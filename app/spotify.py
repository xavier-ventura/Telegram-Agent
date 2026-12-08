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


def _obtener_params_dispositivo(headers: dict) -> tuple[dict, str | None]:
    """Localiza un dispositivo activo o disponible en Spotify para dirigir la reproducción."""
    res_disp = httpx.get(
        "https://api.spotify.com/v1/me/player/devices",
        headers=headers,
        timeout=10.0,
    )
    if res_disp.status_code != 200:
        return {}, None

    dispositivos = res_disp.json().get("devices", [])
    if not dispositivos:
        return {}, (
            "No hay ningún dispositivo de Spotify abierto. "
            "Abre Spotify en el móvil o en el ordenador y vuelve a pedírmelo."
        )

    if any(d.get("is_active") for d in dispositivos):
        return {}, None

    return {"device_id": dispositivos[0]["id"]}, None


def _formatear_ms(ms: int | None) -> str:
    if not ms or ms < 0:
        return "0:00"
    segundos = ms // 1000
    return f"{segundos // 60}:{segundos % 60:02d}"


def buscar_y_reproducir_cancion(consulta: str) -> str:
    """Busca una canción en Spotify y lanza su reproducción en el dispositivo activo."""
    token = obtener_access_token()
    if not token:
        return (
            "Spotify aún no está vinculado. El usuario debe enviar /spotify en Telegram "
            "y abrir el enlace de autorización una sola vez."
        )

    headers = {"Authorization": f"Bearer {token}"}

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

    params_play, error_disp = _obtener_params_dispositivo(headers)
    if error_disp:
        return f"Encontré '{nombre}' de {artistas}, pero {error_disp[0].lower()}{error_disp[1:]}"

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
        return "Spotify rechazó la reproducción (esta función requiere Spotify Premium)."
    if res_play.status_code == 404:
        return "No hay ningún dispositivo activo en Spotify. Abre la app e inténtalo de nuevo."

    return f"Error al reproducir en Spotify ({res_play.status_code}): {res_play.text[:150]}"


def obtener_gustos_spotify(periodo: str = "medium_term") -> str:
    """Lee los artistas más escuchados, géneros, canciones top e historial reciente del usuario."""
    token = obtener_access_token()
    if not token:
        return (
            "Spotify no está vinculado. El usuario debe enviar /spotify en Telegram "
            "y abrir el enlace de autorización."
        )

    if periodo not in ("short_term", "medium_term", "long_term"):
        periodo = "medium_term"

    headers = {"Authorization": f"Bearer {token}"}

    res_artistas = httpx.get(
        "https://api.spotify.com/v1/me/top/artists",
        params={"limit": 10, "time_range": periodo},
        headers=headers,
        timeout=10.0,
    )
    if res_artistas.status_code == 403:
        return (
            "Faltan permisos de lectura en Spotify. Envía /spotify en Telegram y vuelve a "
            "aceptar el enlace de autorización."
        )
    if res_artistas.status_code != 200:
        return f"Error leyendo artistas top ({res_artistas.status_code}): {res_artistas.text[:150]}"

    artistas_items = res_artistas.json().get("items", [])
    lista_artistas = []
    generos_vistos: list[str] = []
    for a in artistas_items:
        generos = a.get("genres", [])[:2]
        for g in generos:
            if g not in generos_vistos:
                generos_vistos.append(g)
        etiqueta_gen = f" ({', '.join(generos)})" if generos else ""
        lista_artistas.append(f"{a['name']}{etiqueta_gen}")

    res_tracks = httpx.get(
        "https://api.spotify.com/v1/me/top/tracks",
        params={"limit": 10, "time_range": periodo},
        headers=headers,
        timeout=10.0,
    )
    lista_tracks = []
    if res_tracks.status_code == 200:
        for t in res_tracks.json().get("items", []):
            arts = ", ".join(a["name"] for a in t.get("artists", []))
            lista_tracks.append(f"{t['name']} - {arts}")

    res_recientes = httpx.get(
        "https://api.spotify.com/v1/me/player/recently-played",
        params={"limit": 8},
        headers=headers,
        timeout=10.0,
    )
    lista_recientes = []
    if res_recientes.status_code == 200:
        for item in res_recientes.json().get("items", []):
            track = item.get("track") or {}
            if track.get("name"):
                arts = ", ".join(a["name"] for a in track.get("artists", []))
                entrada = f"{track['name']} - {arts}"
                if entrada not in lista_recientes:
                    lista_recientes.append(entrada)

    return (
        f"Perfil musical en Spotify (rango: {periodo}):\n"
        f"- Géneros principales: {', '.join(generos_vistos[:8]) or 'sin datos'}\n"
        f"- Artistas más escuchados: {', '.join(lista_artistas) or 'sin datos'}\n"
        f"- Canciones top: {' | '.join(lista_tracks) or 'sin datos'}\n"
        f"- Escuchadas recientemente: {' | '.join(lista_recientes[:6]) or 'sin datos'}"
    )


