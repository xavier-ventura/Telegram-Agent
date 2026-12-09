<div align="center">

# 🤖 Personal AI Agent for Telegram

**A multimodal personal assistant with persistent memory, multi-provider AI failover, 5-day weather forecasts, Google Calendar sync, and full Spotify + stats.fm music intelligence.**

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Google Gemini](https://img.shields.io/badge/Gemini-Primary%20AI-4285F4?style=flat-square&logo=googlegemini&logoColor=white)](https://ai.google.dev/)
[![Groq](https://img.shields.io/badge/Groq-Fallback%20%26%20Whisper-F55036?style=flat-square)](https://groq.com/)
[![Upstash Redis](https://img.shields.io/badge/Upstash-Redis-00E9A3?style=flat-square&logo=redis&logoColor=black)](https://upstash.com/)
[![Spotify API](https://img.shields.io/badge/Spotify-Web%20API-1DB954?style=flat-square&logo=spotify&logoColor=white)](https://developer.spotify.com/)
[![Google Calendar](https://img.shields.io/badge/Google%20Calendar-OAuth%202.0-4285F4?style=flat-square&logo=googlecalendar&logoColor=white)](https://developers.google.com/calendar)
[![stats.fm](https://img.shields.io/badge/stats.fm-Exact%20Streams-1ED760?style=flat-square)](https://stats.fm/)
[![Render](https://img.shields.io/badge/Deploy-Render-46E3B7?style=flat-square&logo=render&logoColor=black)](https://render.com/)

</div>

---

## ✨ Key Features

- **🧠 Multi-AI Architecture with Automatic Failover**  
  Uses **Google Gemini** (`gemini-3.6-flash`, `gemini-3.8-flash`) as the primary engine with API key rotation and automatic cooldowns on `429`, `503`, and `504` errors. When free-tier quotas run out, it seamlessly falls back to **Groq** (`qwen/qwen3.8-27b`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`) with full *Function Calling* support and `<think>` block filtering.
- **🎙️ Multimodality with Voice Fallback**  
  Handles text, images, and voice notes natively. If Gemini hits its daily limit on an incoming voice message, the agent automatically transcribes the audio with **Whisper on Groq** (`whisper-large-v3-turbo` / `whisper-large-v3`) and runs the request with all tools enabled.
- **🎵 Full Spotify Control & stats.fm Exact Analytics**  
  Combines **Spotify OAuth 2.0** (playback control, queue management, live track status, and automated playlist creation) with **stats.fm** to retrieve exact stream counts and listening duration across `today`, `weeks`, `months`, `year`, and `lifetime`.
- **📅 Google Calendar Integration & Expiration Tracking**  
  Reads events across primary and secondary calendars via **OAuth 2.0**, automatically refreshes short-lived access tokens, and tracks `refresh_token_expires_in` in Redis to warn you before credentials expire.
- **🌤️ Dual-Provider 5-Day Weather Forecast**  
  Fetches current weather and real 5-day forecasts (highs, lows, sky conditions, and precipitation probability) via **Open-Meteo**, automatically pausing on `429` limits and falling back to **wttr.in**.
- **🩺 API Health Monitoring & Automated Morning Briefing**  
  Includes an instant `/estado` diagnostic command and a secured `POST /cron/resumen-diario` endpoint that sends a daily 08:00 (`Europe/Madrid`) summary with today's weather, Google Calendar schedule, and proactive alerts if any API fails or is about to expire.
- **💾 Persistent Memory & Polished Telegram UX**  
  Retains conversation history, long-term personal memories, and OAuth tokens in **Upstash Redis**, paired with live editable status indicators (`ProgresoTelegram`), per-chat `asyncio.Lock` concurrency control, and private access restricted via `MI_CHAT_ID`.

---

## 🏗️ Project Architecture

```text
.
├── main.py                  # FastAPI server: Telegram webhook, Spotify & Google OAuth, and daily cron
└── app/
    ├── config.py            # Environment variables, user profile, and model lists
    ├── handler.py           # Message router, media attachments, and instant slash commands
    ├── ai.py                # Gemini engine + Groq/Whisper fallback & quota cooldowns
    ├── tools.py             # Function Calling tool registry
    ├── spotify.py           # Spotify Web API client, OAuth refresh, and playback controls
    ├── statsfm.py           # stats.fm client for exact stream counts and listening duration
    ├── google_calendar.py   # Google Calendar OAuth client, event reader, and API health checks
    ├── memory.py            # Upstash Redis persistence for chat history and memories
    └── telegram.py          # Formatted messaging, file downloads, and live status updates
```

### Resilience Flow

1. **Instant commands** (`/estado`, `/pausa`, `/siguiente`, `/memoria`, etc.) execute immediately without spending AI quota.
2. **Natural language requests** are routed to Gemini with all tools active.
3. If Gemini returns a rate limit or timeout:
   - **Text:** fails over to Groq (`qwen3.8-27b` → `gpt-oss-120b` → `gpt-oss-20b`) with a trimmed context window to stay within TPM limits.
   - **Voice notes:** transcribes audio via `whisper-large-v3-turbo` on Groq and executes the intent using the fallback chat model + tools.

---

## 🛠️ AI Tools (*Function Calling*)

Available across both Gemini and Groq via natural language or voice notes:

| Tool | Description |
| :--- | :--- |
| `consultar_tiempo` | Fetches live weather and a 5-day daily forecast for any city (Open-Meteo + wttr.in fallback). |
| `consultar_calendario` | Queries events, classes, birthdays, and schedules across primary and secondary Google Calendars. |
| `consultar_estadisticas_statsfm` | Fetches top artists and tracks from stats.fm with exact stream counts and listening hours/minutes (`today`, `weeks`, `months`, `year`, `lifetime`). |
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
| `/estado` | Checks health and expiration status across Telegram, Redis, Google Calendar, Spotify, Gemini, Groq, and stats.fm. |
| `/spotify` | Returns the OAuth link to connect or re-authorize your Spotify account. |
| `/calendar` | Returns the OAuth link to connect or re-authorize your Google Calendar account. |
| `/pausa` | Pauses Spotify playback. |
| `/reanudar` | Resumes Spotify playback. |
| `/siguiente` | Skips to the next track. |
| `/anterior` | Goes back to the previous track. |
| `/recuerda <fact>` | Saves a permanent fact to your Redis memory. |
| `/memoria` | Lists all saved memories. |
| `/reset` | Clears conversation history while keeping your profile and memories intact. |
| `/mi_id` | Returns your Telegram `chat_id` for access restriction. |
| `/help` · `/comandos` | Lists all available instant commands. |

---

## ⚙️ Environment Variables

Set these variables in **Render → Environment** (or in a local `.env` file):

| Variable | Description |
| :--- | :--- |
| `TELEGRAM_TOKEN` | Bot token generated via `@BotFather`. |
| `MI_CHAT_ID` | Your numeric Telegram chat ID to block unauthorized users. |
| `API_KEYS` | Comma-separated Google AI Studio API key(s) for Gemini models. |
| `GROQ_API_KEY` | Groq API key for fallback chat models and Whisper transcription. |
| `REDIS_URL` | Upstash Redis REST endpoint URL. |
| `REDIS_TOKEN` | Upstash Redis REST authentication token. |
| `SPOTIFY_CLIENT_ID` | Client ID from the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard). |
| `SPOTIFY_CLIENT_SECRET` | Client Secret from the Spotify Developer Dashboard. |
| `SPOTIFY_REDIRECT_URI` | Callback URL: `https://<your-app>.onrender.com/spotify/callback`. |
| `GOOGLE_CLIENT_ID` | OAuth 2.0 Client ID from [Google Cloud Console](https://console.cloud.google.com/). |
| `GOOGLE_CLIENT_SECRET` | OAuth 2.0 Client Secret from Google Cloud Console. |
| `GOOGLE_REDIRECT_URI` | Callback URL: `https://<your-app>.onrender.com/google/callback`. |
| `STATSFM_USER` | Your public stats.fm username or custom ID. |
| `CRON_SECRET` | Secret token required in the `X-Cron-Secret` header for `/cron/resumen-diario`. |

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

### 3. Connect External Services

1. **Spotify:** In **Spotify Developer Dashboard → Settings**, add `https://<your-app>.onrender.com/spotify/callback` under *Redirect URIs*, send `/spotify` to your bot, and approve permissions.
2. **Google Calendar:** In **Google Cloud Console**, enable the **Google Calendar API**, add `https://<your-app>.onrender.com/google/callback` as an authorized redirect URI, and publish your OAuth consent screen to **Production** (otherwise Google expires refresh tokens every 7 days). Send `/calendar` to your bot and approve read access.
3. **stats.fm:** Open **Settings → Privacy** in the stats.fm app and set your streams and top tracks/artists to public.

### 4. Automated Morning Briefing (`cron-job.org`)

1. **Instance Warm-Up (`07:58` daily):** `GET https://<your-app>.onrender.com/` to wake up the free Render instance.
2. **Daily Summary (`08:00` daily):** `POST https://<your-app>.onrender.com/cron/resumen-diario` with header `X-Cron-Secret: <CRON_SECRET>`.

> **Note:** Spotify Web API playback control endpoints require a **Spotify Premium** account and at least one active device with the Spotify app open.
