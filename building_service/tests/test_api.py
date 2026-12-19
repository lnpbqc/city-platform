from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import ANY, Mock, patch

from fastapi.testclient import TestClient

from building_service.api import Jobs, configured_inference, create_app


EMPTY_RESULT = {"type": "FeatureCollection", "features": []}


class JobApiTests(TestCase):
    def test_shutdown_cancels_queued_work_and_restart_allows_retry(self):
        started, release, pending_done = Event(), Event(), Event()
        calls = []

        def infer(path, *, cancelled, progress):
            calls.append(path.parent.name)
            started.set()
            if not release.wait(5):
                raise RuntimeError('test did not release running predictor')
            return EMPTY_RESULT

        root = Path(self.storage)
        jobs = Jobs(root, infer)
        running = jobs.submit(b'image', 'running')['id']
        stopper = None
        try:
            self.assertTrue(started.wait(2))
            queued = jobs.submit(b'image', 'queued')['id']
            marker = jobs.worker.submit(lambda: None)
            marker.add_done_callback(lambda _: pending_done.set())
            stopper = Thread(target=jobs.shutdown)
            stopper.start()
            self.assertTrue(pending_done.wait(2))
            self.assertTrue(marker.cancelled())
            self.assertTrue(stopper.is_alive())
        finally:
            release.set()
            if stopper is not None:
                stopper.join(5)
            else:
                jobs.worker.shutdown()
        self.assertFalse(stopper.is_alive())
        self.assertEqual(calls, [running])
        self.assertFalse((root / running / 'buildings.geojson').exists())

        with TestClient(create_app(root, lambda: lambda _, **kwargs: EMPTY_RESULT)) as client:
            self.wait_for(client, running, 'failed')
            self.wait_for(client, queued, 'failed')
            retry = self.submit(client, key='retry-after-shutdown').json()['id']
            self.wait_for(client, retry, 'succeeded')

    def test_cancel_signal_reaches_predictor_and_allows_deletion(self):
        started, continue_outline, height_started, release, stopped = (Event() for _ in range(5))
        def infer(_, *, cancelled, progress):
            progress('outline', 6, 16)
            started.set()
            if not continue_outline.wait(5):
                raise RuntimeError('test did not release outline predictor')
            progress('height', 1, 4)
            height_started.set()
            if not release.wait(5):
                raise RuntimeError('test did not release predictor')
            if cancelled():
                progress('height', 2, 4)
                stopped.set()
                raise InterruptedError('已取消')
            return EMPTY_RESULT
        with TestClient(create_app(self.storage, lambda: infer)) as client:
            identity = self.submit(client).json()['id']
            route = f'/v1/jobs/{identity}'
            try:
                self.assertTrue(started.wait(1))
                self.assertEqual(client.get(route).json()['progress'], {'stage': 'outline', 'done': 6, 'total': 16})
                continue_outline.set()
                self.assertTrue(height_started.wait(1))
                self.assertEqual(client.get(route).json()['progress'], {'stage': 'height', 'done': 1, 'total': 4})
                cancelled = client.delete(route).json()
                self.assertEqual(cancelled['status'], 'cancelled')
                self.assertNotIn('progress', cancelled)
                self.assertEqual(client.delete(route + '?purge=true').status_code, 409)
                release.set()
                self.assertTrue(stopped.wait(1))
                self.assertNotIn('progress', client.get(route).json())
                deadline = monotonic() + 2
                while client.delete(route + '?purge=true').status_code == 409 and monotonic() < deadline:
                    sleep(.01)
                self.assertEqual(client.get(route).status_code, 404)
                self.assertFalse((Path(self.storage) / identity).exists())
                next_job = self.submit(client, key='next-job').json()['id']
                self.wait_for(client, next_job, 'succeeded')
            finally:
                continue_outline.set()
                release.set()

    def setUp(self):
        token = patch.dict("os.environ", {"BUILDING_TOKEN": ""})
        token.start()
        self.addCleanup(token.stop)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.storage = directory.name

    def test_model_paths_are_relative_to_the_service_directory(self):
        with patch.dict("os.environ", {
            "BUILDING_MODEL_DIR": "models/test",
            "BUILDING_DEVICE": "cpu",
        }), patch("building_service.api.load_models", return_value=(None, None, "cpu")) as load:
            configured_inference()
        root = Path(__file__).resolve().parents[1]
        load.assert_called_once_with(root / "models/test", "cpu")

    def test_configured_inference_passes_cancellation_and_progress_to_both_predictors(self):
        outline, height = Mock(), Mock()
        cancelled = lambda: True
        progress = Mock()
        with patch('building_service.api.load_models', return_value=(outline, height, 'cpu')), \
                patch('building_service.api.infer_geotiff') as pipeline:
            configured_inference()('input.tif', cancelled=cancelled, progress=progress)
        arguments = pipeline.call_args.kwargs
        self.assertIs(arguments['cancelled'], cancelled)
        arguments['outline']('pixels')
        arguments['height']('pixels')
        outline.assert_called_once_with('pixels', cancelled=cancelled, progress=ANY)
        height.assert_called_once_with('pixels', cancelled=cancelled, progress=ANY)
        outline.call_args.kwargs['progress'](6, 16)
        progress.assert_called_once_with('outline', 6, 16)
        progress.reset_mock()
        height.call_args.kwargs['progress'](1, 4)
        progress.assert_called_once_with('height', 1, 4)

    def submit(self, client, payload=b"test raster", key="trial"):
        return client.post(
            "/v1/jobs", files={"image": ("input.tif", payload, "image/tiff")},
            headers={"Idempotency-Key": key},
        )

    def wait_for(self, client, identity, status):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            state = client.get(f"/v1/jobs/{identity}").json()
            if state["status"] == status:
                return
            if state["status"] in ("failed", "cancelled"):
                self.fail(state)
            sleep(0.02)
        self.fail(f"job did not reach {status}")

    def test_configured_token_protects_jobs_but_not_health(self):
        with patch.dict("os.environ", {"BUILDING_TOKEN": "test-token"}), \
                TestClient(create_app(self.storage, lambda: lambda _, **kwargs: EMPTY_RESULT)) as client:
            self.assertTrue(client.get("/health").json()["ready"])
            self.assertEqual(self.submit(client).status_code, 401)
            client.headers["Authorization"] = "Bearer test-token"
            self.assertEqual(self.submit(client).status_code, 202)

    def test_missing_weights_report_unready_and_reject_submission(self):
        def unavailable():
            raise FileNotFoundError("缺少 建筑模型 权重")

        with TestClient(create_app(self.storage, unavailable)) as client:
            self.assertFalse(client.get("/health").json()["ready"])
            self.assertEqual(self.submit(client).status_code, 503)

    def test_identical_submission_returns_one_persistent_result(self):
        def model():
            return lambda path, **kwargs: EMPTY_RESULT

        with TestClient(create_app(self.storage, model)) as client:
            response = self.submit(client)
            self.assertEqual(response.status_code, 202)
            identity = response.json()["id"]
            self.assertEqual(self.submit(client).json()["id"], identity)
            self.assertEqual(self.submit(client, payload=b"other raster").status_code, 409)
            self.wait_for(client, identity, "succeeded")
            self.assertEqual(client.get(f"/v1/jobs/{identity}/artifacts").json(), EMPTY_RESULT)

        with TestClient(create_app(self.storage, model)) as client:
            self.assertEqual(client.get(f"/v1/jobs/{identity}/artifacts").json(), EMPTY_RESULT)

    def test_cancelled_inference_cannot_publish_a_late_result(self):
        started, release = Event(), Event()

        def inference(_, **kwargs):
            started.set()
            if not release.wait(5):
                raise RuntimeError("test did not release predictor")
            return EMPTY_RESULT

        with TestClient(create_app(self.storage, lambda: inference)) as client:
            identity = self.submit(client).json()["id"]
            route = f"/v1/jobs/{identity}"
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(client.delete(route).json()["status"], "cancelled")
            finally:
                release.set()

        with TestClient(create_app(self.storage, lambda: inference)) as client:
            self.assertEqual(client.get(route).json()["status"], "cancelled")
            self.assertEqual(client.get(route + "/artifacts").status_code, 409)

    def test_failed_inference_can_be_retried_as_a_new_job(self):
        def inference(path, **kwargs):
            if path.read_bytes() == b"bad raster":
                raise ValueError("无法读取影像")
            return EMPTY_RESULT

        with TestClient(create_app(self.storage, lambda: inference)) as client:
            failed = self.submit(client, payload=b"bad raster").json()["id"]
            self.wait_for(client, failed, "failed")
            self.assertEqual(client.get(f"/v1/jobs/{failed}/artifacts").status_code, 409)
            retried = self.submit(client, key="retry").json()["id"]
            self.assertNotEqual(retried, failed)
            self.wait_for(client, retried, "succeeded")

    def test_footprints_are_part_of_the_job_identity(self):
        vector = {"type": "FeatureCollection", "features": []}
        def infer(path, *, footprints, cancelled, progress):
            self.assertEqual(footprints, vector)
            return EMPTY_RESULT
        with TestClient(create_app(self.storage, lambda: infer)) as client:
            files = {"image": ("input.tif", b"test raster"),
                     "footprints": ("outline.geojson", b'{"type":"FeatureCollection","features":[]}')}
            response = client.post("/v1/jobs", files=files, headers={"Idempotency-Key": "trial"})
            self.assertEqual(response.status_code, 202)
            self.wait_for(client, response.json()["id"], "succeeded")
            self.assertEqual(self.submit(client).status_code, 409)

    def test_null_footprints_cannot_fall_back_to_automatic_detection(self):
        with TestClient(create_app(self.storage, lambda: lambda path, **kwargs: EMPTY_RESULT)) as client:
            response = client.post("/v1/jobs", files={
                "image": ("input.tif", b"image"), "footprints": ("invalid.geojson", b"null")})
            self.wait_for(client, response.json()["id"], "failed")

    def test_purge_removes_terminal_task_files_and_is_idempotent(self):
        with TestClient(create_app(self.storage, lambda: lambda _, **kwargs: EMPTY_RESULT)) as client:
            identity = self.submit(client).json()["id"]
            route = f"/v1/jobs/{identity}"
            self.wait_for(client, identity, "succeeded")
            self.assertTrue((Path(self.storage) / identity / "input.tif").is_file())
            self.assertEqual(client.delete(route + "?purge=true").status_code, 200)
            self.assertEqual(client.delete(route + "?purge=true").status_code, 200)
            self.assertEqual(client.get(route).status_code, 404)
            self.assertFalse((Path(self.storage) / identity).exists())

    def test_purge_waits_until_cancelled_predictor_releases_image(self):
        started, release = Event(), Event()
        def infer(_, **kwargs):
            started.set()
            release.wait(5)
            return EMPTY_RESULT
        with TestClient(create_app(self.storage, lambda: infer)) as client:
            identity = self.submit(client).json()["id"]
            route = f"/v1/jobs/{identity}"
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(client.delete(route).json()["status"], "cancelled")
                self.assertEqual(client.delete(route + "?purge=true").status_code, 409)
                self.assertTrue((Path(self.storage) / identity / "input.tif").is_file())
            finally:
                release.set()
