import asyncio
import json
import os
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo
import time

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Request
from google import genai
from google.genai import types

load_dotenv()

app = FastAPI(title="Agente IA Telegram")

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
MI_CHAT_ID = os.getenv("MI_CHAT_ID")  # Opcional: restringe el bot solo a tu usuario

# Opcional: persistencia externa gratuita para que Render no borre la memoria al dormirse
REDIS_URL = os.getenv("UPSTASH_REDIS_REST_URL")
REDIS_TOKEN = os.getenv("UPSTASH_REDIS_REST_TOKEN")

API_KEYS = [
    k.strip()
    for k in (
        os.getenv("GEMINI_API_KEY"),
        os.getenv("GEMINI_API_KEY_2"),
        os.getenv("GEMINI_API_KEY_3"),
    )
    if k and k.strip()
]

if not API_KEYS:
    raise RuntimeError("Falta configurar GEMINI_API_KEY en las variables de entorno.")

CLIENTES = [genai.Client(api_key=k) for k in API_KEYS]

# Pausa temporalmente cada combinación (indice_clave, modelo) tras un error 429
enfriamiento_cuota: dict[tuple[int, str], float] = {}

PERFIL_USUARIO = os.getenv(
    "PERFIL_USUARIO",
    "Usuario general. Responde de forma útil y directa en español.",
)

MODELOS = [
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-4-hydrogen",
]
# Límite de descarga de la API de bots de Telegram
MAX_BYTES = 20 * 1024 * 1024

# Respaldo en RAM y bloqueos para evitar que dos mensajes seguidos se pisen
memoria_ram: dict[int, dict] = {}
locks_chat: dict[int, asyncio.Lock] = {}


async def leer_estado(chat_id: int) -> dict:
    if REDIS_URL and REDIS_TOKEN:
        try:
            async with httpx.AsyncClient(timeout=15.0) as http:
                res = await http.post(
                    REDIS_URL,
                    headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
                    json=["GET", f"bot_estado:{chat_id}"],
                )
                res.raise_for_status()
                dato = res.json().get("result")
                if dato:
                    estado = json.loads(dato)
                    memoria_ram[chat_id] = estado
                    return estado
            return memoria_ram.setdefault(chat_id, {"recuerdos": [], "historial": []})
        except Exception as e:
            print(f"Aviso leyendo Redis (usando RAM): {type(e).__name__}: {e}")

    return memoria_ram.setdefault(chat_id, {"recuerdos": [], "historial": []})


async def guardar_estado(chat_id: int, estado: dict):
    # Limita el historial a los últimos 20 mensajes para no saturar el contexto
    estado["historial"] = estado["historial"][-20:]
    memoria_ram[chat_id] = estado
    if REDIS_URL and REDIS_TOKEN:
        try:
            async with httpx.AsyncClient(timeout=15.0) as http:
                res = await http.post(
                    REDIS_URL,
                    headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
                    json=["SET", f"bot_estado:{chat_id}", json.dumps(estado, ensure_ascii=False)],
                )
                res.raise_for_status()
        except Exception as e:
            print(f"Aviso guardando en Redis: {type(e).__name__}: {e}")


DIAS_SEMANA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
MESES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)


def consultar_tiempo(ciudad: str) -> str:
    """Consulta la temperatura y el tiempo meteorológico actual en una ciudad.
    Pasa solo el nombre de la ciudad sin país (ejemplo: 'Valencia', 'Madrid')."""
    try:
        nombre_limpio = ciudad.split(",")[0].strip()
        geo = httpx.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": nombre_limpio, "count": 1, "language": "es", "format": "json"},
            timeout=10.0,
        ).json()
        resultados = geo.get("results")
        if not resultados:
            return f"No encontré coordenadas para {ciudad}."

        lugar = resultados[0]
        clima = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lugar["latitude"],
                "longitude": lugar["longitude"],
                "current": "temperature_2m,apparent_temperature,precipitation,wind_speed_10m",
                "timezone": "auto",
            },
            timeout=10.0,
        ).json().get("current", {})

        return (
            f"Tiempo actual en {lugar['name']} ({lugar.get('country', '')}): "
            f"{clima.get('temperature_2m')} °C (sensación térmica {clima.get('apparent_temperature')} °C), "
            f"precipitación {clima.get('precipitation')} mm, viento {clima.get('wind_speed_10m')} km/h."
        )
    except Exception as e:
        return f"Error consultando el tiempo: {e}"


