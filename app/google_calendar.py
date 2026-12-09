from datetime import datetime, timedelta
import json
import time
from urllib.parse import quote
from zoneinfo import ZoneInfo
import httpx


from app.config import (
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    REDIS_TOKEN,
    REDIS_URL,
)

from app.config import DIAS_SEMANA, MESES

CLAVE_REDIS_GOOGLE = "google_calendar_tokens"
ZONA_MADRID = ZoneInfo("Europe/Madrid")
cache_tokens_google: dict = {}


async def guardar_tokens_google(datos_token: dict):
    """Guarda access_token y refresh_token de Google en memoria y Upstash Redis."""
    global cache_tokens_google
    ahora = time.time()
    previo = _leer_tokens_sync()
    tokens = {
        "access_token": datos_token["access_token"],
        "refresh_token": datos_token.get("refresh_token") or previo.get("refresh_token"),
        "expires_at": ahora + int(datos_token.get("expires_in", 3600)) - 60,
    }
    cache_tokens_google = tokens

    if REDIS_URL and REDIS_TOKEN:
        async with httpx.AsyncClient(timeout=15.0) as http:
            res = await http.post(
                REDIS_URL,
                headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
                json=["SET", CLAVE_REDIS_GOOGLE, json.dumps(tokens)],
            )
            res.raise_for_status()


def _leer_tokens_sync() -> dict:
    global cache_tokens_google
    if cache_tokens_google.get("refresh_token"):
        return cache_tokens_google

    if REDIS_URL and REDIS_TOKEN:
        try:
            res = httpx.post(
                REDIS_URL,
                headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
                json=["GET", CLAVE_REDIS_GOOGLE],
                timeout=10.0,
            )
            dato = res.json().get("result")
            if dato:
                cache_tokens_google = json.loads(dato)
                return cache_tokens_google
        except Exception as e:
            print(f"Aviso leyendo tokens de Google Calendar en Redis: {e}")

    return cache_tokens_google


def _guardar_tokens_sync(tokens: dict):
    global cache_tokens_google
    cache_tokens_google = tokens
    if REDIS_URL and REDIS_TOKEN:
        try:
            httpx.post(
                REDIS_URL,
                headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
                json=["SET", CLAVE_REDIS_GOOGLE, json.dumps(tokens)],
                timeout=10.0,
            )
        except Exception as e:
            print(f"Aviso guardando tokens renovados de Google Calendar: {e}")


def obtener_access_token_google() -> str | None:
    """Devuelve un access_token válido de Google Calendar, renovándolo si caducó."""
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        return None

    tokens = _leer_tokens_sync()
    if not tokens.get("refresh_token"):
        return None

    if tokens.get("access_token") and tokens.get("expires_at", 0) > time.time():
        return tokens["access_token"]

    res = httpx.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "refresh_token": tokens["refresh_token"],
            "grant_type": "refresh_token",
        },
        timeout=10.0,
    )
    if res.status_code != 200:
        print(f"Error renovando token de Google Calendar ({res.status_code}): {res.text}")
        return None

    nuevo = res.json()
    tokens["access_token"] = nuevo["access_token"]
    if nuevo.get("refresh_token"):
        tokens["refresh_token"] = nuevo["refresh_token"]
    tokens["expires_at"] = time.time() + int(nuevo.get("expires_in", 3600)) - 60
    _guardar_tokens_sync(tokens)
    return tokens["access_token"]


def _parsear_fecha(valor: str, fin_del_dia: bool = False) -> datetime | None:
    texto = (valor or "").strip()
    if not texto:
        return None
    try:
        if len(texto) == 10:  # Formato YYYY-MM-DD
            dt = datetime.strptime(texto, "%Y-%m-%d").replace(tzinfo=ZONA_MADRID)
            if fin_del_dia:
                dt = dt.replace(hour=23, minute=59, second=59)
            return dt
        dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZONA_MADRID)
        return dt.astimezone(ZONA_MADRID)
    except ValueError:
        return None


