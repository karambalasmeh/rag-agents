from io import BytesIO

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.api.dependencies import get_container
from app.domain.models import ReportRequest
from app.infrastructure.bootstrap import ServiceContainer

router = APIRouter()


@router.post("/report")
async def generate_report(
    req: ReportRequest,
    container: ServiceContainer = Depends(get_container),
) -> StreamingResponse:
    artifact = await container.reports.generate(req)
    headers = {"Content-Disposition": f'attachment; filename="{artifact.filename}"'}
    return StreamingResponse(BytesIO(artifact.content), media_type=artifact.media_type, headers=headers)