def construir_config_ia(
    recuerdos: list[str], usar_herramientas: bool = True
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
        "- Si preguntan por el tiempo o temperatura, usa la función consultar_tiempo.\n"
        "- Nunca inventes datos en tiempo real.\n"
        "- Ten en cuenta el contexto del usuario de forma natural sin repetirlo innecesariamente."
    )
    return types.GenerateContentConfig(
        system_instruction=instrucciones,
        tools=[consultar_tiempo] if usar_herramientas else None,
    )


def generar_respuesta_ia(contenido, texto_historial: str, estado: dict) -> str:
    """contenido: texto o lista [Part, instruccion].
    texto_historial: resumen en texto que se guarda en el historial."""
    historial_sdk = [
        types.Content(
            role=turno["role"],
            parts=[types.Part.from_text(text=turno["text"])],
        )
        for turno in estado["historial"]
    ]

    ahora = time.monotonic()

    # Mantiene las herramientas activas probando primero todos los modelos y claves
    for usar_herramientas in (True, False):
        config = construir_config_ia(
            estado["recuerdos"], usar_herramientas=usar_herramientas
        )
        for modelo in MODELOS:
            for idx, cliente in enumerate(CLIENTES):
                if enfriamiento_cuota.get((idx, modelo), 0) > ahora:
                    continue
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
                    if "429" in error_txt or "RESOURCE_EXHAUSTED" in error_txt:
                        # Evita reintentar esa clave+modelo durante 65 s tras un límite RPM
                        enfriamiento_cuota[(idx, modelo)] = time.monotonic() + 65
                    print(
                        f"Fallo con {modelo} (clave #{idx + 1}, tools={usar_herramientas}): {e}"
                    )

    return "No he podido procesarlo ahora; inténtalo de nuevo en unos segundos."


async def enviar_telegram(chat_id: int, texto: str):
    if not texto:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    async with httpx.AsyncClient(timeout=30.0) as http:
        # Telegram admite como máximo 4096 caracteres por mensaje
        for i in range(0, len(texto), 4000):
            res = await http.post(url, json={"chat_id": chat_id, "text": texto[i : i + 4000]})
            if res.status_code != 200:
                print(f"Error enviando a Telegram ({res.status_code}): {res.text}")


async def marcar_escribiendo(chat_id: int):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendChatAction"
    try:
        async with httpx.AsyncClient(timeout=10.0) as http:
            await http.post(url, json={"chat_id": chat_id, "action": "typing"})
    except Exception:
        pass


async def descargar_archivo(file_id: str) -> bytes | None:
    async with httpx.AsyncClient(timeout=60.0) as http:
        res = await http.get(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getFile",
            params={"file_id": file_id},
        )
        ruta = res.json().get("result", {}).get("file_path")
        if not ruta:
            print(f"getFile falló ({res.status_code}): {res.text}")
            return None
        archivo = await http.get(f"https://api.telegram.org/file/bot{TELEGRAM_TOKEN}/{ruta}")
        if archivo.status_code != 200:
            print(f"Descarga falló ({archivo.status_code})")
            return None
        return archivo.content


def extraer_adjunto(message: dict) -> tuple[dict, str, str] | None:
    """Devuelve (datos_del_archivo, tipo_mime, etiqueta) o None."""
    if message.get("photo"):
        return message["photo"][-1], "image/jpeg", "imagen"
    if message.get("voice"):
        voz = message["voice"]
        return voz, voz.get("mime_type") or "audio/ogg", "nota de voz"
    if message.get("audio"):
        audio = message["audio"]
        return audio, audio.get("mime_type") or "audio/mpeg", "audio"
    doc = message.get("document") or {}
    if doc.get("mime_type") in ("image/jpeg", "image/png", "image/webp"):
        return doc, doc["mime_type"], "imagen"
    return None


