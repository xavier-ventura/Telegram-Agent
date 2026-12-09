from collections.abc import Callable
import time
from urllib.parse import quote
import httpx

from app.spotify import (
    anadir_cancion_cola_spotify,
    buscar_y_reproducir_cancion,
    controlar_reproduccion_spotify,
    crear_playlist_con_canciones,
    obtener_gustos_spotify,
    reproducir_playlist_spotify,
    ver_reproduccion_actual_spotify,
)

from app.google_calendar import obtener_eventos_calendario

enfriamiento_open_meteo: float = 0.0


def crear_herramienta_tiempo(
    avisar_estado: Callable[[str], None] | None = None,
) -> Callable[[str], str]:
    """Consulta meteorológica con Open-Meteo (con enfriamiento ante 429) y respaldo en wttr.in."""
    headers = {"User-Agent": "TelegramPersonalBot/1.0"}

    def consultar_open_meteo(nombre_limpio: str) -> str | None:
        global enfriamiento_open_meteo
        if enfriamiento_open_meteo > time.monotonic():
            return None

        geo_res = httpx.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": nombre_limpio, "count": 1, "language": "es", "format": "json"},
            headers=headers,
            timeout=10.0,
        )
        if geo_res.status_code == 429:
            enfriamiento_open_meteo = time.monotonic() + 3600
            print("Open-Meteo geocoding en límite 429; pausado 1 h.")
            return None

        geo = geo_res.json()
        resultados = geo.get("results")
        if not resultados:
            return None

        lugar = resultados[0]
        clima_res = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lugar["latitude"],
                "longitude": lugar["longitude"],
                "current": "temperature_2m,apparent_temperature,precipitation,wind_speed_10m",
                "timezone": "auto",
            },
            headers=headers,
            timeout=10.0,
        )
        if clima_res.status_code == 429:
            enfriamiento_open_meteo = time.monotonic() + 3600
            print("Open-Meteo forecast en límite 429; pausado 1 h.")
            return None

        clima = clima_res.json().get("current")
        if not clima:
            return None

        return (
            f"Tiempo actual en {lugar['name']} ({lugar.get('country', '')}): "
            f"{clima.get('temperature_2m')} °C (sensación térmica {clima.get('apparent_temperature')} °C), "
            f"precipitación {clima.get('precipitation')} mm, viento {clima.get('wind_speed_10m')} km/h."
        )

    def consultar_wttr(nombre_limpio: str) -> str | None:
        res = httpx.get(
            f"https://wttr.in/{quote(nombre_limpio)}",
            params={"format": "j1", "lang": "es"},
            headers=headers,
            timeout=10.0,
        )
        if res.status_code != 200:
            return None
        actual = (res.json().get("current_condition") or [{}])[0]
        if not actual:
            return None
        desc_es = (actual.get("lang_es") or actual.get("weatherDesc") or [{}])[0].get("value", "")
        return (
            f"Tiempo actual en {nombre_limpio}: {actual.get('temp_C')} °C "
            f"(sensación térmica {actual.get('FeelsLikeC')} °C), {desc_es}, "
            f"precipitación {actual.get('precipMM')} mm, viento {actual.get('windspeedKmph')} km/h."
        )

    def consultar_tiempo(ciudad: str) -> str:
        """Consulta la temperatura y el tiempo meteorológico actual en una ciudad.
        Pasa solo el nombre de la ciudad sin país (ejemplo: 'Valencia', 'Madrid')."""
        nombre_limpio = ciudad.split(",")[0].strip()
        if avisar_estado:
            avisar_estado(f"🌤 Consultando el tiempo en {nombre_limpio}...")

        for proveedor in (consultar_open_meteo, consultar_wttr):
            try:
                resultado = proveedor(nombre_limpio)
                if resultado:
                    if avisar_estado:
                        avisar_estado("✍️ Redactando respuesta...")
                    return resultado
            except Exception as e:
                print(f"Error en {proveedor.__name__}: {e}")

        return f"No se pudieron obtener datos meteorológicos reales para {nombre_limpio} en este momento."

    return consultar_tiempo


def crear_herramienta_spotify(
    avisar_estado: Callable[[str], None] | None = None,
) -> Callable[[str], str]:
    def reproducir_spotify(consulta: str) -> str:
        """Busca y reproduce una canción en la cuenta de Spotify del usuario.
        Pasa el nombre de la canción y, si se conoce, el artista (ejemplo: 'Blinding Lights The Weeknd')."""
        if avisar_estado:
            avisar_estado(f"🎵 Poniendo '{consulta}' en Spotify...")
        resultado = buscar_y_reproducir_cancion(consulta)
        if avisar_estado:
            avisar_estado("✍️ Redactando respuesta...")
        return resultado

    return reproducir_spotify


def crear_herramienta_gustos_spotify(
    avisar_estado: Callable[[str], None] | None = None,
) -> Callable[[str], str]:
    def consultar_gustos_spotify(periodo: str = "medium_term") -> str:
        """Consulta los gustos musicales, artistas favoritos, géneros, canciones top y escuchas recientes del usuario en Spotify.
        Valores válidos para periodo: 'short_term' (último mes), 'medium_term' (últimos 6 meses) o 'long_term' (histórico)."""
        if avisar_estado:
            avisar_estado("🎧 Analizando tus gustos en Spotify...")
        resultado = obtener_gustos_spotify(periodo)
        if avisar_estado:
            avisar_estado("✍️ Redactando respuesta...")
        return resultado

    return consultar_gustos_spotify