def _formatear_evento(ev: dict, nombre_cal: str) -> tuple[str, str]:
    """Devuelve (clave_ordenacion, linea_legible) para un evento de Google Calendar."""
    titulo = ev.get("summary") or "(Sin título)"
    inicio = ev.get("start") or {}
    fin = ev.get("end") or {}
    lugar = f" | Lugar: {ev['location']}" if ev.get("location") else ""
    etiqueta_cal = f" [{nombre_cal}]" if nombre_cal else ""

    if "dateTime" in inicio:
        dt_ini = datetime.fromisoformat(inicio["dateTime"].replace("Z", "+00:00")).astimezone(ZONA_MADRID)
        dt_fin = datetime.fromisoformat(fin["dateTime"].replace("Z", "+00:00")).astimezone(ZONA_MADRID)
        horario = f"{dt_ini.strftime('%Y-%m-%d %H:%M')}-{dt_fin.strftime('%H:%M')}"
        clave = dt_ini.isoformat()
    else:
        fecha_dia = inicio.get("date", "")
        horario = f"{fecha_dia} (Todo el día)"
        clave = f"{fecha_dia}T00:00:00"

    return clave, f"- {horario} — {titulo}{etiqueta_cal}{lugar}"


def obtener_eventos_calendario(
    fecha_inicio: str = "",
    fecha_fin: str = "",
    busqueda: str = "",
) -> str:
    """Lee los eventos de Google Calendar entre fecha_inicio y fecha_fin (formato YYYY-MM-DD)."""
    token = obtener_access_token_google()
    if not token:
        return (
            "Google Calendar no está vinculado o la sesión caducó. "
            "El usuario debe enviar /calendar en Telegram y abrir el enlace de autorización."
        )

    ahora = datetime.now(ZONA_MADRID)
    dt_inicio = _parsear_fecha(fecha_inicio, fin_del_dia=False) or ahora.replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    dt_fin = _parsear_fecha(fecha_fin, fin_del_dia=True) or (
        dt_inicio + timedelta(days=7)
    ).replace(hour=23, minute=59, second=59)

    if dt_fin < dt_inicio:
        dt_fin = dt_inicio.replace(hour=23, minute=59, second=59)

    headers = {"Authorization": f"Bearer {token}"}

    # 1. Obtener calendarios activos del usuario (principal + secundarios seleccionados)
    calendarios = [{"id": "primary", "summary": ""}]
    res_cals = httpx.get(
        "https://www.googleapis.com/calendar/v3/users/me/calendarList",
        headers=headers,
        timeout=10.0,
    )
    if res_cals.status_code == 401:
        return (
            "La autorización de Google Calendar ha caducado. "
            "Envía /calendar en Telegram y vuelve a vincular tu cuenta."
        )
    if res_cals.status_code == 200:
        seleccionados = [
            {
                "id": c["id"],
                "summary": "" if c.get("primary") else c.get("summary", ""),
            }
            for c in res_cals.json().get("items", [])
            if c.get("selected", False) or c.get("primary", False)
        ]
        if seleccionados:
            calendarios = seleccionados[:8]

    # 2. Consultar eventos en el rango solicitado
    eventos_formateados: list[tuple[str, str]] = []
    params = {
        "timeMin": dt_inicio.isoformat(),
        "timeMax": dt_fin.isoformat(),
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": 25,
    }
    if busqueda.strip():
        params["q"] = busqueda.strip()

    for cal in calendarios:
        cal_id = quote(cal["id"], safe="")
        res_ev = httpx.get(
            f"https://www.googleapis.com/calendar/v3/calendars/{cal_id}/events",
            params=params,
            headers=headers,
            timeout=10.0,
        )
        if res_ev.status_code != 200:
            continue
        for ev in res_ev.json().get("items", []):
            if ev.get("status") == "cancelled":
                continue
            eventos_formateados.append(_formatear_evento(ev, cal["summary"]))

    rango_txt = f"{dt_inicio.strftime('%Y-%m-%d')} al {dt_fin.strftime('%Y-%m-%d')}"
    if not eventos_formateados:
        filtro = f" que coincidan con '{busqueda}'" if busqueda.strip() else ""
        return f"No tienes ningún evento en Google Calendar del {rango_txt}{filtro}."

    eventos_formateados.sort(key=lambda item: item[0])

    por_dia: dict[str, list[str]] = {}
    for clave, linea in eventos_formateados[:35]:
        fecha_iso = clave[:10]
        dt_dia = datetime.strptime(fecha_iso, "%Y-%m-%d")
        cabecera = f"{DIAS_SEMANA[dt_dia.weekday()].capitalize()} {dt_dia.day} de {MESES[dt_dia.month - 1]}"
        linea_limpia = linea.replace(f"- {fecha_iso} ", "- ", 1)
        por_dia.setdefault(cabecera, []).append(linea_limpia)

    bloques = [f"{dia}:\n" + "\n".join(evs) for dia, evs in por_dia.items()]
    return f"Eventos en Google Calendar ({rango_txt}):\n\n" + "\n\n".join(bloques)