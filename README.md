<div align="center">

# 🤖 Personal AI Agent for Telegram

**A multimodal personal assistant with persistent memory, multi-provider AI failover, real-time weather lookups, and full Spotify control.**

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Google Gemini](https://img.shields.io/badge/Gemini-Primary%20AI-4285F4?style=flat-square&logo=googlegemini&logoColor=white)](https://ai.google.dev/)
[![Groq](https://img.shields.io/badge/Groq-Fallback%20%26%20Whisper-F55036?style=flat-square)](https://groq.com/)
[![Upstash Redis](https://img.shields.io/badge/Upstash-Redis-00E9A3?style=flat-square&logo=redis&logoColor=black)](https://upstash.com/)
[![Spotify API](https://img.shields.io/badge/Spotify-Web%20API-1DB954?style=flat-square&logo=spotify&logoColor=white)](https://developer.spotify.com/)
[![Render](https://img.shields.io/badge/Deploy-Render-46E3B7?style=flat-square&logo=render&logoColor=black)](https://render.com/)

</div>

---

## ✨ Key Features

- **🧠 Multi-AI Architecture with Automatic Failover**  
  Uses **Google Gemini** (`gemini-3.6-flash`, `gemini-3.8-flash`) as the primary engine with API key rotation and automatic cooldowns on `429`, `503`, and `504` errors. When free-tier quotas run out, it seamlessly falls back to **Groq** (`qwen/qwen3.8-27b`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`) with full *Function Calling* support and `<think>` block filtering.
- **🎙️ Multimodality with Voice Fallback**  
  Handles text, images, and voice notes natively. If Gemini hits its daily limit on an incoming voice message, the agent automatically transcribes the audio with **Whisper on Groq** (`whisper-large-v3-turbo` / `whisper-large-v3`) and runs the request with all tools enabled.
- **🎵 Full Spotify Integration (OAuth 2.0)**  
  Real-time playback control, top artists/genres analysis, queue management, and automated playlist creation in your library with transparent token refreshes.
- **🌤️ Dual-Provider Real-Time Weather**  
  Fetches current temperature, feels-like temp, wind speed, and precipitation via **Open-Meteo**, automatically pausing on `429` limits and falling back to **wttr.in**.
- **💾 Persistent Memory via Upstash Redis**  
  Retains conversation history, long-term personal memories, and Spotify OAuth tokens across server restarts.
- **⚡ Polished Telegram UX**  
  Live editable status indicators (`ProgresoTelegram`), per-chat `asyncio.Lock` concurrency control, continuous *"typing..."* feedback, and private access restricted via `MI_CHAT_ID`.

---

## 🏗️ Project Architecture

```text
.
├── main.py              # FastAPI server: Telegram webhook & Spotify OAuth endpoints
└── app/
    ├── config.py        # Environment variables, user profile, and model lists
    ├── handler.py       # Message router, media attachments, and instant slash commands
    ├── ai.py            # Gemini engine + Groq/Whisper fallback & quota cooldowns
    ├── tools.py         # Function Calling tool registry
    ├── spotify.py       # Spotify Web API client, OAuth refresh, and playback controls
    ├── memory.py        # Upstash Redis persistence for chat history and memories
    └── telegram.py      # Formatted messaging, file downloads, and live status updates
```

### Resilience Flow

1. **Instant commands** (`/pausa`, `/siguiente`, `/memoria`, etc.) execute immediately without spending AI quota.
2. **Natural language requests** are routed to Gemini with all tools active.
3. If Gemini returns a rate limit or timeout:
   - **Text:** fails over to Groq (`qwen3.8-27b` → `gpt-oss-120b` → `gpt-oss-20b`) with a trimmed context window to stay within TPM limits.
   - **Voice notes:** transcribes audio via `whisper-large-v3-turbo` on Groq and executes the intent using the fallback chat model + tools.

---

## 🛠️ AI Tools (*Function Calling*)

Available across both Gemini and Groq via natural language or voice notes:

| Tool | Description |
| :--- | :--- |
| `consultar_tiempo` | Fetches live weather data for any city (Open-Meteo + wttr.in fallback). |
| `reproducir_spotify` | Searches and plays a track on your active Spotify device. |
| `poner_playlist_spotify` | Starts playback of a full playlist by name, URL, or Spotify URI. |
| `consultar_gustos_spotify` | Reads your top artists, genres, top tracks, and recent listening history (`short`, `medium`, `long`). |
| `crear_playlist_spotify` | Creates a private playlist in your account and automatically populates it with matched tracks. |
| `controlar_spotify` | Pauses, resumes, skips to the next track, or goes back to the previous track. |
| `anadir_cola_spotify` | Searches a track and queues it without interrupting current playback. |
| `que_suena_spotify` | Displays the currently playing track, artist, album, progress, active device, and link. |

---

## ⚡ Instant Telegram Commands

Executed directly on the server without invoking any AI model:

| Command | Action |
| :--- | :--- |
| `/spotify` | Returns the OAuth link to connect or re-authorize your Spotify account. |
| `/pausa` | Pauses Spotify playback. |
| `/reanudar` | Resumes Spotify playback. |
| `/siguiente` | Skips to the next track. |
| `/anterior` | Goes back to the previous track. |
| `/recuerda <fact>` | Saves a permanent fact to your Redis memory. |
| `/memoria` | Lists all saved memories. |
| `/reset` | Clears conversation history while keeping your profile and memories intact. |
| `/mi_id` | Returns your Telegram `chat_id` for access restriction. |

---

## ⚙️ Environment Variables

Set these variables in **Render → Environment** (or in a local `.env` file):

| Variable | Description |
| :--- | :--- |
| `TELEGRAM_TOKEN` | Bot token generated via `@BotFather`. |
| `MI_CHAT_ID` | Your numeric Telegram chat ID to block unauthorized users. |
| `GEMINI_API_KEY` *(or keys in `config.py`)* | Google AI Studio API key(s) for Gemini models. |
| `GROQ_API_KEY` | Groq API key for fallback chat models and Whisper transcription. |
| `REDIS_URL` | Upstash Redis REST endpoint URL. |
| `REDIS_TOKEN` | Upstash Redis REST authentication token. |
| `SPOTIFY_CLIENT_ID` | Client ID from the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard). |
| `SPOTIFY_CLIENT_SECRET` | Client Secret from the Spotify Developer Dashboard. |
| `SPOTIFY_REDIRECT_URI` | Callback URL: `https://<your-app>.onrender.com/spotify/callback`. |

---

## 🚀 Quick Setup & Deployment

### 1. Run Locally

```bash
pip install -r requirements.txt
uvicorn main:app --reload
```

### 2. Deploy on Render

1. Connect this repository to a **Web Service** on Render with the start command:
   ```bash
   uvicorn main:app --host 0.0.0.0 --port $PORT
   ```
2. Add all environment variables listed above.
3. Register your Telegram webhook pointing to the deployed service:
   ```text
   [https://api.telegram.org/bot](https://api.telegram.org/bot)<TELEGRAM_TOKEN>/setWebhook?url=https://<your-app>[.onrender.com/webhook](https://.onrender.com/webhook)
   ```

### 3. Connect Spotify (One-Time Setup)

1. In **Spotify Developer Dashboard → Settings**, add `https://<your-app>.onrender.com/spotify/callback` under *Redirect URIs* and make sure your account email is listed in *User Management*.
2. Send `/spotify` to your Telegram bot, open the link, and approve the permissions.
3. Tokens are stored in Upstash Redis and refreshed automatically.

> **Note:** Spotify Web API playback control endpoints require a **Spotify Premium** account and at least one device with the Spotify app open.
