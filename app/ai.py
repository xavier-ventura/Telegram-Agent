from collections.abc import Callable
from datetime import datetime
import time
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types

from app.config import API_KEYS, DIAS_SEMANA, MESES, MODELOS, PERFIL_USUARIO
from app.tools import obtener_herramientas

CLIENTES = [
    genai.Client(
        api_key=k,
        http_options=types.HttpOptions(timeout=12_000),  # Salta al siguiente tras 12 s
    )
    for k in API_KEYS
]

enfriamiento_cuota: dict[tuple[int, str], float] = {}
claves_invalidas: set[int] = set()


def construir_config_ia(
    recuerdos: list[str],
    herramientas: list | None = None,
) -> types.GenerateContentConfig:
    ahora = datetime.now(ZoneInfo("Europe/Madrid"))
    fecha_actual = (
        f"{DIAS_SEMANA[ahora.weekday()]}, {ahora.day} de {MESES[ahora.month - 1]} "
        f"de {ahora.year}, {ahora.strftime('%H:%M')} (hora de España)"
    )

    bloque_recuerdos = ""
    if recuerdos:
        lista = "\n".join(f"- {r}" for r in recuerdos)
        bloque_recuerdos = f"\n\nRecuerdos adicionales guardados sobre el usuario:\n{lista}"

    instrucciones = (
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
    return types.GenerateContentConfig(
        system_instruction=instrucciones,
        tools=herramientas,
    )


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
    intento = 0

    for usar_herramientas in (True, False):
        config = construir_config_ia(
            estado["recuerdos"],
            herramientas=herramientas if usar_herramientas else None,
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

    return "Los servidores gratuitos de Gemini tienen un pico de saturación ahora mismo; inténtalo de nuevo en unos segundos."