def crear_playlist_con_canciones(
    nombre: str,
    canciones: list[str],
    descripcion: str = "",
) -> str:
    """Crea una playlist privada en la cuenta de Spotify del usuario y añade las canciones buscadas."""
    token = obtener_access_token()
    if not token:
        return (
            "Spotify no está vinculado. El usuario debe enviar /spotify en Telegram "
            "y abrir el enlace de autorización."
        )

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    res_crear = httpx.post(
        "https://api.spotify.com/v1/me/playlists",
        headers=headers,
        json={
            "name": nombre.strip() or "Mix IA",
            "description": descripcion.strip() or "Playlist generada desde mi asistente de Telegram",
            "public": False,
        },
        timeout=10.0,
    )
    if res_crear.status_code == 403:
        return (
            "Faltan permisos para crear playlists en Spotify. Envía /spotify en Telegram "
            "y vuelve a aceptar el enlace de autorización una vez."
        )
    if res_crear.status_code not in (200, 201):
        return f"Error creando la playlist ({res_crear.status_code}): {res_crear.text[:150]}"

    playlist = res_crear.json()
    playlist_id = playlist["id"]
    url_playlist = playlist.get("external_urls", {}).get("spotify", "")

    uris: list[str] = []
    encontradas_info: list[str] = []
    no_encontradas: list[str] = []

    for consulta in canciones[:30]:
        res_busqueda = httpx.get(
            "https://api.spotify.com/v1/search",
            params={"q": consulta, "type": "track", "limit": 1, "market": "ES"},
            headers={"Authorization": f"Bearer {token}"},
            timeout=10.0,
        )
        if res_busqueda.status_code == 200:
            items = res_busqueda.json().get("tracks", {}).get("items", [])
            if items:
                track = items[0]
                uris.append(track["uri"])
                arts = ", ".join(a["name"] for a in track.get("artists", []))
                link = track.get("external_urls", {}).get("spotify", "")
                encontradas_info.append(f"- {track['name']} ({arts}): {link}")
                continue
        no_encontradas.append(consulta)

    if not uris:
        return f"Se creó la playlist '{nombre}', pero no se encontró ninguna de las canciones en Spotify."

    res_add = None
    for ruta in ("items", "tracks"):
        res_add = httpx.post(
            f"https://api.spotify.com/v1/playlists/{playlist_id}/{ruta}",
            headers=headers,
            json={"uris": uris},
            timeout=15.0,
        )
        if res_add.status_code in (200, 201):
            break

    if res_add is None or res_add.status_code not in (200, 201):
        httpx.delete(
            f"https://api.spotify.com/v1/playlists/{playlist_id}/followers",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10.0,
        )
        detalle = res_add.text[:200] if res_add else "sin respuesta"
        codigo = res_add.status_code if res_add else "N/A"
        return (
            f"Spotify creó la playlist vacía pero bloqueó añadir canciones ({codigo}: {detalle}). "
            f"Se ha borrado la playlist vacía automáticamente. Enlaces directos encontrados:\n"
            + "\n".join(encontradas_info)
        )

    aviso_faltantes = (
        f"\nNo encontradas: {', '.join(no_encontradas)}" if no_encontradas else ""
    )
    return (
        f"Playlist '{nombre}' creada en Spotify con {len(uris)} canciones.\n"
        f"Enlace directo: {url_playlist}\n"
        f"URI: spotify:playlist:{playlist_id}\n"
        f"Canciones añadidas:\n" + "\n".join(encontradas_info) + aviso_faltantes
    )


