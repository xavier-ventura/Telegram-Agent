from collections.abc import Callable
from datetime import datetime
import json
import re
import time
from zoneinfo import ZoneInfo

import httpx
from google import genai
from google.genai import types

from app.config import (
    API_KEYS,
    DIAS_SEMANA,
    GROQ_API_KEY,
    MESES,
    MODELOS,
    MODELOS_GROQ,
    PERFIL_USUARIO,
)
from app.tools import obtener_herramientas

CLIENTES = [
    genai.Client(
        api_key=k,
        http_options=types.HttpOptions(timeout=12_000),
    )
    for k in API_KEYS
]

enfriamiento_cuota: dict[tuple[int, str], float] = {}
claves_invalidas: set[int] = set()

ESQUEMA_HERRAMIENTAS_GROQ = [
   {
        "type": "function",
        "function": {
            "name": "crear_playlist_spotify",
            "description": (
                "Crea una playlist real en la cuenta de Spotify del usuario y añade "
                "las canciones indicadas."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "nombre": {
                        "type": "string",
                        "description": "Título de la playlist, por ejemplo 'Xavi Vibes'.",
                    },
                    "canciones": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Lista de canciones en formato 'Artista - Canción'.",
                    },
                    "descripcion": {
                        "type": "string",
                        "description": "Descripción breve de la playlist.",
                    },
                },
                "required": ["nombre", "canciones"],
            },
        },
    },
]


def construir_instrucciones(recuerdos: list[str]) -> str:
    ahora = datetime.now(ZoneInfo("Europe/Madrid"))
    fecha_actual = (
        f"{DIAS_SEMANA[ahora.weekday()]}, {ahora.day} de {MESES[ahora.month - 1]} "
        f"de {ahora.year}, {ahora.strftime('%H:%M')} (hora de España)"
    )

    bloque_recuerdos = ""
    if recuerdos:
        lista = "\n".join(f"- {r}" for r in recuerdos)
        bloque_recuerdos = f"\n\nRecuerdos adicionales guardados sobre el usuario:\n{lista}"

    return (
        "Eres un asistente personal útil, directo y conciso en Telegram.\n"
        f"Fecha y hora actual: {fecha_actual}.\n\n"
        f"Contexto fijo del usuario:\n{PERFIL_USUARIO.strip()}"
        f"{bloque_recuerdos}\n\n"
        "Reglas:\n"
        "- Usa las herramientas disponibles cuando necesites consultar datos externos o en tiempo real.\n"
        "- Nunca inventes datos en tiempo real.\n"
        "- No uses tablas Markdown (usa listas con viñetas en su lugar).\n"
        "- Ten en cuenta el contexto del usuario de forma natural sin repetirlo innecesariamente."
    )


def limpiar_pensamiento(texto: str) -> str:
    """Elimina bloques <think>...</think> si un modelo de razonamiento los devuelve."""
    return re.sub(r"<think>.*?</think>", "", texto, flags=re.DOTALL).strip()


