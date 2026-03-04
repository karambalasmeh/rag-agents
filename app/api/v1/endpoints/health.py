from fastapi import APIRouter

from app.core.config import settings

router = APIRouter()


@router.get("/health")
async def health():
    return {
        "status": "ok",
        "service": settings.SERVICE_NAME,
        "version": settings.SERVICE_VERSION,
        "env": settings.ENV,
        "llm_provider": settings.LLM_PROVIDER,
        "mock_mode": settings.USE_MOCK_SERVICES,
    }
