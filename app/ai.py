import base64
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


def _log(mensaje: str) -> None:
    print(mensaje, flush=True)


CLIENTES = [
    genai.Client(
        api_key=k,
        http_options=types.HttpOptions(timeout=20_000),
    )
    for k in API_KEYS
]

enfriamiento_cuota: dict[tuple[int, str], float] = {}
enfriamiento_groq: dict[str, float] = {}
claves_invalidas: set[int] = set()
_modelos_vision_groq_cache: list[str] | None = None

MODELOS_WHISPER = [
    "whisper-large-v3-turbo",
    "whisper-large-v3",
]

MODELOS_VISION_GROQ = [
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
]

EXTENSIONES_AUDIO = {
    "audio/ogg": "ogg",
    "audio/opus": "ogg",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/m4a": "m4a",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/webm": "webm",
    "audio/flac": "flac",
}

ESQUEMA_HERRAMIENTAS_GROQ = [
    {
        "type": "function",
        "function": {
            "name": "consultar_tiempo",
            "description": "Consulta el tiempo actual y la previsión real de los próximos 5 días en una ciudad (solo nombre, sin país).",
            "parameters": {
                "type": "object",
                "properties": {
                    "ciudad": {"type": "string", "description": "Ciudad, ej. 'Valencia'."}
                },
                "required": ["ciudad"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reproducir_spotify",
            "description": "Busca y reproduce una canción en Spotify.",
            "parameters": {
                "type": "object",
                "properties": {
                    "consulta": {"type": "string", "description": "Canción y artista."}
                },
                "required": ["consulta"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "consultar_gustos_spotify",
            "description": "Consulta artistas top, géneros, canciones top e historial reciente en Spotify.",
            "parameters": {
                "type": "object",
                "properties": {
                    "periodo": {
                        "type": "string",
                        "enum": ["short_term", "medium_term", "long_term"],
                        "description": "short_term (1 mes), medium_term (6 meses) o long_term.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "crear_playlist_spotify",
            "description": "Crea una playlist en Spotify y añade las canciones indicadas.",
            "parameters": {
                "type": "object",
                "properties": {
                    "nombre": {"type": "string", "description": "Nombre de la playlist."},
                    "canciones": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Lista en formato 'Artista - Canción'.",
                    },
                    "descripcion": {"type": "string", "description": "Descripción breve."},
                },
                "required": ["nombre", "canciones"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "poner_playlist_spotify",
            "description": "Reproduce una playlist completa en Spotify por nombre, enlace o URI.",
            "parameters": {
                "type": "object",
                "properties": {
                    "consulta": {"type": "string", "description": "Nombre, URL o URI de la playlist."}
                },
                "required": ["consulta"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "controlar_spotify",
            "description": "Pausa, reanuda o pasa de canción en Spotify.",
            "parameters": {
                "type": "object",
                "properties": {
                    "accion": {
                        "type": "string",
                        "enum": ["pausar", "reanudar", "siguiente", "anterior"],
                        "description": "Acción de control sobre el reproductor activo.",
                    }
                },
                "required": ["accion"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "anadir_cola_spotify",
            "description": "Añade una canción a la cola de reproducción de Spotify.",
            "parameters": {
                "type": "object",
                "properties": {
                    "consulta": {"type": "string", "description": "Canción y artista."}
                },
                "required": ["consulta"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "que_suena_spotify",
            "description": "Consulta qué canción está sonando ahora mismo en Spotify.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "consultar_calendario",
            "description": "Consulta eventos, horarios y citas del usuario en Google Calendar.",
            "parameters": {
                "type": "object",
                "properties": {
                    "fecha_inicio": {
                        "type": "string",
                        "description": "Fecha de inicio en formato YYYY-MM-DD (vacío = hoy).",
                    },
                    "fecha_fin": {
                        "type": "string",
                        "description": "Fecha de fin en formato YYYY-MM-DD (vacío = +7 días).",
                    },
                    "busqueda": {
                        "type": "string",
                        "description": "Palabra clave opcional para filtrar eventos.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "consultar_estadisticas_statsfm",
            "description": "Obtiene artistas y canciones más escuchadas en stats.fm con su número exacto de reproducciones y minutos escuchados.",
            "parameters": {
                "type": "object",
                "properties": {
                    "periodo": {
                        "type": "string",
                        "enum": ["today", "weeks", "months", "year", "lifetime"],
                        "description": "Periodo de consulta: 'today' (hoy), 'weeks' (últimas 4 semanas), 'months' (últimos 6 meses), 'year' (este año) o 'lifetime' (histórico total).",
                    },
                    "limite": {
                        "type": "integer",
                        "description": "Número de resultados por ranking (por defecto 8).",
                    },
                },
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
        "- Usa SIEMPRE las herramientas disponibles cuando te pidan acciones o datos externos (tiempo, Spotify, playlists, Google Calendar).\n"
        "- Ante CUALQUIER pregunta sobre próximos cumpleaños, citas, clases, planes o fechas futuras (aunque aparezca algún dato en el perfil), consulta SIEMPRE Google Calendar antes de responder. Si preguntan por 'el próximo' sin especificar fecha, busca en un rango amplio (por ejemplo, los próximos 60 días).\n"
        "- NUNCA inventes previsiones meteorológicas de días futuros que no aparezcan en el resultado real de consultar_tiempo, ni afirmes haber ejecutado acciones en Spotify sin haber llamado a la herramienta.\n"
        "- Ante CUALQUIER pregunta sobre estadísticas musicales, reproducciones o periodos distintos (hoy, semanas, 6 meses, año, histórico), llama SIEMPRE de nuevo a consultar_estadisticas_statsfm; nunca reutilices cifras de mensajes anteriores del chat ni cambies la etiqueta del periodo devuelto por la herramienta.\n"
        "- Cuando te pidan número de escuchas, reproducciones o tiempo escuchado en stats.fm, llama SIEMPRE a consultar_estadisticas_statsfm aunque ya hayas hablado de música antes. NUNCA inventes reproducciones, minutos ni títulos de canciones, y si la herramienta devuelve ERROR_TOOL, informa del motivo exacto al usuario.\n"
        "- No uses tablas Markdown ni cursivas con guion bajo (_texto_); usa listas con viñetas y **negritas**.\n"
        "- Ten en cuenta el contexto del usuario de forma natural sin repetirlo innecesariamente."
    )


def construir_prompt_foto_aleman(indicacion_usuario: str = "") -> str:
    extra = (
        f"\nIndicación adicional del alumno: {indicacion_usuario.strip()}"
        if indicacion_usuario.strip()
        else ""
    )
    return (
        "Analiza esta imagen como un tutor de alemán de nivel A1.\n"
        "Identifica entre 4 y 6 objetos, alimentos o elementos visibles más útiles para vocabulario cotidiano.\n"
        "Para cada elemento, usa este formato exacto con viñetas y **negritas** (sin tablas ni guiones bajos _):\n"
        "• **der/die/das Sustantivo** (pl. die Plural) — traducción al español\n"
        "  Ejemplo: [frase corta en alemán A1 usando esa palabra] ([traducción])\n\n"
        "Al final, añade una línea con **Mini-reto:** haciéndome una pregunta sencilla en alemán A1 sobre algo que aparezca en la foto."
        f"{extra}"
    )


def limpiar_pensamiento(texto: str) -> str:
    """Elimina bloques <think>...</think> si un modelo de razonamiento los devuelve."""
    return re.sub(r"<think>.*?</think>", "", texto, flags=re.DOTALL).strip()


def es_respuesta_invalida(texto: str) -> bool:
    """Detecta respuestas vacías o descartes internos de modelos especializados."""
    if not texto:
        return True
    inicio = texto.lstrip().lower()
    return inicio.startswith(("[descartando", "[discarding", "[rejecting"))


def transcribir_audio_groq(
    audio_bytes: bytes,
    mime_type: str,
    avisar_estado: Callable[[str], None] | None = None,
) -> str | None:
    """Transcribe una nota de voz o archivo de audio usando Whisper en Groq."""
    if not GROQ_API_KEY:
        return None

    mime_base = (mime_type or "audio/ogg").split(";")[0].strip().lower()
    ext = EXTENSIONES_AUDIO.get(mime_base, "ogg")
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}"}

    for modelo in MODELOS_WHISPER:
        if avisar_estado:
            avisar_estado("🎙 Transcribiendo audio con Whisper (Groq)...")
        try:
            res = httpx.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers=headers,
                files={"file": (f"nota_voz.{ext}", audio_bytes, mime_base)},
                data={"model": modelo, "response_format": "json"},
                timeout=20.0,
            )
            res.raise_for_status()
            transcripcion = (res.json().get("text") or "").strip()
            if transcripcion:
                _log(f"Audio transcrito con {modelo}: {transcripcion[:120]}")
                return transcripcion
        except Exception as e:
            _log(f"Fallo transcribiendo audio con Groq ({modelo}): {e}")

    return None


def _descubrir_modelos_vision_groq(headers: dict) -> list[str]:
    """Consulta el catálogo activo de Groq para detectar modelos multimodales disponibles."""
    global _modelos_vision_groq_cache
    if _modelos_vision_groq_cache is not None:
        return _modelos_vision_groq_cache

    try:
        res = httpx.get(
            "https://api.groq.com/openai/v1/models",
            headers=headers,
            timeout=10.0,
        )
        res.raise_for_status()
        modelos_api = [m.get("id", "") for m in res.json().get("data", [])]
        pistas_vision = ("vision", "scout", "maverick", "llava", "pixtral", "-vl")
        detectados = [
            m for m in modelos_api if any(p in m.lower() for p in pistas_vision)
        ]
        _log(f"Modelos vision detectados en Groq: {detectados}")
        _modelos_vision_groq_cache = detectados
        return detectados
    except Exception as e:
        _log(f"No se pudo listar modelos de Groq: {e}")
        return []


def analizar_imagen_groq(
    img_bytes: bytes,
    mime_type: str,
    instruccion: str,
    texto_historial: str,
    estado: dict,
    avisar_estado: Callable[[str], None] | None = None,
) -> tuple[str | None, str]:
    """Analiza una imagen usando los modelos multimodales de Groq como respaldo."""
    if not GROQ_API_KEY:
        _log("Groq Vision omitido: falta GROQ_API_KEY")
        return None, "falta GROQ_API_KEY"

    img_b64 = base64.b64encode(img_bytes).decode("utf-8")
    data_url = f"data:{mime_type};base64,{img_b64}"
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }

    candidatos = list(_modelos_vision_groq_cache or MODELOS_VISION_GROQ)
    ultimo_error = "sin modelos disponibles"
    intentados: set[str] = set()
    idx = 0

    while idx < len(candidatos):
        modelo = candidatos[idx]
        idx += 1
        if modelo in intentados:
            continue
        intentados.add(modelo)

        if enfriamiento_groq.get(modelo, 0) > time.monotonic():
            ultimo_error = f"{modelo} en enfriamiento"
            continue

        if avisar_estado:
            avisar_estado(f"👁 Usando visión de respaldo Groq ({modelo.split('/')[-1]})...")
        try:
            payload = {
                "model": modelo,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": instruccion},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    }
                ],
                "temperature": 0.4,
            }
            res = httpx.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers=headers,
                json=payload,
                timeout=25.0,
            )
            res.raise_for_status()
            texto_salida = limpiar_pensamiento(
                res.json()["choices"][0]["message"].get("content") or ""
            )
            if es_respuesta_invalida(texto_salida):
                raise ValueError(f"respuesta inválida de Groq Vision: {texto_salida[:80]}")

            estado["historial"].append({"role": "user", "text": texto_historial})
            estado["historial"].append({"role": "model", "text": texto_salida})
            return texto_salida, ""
        except httpx.HTTPStatusError as e:
            cuerpo = e.response.text[:250]
            ultimo_error = f"HTTP {e.response.status_code} ({modelo})"
            _log(f"Fallo Groq Vision ({modelo}) [{e.response.status_code}]: {cuerpo}")
            if e.response.status_code == 429:
                enfriamiento_groq[modelo] = time.monotonic() + 60
            elif e.response.status_code in (400, 404) and any(
                k in cuerpo.lower() for k in ("not found", "decommissioned", "does not exist")
            ):
                for m_nuevo in _descubrir_modelos_vision_groq(headers):
                    if m_nuevo not in intentados:
                        candidatos.append(m_nuevo)
        except Exception as e:
            ultimo_error = f"{type(e).__name__}: {e}"
            _log(f"Fallo Groq Vision ({modelo}): {e}")

    return None, ultimo_error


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

    for turno in estado["historial"][-8:]:
        rol = "assistant" if turno["role"] == "model" else "user"
        mensajes.append({"role": rol, "content": turno["text"]})
    mensajes.append({"role": "user", "content": texto_usuario})

    mapa_funciones = {fn.__name__: fn for fn in herramientas}
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }

    for modelo in MODELOS_GROQ:
        if enfriamiento_groq.get(modelo, 0) > time.monotonic():
            continue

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
                    _log(f"Groq ({modelo}) llamando herramienta: {nombre_fn}({args})")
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
            if es_respuesta_invalida(texto_salida):
                raise ValueError(f"respuesta inválida de Groq: {texto_salida[:80]}")

            estado["historial"].append({"role": "user", "text": texto_historial})
            estado["historial"].append({"role": "model", "text": texto_salida})
            return texto_salida
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 429:
                enfriamiento_groq[modelo] = time.monotonic() + 60
            _log(f"Fallo con Groq ({modelo}) [{e.response.status_code}]: {e.response.text[:250]}")
        except Exception as e:
            _log(f"Fallo con Groq ({modelo}): {e}")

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
    tiene_media = isinstance(contenido, list)
    config = types.GenerateContentConfig(
        system_instruction=instrucciones,
        tools=None if tiene_media else herramientas,
    )
    intento = 0
    ultimo_error_gemini = (
        "sin claves configuradas (API_KEYS)"
        if not CLIENTES
        else "claves en enfriamiento temporal"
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
                if es_respuesta_invalida(texto_salida):
                    raise ValueError(f"respuesta descartada por el modelo: {texto_salida[:80]}")
                estado["historial"].append({"role": "user", "text": texto_historial})
                estado["historial"].append({"role": "model", "text": texto_salida})
                return texto_salida
            except Exception as e:
                error_txt = str(e)
                ultimo_error_gemini = f"{modelo}: {error_txt[:120]}"
                if "403" in error_txt or "PERMISSION_DENIED" in error_txt or "API_KEY_INVALID" in error_txt:
                    claves_invalidas.add(idx)
                elif "429" in error_txt or "RESOURCE_EXHAUSTED" in error_txt:
                    pausa = 3600 if "PerDay" in error_txt else 65
                    enfriamiento_cuota[(idx, modelo)] = time.monotonic() + pausa
                elif any(k in error_txt for k in ("504", "DEADLINE_EXCEEDED", "Timeout", "timed out")):
                    enfriamiento_cuota[(idx, modelo)] = time.monotonic() + 90
                elif "503" in error_txt or "UNAVAILABLE" in error_txt:
                    enfriamiento_cuota[(idx, modelo)] = time.monotonic() + 20
                _log(f"Fallo con {modelo} (clave #{idx + 1}): {e}")

    if isinstance(contenido, str):
        respuesta_groq = generar_con_groq(
            contenido, texto_historial, estado, herramientas, avisar_estado
        )
        if respuesta_groq:
            return respuesta_groq

    if isinstance(contenido, list):
        parte_media = next(
            (p for p in contenido if isinstance(p, types.Part) and p.inline_data),
            None,
        )
        instruccion_extra = next((p for p in contenido if isinstance(p, str)), "").strip()

        if parte_media and parte_media.inline_data:
            mime = parte_media.inline_data.mime_type or ""
            datos = parte_media.inline_data.data or b""

            if mime.startswith("audio/") and datos:
                transcripcion = transcribir_audio_groq(datos, mime, avisar_estado)
                if transcripcion:
                    es_defecto = instruccion_extra == "Escucha este audio y responde a lo que digo."
                    texto_para_groq = (
                        transcripcion
                        if not instruccion_extra or es_defecto
                        else f'Audio transcrito: "{transcripcion}"\n\nInstrucción del usuario: {instruccion_extra}'
                    )
                    historial_audio = (
                        f"[audio enviado]: {transcripcion}"
                        if not instruccion_extra or es_defecto
                        else f"[audio enviado: {transcripcion}] {instruccion_extra}"
                    )
                    respuesta_groq = generar_con_groq(
                        texto_para_groq, historial_audio, estado, herramientas, avisar_estado
                    )
                    if respuesta_groq:
                        return respuesta_groq

            if mime.startswith("image/") and datos:
                respuesta_vision_groq, error_groq = analizar_imagen_groq(
                    datos,
                    mime,
                    instruccion_extra or "Describe esta imagen y ayúdame con lo que aparezca.",
                    texto_historial,
                    estado,
                    avisar_estado,
                )
                if respuesta_vision_groq:
                    return respuesta_vision_groq
                return (
                    "No pude analizar la imagen ahora mismo.\n"
                    f"• **Gemini:** {ultimo_error_gemini}\n"
                    f"• **Groq Vision:** {error_groq}"
                )

    return "Los servidores gratuitos de IA están saturados ahora mismo; inténtalo de nuevo en unos segundos."