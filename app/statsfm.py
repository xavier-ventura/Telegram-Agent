import time
from urllib.parse import quote
import httpx

from app.config import STATSFM_USER

BASE_URL_STATSFM = "https://api.stats.fm/api/v1"
HEADERS_STATSFM = {
    "User-Agent": "Mozilla/5.0 (compatible; TelegramPersonalBot/1.0)",
    "Accept": "application/json",
}


def _pedir_statsfm(ruta: str, params: dict | None = None) -> tuple[int, dict | None]:
    url = f"{BASE_URL_STATSFM}{ruta}"
    res = httpx.get(url, params=params, headers=HEADERS_STATSFM, timeout=12.0)
    if res.status_code != 200:
        print(f"Aviso stats.fm ({ruta}): HTTP {res.status_code} - {res.text[:200]}")
        return res.status_code, None
    return 200, res.json()


def _resolver_params_periodo(periodo: str) -> tuple[dict, str]:
    clave = (periodo or "semana").strip().lower()
    ahora_ms = int(time.time() * 1000)

    if clave in ("semana", "semanal", "7d", "7day", "7dias"):
        hace_7_dias_ms = ahora_ms - (7 * 24 * 3600 * 1000)
        return {"after": hace_7_dias_ms, "before": ahora_ms}, "últimos 7 días"
    if clave in ("mes", "mensual", "4weeks", "weeks", "1month"):
        return {"range": "weeks"}, "últimas 4 semanas"
    if clave in ("6meses", "6month", "months", "semestre"):
        return {"range": "months"}, "últimos 6 meses"
    return {"range": "lifetime"}, "histórico completo"


def _formatear_minutos(ms: int | float | None) -> str:
    if not ms:
        return ""
    minutos = int(ms // 60000)
    if minutos >= 60:
        horas, mins = divmod(minutos, 60)
        return f" ({horas} h {mins} min)"
    return f" ({minutos} min)"


def obtener_estadisticas_statsfm(periodo: str = "semana", limite: int = 8) -> str:
    """Obtiene artistas y canciones más escuchadas con reproducciones exactas y minutos desde stats.fm."""
    if not STATSFM_USER:
        return "Falta configurar STATSFM_USER en las variables de entorno de Render."

    usuario_cod = quote(STATSFM_USER.strip(), safe="")
    limite = max(1, min(int(limite), 15))
    params_rango, etiqueta = _resolver_params_periodo(periodo)

    status_art, datos_art = _pedir_statsfm(f"/users/{usuario_cod}/top/artists", params_rango)
    status_trk, datos_trk = _pedir_statsfm(f"/users/{usuario_cod}/top/tracks", params_rango)

    # Si el filtro exacto por milisegundos no devuelve resultados o falla, respalda con 'weeks'
    if "after" in params_rango and (
        status_trk != 200 or not (datos_trk or {}).get("items")
    ):
        params_rango = {"range": "weeks"}
        etiqueta = "últimas 4 semanas"
        status_art, datos_art = _pedir_statsfm(f"/users/{usuario_cod}/top/artists", params_rango)
        status_trk, datos_trk = _pedir_statsfm(f"/users/{usuario_cod}/top/tracks", params_rango)

    if status_art == 403 or status_trk == 403:
        return (
            f"El perfil '{STATSFM_USER}' en stats.fm tiene las estadísticas en privado (HTTP 403). "
            "Activa la visibilidad pública en Ajustes → Privacidad dentro de la app de stats.fm."
        )
    if status_art == 404 or status_trk == 404:
        return f"No se encontró el usuario '{STATSFM_USER}' en stats.fm. Revisa STATSFM_USER en Render."

    lineas = [f"Estadísticas exactas de stats.fm (@{STATSFM_USER} — {etiqueta}):\n"]

    items_art = ((datos_art or {}).get("items") or [])[:limite]
    if items_art:
        lineas.append(f"Artistas más escuchados ({etiqueta}):")
        for idx, item in enumerate(items_art, start=1):
            artista = item.get("artist") or {}
            nombre = artista.get("name", "Desconocido")
            reproducciones = item.get("streams") or item.get("count") or 0
            tiempo = _formatear_minutos(item.get("playedMs") or item.get("msPlayed"))
            lineas.append(f"{idx}. {nombre} — {reproducciones} reproducciones{tiempo}")
    else:
        lineas.append(f"No hay datos de artistas disponibles para {etiqueta}.")

    items_trk = ((datos_trk or {}).get("items") or [])[:limite]
    if items_trk:
        lineas.append(f"\nCanciones más escuchadas ({etiqueta}):")
        for idx, item in enumerate(items_trk, start=1):
            pista = item.get("track") or {}
            titulo = pista.get("name", "Sin título")
            artistas_pista = ", ".join(
                a.get("name", "") for a in (pista.get("artists") or []) if a.get("name")
            ) or "Desconocido"
            reproducciones = item.get("streams") or item.get("count") or 0
            tiempo = _formatear_minutos(item.get("playedMs") or item.get("msPlayed"))
            lineas.append(
                f"{idx}. {titulo} – {artistas_pista} — {reproducciones} reproducciones{tiempo}"
            )

    _, datos_rec = _pedir_statsfm(f"/users/{usuario_cod}/streams/recent")
    items_rec = ((datos_rec or {}).get("items") or [])[:5]
    if items_rec:
        lineas.append("\nÚltimas reproducciones registradas:")
        for item in items_rec:
            pista = item.get("track") or {}
            titulo = pista.get("name", "Sin título")
            artistas_pista = ", ".join(
                a.get("name", "") for a in (pista.get("artists") or []) if a.get("name")
            ) or "Desconocido"
            lineas.append(f"- {titulo} – {artistas_pista}")

    return "\n".join(lineas)