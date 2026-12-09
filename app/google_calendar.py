from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
import time
from urllib.parse import quote
from zoneinfo import ZoneInfo
import httpx
import os

import app.config as config
from app.config import (
    DIAS_SEMANA,
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    GROQ_API_KEY,
    MESES,
    REDIS_TOKEN,
    REDIS_URL,
    SPOTIFY_CLIENT_ID,
    SPOTIFY_CLIENT_SECRET,
    TELEGRAM_TOKEN,
)
import app.spotify as spotify_mod

CLAVE_REDIS_GOOGLE = "google_calendar_tokens"
ZONA_MADRID = ZoneInfo("Europe/Madrid")
UMBRAL_ALERTA_SEGUNDOS = 48 * 3600  # Avisa si quedan menos de 48 horas
cache_tokens_google: dict = {}


async def guardar_tokens_google(datos_token: dict):
    """Guarda access_token, refresh_token y caducidades en memoria y Upstash Redis."""
    global cache_tokens_google
    ahora = time.time()
    previo = _leer_tokens_sync()

    refresh_expires_in = datos_token.get("refresh_token_expires_in")
    if refresh_expires_in is not None:
        refresh_expires_at = ahora + int(refresh_expires_in)
    elif datos_token.get("refresh_token"):
        # Si Google entrega un nuevo refresh_token sin caducidad, la app está en Producción
        refresh_expires_at = None
    else:
        refresh_expires_at = previo.get("refresh_expires_at")

    tokens = {
        "access_token": datos_token["access_token"],
        "refresh_token": datos_token.get("refresh_token") or previo.get("refresh_token"),
        "expires_at": ahora + int(datos_token.get("expires_in", 3600)) - 60,
        "refresh_expires_at": refresh_expires_at,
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


def obtener_access_token_google(forzar_refresco: bool = False) -> str | None:
    """Devuelve un access_token válido de Google Calendar, renovándolo si caducó."""
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        return None

    tokens = _leer_tokens_sync()
    if not tokens.get("refresh_token"):
        return None

    if (
        not forzar_refresco
        and tokens.get("access_token")
        and tokens.get("expires_at", 0) > time.time()
    ):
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
        if "invalid_grant" in res.text:
            tokens["access_token"] = ""
            tokens["ultimo_error"] = "invalid_grant"
            _guardar_tokens_sync(tokens)
        return None

    nuevo = res.json()
    ahora = time.time()
    tokens["access_token"] = nuevo["access_token"]
    if nuevo.get("refresh_token"):
        tokens["refresh_token"] = nuevo["refresh_token"]
    if nuevo.get("refresh_token_expires_in") is not None:
        tokens["refresh_expires_at"] = ahora + int(nuevo["refresh_token_expires_in"])
    tokens["expires_at"] = ahora + int(nuevo.get("expires_in", 3600)) - 60
    tokens.pop("ultimo_error", None)
    _guardar_tokens_sync(tokens)
    return tokens["access_token"]


def _formatear_duracion(segundos: float) -> str:
    horas_totales = max(1, int(segundos // 3600))
    dias, horas = divmod(horas_totales, 24)
    if dias > 0:
        return f"{dias}d {horas}h"
    return f"{horas}h"


def verificar_salud_google_calendar() -> dict:
    """Comprueba la validez del refresh_token de Google Calendar y su fecha de caducidad."""
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        return {
            "servicio": "Google Calendar",
            "ok": False,
            "alerta": True,
            "detalle": "Faltan credenciales en Render.",
        }

    tokens = _leer_tokens_sync()
    if not tokens.get("refresh_token"):
        return {
            "servicio": "Google Calendar",
            "ok": False,
            "alerta": True,
            "detalle": "No vinculado — envía /calendar.",
        }

    token = obtener_access_token_google(forzar_refresco=True)
    tokens = _leer_tokens_sync()

    if not token:
        motivo = (
            "Refresh token caducado o revocado (invalid_grant)"
            if tokens.get("ultimo_error") == "invalid_grant"
            else "No se pudo renovar el token"
        )
        return {
            "servicio": "Google Calendar",
            "ok": False,
            "alerta": True,
            "detalle": f"{motivo} — envía /calendar.",
        }

    refresh_expires_at = tokens.get("refresh_expires_at")
    if refresh_expires_at:
        restante = refresh_expires_at - time.time()
        if restante <= 0:
            return {
                "servicio": "Google Calendar",
                "ok": False,
                "alerta": True,
                "detalle": "Refresh token caducado — envía /calendar.",
            }
        duracion = _formatear_duracion(restante)
        if restante < UMBRAL_ALERTA_SEGUNDOS:
            return {
                "servicio": "Google Calendar",
                "ok": True,
                "alerta": True,
                "detalle": f"Activo, pero caduca en {duracion} — envía /calendar pronto.",
            }
        return {
            "servicio": "Google Calendar",
            "ok": True,
            "alerta": False,
            "detalle": f"Activo (caduca en {duracion}).",
        }

    return {
        "servicio": "Google Calendar",
        "ok": True,
        "alerta": False,
        "detalle": "Activo (sesión permanente).",
    }


def _check_telegram() -> dict:
    if not TELEGRAM_TOKEN:
        return {"servicio": "Telegram", "ok": False, "alerta": True, "detalle": "Falta TELEGRAM_TOKEN."}
    try:
        res = httpx.get(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getMe", timeout=8.0)
        if res.status_code == 200 and res.json().get("ok"):
            usuario = res.json().get("result", {}).get("username", "bot")
            return {"servicio": "Telegram", "ok": True, "alerta": False, "detalle": f"Activo (@{usuario})."}
        return {"servicio": "Telegram", "ok": False, "alerta": True, "detalle": f"Error HTTP {res.status_code}."}
    except Exception as e:
        return {"servicio": "Telegram", "ok": False, "alerta": True, "detalle": f"Sin conexión ({type(e).__name__})."}


def _check_redis() -> dict:
    if not REDIS_URL or not REDIS_TOKEN:
        return {"servicio": "Upstash Redis", "ok": False, "alerta": True, "detalle": "Faltan REDIS_URL/REDIS_TOKEN."}
    try:
        res = httpx.post(
            REDIS_URL,
            headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
            json=["PING"],
            timeout=8.0,
        )
        if res.status_code == 200 and res.json().get("result") == "PONG":
            return {"servicio": "Upstash Redis", "ok": True, "alerta": False, "detalle": "Activo (PONG)."}
        return {"servicio": "Upstash Redis", "ok": False, "alerta": True, "detalle": f"Error HTTP {res.status_code}."}
    except Exception as e:
        return {"servicio": "Upstash Redis", "ok": False, "alerta": True, "detalle": f"Sin conexión ({type(e).__name__})."}


def _check_spotify() -> dict:
    if not SPOTIFY_CLIENT_ID or not SPOTIFY_CLIENT_SECRET:
        return {"servicio": "Spotify", "ok": False, "alerta": True, "detalle": "Faltan credenciales en Render."}
    try:
        fn_token = getattr(spotify_mod, "obtener_access_token_spotify", None)
        if callable(fn_token):
            token = fn_token()
            if token:
                return {"servicio": "Spotify", "ok": True, "alerta": False, "detalle": "Activo."}
            return {"servicio": "Spotify", "ok": False, "alerta": True, "detalle": "No vinculado o caducado — envía /spotify."}

        res_txt = spotify_mod.ver_reproduccion_actual_spotify().lower()
        if any(p in res_txt for p in ("no está vinculado", "vincular", "/spotify", "caducado", "error")):
            return {"servicio": "Spotify", "ok": False, "alerta": True, "detalle": "Requiere autorización — envía /spotify."}
        return {"servicio": "Spotify", "ok": True, "alerta": False, "detalle": "Activo."}
    except Exception as e:
        return {"servicio": "Spotify", "ok": False, "alerta": True, "detalle": f"Fallo al comprobar ({type(e).__name__})."}


def _check_gemini() -> dict:
    claves: list[str] = []
    posibles_nombres = (
        "API_KEYS",
        "GEMINI_API_KEY",
        "GEMINI_API_KEYS",
        "CLAVES_GEMINI",
        "GEMINI_KEYS",
        "GOOGLE_API_KEY",
    )
    for nombre in posibles_nombres:
        valor = getattr(config, nombre, None)
        if isinstance(valor, str) and valor.strip() and valor.strip() not in claves:
            claves.append(valor.strip())
        elif isinstance(valor, (list, tuple)):
            for item in valor:
                if isinstance(item, str) and item.strip() and item.strip() not in claves:
                    claves.append(item.strip())

    for env_var in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val_env = os.getenv(env_var, "").strip()
        if val_env and val_env not in claves:
            claves.append(val_env)

    if not claves:
        return {
            "servicio": "Google Gemini",
            "ok": False,
            "alerta": True,
            "detalle": "No hay clave de Gemini configurada en Render.",
        }

    validas = 0
    fallidas = []
    for idx, clave in enumerate(claves, start=1):
        try:
            res = httpx.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                params={"key": clave},
                timeout=8.0,
            )
            if res.status_code == 200:
                validas += 1
            else:
                fallidas.append(f"#{idx} (HTTP {res.status_code})")
        except Exception:
            fallidas.append(f"#{idx} (red)")

    if validas == len(claves):
        return {
            "servicio": "Google Gemini",
            "ok": True,
            "alerta": False,
            "detalle": f"Activo ({validas}/{len(claves)} clave(s) válida(s)).",
        }
    if validas > 0:
        return {
            "servicio": "Google Gemini",
            "ok": True,
            "alerta": True,
            "detalle": f"Parcial: {validas}/{len(claves)} válidas; fallan {', '.join(fallidas)}.",
        }
    return {
        "servicio": "Google Gemini",
        "ok": False,
        "alerta": True,
        "detalle": f"Sin claves válidas ({', '.join(fallidas)}).",
    }


def _check_groq() -> dict:
    if not GROQ_API_KEY:
        return {"servicio": "Groq (Respaldo/Whisper)", "ok": False, "alerta": True, "detalle": "Falta GROQ_API_KEY."}
    try:
        res = httpx.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
            timeout=8.0,
        )
        if res.status_code == 200:
            return {"servicio": "Groq (Respaldo/Whisper)", "ok": True, "alerta": False, "detalle": "Activo."}
        return {
            "servicio": "Groq (Respaldo/Whisper)",
            "ok": False,
            "alerta": True,
            "detalle": f"Clave inválida o error (HTTP {res.status_code}).",
        }
    except Exception as e:
        return {
            "servicio": "Groq (Respaldo/Whisper)",
            "ok": False,
            "alerta": True,
            "detalle": f"Sin conexión ({type(e).__name__}).",
        }


def revisar_salud_apis() -> tuple[str, list[str]]:
    """Revisa todas las APIs en paralelo. Devuelve (informe_completo, lista_alertas)."""
    comprobaciones = [
        _check_telegram,
        _check_redis,
        verificar_salud_google_calendar,
        _check_spotify,
        _check_gemini,
        _check_groq,
        _check_statsfm,
    ]
    with ThreadPoolExecutor(max_workers=len(comprobaciones)) as pool:
        resultados = list(pool.map(lambda fn: fn(), comprobaciones))

    lineas = ["🩺 **Estado de las APIs y servicios**\n"]
    alertas: list[str] = []

    for r in resultados:
        if not r["ok"]:
            icono = "❌"
        elif r["alerta"]:
            icono = "⚠️"
        else:
            icono = "✅"

        lineas.append(f"{icono} **{r['servicio']}:** {r['detalle']}")
        if r["alerta"]:
            alertas.append(f"**{r['servicio']}:** {r['detalle']}")

    return "\n".join(lineas), alertas

def _check_statsfm() -> dict:
    usuario = getattr(config, "STATSFM_USER", "").strip()
    if not usuario:
        return {"servicio": "stats.fm", "ok": False, "alerta": True, "detalle": "Falta STATSFM_USER en Render."}
    try:
        res = httpx.get(
            f"https://api.stats.fm/api/v1/users/{quote(usuario, safe='')}/top/tracks",
            params={"range": "lifetime"},
            headers={"User-Agent": "Mozilla/5.0 (compatible; TelegramPersonalBot/1.0)"},
            timeout=8.0,
        )
        if res.status_code == 200:
            return {"servicio": "stats.fm", "ok": True, "alerta": False, "detalle": f"Activo (@{usuario})."}
        if res.status_code == 403:
            return {"servicio": "stats.fm", "ok": False, "alerta": True, "detalle": "Estadísticas en privado (HTTP 403)."}
        return {"servicio": "stats.fm", "ok": False, "alerta": True, "detalle": f"Error HTTP {res.status_code}."}
    except Exception as e:
        return {"servicio": "stats.fm", "ok": False, "alerta": True, "detalle": f"Sin conexión ({type(e).__name__})."}

def _parsear_fecha(valor: str, fin_del_dia: bool = False) -> datetime | None:
    texto = (valor or "").strip()
    if not texto:
        return None
    try:
        if len(texto) == 10:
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