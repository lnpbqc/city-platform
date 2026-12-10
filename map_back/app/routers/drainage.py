from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import JSONResponse, FileResponse, Response
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool

from app.schemas.drainage import DrainageInput
from app.services import drainage
from app.services import drainage_packages

router = APIRouter(prefix="/api/drainage", tags=["drainage"])
MULTIPART_OVERHEAD = 64 * 1024


class DrainagePackageRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def bounded_upload(request: Request):
            limit = drainage_packages.upload_limit() + MULTIPART_OVERHEAD
            declared = request.headers.get("content-length", "")
            if declared.isdecimal() and int(declared) > limit:
                raise drainage_packages.upload_too_large()
            received = 0

            async def receive():
                nonlocal received
                message = await request.receive()
                received += len(message.get("body", b""))
                if received > limit:
                    raise drainage_packages.upload_too_large()
                return message

            return await handle(Request(request.scope, receive))

        return bounded_upload


async def import_package(file: UploadFile = File()):
    raw = await file.read(drainage_packages.upload_limit() + 1)
    return await run_in_threadpool(drainage_packages.import_package, raw)


router.add_api_route("/packages", import_package, methods=["POST"], status_code=201,
                     route_class_override=DrainagePackageRoute)


@router.get("/packages")
def list_packages():
    return drainage_packages.list_packages()


@router.get("/packages/{identity}/download")
def download_package(identity: str):
    drainage_packages.get_package(identity)
    return FileResponse(drainage_packages.directory() / identity / "package.zip", filename="drainage-" + identity[:8] + ".zip")


@router.get("/packages/{identity}/prepared-download")
def download_prepared_package(identity: str):
    return Response(drainage_packages.prepared_zip(identity), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="drainage-prepared-' + identity[:8] + '.zip"'})


@router.get("/model")
def get_model():
    return drainage.demo_model()


@router.post("/runs", status_code=201)
def create_run(body: DrainageInput):
    return drainage.create_run(body)


@router.get("/runs")
def list_runs():
    return drainage.list_runs()


@router.get("/runs/{identity}")
def get_run(identity: str):
    return drainage.get_run(identity)


@router.get("/runs/{identity}/download")
def download_run(identity: str):
    result = drainage.get_run(identity)
    return JSONResponse(result, headers={"Content-Disposition": f'attachment; filename="drainage-{result["id"]}.json"'})
