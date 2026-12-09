from collections.abc import Callable
from datetime import datetime
import time
from urllib.parse import quote
import httpx

from app.config import DIAS_SEMANA, MESES
from app.google_calendar import obtener_eventos_calendario
from app.spotify import (
    anadir_cancion_cola_spotify,
    buscar_y_reproducir_cancion,
    controlar_reproduccion_spotify,
    crear_playlist_con_canciones,
    obtener_gustos_spotify,
    reproducir_playlist_spotify,
    ver_reproduccion_actual_spotify,
)

enfriamiento_open_meteo: float = 0.0

CODIGOS_WMO = {
    0: "Despejado",
    1: "Mayormente despejado",
    2: "Parcialmente nublado",
    3: "Nublado",
    45: "Niebla",
    48: "Niebla con escarcha",
    51: "Llovizna ligera",
    53: "Llovizna moderada",
    55: "Llovizna intensa",
    56: "Llovizna helada",
    57: "Llovizna helada intensa",
    61: "Lluvia ligera",
    63: "Lluvia moderada",
    65: "Lluvia fuerte",
    66: "Lluvia helada",
    67: "Lluvia helada fuerte",
    71: "Nieve ligera",
    73: "Nieve moderada",
    75: "Nieve intensa",
    77: "Granizo fino",
    80: "Chubascos ligeros",
    81: "Chubascos moderados",
    82: "Chubascos fuertes",
    85: "Chubascos de nieve",
    86: "Chubascos fuertes de nieve",
    95: "Tormenta",
    96: "Tormenta con granizo",
    99: "Tormenta fuerte con granizo",
}


def _formatear_fecha_corta(fecha_iso: str) -> str:
    try:
        dt = datetime.strptime(fecha_iso, "%Y-%m-%d")
        return f"{DIAS_SEMANA[dt.weekday()].capitalize()} {dt.day} {MESES[dt.month - 1][:3]}"
    except ValueError:
        return fecha_iso


def crear_herramienta_tiempo(
    avisar_estado: Callable[[str], None] | None = None,
) -> Callable[[str], str]:
    """Consulta tiempo actual y previsión real con Open-Meteo y respaldo en wttr.in."""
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

        resultados = geo_res.json().get("results")
        if not resultados:
            return None

        lugar = resultados[0]
        clima_res = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lugar["latitude"],
                "longitude": lugar["longitude"],
                "current": "temperature_2m,apparent_temperature,precipitation,wind_speed_10m,weather_code",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "forecast_days": 5,
                "timezone": "auto",
            },
            headers=headers,
            timeout=10.0,
        )
        if clima_res.status_code == 429:
            enfriamiento_open_meteo = time.monotonic() + 3600
            print("Open-Meteo forecast en límite 429; pausado 1 h.")
            return None

        datos = clima_res.json()
        clima = datos.get("current")
        if not clima:
            return None

        estado_actual = CODIGOS_WMO.get(clima.get("weather_code"), "Sin descripción")
        salida = [
            f"Ahora en {lugar['name']} ({lugar.get('country', '')}): "
            f"{clima.get('temperature_2m')} °C (sensación {clima.get('apparent_temperature')} °C), "
            f"{estado_actual}, precipitación {clima.get('precipitation')} mm, "
            f"viento {clima.get('wind_speed_10m')} km/h."
        ]

        diario = datos.get("daily") or {}
        fechas = diario.get("time") or []
        maximas = diario.get("temperature_2m_max") or []
        minimas = diario.get("temperature_2m_min") or []
        prob_lluvia = diario.get("precipitation_probability_max") or []
        codigos = diario.get("weather_code") or []

        if fechas:
            salida.append("\nPrevisión próximos días:")
            for i, fecha in enumerate(fechas):
                desc = CODIGOS_WMO.get(codigos[i] if i < len(codigos) else None, "Variable")
                t_max = maximas[i] if i < len(maximas) else "?"
                t_min = minimas[i] if i < len(minimas) else "?"
                lluvia = prob_lluvia[i] if i < len(prob_lluvia) and prob_lluvia[i] is not None else 0
                salida.append(
                    f"- {_formatear_fecha_corta(fecha)}: {desc}, "
                    f"máx {t_max} °C / mín {t_min} °C, lluvia {lluvia}%"
                )

        return "\n".join(salida)

    def consultar_wttr(nombre_limpio: str) -> str | None:
        res = httpx.get(
            f"https://wttr.in/{quote(nombre_limpio)}",
            params={"format": "j1", "lang": "es"},
            headers=headers,
            timeout=10.0,
        )
        if res.status_code != 200:
            return None

        datos = res.json()
        actual = (datos.get("current_condition") or [{}])[0]
        if not actual:
            return None

        desc_es = (actual.get("lang_es") or actual.get("weatherDesc") or [{}])[0].get("value", "")
        salida = [
            f"Ahora en {nombre_limpio}: {actual.get('temp_C')} °C "
            f"(sensación {actual.get('FeelsLikeC')} °C), {desc_es}, "
            f"precipitación {actual.get('precipMM')} mm, viento {actual.get('windspeedKmph')} km/h."
        ]

        dias = datos.get("weather") or []
        if dias:
            salida.append("\nPrevisión próximos días:")
            for dia in dias[:3]:
                horas = dia.get("hourly") or []
                franja = horas[4] if len(horas) > 4 else (horas[0] if horas else {})
                desc_dia = (franja.get("lang_es") or franja.get("weatherDesc") or [{}])[0].get(
                    "value", "Variable"
                )
                prob_lluvia = max((int(h.get("chanceofrain", 0)) for h in horas), default=0)
                salida.append(
                    f"- {_formatear_fecha_corta(dia.get('date', ''))}: {desc_dia}, "
                    f"máx {dia.get('maxtempC')} °C / mín {dia.get('mintempC')} °C, lluvia {prob_lluvia}%"
                )

        return "\n".join(salida)

    def consultar_tiempo(ciudad: str) -> str:
        """Consulta el tiempo actual y la previsión real de los próximos días (máximas, mínimas, estado y probabilidad de lluvia) en una ciudad.
        Pasa solo el nombre de la ciudad sin país (ejemplo: 'Valencia', 'Madrid')."""
        nombre_limpio = ciudad.split(",")[0].strip()
        if avisar_estado:
            avisar_estado(f"🌤 Consultando tiempo y previsión en {nombre_limpio}...")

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