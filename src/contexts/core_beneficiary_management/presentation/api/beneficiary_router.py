import logging
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, status

from src.contexts.core_beneficiary_management.presentation.schemas.beneficiary_schemas import (
    BeneficiaryResponse, PaginatedBeneficiaryResponse, BeneficiaryPatchRequest, BeneficiaryCreateRequest,
    MdmBeneficiaryMatchResponse
)
from src.contexts.core_beneficiary_management.infrastructure.dependencies.beneficiary_deps import (
    get_beneficiaries_use_case, get_beneficiary_by_id_use_case, get_patch_beneficiary_use_case,
    get_create_beneficiary_use_case, get_beneficiary_by_dni_use_case
)
from src.contexts.core_beneficiary_management.application.use_cases.get_beneficiaries_use_case import GetBeneficiariesUseCase
from src.contexts.core_beneficiary_management.application.use_cases.get_beneficiary_by_id_use_case import GetBeneficiaryByIdUseCase
from src.contexts.core_beneficiary_management.application.use_cases.get_beneficiary_by_dni_use_case import GetBeneficiaryByDniUseCase
from src.contexts.core_beneficiary_management.application.use_cases.patch_beneficiary_use_case import PatchBeneficiaryUseCase
from src.contexts.core_beneficiary_management.application.use_cases.create_beneficiary_use_case import CreateBeneficiaryUseCase
from src.core.validators.exceptions import ConflictException, DomainValidationError
from src.contexts.security_access.infrastructure.api.dependencies.policies import (
    ALLOW_ANY_STAFF,
    ALLOW_OPERATIONS,
    ALLOW_MDM_AND_TRIAGE_EDIT,
)
from src.contexts.security_access.infrastructure.dependencies import get_current_user
from src.contexts.security_access.domain.value_objects.token_claims import TokenClaims
from src.contexts.security_access.domain.value_objects.role import Role
from src.contexts.core_beneficiary_management.presentation.mappers.privacy_mask import (
    mask_summary_for_role,
    mask_detail_for_role,
)
from src.core.database import get_async_db
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from src.contexts.core_beneficiary_management.infrastructure.persistence.model.adult_model import AdultModel

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/beneficiaries", tags=["Master Data - Beneficiaries"])

from sqlalchemy import or_

@router.get("/adults/search", dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
async def search_adult(query: str, db: AsyncSession = Depends(get_async_db)):
    """Busca un adulto por su DNI o Nombre/Apellido para autocompletar formularios (solo Admin y Revisor)."""
    stmt = select(AdultModel).where(
        or_(
            AdultModel.dni.ilike(f"{query}%"),
            AdultModel.first_name.ilike(f"%{query}%"),
            AdultModel.last_name.ilike(f"%{query}%")
        )
    ).limit(10)
    
    result = await db.execute(stmt)
    adults = result.scalars().all()
    
    return [
        {
            "id": adult.id,
            "dni": adult.dni,
            "first_name": adult.first_name,
            "last_name": adult.last_name,
            "phone": adult.phone,
            "role": adult.role
        }
        for adult in adults
    ]

@router.get("", response_model=PaginatedBeneficiaryResponse, dependencies=[Depends(ALLOW_ANY_STAFF)])
async def get_beneficiaries(
    skip: int = 0,
    limit: int = 100,
    use_case: GetBeneficiariesUseCase = Depends(get_beneficiaries_use_case),
    current_user: TokenClaims = Depends(get_current_user),
):
    """Obtiene una lista paginada de todos los beneficiarios.

    RF-11: aplica censura multinivel en el servidor según el rol:
      - Admin / Revisor: datos completos.
      - Operativo: primer nombre + apellidos en iniciales, DNI enmascarado y sin fecha de nacimiento.
      - Visualizador: nombres y apellidos en iniciales, DNI enmascarado y sin fecha de nacimiento.
    """
    page = await use_case.execute(skip=skip, limit=limit)
    if current_user.role in (Role.VISUALIZADOR, Role.OPERATIVO):
        page.items = [mask_summary_for_role(item, current_user.role) for item in page.items]
    return page

@router.get("/by-dni/{dni}", response_model=MdmBeneficiaryMatchResponse, dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
async def get_beneficiary_by_dni(
    dni: str,
    use_case: GetBeneficiaryByDniUseCase = Depends(get_beneficiary_by_dni_use_case)
):
    """Busca un beneficiario por DNI en el maestro (triaje): `exists` + snapshot
    de identidad y familiares si está registrado, `exists=false` si no."""
    return await use_case.execute(dni)

@router.get("/{beneficiary_id}", response_model=BeneficiaryResponse, dependencies=[Depends(ALLOW_OPERATIONS)])
async def get_beneficiary(
    beneficiary_id: UUID,
    use_case: GetBeneficiaryByIdUseCase = Depends(get_beneficiary_by_id_use_case),
    current_user: TokenClaims = Depends(get_current_user),
):
    """Obtiene el perfil de un beneficiario por su ID (censurado si el rol es Operativo)."""
    beneficiary = await use_case.execute(beneficiary_id)
    if not beneficiary:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Beneficiary not found")
    return mask_detail_for_role(beneficiary, current_user.role)

@router.patch("/{beneficiary_id}", response_model=BeneficiaryResponse, dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
async def patch_beneficiary(
    beneficiary_id: UUID,
    payload: BeneficiaryPatchRequest,
    use_case: PatchBeneficiaryUseCase = Depends(get_patch_beneficiary_use_case)
):
    """Actualiza parcialmente la información de un beneficiario en MDM (solo Admin y Revisor)."""
    try:
        return await use_case.execute(beneficiary_id, payload)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        logger.error(f"Error patching beneficiary {beneficiary_id}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

@router.post("", response_model=BeneficiaryResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
@router.post("/", response_model=BeneficiaryResponse, status_code=status.HTTP_201_CREATED, include_in_schema=False, dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
async def create_beneficiary(
    payload: BeneficiaryCreateRequest,
    use_case: CreateBeneficiaryUseCase = Depends(get_create_beneficiary_use_case)
):
    """Crea manualmente un nuevo beneficiario en MDM (solo Admin y Revisor)."""
    try:
        return await use_case.execute(payload)
    except ConflictException as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e.message))
    except (DomainValidationError, ValueError) as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Error creating beneficiary: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))

@router.post("/{beneficiary_id}", response_model=BeneficiaryResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
async def create_beneficiary_with_id(
    beneficiary_id: UUID,
    payload: BeneficiaryCreateRequest,
    use_case: CreateBeneficiaryUseCase = Depends(get_create_beneficiary_use_case)
):
    """Crea manualmente un nuevo beneficiario especificando su ID en la URL."""
    try:
        return await use_case.execute(payload, explicit_id=beneficiary_id)
    except ConflictException as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e.message))
    except (DomainValidationError, ValueError) as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Error creating beneficiary with id {beneficiary_id}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))

