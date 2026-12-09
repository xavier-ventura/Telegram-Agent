import os
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")

_raw_chat_id = os.getenv("MI_CHAT_ID", "")
MI_CHAT_ID = _raw_chat_id.strip().strip('"').strip("'") or None

REDIS_URL = os.getenv("UPSTASH_REDIS_REST_URL")
REDIS_TOKEN = os.getenv("UPSTASH_REDIS_REST_TOKEN")

PERFIL_USUARIO = os.getenv(
    "PERFIL_USUARIO",
    "Usuario general. Responde de forma útil y directa en español.",
)

_raw_gemini_keys = os.getenv("API_KEYS") or os.getenv("GEMINI_API_KEY") or ""
API_KEYS = [k.strip() for k in _raw_gemini_keys.split(",") if k.strip()]

if not API_KEYS:
    raise RuntimeError("Falta configurar GEMINI_API_KEY en las variables de entorno.")

GROQ_API_KEY = (os.getenv("GROQ_API_KEY") or "").strip() or None

MODELOS = [
    "gemini-4-neon",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-2.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
]
MODELOS_GROQ = [
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
]

MAX_BYTES = 20 * 1024 * 1024

DIAS_SEMANA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
MESES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)

SPOTIFY_CLIENT_ID = (os.getenv("SPOTIFY_CLIENT_ID") or "").strip() or None
SPOTIFY_CLIENT_SECRET = (os.getenv("SPOTIFY_CLIENT_SECRET") or "").strip() or None
SPOTIFY_REDIRECT_URI = (os.getenv("SPOTIFY_REDIRECT_URI") or "").strip() or None

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "")

CRON_SECRET = os.getenv("CRON_SECRET", "")

STATSFM_USER = os.getenv("STATSFM_USER", "")