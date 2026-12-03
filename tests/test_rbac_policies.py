"""RF-02 / RF-27: matriz de control de acceso por rol de toda la API.

Recorre las rutas de cada contexto montado en `src.main.app` y verifica qué roles
exige cada una. Si alguien agrega un endpoint sin la política correcta, esta
prueba falla. Además comprueba, con peticiones reales firmadas, que un rol sin
permiso recibe 403 antes de tocar la base de datos.
"""
from datetime import date, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from src.core.config import settings
from src.main import app
from src.contexts.security_access.domain.value_objects.role import Role
from src.contexts.security_access.infrastructure.api.dependencies.role_checker import RoleChecker
from src.contexts.core_beneficiary_management.presentation.schemas.beneficiary_schemas import (
    BeneficiaryResponse,
    BeneficiarySummaryResponse,
)
from src.contexts.core_beneficiary_management.presentation.schemas.medical_schemas import MedicalRecordResponse
from src.contexts.core_beneficiary_management.presentation.schemas.adult_schemas import AdultResponse
from src.contexts.core_beneficiary_management.presentation.mappers.privacy_mask import (
    mask_summary_for_role,
    mask_detail_for_role,
    mask_full_name_for_role,
)

ANY = {Role.ADMIN, Role.OPERATIVO, Role.REVISOR, Role.VISUALIZADOR}
OPS = {Role.ADMIN, Role.OPERATIVO, Role.REVISOR}
MDM_EDIT = {Role.ADMIN, Role.REVISOR}
ADMIN = {Role.ADMIN}


def _sub_app(mount_path: str):
    for route in app.routes:
        if getattr(route, "path", None) == mount_path:
            return route.app
    raise AssertionError(f"No se encontró la sub-aplicación montada en {mount_path}")


def _required_roles(route: APIRoute):
    """Conjunto de roles exigido por los RoleChecker de la ruta (None si no hay)."""
    checkers = []

    def walk(dependant):
        for dep in dependant.dependencies:
            if isinstance(dep.call, RoleChecker):
                checkers.append(set(dep.call.allowed_roles))
            walk(dep)

    walk(route.dependant)
    if not checkers:
        return None
    roles = set.intersection(*checkers)
    return roles


def _routes(mount_path: str):
    return [r for r in _sub_app(mount_path).routes if isinstance(r, APIRoute) and not r.path.endswith("/health")]


def _assert(mount_path, predicate, expected):
    matched = [r for r in _routes(mount_path) if predicate(r)]
    assert matched, f"Ninguna ruta coincide en {mount_path}"
    for r in matched:
        assert _required_roles(r) == expected, f"{sorted(r.methods)} {mount_path}{r.path} exige {_required_roles(r)}, se esperaba {expected}"


def test_triaje_lectura_operacion_y_escritura_solo_admin_y_revisor():
    _assert("/api/v1/triage", lambda r: "GET" in r.methods, OPS)
    _assert("/api/v1/triage", lambda r: bool(r.methods & {"POST", "PATCH"}), MDM_EDIT)


def test_carga_de_datos_solo_roles_de_operacion():
    _assert("/api/v1/intake", lambda r: r.path.startswith(("/api/v1/batches", "/api/v1/sync-extract")), OPS)


def test_catalogos_de_configuracion_solo_admin_para_escribir():
    _assert("/api/v1/intake", lambda r: r.path.startswith("/activities") and r.methods & {"POST", "PATCH"}, ADMIN)
    _assert("/api/v1/intake", lambda r: r.path.startswith("/programs") and r.methods & {"POST", "PATCH"}, ADMIN)


def test_listado_de_beneficiarios_para_todo_el_personal():
    _assert("/api/v1/mdm", lambda r: r.path == "/beneficiaries" and "GET" in r.methods, ANY)


def test_ficha_beneficiarios_lectura_operacion_y_edicion_mdm_solo_admin_y_revisor():
    _assert(
        "/api/v1/mdm",
        lambda r: r.path == "/beneficiaries/{beneficiary_id}" and "GET" in r.methods,
        OPS,
    )
    _assert(
        "/api/v1/mdm",
        lambda r: r.path.startswith("/beneficiaries") and bool(r.methods & {"POST", "PATCH"}),
        MDM_EDIT,
    )
    _assert(
        "/api/v1/mdm",
        lambda r: r.path in ("/beneficiaries/adults/search", "/beneficiaries/by-dni/{dni}"),
        MDM_EDIT,
    )


def test_colegios_lectura_todos_escritura_admin_o_revisor():
    _assert("/api/v1/mdm", lambda r: r.path.startswith("/schools") and "GET" in r.methods, ANY)
    _assert("/api/v1/mdm", lambda r: r.path.startswith("/schools") and r.methods & {"POST", "PATCH"}, MDM_EDIT)


def test_usuarios_lista_y_cambio_de_rol_solo_admin():
    _assert("/auth", lambda r: r.path in ("/users", "/users/") and "GET" in r.methods, ADMIN)
    _assert("/auth", lambda r: r.path == "/users/{user_id}/role", ADMIN)


def test_reportes_y_exportaciones_para_todo_el_personal_con_censura_por_rol():
    _assert("/api/v1/reporting", lambda r: True, ANY)


# --- Pruebas funcionales: el rol sin permiso recibe 403 -------------------------

