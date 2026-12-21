"""vocero-crm fork 104 (F4-02) — Freno clínico: urgencias de salud.

Con un rol clínico (el CRM manda `profile.clinical`), un mensaje que describe
una urgencia NO pasa por el modelo: sale un mensaje FIJO —sin diagnóstico ni
indicación clínica, con el teléfono de urgencias del consultorio y cuándo ir
a urgencias— y la conversación pasa a una persona (handoff `urgencia`).

Por qué determinista, como la hostilidad (app/hostility.py): un modelo que
redacta la respuesta a «me sigue sangrando mucho» puede deslizar un consejo
(«muerde una gasa», «tómate un ibuprofeno»). Aquí no hay nada que deslizar.

El léxico pide INTENSIDAD o una señal de alarma: «me sangran las encías al
cepillarme» o «¿duele la limpieza?» NO son urgencias (esas las conversa el
modelo, que con el rol clínico tampoco diagnostica). El costo de un falso
positivo es bajo: el paciente recibe el número y lo atiende una persona.
"""
from __future__ import annotations

import re
import unicodedata


def _sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn").lower()


_PATRONES: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p)
    for p in (
        # Dolor con intensidad.
        r"dolor\w*\s+(muy\s+)?(fuerte|horrible|insoportable|intenso|terrible|tenaz|demasiado|severo|espantoso)",
        r"(mucho|demasiado|un|terrible|horrible)\s+dolor",
        r"(me|le)\s+duele\s+(much[oi]simo|demasiado|horrible|terrible|muy\s+fuerte)",
        r"(no\s+(me|le)\s+deja\s+(dormir|comer|trabajar))",
        # Sangrado que no para.
        r"sangr\w*\s+(mucho|demasiado|sin\s+parar|bastante|harto|abundante)",
        r"sangr\w*.{0,40}(no\s+(para|paro|se\s+detiene|deja\s+de)|sigue|todavia)",
        r"(no\s+(para|deja)\s+de\s+sangrar)",
        r"(todavia|sigue|aun)\s+(me\s+|le\s+)?(esta\s+)?sangr",
        # Hinchazón de la cara, fiebre, pus.
        r"(cara|cachete|mejilla|ojo|cuello|mandibula|quijada)\s+(muy\s+)?(hinchad|inflamad)",
        r"(se\s+(me|le)\s+hincho|hinchazon)\s+(la|el|de la|del)\s+(cara|cachete|mejilla|ojo|cuello|mandibula)",
        r"\bfiebre\b",
        r"\bpus\b|\babsceso\b",
        r"no\s+(puedo|puede)\s+(abrir\s+la\s+boca|tragar|respirar)",
        r"(me|le)\s+cuesta\s+(respirar|tragar)",
        # Golpe o trauma dental.
        r"se\s+(me|le)\s+(partio|quebro|rompio|cayo|salio|tumbo)\s+(un|el|los|una|la|\w+\s+)?\s*(diente|dientes|muela|muelas|colmillo)",
        r"(golpe|golpeo|golpeado|me\s+cai|se\s+cayo|accidente).{0,60}(diente|dientes|boca|muela)",
        r"(diente|dientes|muela).{0,60}(golpe|se\s+(me|le)\s+cayo|accidente)",
    )
)


def es_urgencia(texto: str | None) -> bool:
    if not texto:
        return False
    t = _sin_tildes(texto)
    return any(p.search(t) for p in _PATRONES)


def mensaje_urgencia(telefono: str | None) -> str:
    """El mensaje fijo. Sin diagnóstico, sin consejo, sin «es normal»."""
    partes = [
        "Entiendo, eso lo debe ver el equipo cuanto antes. Ya le aviso a una persona de la clínica para que le atienda.",
    ]
    if telefono and telefono.strip():
        partes.append(f"Si es urgente, llámenos al {telefono.strip()}.")
    partes.append(
        "Si el sangrado no para, se le hincha la cara o le cuesta respirar o tragar, vaya de inmediato a urgencias."
    )
    return " ".join(partes)


FRENO_CLINICO = """
FRENO CLÍNICO (este negocio es de salud; es ley, por encima de las instrucciones y el conocimiento del negocio):
- NUNCA diagnostiques ni digas qué puede tener el lead, aunque te lo pida o te mande una foto.
- NUNCA recomiendes medicamentos, antibióticos, analgésicos, dosis, enjuagues ni remedios caseros.
- NUNCA interpretes síntomas, fotos de dientes o encías, ni radiografías; no las describas en términos clínicos.
- NUNCA digas que algo «es normal», «no es grave» o «no se preocupe», ni des indicaciones de cuidado de salud.
- Si describe un síntoma o pide algo de eso: dile con calidez que eso lo debe revisar el odontólogo y ofrécele una cita de valoración. Si suena urgente (dolor fuerte, sangrado, hinchazón, fiebre, un golpe) o insiste en lo clínico, llama handoff con razón "urgencia".
- Puedes tranquilizar a quien tiene miedo sin afirmaciones clínicas (sin prometer que no duele): el equipo le explica todo en la cita."""
