import json
import os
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

client = genai.Client(api_key=GEMINI_API_KEY)

# --- EDITA AQUÍ TU CONTEXTO FIJO ---
PERFIL_USUARIO = os.getenv(
    "PERFIL_USUARIO",
    "Usuario general. Responde de forma útil y directa en español.",
)

MODELOS = [
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-4-argon",
]

# Respaldo en RAM si no se configura Upstash Redis
memoria_ram: dict[int, dict] = {}


async def leer_estado(chat_id: int) -> dict:
    if REDIS_URL and REDIS_TOKEN:
        async with httpx.AsyncClient(timeout=10.0) as http:
            res = await http.post(
                REDIS_URL,
                headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
                json=["GET", f"bot_estado:{chat_id}"],
            )
            dato = res.json().get("result")
            if dato:
                return json.loads(dato)
        return {"recuerdos": [], "historial": []}

    return memoria_ram.setdefault(chat_id, {"recuerdos": [], "historial": []})


async def guardar_estado(chat_id: int, estado: dict):
    # Limita el historial a los últimos 20 mensajes para no saturar el contexto
    estado["historial"] = estado["historial"][-20:]
    if REDIS_URL and REDIS_TOKEN:
        async with httpx.AsyncClient(timeout=10.0) as http:
            await http.post(
                REDIS_URL,
                headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
                json=["SET", f"bot_estado:{chat_id}", json.dumps(estado, ensure_ascii=False)],
            )
    else:
        memoria_ram[chat_id] = estado


def construir_config_ia(recuerdos: list[str]) -> types.GenerateContentConfig:
    bloque_recuerdos = ""
    if recuerdos:
        lista = "\n".join(f"- {r}" for r in recuerdos)
        bloque_recuerdos = f"\n\nRecuerdos adicionales guardados sobre el usuario:\n{lista}"

    instrucciones = (
        "Eres un asistente personal útil, directo y conciso en Telegram.\n\n"
        f"Contexto fijo del usuario:\n{PERFIL_USUARIO.strip()}"
        f"{bloque_recuerdos}\n\n"
        "Ten en cuenta este contexto de forma natural sin repetirlo innecesariamente."
    )
    return types.GenerateContentConfig(system_instruction=instrucciones)


def generar_respuesta_ia(mensaje: str, estado: dict) -> str:
    historial_sdk = [
        types.Content(
            role=turno["role"],
            parts=[types.Part.from_text(text=turno["text"])],
        )
        for turno in estado["historial"]
    ]
    config = construir_config_ia(estado["recuerdos"])

    for modelo in MODELOS:
        try:
            chat = client.chats.create(
                model=modelo,
                config=config,
                history=historial_sdk,
            )
            respuesta = chat.send_message(mensaje)
            estado["historial"].append({"role": "user", "text": mensaje})
            estado["historial"].append({"role": "model", "text": respuesta.text})
            return respuesta.text
        except Exception as e:
            print(f"Fallo con {modelo}: {e}")

    return "Tengo mucha demanda en este momento; escríbeme de nuevo en unos segundos."


async def enviar_telegram(chat_id: int, texto: str):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    async with httpx.AsyncClient(timeout=30.0) as http:
        res = await http.post(url, json={"chat_id": chat_id, "text": texto})
        if res.status_code != 200:
            print(f"Error enviando a Telegram ({res.status_code}): {res.text}")


async def marcar_escribiendo(chat_id: int):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendChatAction"
    async with httpx.AsyncClient(timeout=10.0) as http:
        await http.post(url, json={"chat_id": chat_id, "action": "typing"})


async def procesar_y_responder(chat_id: int, texto_usuario: str):
    try:
        # Si configuraste MI_CHAT_ID en Render, ignora mensajes de desconocidos
        if MI_CHAT_ID and str(chat_id) != str(MI_CHAT_ID).strip():
            return

        texto = texto_usuario.strip()

        if texto == "/mi_id":
            await enviar_telegram(chat_id, f"Tu chat_id es: {chat_id}")
            return

        estado = await leer_estado(chat_id)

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
            await enviar_telegram(chat_id, "Historial de conversación reiniciado (tu perfil y recuerdos siguen intactos).")
            return

        await marcar_escribiendo(chat_id)
        respuesta_ia = generar_respuesta_ia(texto, estado)
        await guardar_estado(chat_id, estado)
        await enviar_telegram(chat_id, respuesta_ia)

    except Exception as e:
        print(f"Error procesando mensaje: {e}")


@app.get("/")
async def estado():
    return {"status": "Agente IA de Telegram activo"}


@app.post("/webhook")
async def recibir_mensaje(request: Request, background_tasks: BackgroundTasks):
    data = await request.json()
    message = data.get("message")
    if message and "text" in message:
        chat_id = message["chat"]["id"]
        texto_usuario = message["text"]
        background_tasks.add_task(procesar_y_responder, chat_id, texto_usuario)
    return {"ok": True}