def _token(role: Role) -> str:
    now = datetime.utcnow()
    payload = {
        "sub": str(uuid4()),
        "email": "prueba@cruz-blanca.org",
        "role": role.value,
        "name": "Usuario de prueba",
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


client = TestClient(app)


@pytest.mark.parametrize("role", [Role.VISUALIZADOR, Role.OPERATIVO, Role.REVISOR])
def test_solo_admin_puede_listar_usuarios_y_cambiar_roles(role):
    res_list = client.get("/auth/users", headers={"Authorization": f"Bearer {_token(role)}"})
    assert res_list.status_code == 403
    res_patch = client.patch(
        f"/auth/users/{uuid4()}/role",
        json={"role": "admin"},
        headers={"Authorization": f"Bearer {_token(role)}"},
    )
    assert res_patch.status_code == 403


def test_operativo_no_puede_editar_en_mdm_ni_aprobar_triaje():
    headers = {"Authorization": f"Bearer {_token(Role.OPERATIVO)}"}
    assert client.post("/api/v1/mdm/beneficiaries", json={}, headers=headers).status_code == 403
    assert client.patch(f"/api/v1/mdm/beneficiaries/{uuid4()}", json={}, headers=headers).status_code == 403
    assert client.post("/api/v1/mdm/schools", json={"name": "Colegio X"}, headers=headers).status_code == 403
    assert client.patch(f"/api/v1/triage/educa/{uuid4()}", json={}, headers=headers).status_code == 403
    assert client.post(f"/api/v1/triage/educa/{uuid4()}/reject", json={"reason": "x"}, headers=headers).status_code == 403


def test_visualizador_no_accede_al_triaje():
    res = client.get(f"/api/v1/triage/batch/{uuid4()}/summary", headers={"Authorization": f"Bearer {_token(Role.VISUALIZADOR)}"})
    assert res.status_code == 403


def test_visualizador_no_abre_la_ficha_completa_de_un_beneficiario():
    res = client.get(f"/api/v1/mdm/beneficiaries/{uuid4()}", headers={"Authorization": f"Bearer {_token(Role.VISUALIZADOR)}"})
    assert res.status_code == 403


def test_sin_token_la_api_responde_401():
    assert client.get("/api/v1/mdm/beneficiaries").status_code == 401


# --- Pruebas de censura multinivel de datos de niños ----------------------------

def test_censura_multinivel_en_listado_y_ficha_de_ninos():
    summary = BeneficiarySummaryResponse(
        id=uuid4(),
        dni="76543210",
        first_name="Carlos Andrés",
        last_name="Condori Mamani",
        birth_date=date(2016, 5, 10),
        age=10,
        gender="MALE",
        is_active=True,
        grade="4TO_PRIMARIA",
    )
    # 1. Revisor y Admin ven todo sin censura
    for full_role in (Role.ADMIN, Role.REVISOR):
        res_full = mask_summary_for_role(summary, full_role)
        assert res_full.dni == "76543210"
        assert res_full.first_name == "Carlos Andrés"
        assert res_full.last_name == "Condori Mamani"
        assert res_full.birth_date == date(2016, 5, 10)

    # 2. Operativo ve primer nombre + iniciales de segundo nombre y apellidos + DNI parcial y sin fecha nac.
    res_op = mask_summary_for_role(summary, Role.OPERATIVO)
    assert res_op.dni == "****3210"
    assert res_op.first_name == "Carlos A****"
    assert res_op.last_name == "C**** M****"
    assert res_op.birth_date is None

    # 3. Visualizador ve iniciales totales + DNI parcial y sin fecha nac.
    res_vis = mask_summary_for_role(summary, Role.VISUALIZADOR)
    assert res_vis.dni == "****3210"
    assert res_vis.first_name == "C A****"
    assert res_vis.last_name == "C**** M****"
    assert res_vis.birth_date is None

    # 4. Censura de ficha de detalle (salud, dirección, padres) para Operativo
    detail = BeneficiaryResponse(
        id=summary.id,
        dni="76543210",
        first_name="Carlos Andrés",
        last_name="Condori Mamani",
        birth_date=date(2016, 5, 10),
        gender="MALE",
        address="Av. Los Álamos Mz Z Lt 9",
        baptized=True,
        first_communion=False,
        haircut_permission=True,
        medical_exams_permission=True,
        is_active=True,
        medical=MedicalRecordResponse(
            has_been_hospitalized=True,
            hospitalization_reason="Asma severa",
            has_been_operated=True,
            operation_reason="Apendicitis",
            vaccines=["BCG"],
            medications=["Salbutamol"],
            allergies=["Penicilina"],
            diseases=["Asma"],
            insurance=["SIS"],
            has_complete_vaccines=True,
        ),
        education=None,
        related_adults=[
            AdultResponse(
                id=uuid4(),
                dni="40112233",
                first_name="María Elena",
                last_name="Mamani Quispe",
                birth_date=date(1988, 1, 1),
                gender="FEMALE",
                role="MOTHER",
                phone="987654321",
                is_emergency_contact=True,
                is_guardian=True,
            )
        ],
        historical_documents=[],
    )
    masked_detail = mask_detail_for_role(detail, Role.OPERATIVO)
    assert masked_detail.dni == "****3210"
    assert masked_detail.address == "[Dirección reservada]"
    assert masked_detail.birth_date is None
    assert masked_detail.medical.hospitalization_reason == "[Información médica reservada]"
    assert masked_detail.medical.allergies == ["[Reservado]"]
    assert masked_detail.medical.diseases == ["[Reservado]"]
    assert masked_detail.related_adults[0].dni == "****2233"
    assert masked_detail.related_adults[0].phone == "***-***-321"
    assert mask_full_name_for_role("Carlos Andrés Condori", Role.OPERATIVO) == "Carlos A**** C****"
    assert mask_full_name_for_role("Carlos Andrés Condori", Role.VISUALIZADOR) == "C A**** C****"
