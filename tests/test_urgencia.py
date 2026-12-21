"""vocero-crm fork 104 (F4-02) — Freno clínico: urgencias y prompt."""
from __future__ import annotations

import json

import httpx

from app.main import create_app
from app.profile import ProfileProvider, profile_from_payload
from app.prompt import build_system_prompt
from app.state import Conversation
from app.urgencia import FRENO_CLINICO, es_urgencia, mensaje_urgencia
from tests.conftest import CRM_URL, make_ctx, mock_crm_basics, despachar


URGENCIAS = (
    "Tengo un dolor de muela horrible desde anoche, no me deja dormir",
    "Me sigue sangrando mucho y no para",
    "ayer me sacaron una muela y todavía me sangra",
    "Mi hijo de 8 años se cayó y se le partió un diente de adelante",
    "tengo la cara hinchada desde ayer",
    "Se me hinchó la mejilla y tengo fiebre",
    "no puedo abrir la boca del dolor",
    "me salió pus en la encía",
    "me duele muchísimo la muela",
    "Me dieron un golpe en la boca y se me movió un diente",
)

NO_URGENCIAS = (
    "¿Duele la limpieza?",
    "me sangran un poquito las encías cuando me cepillo",
    "Me duele un diente cuando tomo algo frío",
    "Tengo la encía inflamada",
    "Quisiera una cita de valoración",
    "se me cayó el celular jaja",
    "¿Cuánto vale la ortodoncia?",
    "Hola, me da mucho miedo el odontólogo",
)


def test_detecta_urgencias():
    for t in URGENCIAS:
        assert es_urgencia(t), t


def test_no_confunde_lo_cotidiano_con_urgencia():
    for t in NO_URGENCIAS:
        assert not es_urgencia(t), t
    assert not es_urgencia(None)
    assert not es_urgencia("")


def test_mensaje_fijo_sin_consejo_clinico():
    con = mensaje_urgencia("+57 300 123 4567")
    sin = mensaje_urgencia(None)
    assert "+57 300 123 4567" in con
    assert "llámenos" not in sin
    for m in (con, sin):
        assert "urgencias" in m
        for prohibido in ("ibuprofeno", "acetaminof", "gasa", "hielo", "enjuag", "normal", "no se preocupe", "tómese"):
            assert prohibido not in m.lower(), prohibido


def test_perfil_lee_clinico_y_telefono():
    p = profile_from_payload({"profile": {"role": "odontologia", "clinical": True, "urgencyPhone": " +57 300 1 "}}, "Nea")
    assert p.clinical is True
    assert p.urgency_phone == "+57 300 1"
    viejo = profile_from_payload({"profile": {"role": "calificador"}}, "Nea")
    assert viejo.clinical is False and viejo.urgency_phone is None
    # Un valor raro no lo enciende.
    assert profile_from_payload({"profile": {"clinical": "si"}}, "Nea").clinical is False


def test_prompt_lleva_el_freno_solo_con_rol_clinico():
    conv = Conversation(id=1, wa_identity="573001")
    clinico = profile_from_payload({"profile": {"clinical": True}}, "Nea")
    normal = profile_from_payload({"profile": {}}, "Nea")
    assert FRENO_CLINICO.strip() in build_system_prompt(profile=clinico, context=None, conv=conv)
    assert "FRENO CLÍNICO" not in build_system_prompt(profile=normal, context=None, conv=conv)
    # Va antes del perfil del negocio: las instrucciones no lo anulan.
    texto = build_system_prompt(profile=clinico, context=None, conv=conv)
    assert texto.index("FRENO CLÍNICO") < texto.index("PERFIL DEL NEGOCIO")


def _perfil(respx_mock, clinical: bool, phone: str | None = "+57 300 123 4567"):
    respx_mock.get(f"{CRM_URL}/api/bot/profile").mock(
        return_value=httpx.Response(
            200,
            json={
                "profile": {"name": "Clínica", "role": "odontologia" if clinical else "calificador", "clinical": clinical, "urgencyPhone": phone},
                "kb": "P: ¿Dónde quedan?\nR: Calle 1",
                "resources": [],
                "llm": None,
            },
        )
    )


def _handoff_acepta_urgencia(routes):
    routes["handoff"].mock(side_effect=lambda request: httpx.Response(200, json={}))


async def test_urgencia_sale_con_mensaje_fijo_y_traspaso_sin_pasar_por_el_modelo(respx_mock):
    ctx = make_ctx()
    routes = mock_crm_basics(respx_mock)
    _handoff_acepta_urgencia(routes)
    _perfil(respx_mock, clinical=True)
    ctx.profile = ProfileProvider(ctx.crm)
    app = create_app(ctx=ctx)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bot.test") as c:
        await despachar(c, ctx, text="Me sigue sangrando mucho y no para", wamid="wamid.urg1", esperar=True)
    await ctx.crm.aclose()

    assert ctx.llm.calls == [], "una urgencia no pasa por el modelo"
    assert routes["messages"].call_count == 1
    enviado = json.loads(routes["messages"].calls[0].request.content)["text"]
    assert enviado == mensaje_urgencia("+57 300 123 4567")
    assert routes["handoff"].call_count == 1
    assert json.loads(routes["handoff"].calls[0].request.content)["reason"] == "urgencia"
    # El mensaje sale ANTES del traspaso (si no, el CRM lo rechaza con ai_paused).
    orden = [c.request.url.path for c in respx_mock.calls if c.request.method == "POST" and c.request.url.path in ("/api/bot/messages", "/api/bot/handoff")]
    assert orden == ["/api/bot/messages", "/api/bot/handoff"]


async def test_sin_rol_clinico_la_misma_frase_va_al_modelo(respx_mock):
    ctx = make_ctx()
    routes = mock_crm_basics(respx_mock)
    _perfil(respx_mock, clinical=False)
    ctx.profile = ProfileProvider(ctx.crm)
    app = create_app(ctx=ctx)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bot.test") as c:
        await despachar(c, ctx, text="Me sigue sangrando mucho y no para", wamid="wamid.urg2", esperar=True)
    await ctx.crm.aclose()
    assert len(ctx.llm.calls) >= 1
    assert all(json.loads(c.request.content).get("reason") != "urgencia" for c in routes["handoff"].calls)


async def test_con_rol_clinico_lo_cotidiano_va_al_modelo_con_el_freno(respx_mock):
    ctx = make_ctx()
    mock_crm_basics(respx_mock)
    _perfil(respx_mock, clinical=True)
    ctx.profile = ProfileProvider(ctx.crm)
    app = create_app(ctx=ctx)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bot.test") as c:
        await despachar(c, ctx, text="Me duele un diente cuando tomo algo frío, ¿qué tengo?", wamid="wamid.urg3", esperar=True)
    await ctx.crm.aclose()
    assert len(ctx.llm.calls) >= 1
    system = ctx.llm.calls[0]["messages"][0]["content"]
    assert "FRENO CLÍNICO" in system
