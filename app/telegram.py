import html
import re
import httpx

from app.config import TELEGRAM_TOKEN


class ProgresoTelegram:
    """Envía un mensaje temporal de estado, lo actualiza por fases y lo elimina al acabar."""

    def __init__(self, chat_id: int):
        self.chat_id = chat_id
        self.message_id: int | None = None
        self.ultimo_texto: str = ""
        self.cerrado: bool = False

    async def actualizar(self, texto: str):
        if self.cerrado or not texto or texto == self.ultimo_texto:
            return
        self.ultimo_texto = texto
        try:
            async with httpx.AsyncClient(timeout=10.0) as http:
                if self.message_id is None:
                    res = await http.post(
                        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                        json={
                            "chat_id": self.chat_id,
                            "text": texto,
                            "disable_notification": True,
                        },
                    )
                    if res.status_code == 200:
                        self.message_id = res.json().get("result", {}).get("message_id")
                else:
                    await http.post(
                        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/editMessageText",
                        json={
                            "chat_id": self.chat_id,
                            "message_id": self.message_id,
                            "text": texto,
                        },
                    )
        except Exception as e:
            print(f"Aviso actualizando estado: {e}")

    async def limpiar(self):
        self.cerrado = True
        if self.message_id is None:
            return
        msg_id = self.message_id
        self.message_id = None
        try:
            async with httpx.AsyncClient(timeout=10.0) as http:
                await http.post(
                    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/deleteMessage",
                    json={"chat_id": self.chat_id, "message_id": msg_id},
                )
        except Exception as e:
            print(f"Aviso borrando mensaje de estado: {e}")


def markdown_a_html_telegram(texto: str) -> str:
    bloques_codigo: list[str] = []
    codigos_inline: list[str] = []

    def guardar_bloque(match: re.Match) -> str:
        codigo = html.escape(match.group(1).strip("\n"), quote=False)
        bloques_codigo.append(f"<pre><code>{codigo}</code></pre>")
        return f"\x00BLOQUE{len(bloques_codigo) - 1}\x00"

    def guardar_inline(match: re.Match) -> str:
        codigo = html.escape(match.group(1), quote=False)
        codigos_inline.append(f"<code>{codigo}</code>")
        return f"\x00INLINE{len(codigos_inline) - 1}\x00"

    texto = re.sub(r"```(?:\w+)?\n?(.*?)```", guardar_bloque, texto, flags=re.DOTALL)
    texto = re.sub(r"`([^`\n]+)`", guardar_inline, texto)
    texto = html.escape(texto, quote=False)

    texto = re.sub(r"^#{1,6}\s+(.+)$", r"<b>\1</b>", texto, flags=re.MULTILINE)
    texto = re.sub(r"^[\*\-]\s+", "• ", texto, flags=re.MULTILINE)
    texto = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", texto, flags=re.DOTALL)
    texto = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<i>\1</i>", texto)
    texto = re.sub(r"~~(.+?)~~", r"<s>\1</s>", texto)
    texto = re.sub(r"(?<!~)~(?!~|\s)(.+?)(?<!\s|~)~(?!~)", r"<s>\1</s>", texto)
    texto = re.sub(r"\[([^\]]+)\]\((https?://[^\)]+)\)", r'<a href="\2">\1</a>', texto)

    for idx, bloque in enumerate(bloques_codigo):
        texto = texto.replace(f"\x00BLOQUE{idx}\x00", bloque)
    for idx, inline in enumerate(codigos_inline):
        texto = texto.replace(f"\x00INLINE{idx}\x00", inline)

    return texto


def dividir_texto(texto: str, limite: int = 3500) -> list[str]:
    if len(texto) <= limite:
        return [texto]
    fragmentos = []
    while texto:
        if len(texto) <= limite:
            fragmentos.append(texto)
            break
        corte = texto.rfind("\n", 0, limite)
        if corte == -1:
            corte = limite
        fragmentos.append(texto[:corte])
        texto = texto[corte:].lstrip("\n")
    return fragmentos


async def enviar_telegram(chat_id: int, texto: str):
    if not texto:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    async with httpx.AsyncClient(timeout=30.0) as http:
        for fragmento in dividir_texto(texto):
            html_formateado = markdown_a_html_telegram(fragmento)
            res = await http.post(
                url,
                json={
                    "chat_id": chat_id,
                    "text": html_formateado,
                    "parse_mode": "HTML",
                },
            )
            if res.status_code != 200:
                print(f"Aviso HTML Telegram ({res.status_code}), reenviando plano: {res.text}")
                await http.post(url, json={"chat_id": chat_id, "text": fragmento})


async def marcar_escribiendo(chat_id: int):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendChatAction"
    try:
        async with httpx.AsyncClient(timeout=10.0) as http:
            await http.post(url, json={"chat_id": chat_id, "action": "typing"})
    except Exception:
        pass


async def descargar_archivo(file_id: str) -> bytes | None:
    async with httpx.AsyncClient(timeout=60.0) as http:
        res = await http.get(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getFile",
            params={"file_id": file_id},
        )
        ruta = res.json().get("result", {}).get("file_path")
        if not ruta:
            print(f"getFile falló ({res.status_code}): {res.text}")
            return None
        archivo = await http.get(f"https://api.telegram.org/file/bot{TELEGRAM_TOKEN}/{ruta}")
        if archivo.status_code != 200:
            print(f"Descarga falló ({archivo.status_code})")
            return None
        return archivo.content


def extraer_adjunto(message: dict) -> tuple[dict, str, str] | None:
    if message.get("photo"):
        return message["photo"][-1], "image/jpeg", "imagen"
    if message.get("voice"):
        voz = message["voice"]
        return voz, voz.get("mime_type") or "audio/ogg", "nota de voz"
    if message.get("audio"):
        audio = message["audio"]
        return audio, audio.get("mime_type") or "audio/mpeg", "audio"
    doc = message.get("document") or {}
    if doc.get("mime_type") in ("image/jpeg", "image/png", "image/webp"):
        return doc, doc["mime_type"], "imagen"
    return None