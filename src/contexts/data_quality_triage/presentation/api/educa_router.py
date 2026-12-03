from uuid import UUID
import logging
from fastapi import APIRouter, Depends, HTTPException

from src.contexts.data_quality_triage.application.shared.schemas.triage_schemas import (
    TriageCaseDetailResponse, DiscrepancySchema, TriageRejectRequest
)
from src.contexts.data_quality_triage.application.educa.schemas.educa_inscription_schemas import EducaInscriptionData, EducaTriageCaseDetailResponse, EducaTriageCasePreviewResponse
from src.contexts.data_quality_triage.infrastructure.dependencies.triage_deps import (
    get_submit_correction_use_case, get_triage_repository, get_reject_dossier_use_case, get_retry_case_sync_use_case
)
from src.contexts.data_quality_triage.infrastructure.persistence.repositories.sql_triage_repository import SqlTriageRepository
from src.contexts.data_quality_triage.application.shared.use_cases.submit_correction_use_case import SubmitCorrectionUseCase
from src.contexts.data_quality_triage.application.shared.use_cases.reject_dossier_use_case import RejectDossierUseCase
from src.contexts.data_quality_triage.application.use_cases.retry_case_sync_use_case import RetryCaseSyncUseCase
from src.contexts.data_quality_triage.application.shared.factories.dossier_factory import DossierFactory
from src.contexts.data_quality_triage.domain.shared.value_objects.activity_type import ActivityType
from src.contexts.security_access.infrastructure.dependencies import get_current_user
from src.contexts.security_access.infrastructure.api.dependencies.policies import (
    ALLOW_OPERATIONS,
    ALLOW_MDM_AND_TRIAGE_EDIT,
)
from src.contexts.security_access.domain.value_objects.token_claims import TokenClaims
from dataclasses import asdict

logger = logging.getLogger(__name__)
# RF-02: Lectura operativa para Admin/Revisor/Operativo; edición/aprobación/rechazo solo Admin y Revisor.
router = APIRouter(prefix="/educa", tags=["Educa Triage"], dependencies=[Depends(ALLOW_OPERATIONS)])

