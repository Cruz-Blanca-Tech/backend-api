"""Políticas RBAC centralizadas (RF-02).

Espejan la matriz de acceso del frontend (cruz-blanca-app/src/config/routes.ts):
  - Todo el personal autenticado (ALLOW_ANY_STAFF): dashboard, beneficiarios
    (censurado según rol) y reportes/exportaciones CSV (censurados según rol).
  - Operación general (ALLOW_OPERATIONS - Admin, Revisor, Operativo): carga de lotes
    documentales y lectura operativa (con datos sensibles de menores censurados para Operativo).
  - Edición MDM y aprobación de Triaje (ALLOW_MDM_AND_TRIAGE_EDIT - Admin, Revisor):
    revisión/aprobación/rechazo en triaje, alta y edición en MDM (Beneficiarios y Colegios).
  - Solo Admin (ALLOW_ADMIN_ONLY): gestión de usuarios, cambio de roles, programas,
    actividades y catálogo documental.
"""
from src.contexts.security_access.domain.value_objects.role import Role
from src.contexts.security_access.infrastructure.api.dependencies.role_checker import RoleChecker


ALLOW_ANY_STAFF = RoleChecker([Role.ADMIN, Role.OPERATIVO, Role.REVISOR, Role.VISUALIZADOR])
ALLOW_OPERATIONS = RoleChecker([Role.ADMIN, Role.OPERATIVO, Role.REVISOR])
ALLOW_MDM_AND_TRIAGE_EDIT = RoleChecker([Role.ADMIN, Role.REVISOR])
ALLOW_ADMIN_OR_REVIEWER = ALLOW_MDM_AND_TRIAGE_EDIT
ALLOW_ADMIN_OR_OPERATIVO = RoleChecker([Role.ADMIN, Role.OPERATIVO])
ALLOW_ADMIN_ONLY = RoleChecker([Role.ADMIN])
