from urllib.parse import urlencode
import httpx
from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.config import (SPOTIFY_CLIENT_ID, 
                        SPOTIFY_CLIENT_SECRET, 
                        SPOTIFY_REDIRECT_URI, 
                        GOOGLE_CLIENT_ID, 
                        GOOGLE_CLIENT_SECRET,
                        GOOGLE_REDIRECT_URI)
from app.handler import procesar_y_responder
from app.spotify import guardar_tokens_spotify
from app.google_calendar import guardar_tokens_google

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