from fastapi import APIRouter
from fastapi import Request

from app.schemas.common import UploadLimitsOutput, VersionOutput
from app.services.oem.assets import MODEL_VERSION
from app.services import uploads

router = APIRouter()


@router.get("/api/health")
def health():
    return {"status": "ok"}


@router.get("/api/upload-limits", response_model=UploadLimitsOutput)
def upload_limits():
    return {
        'geojson_max_bytes': uploads.GEOJSON_LIMIT,
        'zip_max_bytes': uploads.ZIP_LIMIT,
        'zip_expanded_max_bytes': uploads.EXPANDED_LIMIT,
        'zip_max_entries': uploads.FILE_LIMIT,
    }


@router.get("/api/version", response_model=VersionOutput)
def version(request: Request):
    return {"service_version": request.app.version, "api_version": "1.0", "model_version": MODEL_VERSION, "data_version": "oem-8-class-v1"}
