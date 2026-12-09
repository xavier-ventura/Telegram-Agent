import asyncio
from datetime import datetime
import hmac
import re
import time
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.ai import CLIENTES, claves_invalidas, enfriamiento_cuota, limpiar_pensamiento
from app.config import (
    CRON_SECRET,
    DIAS_SEMANA,
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    GOOGLE_REDIRECT_URI,
    GROQ_API_KEY,
    MESES,
    MI_CHAT_ID,
    MODELOS,
    MODELOS_GROQ,
    SPOTIFY_CLIENT_ID,
    SPOTIFY_CLIENT_SECRET,
    SPOTIFY_REDIRECT_URI,
)
from app.google_calendar import (
    guardar_tokens_google,
    obtener_eventos_calendario,
    revisar_salud_apis,
)
from app.handler import procesar_y_responder
from app.memory import guardar_estado, leer_estado
from app.spotify import guardar_tokens_spotify
from app.telegram import enviar_telegram
from app.tools import crear_herramienta_tiempo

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
            "show_dialog": "true",
            "scope": (
                "user-modify-playback-state user-read-playback-state "
                "user-read-currently-playing user-top-read user-read-recently-played "
                "playlist-read-private playlist-read-collaborative "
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


TEMAS_ALEMAN_A1 = [
    "cafetería y comida",
    "universidad y estudios",
    "transporte y ciudad",
    "casa y objetos cotidianos",
    "tiempo libre y música",
    "compras y precios",
    "tiempo atmosférico y ropa",
    "familia y amigos",
]

PILDORAS_RESPALDO_A1 = [
    (
        "der Bahnhof",
        "• **Palabra:** der Bahnhof (pl. die Bahnhöfe) — la estación de tren\n"
        "• **Ejemplo:** Der Bahnhof ist gleich links. (La estación de tren está justo a la izquierda.)\n"
        "• **Mini-reto:** ¿Cómo preguntarías en alemán «¿Dónde está la estación de tren?»?",
    ),
    (
        "die Rechnung",
        "• **Palabra:** die Rechnung (pl. die Rechnungen) — la cuenta / factura\n"
        "• **Ejemplo:** Die Rechnung, bitte! (¡La cuenta, por favor!)\n"
        "• **Mini-reto:** Estás en una cafetería y quieres pedir un café y la cuenta. ¿Qué dirías?",
    ),
    (
        "das Wochenende",
        "• **Palabra:** das Wochenende (pl. die Wochenenden) — el fin de semana\n"
        "• **Ejemplo:** Am Wochenende höre ich viel Musik. (El fin de semana escucho mucha música.)\n"
        "• **Mini-reto:** Completa la frase: «Am Wochenende gehe ich ___ Kino.» (ins / im)",
    ),
    (
        "der Termin",
        "• **Palabra:** der Termin (pl. die Termine) — la cita\n"
        "• **Ejemplo:** Ich habe heute um zehn Uhr einen Termin. (Hoy tengo una cita a las diez.)\n"
        "• **Mini-reto:** ¿Cómo dirías en alemán «Mañana no tengo ninguna cita»?",
    ),
    (
        "die Prüfung",
        "• **Palabra:** die Prüfung (pl. die Prüfungen) — el examen\n"
        "• **Ejemplo:** Die Prüfung ist nächste Woche. (El examen es la semana que viene.)\n"
        "• **Mini-reto:** Traduce al alemán: «Estudio para el examen» (lernen = estudiar).",
    ),
    (
        "das Gleis",
        "• **Palabra:** das Gleis (pl. die Gleise) — el andén / la vía\n"
        "• **Ejemplo:** Der Zug fährt auf Gleis vier ab. (El tren sale del andén cuatro.)\n"
        "• **Mini-reto:** ¿Qué significa «Auf welchem Gleis fährt der Zug?»?",
    ),
]


def generar_pildora_aleman_a1(palabras_vistas: list[str] | None = None) -> tuple[str, str]:
    """Genera una píldora diaria de alemán A1 con respaldo en Groq y banco local."""
    vistas = [p.strip() for p in (palabras_vistas or []) if p.strip()][-25:]
    dia_ano = datetime.now(ZoneInfo("Europe/Madrid")).timetuple().tm_yday
    tema_hoy = TEMAS_ALEMAN_A1[dia_ano % len(TEMAS_ALEMAN_A1)]

    bloque_evitar = (
        f"Evita repetir estas palabras ya vistas: {', '.join(vistas)}.\n" if vistas else ""
    )
    prompt = (
        "Genera una píldora diaria muy breve para aprender alemán nivel A1 (máximo 5 líneas).\n"
        f"Tema sugerido hoy: {tema_hoy}.\n"
        f"{bloque_evitar}"
        "Usa EXACTAMENTE estas 3 viñetas con **negritas** (no uses guiones bajos _ ni saludos):\n"
        "• **Palabra:** [artículo der/die/das + sustantivo en singular, pl. plural] — [traducción al español]\n"
        "• **Ejemplo:** [frase cotidiana corta en alemán A1] ([traducción al español])\n"
        "• **Mini-reto:** [pregunta muy sencilla o traducción corta para que el alumno responda en el chat]"
    )

    texto_generado = ""

    # 1. Intento con Gemini
    for modelo in MODELOS:
        for idx, cliente in enumerate(CLIENTES):
            if idx in claves_invalidas or enfriamiento_cuota.get((idx, modelo), 0) > time.monotonic():
                continue
            try:
                res = cliente.models.generate_content(model=modelo, contents=prompt)
                candidato = (res.text or "").strip()
                if candidato and "**Palabra:**" in candidato:
                    texto_generado = candidato
                    break
            except Exception as e:
                err = str(e)
                if "429" in err or "RESOURCE_EXHAUSTED" in err:
                    enfriamiento_cuota[(idx, modelo)] = time.monotonic() + (
                        3600 if "PerDay" in err else 65
                    )
                elif "504" in err or "DEADLINE_EXCEEDED" in err:
                    enfriamiento_cuota[(idx, modelo)] = time.monotonic() + 15
                print(f"Fallo píldora alemán con {modelo}: {e}")
        if texto_generado:
            break

    # 2. Respaldo con Groq si Gemini está sin cuota
    if not texto_generado and GROQ_API_KEY:
        for modelo_groq in MODELOS_GROQ:
            try:
                res = httpx.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {GROQ_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": modelo_groq,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.7,
                    },
                    timeout=12.0,
                )
                res.raise_for_status()
                candidato = limpiar_pensamiento(
                    res.json()["choices"][0]["message"].get("content") or ""
                )
                if candidato and "**Palabra:**" in candidato:
                    texto_generado = candidato
                    break
            except Exception as e:
                print(f"Fallo píldora alemán con Groq ({modelo_groq}): {e}")

    # 3. Respaldo local garantizado
    if not texto_generado:
        clave_respaldo, texto_respaldo = PILDORAS_RESPALDO_A1[dia_ano % len(PILDORAS_RESPALDO_A1)]
        return texto_respaldo, clave_respaldo

    match = re.search(r"\*\*Palabra:\*\*\s*([^\n—(-]+)", texto_generado)
    palabra_extraida = match.group(1).strip() if match else ""
    return texto_generado, palabra_extraida


