from fastapi import APIRouter, Depends

from app.api.dependencies import get_container
from app.domain.models import PersonalizationResponse, PersonalizationUpsertRequest
from app.infrastructure.bootstrap import ServiceContainer

router = APIRouter()


@router.put("/users/{user_id}/personalization", response_model=PersonalizationResponse)
async def upsert_personalization(
    user_id: str,
    req: PersonalizationUpsertRequest,
    container: ServiceContainer = Depends(get_container),
) -> PersonalizationResponse:
    record = container.repository.upsert_personalization(
        user_id=user_id,
        job=req.job,
        sector_type=req.sector_type,
        institution=req.institution,
        language_pref=req.language_pref,
    )
    return PersonalizationResponse(
        user_id=record.user_id,
        job=record.job,
        sector_type=record.sector_type,
        institution=record.institution,
        language_pref=record.language_pref,
        updated_at=record.updated_at.isoformat() if record.updated_at else None,
    )


@router.get("/users/{user_id}/personalization", response_model=PersonalizationResponse)
async def get_personalization(
    user_id: str,
    container: ServiceContainer = Depends(get_container),
) -> PersonalizationResponse:
    record = container.repository.get_personalization(user_id)
    return PersonalizationResponse(
        user_id=record.user_id,
        job=record.job,
        sector_type=record.sector_type,
        institution=record.institution,
        language_pref=record.language_pref,
        updated_at=record.updated_at.isoformat() if record.updated_at else None,
    )
