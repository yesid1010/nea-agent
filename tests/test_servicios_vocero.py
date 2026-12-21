"""vocero-crm fork 102 — agenda multiprofesional en Vocero raíz.

El perfil trae `agenda.services`; Nea pide los horarios de ESE servicio (y del
profesional, si el lead lo nombró) mandando `serviceId` y `agendaId`. El CRM
registra la oferta con ellos, así que `book_session` no cambia. Con un Vocero
de una sola agenda nada de esto aparece.
"""
from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.crm import CrmClient, ServicioRequerido
from app.profile import BusinessProfile, profile_from_payload
from app.tools import (
    ToolRuntime,
    profesionales_del_contexto,
    resolver_servicio,
    tool_schemas,
)
from tests.conftest import CRM_CONV_ID, IDENTITY, make_ctx

SERVICIOS = [
    {"id": "svc_limp", "name": "Limpieza", "durationMinutes": 30},
    {"id": "svc_endo", "name": "Endodoncia", "durationMinutes": 90},
    {"id": "svc_val", "name": "Valoración", "durationMinutes": 20},
]
CONTEXTO = {
    "booking": {
        "timezone": "America/Bogota",
        "agendas": [
            {"id": "pro_ana", "name": "Dra. Ana", "description": "Atiende: Endodoncia, Limpieza"},
            {"id": "pro_beto", "name": "Dr. Beto", "description": "Atiende: Limpieza"},
        ],
    }
}


def test_el_perfil_lee_los_servicios_y_tolera_basura():
    p = profile_from_payload(
        {
            "profile": {"name": "Sofía"},
            "kb": "x",
            "agenda": {"mode": "multiprofesional", "services": SERVICIOS + [{"id": 3}, "basura", {"name": "sin id"}]},
        },
        "Nea",
    )
    assert [s["id"] for s in p.servicios] == ["svc_limp", "svc_endo", "svc_val"]
    assert profile_from_payload({"profile": {}}, "Nea").servicios == []
    assert profile_from_payload({"profile": {}, "agenda": "raro"}, "Nea").servicios == []


@pytest.mark.parametrize(
    "valor,esperado",
    [("limpieza", "svc_limp"), ("ENDODONCIA", "svc_endo"), ("valoracion", "svc_val"), ("svc_endo", "svc_endo"), ("ortodoncia", None), ("", None)],
)
def test_resolver_servicio(valor, esperado):
    s = resolver_servicio(valor, SERVICIOS)
    assert (s["id"] if s else None) == esperado


def test_propose_slots_ofrece_el_parametro_servicio():
    schema = next(t for t in tool_schemas() if t["function"]["name"] == "propose_slots")
    assert "servicio" in schema["function"]["parameters"]["properties"]


class _CrmQueAnota:
    def __init__(self, error: Exception | None = None) -> None:
        self.llamadas: list[dict[str, Any]] = []
        self.error = error

    async def consultar_huecos(self, conversation_id: str, **kw: Any) -> dict[str, Any]:
        self.llamadas.append(kw)
        if self.error:
            raise self.error
        return {
            "slots": [
                {
                    "startUtc": "2027-01-04T14:00:00.000Z",
                    "endUtc": "2027-01-04T15:30:00.000Z",
                    "label": "lun 4 ene, 9:00",
                    "dayLabel": "el lunes 4 de enero",
                    "time": "9:00",
                    "agenda": {"id": "pro_ana", "name": "Dra. Ana"},
                }
            ],
            "query": None,
        }

    async def aclose(self) -> None:  # pragma: no cover
        return None


async def _runtime(crm: _CrmQueAnota, servicios=SERVICIOS):
    ctx = make_ctx()
    real = ctx.crm
    ctx.crm = crm  # type: ignore[assignment]
    conv = await ctx.store.get_or_create_conversation(IDENTITY)
    rt = ToolRuntime(
        ctx,
        conv,
        CRM_CONV_ID,
        profile=BusinessProfile(servicios=list(servicios)),
        profesionales=profesionales_del_contexto(CONTEXTO),
    )
    return rt, real


async def test_quiero_endodoncia_con_ana_pide_ese_servicio_y_esa_profesional():
    crm = _CrmQueAnota()
    rt, real = await _runtime(crm)
    try:
        r = await rt.execute("propose_slots", {"servicio": "endodoncia", "profesional": "Ana"})
        assert crm.llamadas[-1]["servicio_id"] == "svc_endo"
        assert crm.llamadas[-1]["agenda_id"] == "pro_ana"
        assert r["ok"] and r["slots"][0]["label"].endswith("con Dra. Ana")
    finally:
        await real.aclose()


async def test_servicio_desconocido_no_consulta_y_lista_los_que_hay():
    crm = _CrmQueAnota()
    rt, real = await _runtime(crm)
    try:
        r = await rt.execute("propose_slots", {"servicio": "ortodoncia"})
        assert r["ok"] is False and r["error"] == "servicio_desconocido"
        assert {s["nombre"] for s in r["servicios"]} == {"Limpieza", "Endodoncia", "Valoración"}
        assert crm.llamadas == []
    finally:
        await real.aclose()


async def test_sin_servicio_consulta_igual_y_el_crm_usa_el_de_por_defecto():
    crm = _CrmQueAnota()
    rt, real = await _runtime(crm)
    try:
        await rt.execute("propose_slots", {})
        assert "servicio_id" not in crm.llamadas[-1]
    finally:
        await real.aclose()


async def test_si_el_crm_pide_servicio_se_le_pregunta_al_lead():
    crm = _CrmQueAnota(error=ServicioRequerido([{"id": "svc_limp", "name": "Limpieza"}]))
    rt, real = await _runtime(crm)
    try:
        r = await rt.execute("propose_slots", {})
        assert r["ok"] is False and r["error"] == "falta_servicio"
        assert r["servicios"] == [{"nombre": "Limpieza"}]
    finally:
        await real.aclose()


async def test_un_negocio_sin_servicios_ignora_el_parametro():
    crm = _CrmQueAnota()
    rt, real = await _runtime(crm, servicios=[])
    try:
        r = await rt.execute("propose_slots", {"servicio": "lo que sea"})
        assert r["ok"] and "servicio_id" not in crm.llamadas[-1]
    finally:
        await real.aclose()


async def test_el_cliente_raiz_manda_service_id_y_agenda_id(respx_mock):
    client = CrmClient("https://crm.test", "k" * 32)
    ruta = respx_mock.get("https://crm.test/api/bot/availability").mock(
        return_value=httpx.Response(200, json={"slots": [], "query": None})
    )
    await client.consultar_huecos("cv_1", agenda_id="pro_ana", servicio_id="svc_endo")
    params = ruta.calls.last.request.url.params
    assert params["agendaId"] == "pro_ana" and params["serviceId"] == "svc_endo"
    await client.consultar_huecos("cv_1")
    params = ruta.calls.last.request.url.params
    assert "agendaId" not in params and "serviceId" not in params
    await client.aclose()


async def test_el_cliente_raiz_traduce_service_required(respx_mock):
    client = CrmClient("https://crm.test", "k" * 32)
    respx_mock.get("https://crm.test/api/bot/availability").mock(
        return_value=httpx.Response(
            422,
            json={"error": {"code": "service_required", "message": "x"}, "services": [{"id": "svc_limp", "name": "Limpieza", "durationMinutes": 30}]},
        )
    )
    with pytest.raises(ServicioRequerido) as exc:
        await client.consultar_huecos("cv_1")
    assert exc.value.servicios == [{"id": "svc_limp", "name": "Limpieza"}]
    await client.aclose()