def generar_con_groq(
    texto_usuario: str,
    texto_historial: str,
    estado: dict,
    herramientas: list[Callable],
    avisar_estado: Callable[[str], None] | None = None,
) -> str | None:
    if not GROQ_API_KEY:
        return None

    instrucciones = construir_instrucciones(estado["recuerdos"])
    mensajes: list[dict] = [{"role": "system", "content": instrucciones}]
    for turno in estado["historial"]:
        rol = "assistant" if turno["role"] == "model" else "user"
        mensajes.append({"role": rol, "content": turno["text"]})
    mensajes.append({"role": "user", "content": texto_usuario})

    mapa_funciones = {fn.__name__: fn for fn in herramientas}
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }

    for modelo in MODELOS_GROQ:
        if avisar_estado:
            avisar_estado(f"⚡ Usando respaldo Groq ({modelo.split('/')[-1]})...")
        try:
            mensajes_turno = list(mensajes)
            payload = {
                "model": modelo,
                "messages": mensajes_turno,
                "tools": ESQUEMA_HERRAMIENTAS_GROQ,
                "tool_choice": "auto",
            }
            res = httpx.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers=headers,
                json=payload,
                timeout=15.0,
            )
            res.raise_for_status()
            msg = res.json()["choices"][0]["message"]

            if msg.get("tool_calls"):
                mensajes_turno.append(msg)
                for tc in msg["tool_calls"]:
                    nombre_fn = tc["function"]["name"]
                    args = json.loads(tc["function"].get("arguments") or "{}")
                    fn = mapa_funciones.get(nombre_fn)
                    resultado_fn = fn(**args) if fn else f"Herramienta {nombre_fn} no disponible."
                    mensajes_turno.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": str(resultado_fn),
                        }
                    )
                res_final = httpx.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers=headers,
                    json={"model": modelo, "messages": mensajes_turno},
                    timeout=15.0,
                )
                res_final.raise_for_status()
                msg = res_final.json()["choices"][0]["message"]

            texto_salida = limpiar_pensamiento(msg.get("content") or "")
            if not texto_salida:
                raise ValueError("respuesta vacía de Groq")

            estado["historial"].append({"role": "user", "text": texto_historial})
            estado["historial"].append({"role": "model", "text": texto_salida})
            return texto_salida
        except Exception as e:
            print(f"Fallo con Groq ({modelo}): {e}")

    return None


def generar_respuesta_ia(
    contenido,
    texto_historial: str,
    estado: dict,
    avisar_estado: Callable[[str], None] | None = None,
) -> str:
    historial_sdk = [
        types.Content(
            role=turno["role"],
            parts=[types.Part.from_text(text=turno["text"])],
        )
        for turno in estado["historial"]
    ]

    herramientas = obtener_herramientas(avisar_estado)
    instrucciones = construir_instrucciones(estado["recuerdos"])
    intento = 0

    for usar_herramientas in (True, False):
        config = types.GenerateContentConfig(
            system_instruction=instrucciones,
            tools=herramientas if usar_herramientas else None,
        )
        for modelo in MODELOS:
            for idx, cliente in enumerate(CLIENTES):
                if idx in claves_invalidas or enfriamiento_cuota.get((idx, modelo), 0) > time.monotonic():
                    continue

                intento += 1
                if intento > 1 and avisar_estado:
                    avisar_estado(f"⏳ Probando respaldo ({modelo})...")

                try:
                    chat = cliente.chats.create(
                        model=modelo, config=config, history=historial_sdk
                    )
                    respuesta = chat.send_message(contenido)
                    texto_salida = (respuesta.text or "").strip()
                    if not texto_salida:
                        raise ValueError("respuesta vacía")
                    estado["historial"].append({"role": "user", "text": texto_historial})
                    estado["historial"].append({"role": "model", "text": texto_salida})
                    return texto_salida
                except Exception as e:
                    error_txt = str(e)
                    if "403" in error_txt or "PERMISSION_DENIED" in error_txt or "API_KEY_INVALID" in error_txt:
                        claves_invalidas.add(idx)
                    elif "429" in error_txt or "RESOURCE_EXHAUSTED" in error_txt:
                        pausa = 3600 if "PerDay" in error_txt else 65
                        enfriamiento_cuota[(idx, modelo)] = time.monotonic() + pausa
                    elif any(k in error_txt for k in ("504", "DEADLINE_EXCEEDED", "Timeout", "timed out")):
                        enfriamiento_cuota[(idx, modelo)] = time.monotonic() + 90
                    elif "503" in error_txt or "UNAVAILABLE" in error_txt:
                        enfriamiento_cuota[(idx, modelo)] = time.monotonic() + 20
                    print(
                        f"Fallo con {modelo} (clave #{idx + 1}, tools={usar_herramientas}): {e}"
                    )

    if isinstance(contenido, str):
        respuesta_groq = generar_con_groq(
            contenido, texto_historial, estado, herramientas, avisar_estado
        )
        if respuesta_groq:
            return respuesta_groq

    return "Los servidores gratuitos de IA están saturados ahora mismo; inténtalo de nuevo en unos segundos."