def reproducir_playlist_spotify(consulta: str) -> str:
    """Reproduce una playlist en Spotify a partir de su nombre, enlace o URI."""
    token = obtener_access_token()
    if not token:
        return (
            "Spotify no está vinculado. El usuario debe enviar /spotify en Telegram "
            "y abrir el enlace de autorización."
        )

    headers = {"Authorization": f"Bearer {token}"}
    playlist_id: str | None = None
    nombre_playlist = consulta.strip()

    if "open.spotify.com/playlist/" in consulta:
        parte = consulta.split("open.spotify.com/playlist/", 1)[1]
        playlist_id = parte.split("?")[0].split("/")[0].strip()
    elif "spotify:playlist:" in consulta:
        playlist_id = consulta.split("spotify:playlist:", 1)[1].split()[0].strip()

    if not playlist_id:
        res_mias = httpx.get(
            "https://api.spotify.com/v1/me/playlists",
            params={"limit": 30},
            headers=headers,
            timeout=10.0,
        )
        if res_mias.status_code == 200:
            buscado = nombre_playlist.lower()
            for pl in res_mias.json().get("items", []):
                if buscado in pl.get("name", "").lower():
                    playlist_id = pl["id"]
                    nombre_playlist = pl["name"]
                    break

    if not playlist_id:
        res_search = httpx.get(
            "https://api.spotify.com/v1/search",
            params={"q": nombre_playlist, "type": "playlist", "limit": 1, "market": "ES"},
            headers=headers,
            timeout=10.0,
        )
        if res_search.status_code == 200:
            items = [i for i in res_search.json().get("playlists", {}).get("items", []) if i]
            if items:
                playlist_id = items[0]["id"]
                nombre_playlist = items[0]["name"]

    if not playlist_id:
        return f"No encontré ninguna playlist llamada '{consulta}' en tu Spotify."

    params_play, error_disp = _obtener_params_dispositivo(headers)
    if error_disp:
        return f"Encontré la playlist '{nombre_playlist}', pero {error_disp[0].lower()}{error_disp[1:]}"

    res_play = httpx.put(
        "https://api.spotify.com/v1/me/player/play",
        params=params_play,
        headers=headers,
        json={"context_uri": f"spotify:playlist:{playlist_id}"},
        timeout=10.0,
    )
    if res_play.status_code in (200, 202, 204):
        return f"Reproduciendo la playlist '{nombre_playlist}' en Spotify."
    if res_play.status_code == 403:
        return "Spotify rechazó la reproducción (requiere Spotify Premium)."
    if res_play.status_code == 404:
        return "No hay ningún dispositivo activo en Spotify. Abre la app e inténtalo de nuevo."

    return f"Error al reproducir la playlist ({res_play.status_code}): {res_play.text[:150]}"


def controlar_reproduccion_spotify(accion: str) -> str:
    """Pausa, reanuda o cambia de canción en el reproductor activo de Spotify."""
    token = obtener_access_token()
    if not token:
        return (
            "Spotify no está vinculado. El usuario debe enviar /spotify en Telegram "
            "y abrir el enlace de autorización."
        )

    headers = {"Authorization": f"Bearer {token}"}
    accion_norm = accion.strip().lower()

    params_disp, error_disp = _obtener_params_dispositivo(headers)
    if error_disp:
        return error_disp

    if accion_norm == "pausar":
        res = httpx.put(
            "https://api.spotify.com/v1/me/player/pause",
            params=params_disp,
            headers=headers,
            content=b"",
            timeout=10.0,
        )
        mensaje_ok = "Música pausada en Spotify."
    elif accion_norm == "reanudar":
        res = httpx.put(
            "https://api.spotify.com/v1/me/player/play",
            params=params_disp,
            headers=headers,
            content=b"",
            timeout=10.0,
        )
        mensaje_ok = "Reproducción reanudada en Spotify."
    elif accion_norm == "siguiente":
        res = httpx.post(
            "https://api.spotify.com/v1/me/player/next",
            params=params_disp,
            headers=headers,
            content=b"",
            timeout=10.0,
        )
        mensaje_ok = "Pasando a la siguiente canción en Spotify."
    elif accion_norm == "anterior":
        res = httpx.post(
            "https://api.spotify.com/v1/me/player/previous",
            params=params_disp,
            headers=headers,
            content=b"",
            timeout=10.0,
        )
        mensaje_ok = "Volviendo a la canción anterior en Spotify."
    else:
        return f"Acción '{accion}' no reconocida. Usa 'pausar', 'reanudar', 'siguiente' o 'anterior'."

    print(f"Spotify control ({accion_norm}) -> HTTP {res.status_code}")

    if res.status_code in (200, 202, 204):
        return mensaje_ok
    if res.status_code == 403:
        if accion_norm == "pausar":
            return "La reproducción ya estaba en pausa (o la cuenta no tiene Spotify Premium)."
        return "Spotify rechazó el control de reproducción (requiere Spotify Premium)."
    if res.status_code == 404:
        return "No hay ningún dispositivo activo en Spotify. Abre la app e inténtalo de nuevo."

    return f"Error controlando Spotify ({res.status_code}): {res.text[:150]}"


