from uuid import UUID
import logging
from fastapi import APIRouter, Depends, HTTPException, status

from src.contexts.data_quality_triage.application.shared.schemas.triage_schemas import (
    BatchTriageSummary, TriageRejectRequest, PaginatedTriageResponse, TriageCaseListItem
)
from src.contexts.data_quality_triage.domain.shared.value_objects.triage_status import TriageStatus, TriageVerdict
from src.contexts.data_quality_triage.infrastructure.dependencies.triage_deps import (
    get_reject_batch_use_case, get_cases_by_batch_use_case, get_verify_batch_completion_use_case, get_batch_summary_use_case, get_retry_batch_sync_use_case
)
from src.contexts.data_quality_triage.application.shared.use_cases.reject_batch_use_case import RejectBatchUseCase
from src.contexts.data_quality_triage.application.shared.use_cases.get_cases_by_batch_use_case import GetCasesByBatchUseCase
from src.contexts.data_quality_triage.application.use_cases.verify_batch_completion_use_case import VerifyBatchCompletionUseCase
from src.contexts.data_quality_triage.application.use_cases.get_batch_summary_use_case import GetBatchSummaryUseCase
from src.contexts.data_quality_triage.application.use_cases.retry_batch_sync_use_case import RetryBatchSyncUseCase
from src.contexts.security_access.infrastructure.dependencies import get_current_user
from src.contexts.security_access.infrastructure.api.dependencies.policies import (
    ALLOW_OPERATIONS,
    ALLOW_MDM_AND_TRIAGE_EDIT,
)
from src.contexts.security_access.domain.value_objects.token_claims import TokenClaims

logger = logging.getLogger(__name__)
# RF-02: Lectura de lotes para operación; rechazo/sincronización solo Admin y Revisor.
router = APIRouter(prefix="/batch", tags=["Triage Batches"], dependencies=[Depends(ALLOW_OPERATIONS)])


@router.post("/{batch_id}/reject", dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
async def reject_batch(
    batch_id: UUID,
    payload: TriageRejectRequest,
    reject_uc: RejectBatchUseCase = Depends(get_reject_batch_use_case),
    current_user: TokenClaims = Depends(get_current_user),
):
    """Rechaza masivamente todos los casos pendientes de un lote."""
    try:
        rejected_count = await reject_uc.execute(batch_id=batch_id, user_id=current_user.user_id, reason=payload.reason)
        return {"batch_id": str(batch_id), "rejected_count": rejected_count, "message": f"{rejected_count} expedientes rechazados"}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

@router.get("/{batch_id}/cases", response_model=PaginatedTriageResponse)
async def get_cases_by_batch(
    batch_id: UUID,
    skip: int = 0,
    limit: int = 100,
    use_case: GetCasesByBatchUseCase = Depends(get_cases_by_batch_use_case)
):
    """Devuelve la lista de expedientes de triaje que pertenecen a un lote (batch) específico."""
    return await use_case.execute(batch_id, skip=skip, limit=limit)

@router.post("/{batch_id}/verify-completion", dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
async def verify_batch_completion(batch_id: UUID, uc: VerifyBatchCompletionUseCase = Depends(get_verify_batch_completion_use_case)):
    """Verifica si todos los expedientes de un lote están decididos y sincroniza los que falten.

    Ya no hay un botón que lo llame: cada expediente se carga a MDM al aprobarlo, y
    el lote se cierra solo cuando todos están rechazados y/o cargados
    (`FinalizeBatchIfCompleteUseCase`). Queda el endpoint porque la lógica de
    verificar y sincronizar pendientes es la misma que usa el cierre automático, y
    borrar el use case entero es más riesgoso que dejar el endpoint sin UI.

    OJO: este endpoint devuelve `COMPLETED` con dos significados distintos según
    donde corte (línea 34: "no había nada pendiente", sin haber sincronizado nada;
    línea 186: sincronizó de verdad). Es un nombre sobrecargado: el front ya no lo
    consume, pero si alguien lo vuelve a usar tiene que mirar el `message`.
    """
    return await uc.execute(batch_id)

@router.post("/{batch_id}/retry-sync", dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
async def retry_batch_sync(
    batch_id: UUID,
    uc: RetryBatchSyncUseCase = Depends(get_retry_batch_sync_use_case)
):
    """Reintenta la sincronización con Beneficiarios de todos los expedientes con fallas en un lote."""
    return await uc.execute(batch_id)

@router.get("/{batch_id}/summary")
async def get_batch_summary(batch_id: UUID, uc: GetBatchSummaryUseCase = Depends(get_batch_summary_use_case)):
    """Obtiene un resumen de la cantidad de expedientes aprobados y pendientes de un lote específico."""
    return await uc.execute(batch_id)

@router.get("/verdicts", summary="Obtiene la lista de veredictos de triaje")
async def get_triage_verdicts():
    """Devuelve los veredictos de triaje válidos (AUTO_APPROVED, REQUIRES_TRIAGE, etc)."""
    return [v.value for v in TriageVerdict]

@router.get("/statuses", summary="Obtiene la lista de estados del expediente de triaje")
async def get_triage_statuses():
    """Devuelve los estados de triaje válidos (PENDING_REVIEW, APPROVED, etc)."""
    return [s.value for s in TriageStatus]