@router.get("/{case_id}", response_model=EducaTriageCasePreviewResponse)
async def get_educa_triage_case(
    case_id: UUID,
    triage_repo: SqlTriageRepository = Depends(get_triage_repository)
):
    """
    Recupera el expediente de triage específico de Educa.
    Devuelve la data fuertemente tipada con EducaInscriptionData.
    """
    case = await triage_repo.get_by_id(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Expediente no encontrado")
        
    if case.activity_type != "EDUCA_INSCRIPTION":
        raise HTTPException(
            status_code=400, 
            detail=f"Este endpoint es exclusivo para EDUCA_INSCRIPTION. El expediente pertenece a {case.activity_type}."
        )

    discrepancies = [
        DiscrepancySchema.from_domain(d) for d in case.discrepancies
    ]

    # Reconstruimos la entidad de dominio para asegurar integridad
    domain_entity = DossierFactory.reconstitute(case.dossier_data, ActivityType(case.activity_type))

    return EducaTriageCasePreviewResponse(
        status=case.status.value,
        sync_status=case.sync_status,
        sync_error=case.sync_error,
        dossier_data=asdict(domain_entity),
        discrepancies=discrepancies,
    )

@router.patch("/{case_id}", response_model=EducaTriageCaseDetailResponse, dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
async def submit_correction(
    case_id: UUID,
    payload: EducaInscriptionData,
    submit_correction_uc: SubmitCorrectionUseCase = Depends(get_submit_correction_use_case),
    triage_repo: SqlTriageRepository = Depends(get_triage_repository),
    current_user: TokenClaims = Depends(get_current_user),
):
    """
    Guarda las correcciones manuales hechas sobre un expediente de Educa.
    Tipado fuertemente con EducaInscriptionData.
    """
    case_record = await triage_repo.get_by_id(case_id)
    if not case_record:
        raise HTTPException(status_code=404, detail="Expediente no encontrado")
        
    if case_record.activity_type != "EDUCA_INSCRIPTION":
        raise HTTPException(
            status_code=400, 
            detail=f"Este endpoint es exclusivo para EDUCA_INSCRIPTION. El expediente pertenece a {case_record.activity_type}."
        )

    case = await submit_correction_uc.execute(
        case_id=case_id, 
        user_id=current_user.user_id,
        corrected_data=payload.model_dump()
    )

    discrepancies = [
        DiscrepancySchema.from_domain(d) for d in case.discrepancies
    ]

    return EducaTriageCaseDetailResponse(
        id=str(case.id), batch_id=str(case.batch_id), dni_reference=case.dni_reference,
        status=case.status.value, verdict=case.verdict.value,
        sync_status=case.sync_status,
        sync_error=case.sync_error,
        confidence_scores=case.confidence_scores,
        dossier_data=case.dossier_data,
        discrepancies=discrepancies,
    )

@router.post("/{case_id}/reject", dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
async def reject_triage_case(
    case_id: UUID,
    payload: TriageRejectRequest,
    reject_uc: RejectDossierUseCase = Depends(get_reject_dossier_use_case),
    triage_repo: SqlTriageRepository = Depends(get_triage_repository),
    current_user: TokenClaims = Depends(get_current_user),
):
    """
    Rechaza un expediente específico de Educa, indicando un motivo.
    """
    case_record = await triage_repo.get_by_id(case_id)
    if not case_record:
        raise HTTPException(status_code=404, detail="Expediente no encontrado")
        
    if case_record.activity_type != "EDUCA_INSCRIPTION":
        raise HTTPException(
            status_code=400, 
            detail=f"Este endpoint es exclusivo para EDUCA_INSCRIPTION. El expediente pertenece a {case_record.activity_type}."
        )

    await reject_uc.execute(case_id=case_id, user_id=current_user.user_id, reason=payload.reason)
    
    return {"case_id": str(case_id), "message": "Expediente rechazado correctamente"}

@router.post("/{case_id}/retry-sync", dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
async def retry_case_sync(
    case_id: UUID,
    uc: RetryCaseSyncUseCase = Depends(get_retry_case_sync_use_case)
):
    """Reintenta la sincronización con Beneficiarios (MDM) de un expediente aprobado.

    Es el reintento de a uno: se usa desde la ficha del expediente que falló,
    donde además se ve el motivo concreto del error. El reintento del lote entero
    se fue con el botón "Validar y cargar lote", así que acá solo queda este.

    Devuelve 400 si el expediente no está aprobado, o si ya está en el registro de
    beneficiarios (en ese caso no hay nada que reintentar y volver a correr el
    handler escribiría dos veces sobre el mismo beneficiario).
    """
    try:
        return await uc.execute(case_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/manual-trigger", status_code=202, dependencies=[Depends(ALLOW_MDM_AND_TRIAGE_EDIT)])
async def manual_triage_trigger(batch_id: UUID, dni_reference: str):
    """
    Endpoint de rescate/soporte técnico para Educa: 
    Dispara manualmente el motor de Triage simulando el OCR.
    """
    from src.core.events.event_dispatcher import EventDispatcher
    from src.contexts.shared.events.documents_extracted_event import DocumentsExtractedEvent
    
    activity_type = "EDUCA_INSCRIPTION"
    event = DocumentsExtractedEvent(
        batch_id=batch_id,
        activity_type=activity_type,
        dni_reference=dni_reference
    )
    
    await EventDispatcher.dispatch(event)
    
    return {
        "status": "accepted",
        "message": f"Señal de triage enviada manualmente para el DNI {dni_reference} con actividad {activity_type}",
        "action_required": "Revisa la bandeja de entrada (/batch/{batch_id}) en unos segundos"
    }
