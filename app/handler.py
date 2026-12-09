import asyncio
import re
import traceback
from google.genai import types

from app.ai import construir_prompt_foto_aleman, generar_respuesta_ia
from app.config import GOOGLE_REDIRECT_URI, MAX_BYTES, MI_CHAT_ID, SPOTIFY_REDIRECT_URI
from app.google_calendar import revisar_salud_apis
from app.memory import guardar_estado, leer_estado
from app.spotify import controlar_reproduccion_spotify
from app.telegram import (
    ProgresoTelegram,
    descargar_archivo,
    enviar_telegram,
    extraer_adjunto,
    marcar_escribiendo,
)

locks_chat: dict[int, asyncio.Lock] = {}

COMANDOS_SPOTIFY = {
    "/pausa": "pausar",
    "/reanudar": "reanudar",
    "/siguiente": "siguiente",
    "/anterior": "anterior",
}


async def mantener_escribiendo(chat_id: int):
    """Renueva el estado 'escribiendo...' cada 4,5 s (Telegram lo apaga a los 5 s)."""
    while True:
        await marcar_escribiendo(chat_id)
        await asyncio.sleep(4.5)


async def procesar_y_responder(chat_id: int, message: dict):
    progreso = ProgresoTelegram(chat_id)
    tarea_typing: asyncio.Task | None = None
    try:
        if MI_CHAT_ID and str(chat_id) != MI_CHAT_ID:
            print(f"Mensaje ignorado de chat_id no autorizado: {chat_id}")
            return

        texto = (message.get("text") or message.get("caption") or "").strip()
        adjunto = extraer_adjunto(message)

        if not texto and not adjunto:
            await enviar_telegram(chat_id, "Solo entiendo texto, imágenes y audio.")
            return

        comando = texto.split(maxsplit=1)[0].split("@")[0].lower() if texto.startswith("/") else ""

        if comando == "/mi_id":
            await enviar_telegram(chat_id, f"Tu chat_id es: {chat_id}")
            return

        lock = locks_chat.setdefault(chat_id, asyncio.Lock())
        async with lock:
            if not adjunto and (
                texto.startswith("/recuerda ")
                or comando in ("/memoria", "/reset", "/spotify", "/calendar", "/estado", "/help", "/comandos")
                or comando in COMANDOS_SPOTIFY
            ):
                if comando in COMANDOS_SPOTIFY:
                    resultado = await asyncio.to_thread(
                        controlar_reproduccion_spotify, COMANDOS_SPOTIFY[comando]
                    )
                    await enviar_telegram(chat_id, resultado)
                    return

                if comando == "/spotify":
                    if not SPOTIFY_REDIRECT_URI:
                        await enviar_telegram(
                            chat_id,
                            "Falta configurar SPOTIFY_REDIRECT_URI en Render.",
                        )
                    else:
                        url_login = SPOTIFY_REDIRECT_URI.replace(
                            "/spotify/callback", "/spotify/login"
                        )
                        await enviar_telegram(
                            chat_id,
                            f"Pulsa aquí para vincular tu cuenta de Spotify:\n{url_login}",
                        )
                    return

                if comando == "/calendar":
                    if not GOOGLE_REDIRECT_URI:
                        await enviar_telegram(
                            chat_id,
                            "Falta configurar GOOGLE_REDIRECT_URI en Render.",
                        )
                    else:
                        url_login = GOOGLE_REDIRECT_URI.replace(
                            "/google/callback", "/google/login"
                        )
                        await enviar_telegram(
                            chat_id,
                            f"Pulsa aquí para vincular tu cuenta de Google Calendar:\n{url_login}",
                        )
                    return

                if comando == "/estado":
                    informe, _ = await asyncio.to_thread(revisar_salud_apis)
                    await enviar_telegram(chat_id, informe)
                    return

                if comando in ("/help", "/comandos"):
                    await enviar_telegram(
                        chat_id,
                        "Comandos directos disponibles:\n"
                        "• /pausa, /reanudar, /siguiente, /anterior — Control rápido de Spotify\n"
                        "• /spotify — Vincular o renovar permisos de Spotify\n"
                        "• /calendar — Vincular o renovar permisos de Google Calendar\n"
                        "• /estado — Revisar la salud y caducidad de todas las APIs\n"
                        "• /recuerda [dato] — Guardar un dato en memoria permanente\n"
                        "• /memoria — Ver tus recuerdos guardados\n"
                        "• /reset — Reiniciar el historial de la conversación actual\n"
                        "• /de (en pie de foto) — Extraer vocabulario alemán A1 de una imagen",
                    )
                    return

                estado = await leer_estado(chat_id)

                if texto.startswith("/recuerda "):
                    nuevo_dato = texto.replace("/recuerda ", "", 1).strip()
                    if nuevo_dato:
                        estado["recuerdos"].append(nuevo_dato)
                        await guardar_estado(chat_id, estado)
                        await enviar_telegram(chat_id, f"Guardado en mi memoria: {nuevo_dato}")
                    return

                if comando == "/memoria":
                    if not estado["recuerdos"]:
                        await enviar_telegram(chat_id, "No tienes recuerdos dinámicos guardados todavía.")
                    else:
                        lista = "\n".join(f"• {r}" for r in estado["recuerdos"])
                        await enviar_telegram(chat_id, f"Esto es lo que recuerdo:\n{lista}")
                    return

                if comando == "/reset":
                    estado["historial"] = []
                    await guardar_estado(chat_id, estado)
                    await enviar_telegram(
                        chat_id,
                        "Historial de conversación reiniciado (tu perfil y recuerdos siguen intactos).",
                    )
                    return

            tarea_typing = asyncio.create_task(mantener_escribiendo(chat_id))
            await progreso.actualizar("🧠 Leyendo tu memoria y contexto...")
            estado = await leer_estado(chat_id)

            contenido = texto
            texto_historial = texto
            es_modo_aleman_img = False

            if adjunto:
                archivo, mime, etiqueta = adjunto
                if (archivo.get("file_size") or 0) > MAX_BYTES:
                    await enviar_telegram(chat_id, "El archivo supera los 20 MB.")
                    return

                await progreso.actualizar(f"📥 Descargando {etiqueta}...")
                datos = await descargar_archivo(archivo["file_id"])
                if datos is None:
                    await enviar_telegram(chat_id, "No he podido descargar el archivo.")
                    return

                if etiqueta == "imagen":
                    texto_lower = texto.lower()
                    es_modo_aleman_img = texto_lower.startswith(("/de", "/aleman", "/alemán")) or any(
                        palabra in texto_lower for palabra in ("aleman", "alemán", "deutsch", "vocabulario")
                    )
                    if es_modo_aleman_img:
                        nota_extra = re.sub(
                            r"^/(?:de|aleman|alemán)\b", "", texto, flags=re.IGNORECASE
                        ).strip()
                        instruccion = construir_prompt_foto_aleman(nota_extra)
                        texto_historial = f"[Foto enviada para vocabulario alemán A1] {nota_extra}".strip()
                        await progreso.actualizar("🇩🇪 Extrayendo vocabulario alemán A1 de la imagen...")
                    else:
                        instruccion = texto or "Describe esta imagen y ayúdame con lo que aparezca."
                        texto_historial = f"[{etiqueta} enviada] {instruccion}"
                        await progreso.actualizar("👀 Analizando la imagen...")
                else:
                    nota_usuario = f" ({texto})" if texto else ""
                    instruccion = (
                        f"Escucha este audio{nota_usuario} y responde a lo que digo.\n"
                        "En la primera línea escribe exactamente [Transcripción: ...] con las palabras literales "
                        "que digo en el audio (en el idioma original y sin corregir errores), y a partir de la "
                        "siguiente línea escribe tu respuesta."
                    )
                    texto_historial = f"[{etiqueta} enviada]"
                    await progreso.actualizar("🎧 Escuchando y procesando el audio...")

                contenido = [types.Part.from_bytes(data=datos, mime_type=mime), instruccion]
            else:
                await progreso.actualizar("💭 Pensando respuesta...")

            loop = asyncio.get_running_loop()

            def avisar_desde_hilo(texto_estado: str):
                asyncio.run_coroutine_threadsafe(progreso.actualizar(texto_estado), loop)

            try:
                respuesta_ia = await asyncio.wait_for(
                    asyncio.to_thread(
                        generar_respuesta_ia,
                        contenido,
                        texto_historial,
                        estado,
                        avisar_desde_hilo,
                    ),
                    timeout=55.0,
                )
            except asyncio.TimeoutError:
                respuesta_ia = "La respuesta tardó demasiado en generarse; vuelve a enviarme el mensaje."

            if es_modo_aleman_img:
                vistas = estado.get("aleman_vistas", [])
                nuevas = re.findall(
                    r"•\s*\*\*((?:der|die|das)\s+[A-ZÄÖÜ][a-zäöüß]+)\*\*", respuesta_ia
                ) or re.findall(r"\b((?:der|die|das)\s+[A-ZÄÖÜ][a-zäöüß]+)", respuesta_ia)
                for palabra in nuevas:
                    if palabra not in vistas:
                        vistas.append(palabra)
                estado["aleman_vistas"] = vistas[-40:]

            await guardar_estado(chat_id, estado)
            await progreso.limpiar()
            await enviar_telegram(chat_id, respuesta_ia)

    except Exception as e:
        print(f"Error procesando mensaje:\n{traceback.format_exc()}")
        await progreso.limpiar()
        await enviar_telegram(
            chat_id,
            f"Ocurrió un fallo interno ({type(e).__name__}). Vuelve a intentarlo.",
        )
    finally:
        if tarea_typing:
            tarea_typing.cancel()
        await progreso.limpiar()