async def procesar_y_responder(chat_id: int, message: dict):
    try:
        # Limpia posibles comillas o espacios si MI_CHAT_ID se pegó con formato en Render
        if MI_CHAT_ID:
            id_permitido = str(MI_CHAT_ID).strip().strip('"').strip("'")
            if str(chat_id) != id_permitido:
                print(f"Mensaje ignorado de chat_id no autorizado: {chat_id}")
                return

        texto = (message.get("text") or message.get("caption") or "").strip()
        adjunto = extraer_adjunto(message)

        if not texto and not adjunto:
            await enviar_telegram(chat_id, "Solo entiendo texto, imágenes y audio.")
            return

        if texto == "/mi_id":
            await enviar_telegram(chat_id, f"Tu chat_id es: {chat_id}")
            return

        lock = locks_chat.setdefault(chat_id, asyncio.Lock())
        async with lock:
            estado = await leer_estado(chat_id)

            if not adjunto:
                if texto.startswith("/recuerda "):
                    nuevo_dato = texto.replace("/recuerda ", "", 1).strip()
                    if nuevo_dato:
                        estado["recuerdos"].append(nuevo_dato)
                        await guardar_estado(chat_id, estado)
                        await enviar_telegram(chat_id, f"Guardado en mi memoria: {nuevo_dato}")
                    return

                if texto == "/memoria":
                    if not estado["recuerdos"]:
                        await enviar_telegram(chat_id, "No tienes recuerdos dinámicos guardados todavía.")
                    else:
                        lista = "\n".join(f"• {r}" for r in estado["recuerdos"])
                        await enviar_telegram(chat_id, f"Esto es lo que recuerdo:\n{lista}")
                    return

                if texto == "/reset":
                    estado["historial"] = []
                    await guardar_estado(chat_id, estado)
                    await enviar_telegram(
                        chat_id,
                        "Historial de conversación reiniciado (tu perfil y recuerdos siguen intactos).",
                    )
                    return

            await marcar_escribiendo(chat_id)
            contenido = texto
            texto_historial = texto

            if adjunto:
                archivo, mime, etiqueta = adjunto
                if (archivo.get("file_size") or 0) > MAX_BYTES:
                    await enviar_telegram(chat_id, "El archivo supera los 20 MB.")
                    return
                datos = await descargar_archivo(archivo["file_id"])
                if datos is None:
                    await enviar_telegram(chat_id, "No he podido descargar el archivo.")
                    return

                if etiqueta == "imagen":
                    instruccion = texto or "Describe esta imagen y ayúdame con lo que aparezca."
                else:
                    instruccion = texto or "Escucha este audio y responde a lo que digo."

                contenido = [types.Part.from_bytes(data=datos, mime_type=mime), instruccion]
                texto_historial = f"[{etiqueta} enviada] {instruccion}"

            respuesta_ia = await asyncio.to_thread(
                generar_respuesta_ia, contenido, texto_historial, estado
            )
            await guardar_estado(chat_id, estado)
            await enviar_telegram(chat_id, respuesta_ia)

    except Exception as e:
        print(f"Error procesando mensaje:\n{traceback.format_exc()}")
        await enviar_telegram(
            chat_id,
            f"Ocurrió un fallo interno ({type(e).__name__}). Vuelve a intentarlo.",
        )


@app.get("/")
async def estado():
    return {"status": "Agente IA de Telegram activo"}


@app.post("/webhook")
async def recibir_mensaje(request: Request, background_tasks: BackgroundTasks):
    data = await request.json()
    message = data.get("message") or data.get("edited_message")
    if message and "chat" in message:
        background_tasks.add_task(procesar_y_responder, message["chat"]["id"], message)
    return {"ok": True}