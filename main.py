from fastapi import BackgroundTasks, FastAPI, Request
from app.handler import procesar_y_responder

app = FastAPI(title="Agente IA Telegram")


@app.api_route("/", methods=["GET", "HEAD"])
async def estado():
    return {"status": "Agente IA de Telegram activo"}


@app.post("/webhook")
async def recibir_mensaje(request: Request, background_tasks: BackgroundTasks):
    data = await request.json()
    message = data.get("message") or data.get("edited_message")
    if message and "chat" in message:
        background_tasks.add_task(procesar_y_responder, message["chat"]["id"], message)
    return {"ok": True}