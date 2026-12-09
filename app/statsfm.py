from datetime import datetime
import re
from urllib.parse import quote
from zoneinfo import ZoneInfo
import httpx

from app.config import STATSFM_USER

BASE_URL_STATSFM = "https://api.stats.fm/api/v1"
ZONA_MADRID = ZoneInfo("Europe/Madrid")
HEADERS_STATSFM = {
    "User-Agent": "Mozilla/5.0 (compatible; TelegramPersonalBot/1.0)",
    "Accept": "application/json",
}


def _pedir_statsfm(ruta: str, params: dict | None = None) -> tuple[int, dict | None, str]:
    url = f"{BASE_URL_STATSFM}{ruta}"
    res = httpx.get(url, params=params, headers=HEADERS_STATSFM, timeout=12.0)
    if res.status_code != 200:
        detalle = res.text[:200]
        print(f"Error stats.fm ({ruta}): HTTP {res.status_code} - {detalle}")
        return res.status_code, None, detalle
    return 200, res.json(), ""


def _resolver_params_periodo(periodo: str) -> tuple[dict, str]:
    clave = re.sub(r"[\s_-]+", "", (periodo or "weeks").strip().lower())
    if clave in ("hoy", "today", "dia", "24h"):
        return {"range": "today"}, "hoy"
    if clave in ("semana", "semanal", "7d", "7day", "7dias", "week", "weeks", "mes", "mensual", "4weeks", "1month"):
        return {"range": "weeks"}, "últimas 4 semanas"
    if clave in ("6meses", "6month", "6months", "last6months", "months", "semestre"):
        return {"range": "months"}, "últimos 6 meses"
    if clave in ("ano", "año", "year", "anual", "12months", "12month", "esteano", "esteaño"):
        ahora = datetime.now(ZONA_MADRID)
        inicio_ano_ms = int(datetime(ahora.year, 1, 1, tzinfo=ZONA_MADRID).timestamp() * 1000)
        return {"after": inicio_ano_ms}, f"año {ahora.year} (desde el 1 de enero)"
    return {"range": "lifetime"}, "histórico completo"


def _formatear_minutos(ms: int | float | None) -> str:
    if not ms:
        return ""
    minutos = int(ms // 60000)
    if minutos >= 60:
        horas, mins = divmod(minutos, 60)
        return f" ({horas} h {mins} min)"
    return f" ({minutos} min)"


def obtener_estadisticas_statsfm(periodo: str = "weeks", limite: int = 8) -> str:
    """Obtiene artistas y canciones más escuchadas con reproducciones exactas y minutos desde stats.fm."""
    if not STATSFM_USER:
        return "ERROR_TOOL: Falta configurar STATSFM_USER en las variables de entorno de Render."

    usuario_cod = quote(STATSFM_USER.strip(), safe="")
    limite = max(1, min(int(limite), 15))
    params_rango, etiqueta = _resolver_params_periodo(periodo)

    status_art, datos_art, err_art = _pedir_statsfm(f"/users/{usuario_cod}/top/artists", params_rango)
    status_trk, datos_trk, err_trk = _pedir_statsfm(f"/users/{usuario_cod}/top/tracks", params_rango)

    # Si el filtro por fecha de inicio de año no está permitido en público, respalda con 'lifetime'
    if "after" in params_rango and (
        status_art != 200
        or status_trk != 200
        or (not (datos_art or {}).get("items") and not (datos_trk or {}).get("items"))
    ):
        params_rango = {"range": "lifetime"}
        etiqueta = "histórico completo (la API pública de stats.fm no soporta filtro anual nativo)"
        status_art, datos_art, err_art = _pedir_statsfm(f"/users/{usuario_cod}/top/artists", params_rango)
        status_trk, datos_trk, err_trk = _pedir_statsfm(f"/users/{usuario_cod}/top/tracks", params_rango)

    if status_art == 403 or status_trk == 403:
        return (
            f"ERROR_TOOL: El perfil '{STATSFM_USER}' en stats.fm tiene las estadísticas en privado (HTTP 403). "
            "Activa la visibilidad pública en Ajustes → Privacidad dentro de la app de stats.fm."
        )
    if status_art == 404 or status_trk == 404:
        return f"ERROR_TOOL: No se encontró el usuario '{STATSFM_USER}' en stats.fm (HTTP 404)."
    if status_art != 200 and status_trk != 200:
        return (
            f"ERROR_TOOL: stats.fm respondió con HTTP {status_art}/{status_trk} ({err_art or err_trk}). "
            "No inventes estadísticas."
        )
    lineas = [
        f"DATOS REALES DE STATSFM (@{STATSFM_USER} — {etiqueta}). "
        f"Nota: los totales por artista incluyen toda su discografía, mientras que el listado de canciones muestra únicamente el Top {limite} global (por eso su suma es menor que el total del artista; no es un error). "
        "Reproduce únicamente estas cifras y títulos sin añadir advertencias ni modificar nada:\n"
    ]

    items_art = sorted(
        (datos_art or {}).get("items") or [],
        key=lambda x: x.get("streams") or x.get("count") or 0,
        reverse=True,
    )[:limite]
    if items_art:
        lineas.append(f"Artistas más escuchados ({etiqueta}):")
        for idx, item in enumerate(items_art, start=1):
            artista = item.get("artist") or {}
            nombre = artista.get("name", "Desconocido")
            reproducciones = item.get("streams") or item.get("count") or 0
            tiempo = _formatear_minutos(item.get("playedMs") or item.get("msPlayed"))
            lineas.append(f"{idx}. {nombre} — {reproducciones} reproducciones{tiempo}")

    items_trk = sorted(
        (datos_trk or {}).get("items") or [],
        key=lambda x: x.get("streams") or x.get("count") or 0,
        reverse=True,
    )[:limite]
    if items_trk:
        lineas.append(f"\nCanciones más escuchadas ({etiqueta}):")
        for idx, trk_item in enumerate(items_trk, start=1):
            pista = trk_item.get("track") or {}
            titulo = pista.get("name", "Sin título")
            artistas_pista = ", ".join(
                a.get("name", "") for a in (pista.get("artists") or []) if a.get("name")
            ) or "Desconocido"
            reproducciones = trk_item.get("streams") or trk_item.get("count") or 0
            tiempo = _formatear_minutos(trk_item.get("playedMs") or trk_item.get("msPlayed"))
            lineas.append(
                f"{idx}. {titulo} – {artistas_pista} — {reproducciones} reproducciones{tiempo}"
            )

    if not items_art and not items_trk:
        return (
            f"ERROR_TOOL: stats.fm devolvió 0 elementos para '{etiqueta}'. "
            "Comprueba en Ajustes → Privacidad de stats.fm que 'Top tracks' y 'Top artists' estén públicos."
        )

    return "\n".join(lineas)