def crear_herramienta_playlist_spotify(
    avisar_estado: Callable[[str], None] | None = None,
) -> Callable[[str, list[str], str], str]:
    def crear_playlist_spotify(
        nombre: str,
        canciones: list[str],
        descripcion: str = "",
    ) -> str:
        """Crea una playlist real en la cuenta de Spotify del usuario con una lista de canciones.
        Pasa un nombre para la playlist, una lista de strings con formato 'Artista - Canción' y una descripción opcional."""
        if avisar_estado:
            avisar_estado(f"🎶 Creando playlist '{nombre}' en Spotify...")
        resultado = crear_playlist_con_canciones(nombre, canciones, descripcion)
        if avisar_estado:
            avisar_estado("✍️ Redactando respuesta...")
        return resultado

    return crear_playlist_spotify


def crear_herramienta_reproducir_playlist(
    avisar_estado: Callable[[str], None] | None = None,
) -> Callable[[str], str]:
    def poner_playlist_spotify(consulta: str) -> str:
        """Reproduce una playlist completa en Spotify.
        Pasa el nombre de la playlist (ejemplo: 'Xavi Vibes') o su enlace/URI de Spotify."""
        if avisar_estado:
            avisar_estado("🎶 Iniciando playlist en Spotify...")
        resultado = reproducir_playlist_spotify(consulta)
        if avisar_estado:
            avisar_estado("✍️ Redactando respuesta...")
        return resultado

    return poner_playlist_spotify


def crear_herramienta_control_spotify(
    avisar_estado: Callable[[str], None] | None = None,
) -> Callable[[str], str]:
    def controlar_spotify(accion: str) -> str:
        """Pausa, reanuda o cambia de canción en el reproductor activo de Spotify.
        Valores válidos para accion: 'pausar', 'reanudar', 'siguiente' o 'anterior'."""
        if avisar_estado:
            avisar_estado(f"⏯ Ejecutando '{accion}' en Spotify...")
        resultado = controlar_reproduccion_spotify(accion)
        if avisar_estado:
            avisar_estado("✍️ Redactando respuesta...")
        return resultado

    return controlar_spotify


def crear_herramienta_cola_spotify(
    avisar_estado: Callable[[str], None] | None = None,
) -> Callable[[str], str]:
    def anadir_cola_spotify(consulta: str) -> str:
        """Busca una canción en Spotify y la añade a la cola de reproducción sin cortar la canción actual.
        Pasa el título de la canción y el artista."""
        if avisar_estado:
            avisar_estado(f"➕ Añadiendo '{consulta}' a la cola...")
        resultado = anadir_cancion_cola_spotify(consulta)
        if avisar_estado:
            avisar_estado("✍️ Redactando respuesta...")
        return resultado

    return anadir_cola_spotify


def crear_herramienta_actual_spotify(
    avisar_estado: Callable[[str], None] | None = None,
) -> Callable[[], str]:
    def que_suena_spotify() -> str:
        """Consulta qué canción está sonando ahora mismo en Spotify, el artista, el tiempo y el dispositivo."""
        if avisar_estado:
            avisar_estado("📻 Mirando qué suena en Spotify...")
        resultado = ver_reproduccion_actual_spotify()
        if avisar_estado:
            avisar_estado("✍️ Redactando respuesta...")
        return resultado

    return que_suena_spotify


def crear_herramienta_calendario(
    avisar_estado: Callable[[str], None] | None = None,
) -> Callable[[str, str, str], str]:
    def consultar_calendario(
        fecha_inicio: str = "",
        fecha_fin: str = "",
        busqueda: str = "",
    ) -> str:
        """Consulta los eventos, clases, citas y horarios del usuario en Google Calendar.
        Pasa fecha_inicio y fecha_fin en formato 'YYYY-MM-DD' (ej. '2026-12-09').
        Si no se indican fechas, consulta los próximos 7 días. Usa 'busqueda' para filtrar por palabra clave."""
        if avisar_estado:
            avisar_estado("📅 Consultando tu Google Calendar...")
        resultado = obtener_eventos_calendario(fecha_inicio, fecha_fin, busqueda)
        if avisar_estado:
            avisar_estado("✍️ Redactando respuesta...")
        return resultado

    return consultar_calendario

def obtener_herramientas(
    avisar_estado: Callable[[str], None] | None = None,
) -> list[Callable]:
    """Devuelve todas las herramientas disponibles para pasarlas a Gemini y Groq."""
    return [
        crear_herramienta_tiempo(avisar_estado),
        crear_herramienta_spotify(avisar_estado),
        crear_herramienta_gustos_spotify(avisar_estado),
        crear_herramienta_playlist_spotify(avisar_estado),
        crear_herramienta_reproducir_playlist(avisar_estado),
        crear_herramienta_control_spotify(avisar_estado),
        crear_herramienta_cola_spotify(avisar_estado),
        crear_herramienta_actual_spotify(avisar_estado),
        crear_herramienta_calendario(avisar_estado)
    ]