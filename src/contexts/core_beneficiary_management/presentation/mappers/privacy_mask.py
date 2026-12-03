"""Enmascarado y censura multinivel de datos personales de menores (RF-11, ISO/IEC 27001 A.8.11).

Niveles de visibilidad por rol:
  - ADMIN y REVISOR (Nivel 1 - Sin censura): Acceso completo para validación de triaje y edición en MDM.
  - OPERATIVO (Nivel 2 - Censura sensible/operativa): Solo carga lotes y consulta en modo lectura;
    ve primer nombre + apellidos en iniciales, DNI parcial ("****5678"), sin fecha de nacimiento,
    sin dirección domiciliaria, ficha médica/salud censurada y teléfonos/DNI de familiares enmascarados.
  - VISUALIZADOR (Nivel 3 - Censura total/estadística): DNI reducido a últimos 4 dígitos ("****5678"),
    nombres y apellidos reducidos a iniciales, sin fecha de nacimiento ni acceso a ficha individual.
"""
from typing import Optional
from src.contexts.security_access.domain.value_objects.role import Role
from src.contexts.core_beneficiary_management.presentation.schemas.beneficiary_schemas import (
    BeneficiaryResponse,
    BeneficiarySummaryResponse,
)


def mask_dni(dni: str) -> str:
    dni = (dni or "").strip()
    return "****" + dni[-4:] if dni else ""


def mask_phone(phone: Optional[str]) -> Optional[str]:
    if not phone:
        return None
    clean = phone.strip()
    if len(clean) <= 3:
        return "***"
    return "***-***-" + clean[-3:]


def _mask_word(word: str, first: bool) -> str:
    if not word:
        return ""
    if first:
        return word[0].upper()
    return word[0].upper() + "*" * min(max(len(word) - 1, 1), 4)


def mask_first_name(first_name: str) -> str:
    words = (first_name or "").split()
    return " ".join(_mask_word(w, i == 0) for i, w in enumerate(words))


def mask_partial_first_name(first_name: str) -> str:
    """Mantiene visible el primer nombre para referencia operativa y enmascara segundos nombres."""
    words = (first_name or "").split()
    if not words:
        return ""
    if len(words) == 1:
        return words[0]
    return " ".join([words[0]] + [_mask_word(w, False) for w in words[1:]])


def mask_last_name(last_name: str) -> str:
    return " ".join(_mask_word(w, False) for w in (last_name or "").split())


def mask_full_name_for_role(full_name: str, role: Optional[Role]) -> str:
    """Enmascara un nombre completo concatenado según el rol (útil para exportaciones CSV)."""
    if role in (None, Role.ADMIN, Role.REVISOR):
        return full_name
    words = (full_name or "").split()
    if not words:
        return ""
    if role == Role.OPERATIVO:
        return " ".join([words[0]] + [_mask_word(w, False) for w in words[1:]])
    # VISUALIZADOR
    return " ".join(_mask_word(w, i == 0) for i, w in enumerate(words))


def mask_summary(item: BeneficiarySummaryResponse) -> BeneficiarySummaryResponse:
    """Enmascarado total para rol Visualizador (compatibilidad directa con RF-11)."""
    return item.model_copy(update={
        "dni": mask_dni(item.dni),
        "first_name": mask_first_name(item.first_name),
        "last_name": mask_last_name(item.last_name),
        "birth_date": None,
    })


def mask_summary_for_role(
    item: BeneficiarySummaryResponse,
    role: Optional[Role],
) -> BeneficiarySummaryResponse:
    """Aplica el nivel de censura correspondiente en el listado de beneficiarios."""
    if role == Role.VISUALIZADOR:
        return mask_summary(item)
    if role == Role.OPERATIVO:
        return item.model_copy(update={
            "dni": mask_dni(item.dni),
            "first_name": mask_partial_first_name(item.first_name),
            "last_name": mask_last_name(item.last_name),
            "birth_date": None,
        })
    return item


def mask_detail_for_role(
    beneficiary: BeneficiaryResponse,
    role: Optional[Role],
) -> BeneficiaryResponse:
    """Censura datos sensibles del niño (salud, dirección, DNI, familiares) en la ficha de detalle."""
    if role in (None, Role.ADMIN, Role.REVISOR):
        return beneficiary

    masked_medical = None
    if beneficiary.medical is not None:
        masked_medical = beneficiary.medical.model_copy(update={
            "hospitalization_reason": "[Información médica reservada]" if beneficiary.medical.hospitalization_reason else None,
            "operation_reason": "[Información médica reservada]" if beneficiary.medical.operation_reason else None,
            "medications": ["[Reservado]"] if beneficiary.medical.medications else [],
            "allergies": ["[Reservado]"] if beneficiary.medical.allergies else [],
            "diseases": ["[Reservado]"] if beneficiary.medical.diseases else [],
        })

    masked_adults = [
        adult.model_copy(update={
            "dni": mask_dni(adult.dni),
            "first_name": (
                mask_partial_first_name(adult.first_name)
                if role == Role.OPERATIVO
                else mask_first_name(adult.first_name)
            ),
            "last_name": mask_last_name(adult.last_name),
            "birth_date": None,
            "phone": mask_phone(adult.phone),
        })
        for adult in (beneficiary.related_adults or [])
    ]

    return beneficiary.model_copy(update={
        "dni": mask_dni(beneficiary.dni),
        "first_name": (
            mask_partial_first_name(beneficiary.first_name)
            if role == Role.OPERATIVO
            else mask_first_name(beneficiary.first_name)
        ),
        "last_name": mask_last_name(beneficiary.last_name),
        "birth_date": None,
        "address": "[Dirección reservada]" if beneficiary.address else None,
        "medical": masked_medical,
        "related_adults": masked_adults,
        "historical_documents": [],
    })
