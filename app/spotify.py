import json
import time
import httpx

from app.config import (
    REDIS_TOKEN,
    REDIS_URL,
    SPOTIFY_CLIENT_ID,
    SPOTIFY_CLIENT_SECRET,
)

CLAVE_REDIS_SPOTIFY = "spotify_tokens"
cache_tokens: dict = {}


async def guardar_tokens_spotify(datos_token: dict):
    """Guarda access_token y refresh_token en memoria y en Upstash Redis."""
    global cache_tokens
    ahora = time.time()
    tokens = {
        "access_token": datos_token["access_token"],
        "refresh_token": datos_token.get("refresh_token") or cache_tokens.get("refresh_token"),
        "expires_at": ahora + int(datos_token.get("expires_in", 3600)) - 60,
    }
    cache_tokens = tokens

    if REDIS_URL and REDIS_TOKEN:
        async with httpx.AsyncClient(timeout=15.0) as http:
            res = await http.post(
                REDIS_URL,
                headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
                json=["SET", CLAVE_REDIS_SPOTIFY, json.dumps(tokens)],
            )
            res.raise_for_status()


def _leer_tokens_sync() -> dict:
    global cache_tokens
    if cache_tokens.get("refresh_token"):
        return cache_tokens

    if REDIS_URL and REDIS_TOKEN:
        try:
            res = httpx.post(
                REDIS_URL,
                headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
                json=["GET", CLAVE_REDIS_SPOTIFY],
                timeout=10.0,
            )
            dato = res.json().get("result")
            if dato:
                cache_tokens = json.loads(dato)
                return cache_tokens
        except Exception as e:
            print(f"Aviso leyendo tokens de Spotify en Redis: {e}")

    return cache_tokens


def _guardar_tokens_sync(tokens: dict):
    global cache_tokens
    cache_tokens = tokens
    if REDIS_URL and REDIS_TOKEN:
        try:
            httpx.post(
                REDIS_URL,
                headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
                json=["SET", CLAVE_REDIS_SPOTIFY, json.dumps(tokens)],
                timeout=10.0,
            )
        except Exception as e:
            print(f"Aviso guardando tokens renovados de Spotify: {e}")


def obtener_access_token() -> str | None:
    """Devuelve un access_token válido, renovándolo automáticamente si caducó."""
    if not SPOTIFY_CLIENT_ID or not SPOTIFY_CLIENT_SECRET:
        return None

    tokens = _leer_tokens_sync()
    if not tokens.get("refresh_token"):
        return None

    if tokens.get("access_token") and tokens.get("expires_at", 0) > time.time():
        return tokens["access_token"]

    res = httpx.post(
        "https://accounts.spotify.com/api/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
        },
        auth=(SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET),
        timeout=10.0,
    )
    if res.status_code != 200:
        print(f"Error renovando token de Spotify ({res.status_code}): {res.text}")
        return None

    nuevo = res.json()
    tokens["access_token"] = nuevo["access_token"]
    if nuevo.get("refresh_token"):
        tokens["refresh_token"] = nuevo["refresh_token"]
    tokens["expires_at"] = time.time() + int(nuevo.get("expires_in", 3600)) - 60
    _guardar_tokens_sync(tokens)
    return tokens["access_token"]


def buscar_y_reproducir_cancion(consulta: str) -> str:
    """Busca una canción en Spotify y lanza su reproducción en el dispositivo activo."""
    token = obtener_access_token()
    if not token:
        return (
            "Spotify aún no está vinculado. El usuario debe enviar /spotify en Telegram "
            "y abrir el enlace de autorización una sola vez."
        )

    headers = {"Authorization": f"Bearer {token}"}

    # 1. Buscar la canción
    res_busqueda = httpx.get(
        "https://api.spotify.com/v1/search",
        params={"q": consulta, "type": "track", "limit": 1, "market": "ES"},
        headers=headers,
        timeout=10.0,
    )
    if res_busqueda.status_code != 200:
        return f"Error buscando en Spotify ({res_busqueda.status_code}): {res_busqueda.text[:150]}"

    items = res_busqueda.json().get("tracks", {}).get("items", [])
    if not items:
        return f"No encontré ninguna canción en Spotify para '{consulta}'."

    cancion = items[0]
    uri = cancion["uri"]
    nombre = cancion["name"]
    artistas = ", ".join(a["name"] for a in cancion.get("artists", []))

    # 2. Comprobar dispositivos disponibles para despertar uno si está en pausa
    params_play = {}
    res_disp = httpx.get(
        "https://api.spotify.com/v1/me/player/devices",
        headers=headers,
        timeout=10.0,
    )
    if res_disp.status_code == 200:
        dispositivos = res_disp.json().get("devices", [])
        if not dispositivos:
            return (
                f"Encontré '{nombre}' de {artistas}, pero no hay ningún dispositivo de Spotify abierto. "
                "Abre Spotify en el móvil o en el ordenador y vuelve a pedírmelo."
            )
        activo = next((d for d in dispositivos if d.get("is_active")), dispositivos[0])
        params_play["device_id"] = activo["id"]

    # 3. Iniciar reproducción
    res_play = httpx.put(
        "https://api.spotify.com/v1/me/player/play",
        params=params_play,
        headers=headers,
        json={"uris": [uri]},
        timeout=10.0,
    )
    if res_play.status_code in (200, 202, 204):
        return f"Reproduciendo en Spotify: '{nombre}' de {artistas}."
    if res_play.status_code == 403:
        return "Spotify rechazó la reproducción (esta función de la API requiere Spotify Premium)."
    if res_play.status_code == 404:
        return "No hay ningún dispositivo activo en Spotify. Abre la app de Spotify e inténtalo de nuevo."

    return f"Error al reproducir en Spotify ({res_play.status_code}): {res_play.text[:150]}"