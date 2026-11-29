import httpx
import pytest

from app.database import SessionLocal
from app.models import OemResult
from app.services.oem.worker import oem_queue
from test_oem import prepare
from test_oem_results import run, finish, resolve
from test_oem_management import delete, wait_operation


@pytest.mark.parametrize('kind', ['tasks', 'batches', 'choice'])
def test_cleanup_keeps_every_remote_attempt_across_retries(client, monkeypatch, kind):
    oem_queue.close()
    task, batch = prepare(client)
    result = run(client, batch)
    for number in range(1, 4):
        with SessionLocal() as session:
            row = session.get(OemResult, result['id'])
            row.status, row.remote_id = 'failed', f'attempt-{number}'
            session.commit()
        if number < 3:
            response = client.post(f"/api/oem/results/{result['id']}/retry")
            assert response.status_code == 200, response.text
    if kind == 'choice':
        finish(result['id'])
        replacement = run(client, batch, 'sparsemask')
        finish(replacement['id'], 4)
    removed = []
    offline = [kind != 'choice']
    def remote(request):
        if offline[0]:
            raise httpx.ConnectError('offline', request=request)
        assert request.method == 'DELETE'
        assert request.url.params['purge'] == 'true'
        removed.append(request.url.path.rsplit('/', 1)[-1])
        return httpx.Response(200, json={'purged': True})
    original = httpx.Client
    monkeypatch.setattr(httpx, 'Client', lambda **kwargs: original(transport=httpx.MockTransport(remote), **kwargs))
    monkeypatch.setenv('OEM_SERVICE_URL', 'http://inference.test')
    if kind == 'choice':
        resolve(client, batch, replacement['id'])
    else:
        target = task if kind == 'tasks' else batch
        operation = wait_operation(client, delete(client, kind, target['id'], 'all-attempts'))
        assert operation['status'] == 'failed'
        offline[0] = False
        retry = client.post(f"/api/oem/operations/{operation['id']}/retry")
        assert wait_operation(client, retry)['status'] == 'succeeded'
    assert set(removed) == {'attempt-1', 'attempt-2', 'attempt-3'}
