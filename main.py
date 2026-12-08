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

client = genai.Client(api_key=GEMINI_API_KEY)

sesiones = {}

MODELOS = [
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-4-argon",
]

CONFIG_IA = types.GenerateContentConfig(
    system_instruction="Eres un asistente personal útil, directo y conciso en Telegram."
)


def obtener_respuesta_ia(chat_id: int, mensaje: str) -> str:
    historial = None

    if chat_id in sesiones:
        try:
            return sesiones[chat_id].send_message(mensaje).text
        except Exception as e:
            print(f"Fallo en sesión activa: {e}")
            try:
                historial = sesiones[chat_id].get_history()
            except Exception:
                historial = None
            del sesiones[chat_id]

    for modelo in MODELOS:
        try:
            chat = client.chats.create(
                model=modelo,
                config=CONFIG_IA,
                history=historial,
            )
            respuesta = chat.send_message(mensaje)
            sesiones[chat_id] = chat
            return respuesta.text
        except Exception as e:
            print(f"Fallo con {modelo}: {e}")

    return "Tengo mucha demanda en este momento; escríbeme de nuevo en unos segundos."


async def enviar_telegram(chat_id: int, texto: str):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": chat_id, "text": texto}
    async with httpx.AsyncClient(timeout=30.0) as http:
        res = await http.post(url, json=payload)
        if res.status_code != 200:
            print(f"Error enviando a Telegram ({res.status_code}): {res.text}")


async def marcar_escribiendo(chat_id: int):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendChatAction"
    async with httpx.AsyncClient(timeout=10.0) as http:
        await http.post(url, json={"chat_id": chat_id, "action": "typing"})


async def procesar_y_responder(chat_id: int, texto_usuario: str):
    try:
        print(f"Mensaje recibido de {chat_id}: {texto_usuario}")
        await marcar_escribiendo(chat_id)
        respuesta_ia = obtener_respuesta_ia(chat_id, texto_usuario)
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