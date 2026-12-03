from fastapi import APIRouter, File, UploadFile
from fastapi.responses import JSONResponse, FileResponse, Response
from starlette.concurrency import run_in_threadpool

from app.schemas.drainage import DrainageInput
from app.services import drainage
from app.services import drainage_packages
from app.errors import ApiProblem

router = APIRouter(prefix="/api/drainage", tags=["drainage"])


@router.post("/packages", status_code=201)
async def import_package(file: UploadFile = File()):
    raw = await file.read(drainage_packages.MAX_BYTES + 1)
    if len(raw) > drainage_packages.MAX_BYTES:
        raise ApiProblem(413, "DRAINAGE_PACKAGE_TOO_LARGE", "排水ZIP不能超过20MiB")
    return await run_in_threadpool(drainage_packages.import_package, raw)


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