def anadir_cancion_cola_spotify(consulta: str) -> str:
    """Busca una canción en Spotify y la añade a la cola de reproducción."""
    token = obtener_access_token()
    if not token:
        return (
            "Spotify no está vinculado. El usuario debe enviar /spotify en Telegram "
            "y abrir el enlace de autorización."
        )

    headers = {"Authorization": f"Bearer {token}"}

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

    params_cola, error_disp = _obtener_params_dispositivo(headers)
    if error_disp:
        return f"Encontré '{nombre}' de {artistas}, pero {error_disp[0].lower()}{error_disp[1:]}"

    params_cola["uri"] = uri
    res_cola = httpx.post(
        "https://api.spotify.com/v1/me/player/queue",
        params=params_cola,
        headers=headers,
        content=b"",
        timeout=10.0,
    )
    if res_cola.status_code in (200, 202, 204):
        return f"Añadida a la cola de Spotify: '{nombre}' de {artistas}."
    if res_cola.status_code == 403:
        return "Spotify rechazó añadir a la cola (requiere Spotify Premium)."
    if res_cola.status_code == 404:
        return "No hay ningún dispositivo activo en Spotify. Abre la app e inténtalo de nuevo."

    return f"Error añadiendo a la cola de Spotify ({res_cola.status_code}): {res_cola.text[:150]}"


def ver_reproduccion_actual_spotify() -> str:
    """Consulta qué canción está sonando actualmente en Spotify y su estado."""
    token = obtener_access_token()
    if not token:
        return (
            "Spotify no está vinculado. El usuario debe enviar /spotify en Telegram "
            "y abrir el enlace de autorización."
        )

    headers = {"Authorization": f"Bearer {token}"}
    res = httpx.get(
        "https://api.spotify.com/v1/me/player",
        headers=headers,
        timeout=10.0,
    )
    if res.status_code == 204:
        return "No hay ninguna canción sonando ahora mismo en Spotify."
    if res.status_code != 200:
        return f"Error consultando el reproductor de Spotify ({res.status_code}): {res.text[:150]}"

    data = res.json()
    item = data.get("item")
    if not item:
        return "No hay ninguna pista activa en el reproductor de Spotify."

    nombre = item.get("name", "Desconocida")
    artistas = ", ".join(a["name"] for a in item.get("artists", []))
    album = (item.get("album") or {}).get("name", "Sin álbum")
    estado = "Reproduciendo" if data.get("is_playing") else "En pausa"
    progreso = _formatear_ms(data.get("progress_ms"))
    duracion = _formatear_ms(item.get("duration_ms"))
    dispositivo = (data.get("device") or {}).get("name", "Desconocido")
    enlace = (item.get("external_urls") or {}).get("spotify", "")

    return (
        f"Estado de Spotify ({estado}):\n"
        f"- Canción: {nombre} — {artistas}\n"
        f"- Álbum: {album}\n"
        f"- Tiempo: {progreso} / {duracion}\n"
        f"- Dispositivo: {dispositivo}\n"
        f"- Enlace: {enlace}"
    )