async def enviar_resumen_matutino():
    if not MI_CHAT_ID:
        print("MI_CHAT_ID no configurado; se omite el resumen diario.")
        return

    chat_id = int(MI_CHAT_ID)
    ahora = datetime.now(ZoneInfo("Europe/Madrid"))
    hoy_iso = ahora.strftime("%Y-%m-%d")
    cabecera_fecha = (
        f"☀️ **Buenos días, Xavi** ({DIAS_SEMANA[ahora.weekday()]} "
        f"{ahora.day} de {MESES[ahora.month - 1]})"
    )

    consultar_tiempo = crear_herramienta_tiempo()
    estado_usuario = await leer_estado(chat_id)
    palabras_vistas = estado_usuario.get("aleman_vistas", [])

    tiempo_valencia, agenda_hoy, (informe_salud, hay_alertas), (pildora_de, palabra_nueva) = (
        await asyncio.gather(
            asyncio.to_thread(consultar_tiempo, "Valencia"),
            asyncio.to_thread(obtener_eventos_calendario, hoy_iso, hoy_iso, ""),
            asyncio.to_thread(revisar_salud_apis),
            asyncio.to_thread(generar_pildora_aleman_a1, palabras_vistas),
        )
    )

    lineas_tiempo = [
        l.strip() for l in tiempo_valencia.splitlines() if l.strip() and not l.startswith("Previsión")
    ]
    resumen_tiempo = "\n".join(lineas_tiempo[:2])

    bloques = [
        cabecera_fecha,
        f"🌤 **Tiempo en Valencia**\n{resumen_tiempo}",
        f"📅 **Agenda de hoy**\n{agenda_hoy}",
    ]

    if hay_alertas:
        alertas = [
            l for l in informe_salud.splitlines()[1:] if l.startswith(("❌", "⚠️"))
        ]
        if alertas:
            bloques.append("🚨 **Alertas del sistema**\n" + "\n".join(alertas))

    bloques.append(f"🇩🇪 **Píldora de alemán A1**\n{pildora_de}")

    mensaje_final = "\n\n".join(bloques)
    await enviar_telegram(chat_id, mensaje_final)

    if palabra_nueva and palabra_nueva not in palabras_vistas:
        palabras_vistas.append(palabra_nueva)
        estado_usuario["aleman_vistas"] = palabras_vistas[-40:]

    estado_usuario["historial"].append(
        {
            "role": "model",
            "text": f"[Resumen matutino — Píldora alemán A1]\n{pildora_de}",
        }
    )
    await guardar_estado(chat_id, estado_usuario)


@app.post("/cron/resumen-diario")
async def cron_resumen_diario(
    background_tasks: BackgroundTasks,
    x_cron_secret: str | None = Header(default=None),
):
    if not CRON_SECRET:
        raise HTTPException(status_code=500, detail="CRON_SECRET no configurado.")
    if not x_cron_secret or not hmac.compare_digest(x_cron_secret, CRON_SECRET):
        raise HTTPException(status_code=401, detail="No autorizado.")

    background_tasks.add_task(enviar_resumen_matutino)
    return {"ok": True, "status": "Resumen diario programado."}