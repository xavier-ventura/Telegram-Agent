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

def obtener_gustos_spotify(periodo: str = "medium_term") -> str:
    """Lee los artistas más escuchados, géneros, canciones top e historial reciente del usuario.
    periodo puede ser 'short_term' (últimas 4 semanas), 'medium_term' (6 meses) o 'long_term' (histórico)."""
    token = obtener_access_token()
    if not token:
        return (
            "Spotify no está vinculado. El usuario debe enviar /spotify en Telegram "
            "y abrir el enlace de autorización."
        )

    if periodo not in ("short_term", "medium_term", "long_term"):
        periodo = "medium_term"

    headers = {"Authorization": f"Bearer {token}"}

    # 1. Top artistas y géneros
    res_artistas = httpx.get(
        "https://api.spotify.com/v1/me/top/artists",
        params={"limit": 10, "time_range": periodo},
        headers=headers,
        timeout=10.0,
    )
    if res_artistas.status_code == 403:
        return (
            "Faltan permisos de lectura en Spotify. Envía /spotify en Telegram y vuelve a "
            "aceptar el enlace de autorización para activar la lectura de gustos."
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

    # 2. Top canciones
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

    # 3. Escuchadas recientemente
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

    # 1. Crear la playlist vacía en la cuenta del usuario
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
        print(f"Spotify 403 creando playlist: {res_crear.text}")
        return (
            "Faltan permisos para crear playlists en Spotify. Envía /spotify en Telegram "
            "y vuelve a aceptar el enlace de autorización una vez."
        )
    if res_crear.status_code not in (200, 201):
        print(f"Spotify error creando playlist ({res_crear.status_code}): {res_crear.text}")
        return f"Error creando la playlist ({res_crear.status_code}): {res_crear.text[:150]}"

    playlist = res_crear.json()
    playlist_id = playlist["id"]
    url_playlist = playlist.get("external_urls", {}).get("spotify", "")

    # 2. Buscar cada canción y recoger su URI y enlace directo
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

    # 3. Añadir las canciones (probando /items actual y respaldo en /tracks)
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
        print(f"Spotify fallo en /playlists/{playlist_id}/{ruta} ({res_add.status_code}): {res_add.text}")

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

    # 1. Extraer ID directo si viene un enlace o URI de Spotify
    if "open.spotify.com/playlist/" in consulta:
        parte = consulta.split("open.spotify.com/playlist/", 1)[1]
        playlist_id = parte.split("?")[0].split("/")[0].strip()
    elif "spotify:playlist:" in consulta:
        playlist_id = consulta.split("spotify:playlist:", 1)[1].split()[0].strip()

    # 2. Si no hay ID directo, buscar primero en las playlists del usuario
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

    # 3. Respaldo: buscar playlists públicas en Spotify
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

    # 4. Localizar dispositivo disponible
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
                f"Encontré la playlist '{nombre_playlist}', pero no hay ningún dispositivo "
                "de Spotify abierto. Abre Spotify en el móvil o PC y vuelve a pedírmelo."
            )
        activo = next((d for d in dispositivos if d.get("is_active")), dispositivos[0])
        params_play["device_id"] = activo["id"]

    # 5. Iniciar reproducción de la playlist completa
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