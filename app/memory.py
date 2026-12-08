import json
import httpx

from app.config import REDIS_TOKEN, REDIS_URL

memoria_ram: dict[int, dict] = {}


async def leer_estado(chat_id: int) -> dict:
    if REDIS_URL and REDIS_TOKEN:
        try:
            async with httpx.AsyncClient(timeout=15.0) as http:
                res = await http.post(
                    REDIS_URL,
                    headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
                    json=["GET", f"bot_estado:{chat_id}"],
                )
                res.raise_for_status()
                dato = res.json().get("result")
                if dato:
                    estado = json.loads(dato)
                    memoria_ram[chat_id] = estado
                    return estado
            return memoria_ram.setdefault(chat_id, {"recuerdos": [], "historial": []})
        except Exception as e:
            print(f"Aviso leyendo Redis (usando RAM): {type(e).__name__}: {e}")

    return memoria_ram.setdefault(chat_id, {"recuerdos": [], "historial": []})


async def guardar_estado(chat_id: int, estado: dict):
    estado["historial"] = estado["historial"][-20:]
    memoria_ram[chat_id] = estado
    if REDIS_URL and REDIS_TOKEN:
        try:
            async with httpx.AsyncClient(timeout=15.0) as http:
                res = await http.post(
                    REDIS_URL,
                    headers={"Authorization": f"Bearer {REDIS_TOKEN}"},
                    json=["SET", f"bot_estado:{chat_id}", json.dumps(estado, ensure_ascii=False)],
                )
                res.raise_for_status()
        except Exception as e:
            print(f"Aviso guardando en Redis: {type(e).__name__}: {e}")