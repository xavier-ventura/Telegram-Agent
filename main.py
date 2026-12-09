import asyncio
from datetime import datetime
import hmac
import traceback
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
import httpx

from app.config import (
    CRON_SECRET,
    DIAS_SEMANA,
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    GOOGLE_REDIRECT_URI,
    MESES,
    MI_CHAT_ID,
    SPOTIFY_CLIENT_ID,
    SPOTIFY_CLIENT_SECRET,
    SPOTIFY_REDIRECT_URI,
)
from app.handler import procesar_y_responder
from app.spotify import guardar_tokens_spotify
from app.telegram import enviar_telegram
from app.tools import obtener_herramientas

from app.google_calendar import (
    guardar_tokens_google,
    obtener_eventos_calendario,
    revisar_salud_apis,
)

app = FastAPI(title="Agente IA Telegram")


@app.api_route("/", methods=["GET", "HEAD"])
async def estado():
    return {"status": "Agente IA de Telegram activo"}


@app.get("/spotify/login")
async def spotify_login():
    if not SPOTIFY_CLIENT_ID or not SPOTIFY_REDIRECT_URI:
        return HTMLResponse("Faltan SPOTIFY_CLIENT_ID o SPOTIFY_REDIRECT_URI.", status_code=500)

    params = urlencode(
        {
            "client_id": SPOTIFY_CLIENT_ID,
            "response_type": "code",
            "redirect_uri": SPOTIFY_REDIRECT_URI,
            "scope": (
                "user-modify-playback-state user-read-playback-state "
                "user-read-currently-playing user-top-read user-read-recently-played "
                "playlist-modify-private playlist-modify-public"
            ),
        }
    )
    return RedirectResponse(f"https://accounts.spotify.com/authorize?{params}")


@app.get("/spotify/callback")
async def spotify_callback(code: str | None = None, error: str | None = None):
    if error or not code:
        return HTMLResponse(f"Autorización cancelada o fallida: {error}", status_code=400)

    async with httpx.AsyncClient(timeout=15.0) as http:
        res = await http.post(
            "https://accounts.spotify.com/api/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": SPOTIFY_REDIRECT_URI,
            },
            auth=(SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET),
        )
    if res.status_code != 200:
        return HTMLResponse(f"Error obteniendo token ({res.status_code}): {res.text}", status_code=400)

    await guardar_tokens_spotify(res.json())
    return HTMLResponse(
        "<h2>Spotify conectado correctamente</h2>"
        "<p>Ya puedes cerrar esta pestaña y pedirle canciones a tu bot en Telegram.</p>"
    )


@app.post("/webhook")
async def recibir_mensaje(request: Request, background_tasks: BackgroundTasks):
    data = await request.json()
    message = data.get("message") or data.get("edited_message")
    if message and "chat" in message:
        background_tasks.add_task(procesar_y_responder, message["chat"]["id"], message)
    return {"ok": True}


@app.get("/google/login")
async def google_login():
    if not GOOGLE_CLIENT_ID or not GOOGLE_REDIRECT_URI:
        return HTMLResponse("Faltan GOOGLE_CLIENT_ID o GOOGLE_REDIRECT_URI.", status_code=500)

    params = urlencode(
        {
            "client_id": GOOGLE_CLIENT_ID,
            "redirect_uri": GOOGLE_REDIRECT_URI,
            "response_type": "code",
            "scope": "https://www.googleapis.com/auth/calendar.readonly",
            "access_type": "offline",
            "prompt": "consent",
        }
    )
    return RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{params}")


@app.get("/google/callback")
async def google_callback(code: str | None = None, error: str | None = None):
    if error or not code:
        return HTMLResponse(f"Autorización cancelada o fallida: {error}", status_code=400)

    async with httpx.AsyncClient(timeout=15.0) as http:
        res = await http.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "redirect_uri": GOOGLE_REDIRECT_URI,
                "grant_type": "authorization_code",
            },
        )

    if res.status_code != 200:
        return HTMLResponse(
            f"Error obteniendo token de Google ({res.status_code}): {res.text}",
            status_code=500,
        )

    await guardar_tokens_google(res.json())
    return HTMLResponse(
        "<h2>✅ Google Calendar vinculado correctamente.</h2>"
        "<p>Ya puedes cerrar esta pestaña y preguntarle a tu bot en Telegram por tus eventos y horarios.</p>"
    )


async def enviar_resumen_matutino():
    """Consulta la agenda de hoy, el tiempo en Valencia y alerta si alguna API falla o caduca."""
    try:
        if not MI_CHAT_ID:
            print("Cron cancelado: falta MI_CHAT_ID en las variables de entorno.")
            return

        zona = ZoneInfo("Europe/Madrid")
        ahora = datetime.now(zona)
        hoy_iso = ahora.strftime("%Y-%m-%d")
        fecha_bonita = (
            f"{DIAS_SEMANA[ahora.weekday()].capitalize()}, "
            f"{ahora.day} de {MESES[ahora.month - 1]}"
        )

        mapa_tools = {fn.__name__: fn for fn in obtener_herramientas()}
        fn_tiempo = mapa_tools.get("consultar_tiempo")

        tarea_agenda = asyncio.to_thread(obtener_eventos_calendario, hoy_iso, hoy_iso)
        tarea_tiempo = (
            asyncio.to_thread(fn_tiempo, "Valencia")
            if fn_tiempo
            else asyncio.sleep(0, result="Servicio de tiempo no disponible.")
        )
        tarea_salud = asyncio.to_thread(revisar_salud_apis)

        agenda, tiempo, salud = await asyncio.gather(
            tarea_agenda, tarea_tiempo, tarea_salud, return_exceptions=True
        )

        if isinstance(agenda, Exception):
            print(f"Error consultando agenda en cron: {agenda}")
            agenda = "No se pudo consultar Google Calendar."
        if isinstance(tiempo, Exception):
            print(f"Error consultando tiempo en cron: {tiempo}")
            tiempo = "No se pudo consultar el tiempo."

        bloque_alertas = ""
        if isinstance(salud, Exception):
            print(f"Error comprobando salud de APIs en cron: {salud}")
        else:
            _, alertas = salud
            if alertas:
                bloque_alertas = "\n\n⚠️ **Alertas de APIs**\n" + "\n".join(
                    f"• {a}" for a in alertas
                )

        mensaje = (
            f"☀️ **Buenos días — {fecha_bonita}**\n\n"
            f"🌤 **Tiempo en Valencia**\n{tiempo}\n\n"
            f"📅 **Tu agenda de hoy**\n{agenda}"
            f"{bloque_alertas}"
        )
        await enviar_telegram(int(MI_CHAT_ID), mensaje)
    except Exception:
        print(f"Error en enviar_resumen_matutino:\n{traceback.format_exc()}")

@app.post("/cron/resumen-diario")
async def cron_resumen_diario(
    background_tasks: BackgroundTasks,
    x_cron_secret: str | None = Header(default=None),
):
    if not CRON_SECRET:
        raise HTTPException(status_code=500, detail="CRON_SECRET no configurado.")
    if not x_cron_secret or not hmac.compare_digest(x_cron_secret, CRON_SECRET):
        raise HTTPException(status_code=401, detail="No autorizado.")

    background_tasks.add_task(enviar_resumen_matutino)
    return {"ok": True, "status": "Resumen diario programado."}