# main.py
import logging
import os

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("vk-callback")

CONFIRMATION_CODE = os.environ["VK_CONFIRMATION_CODE"]  # строка из настроек Callback API
SECRET = os.environ.get("VK_SECRET")                    # секретный ключ (необязательно)

app = FastAPI()


@app.post("/vk/callback")
async def vk_callback(request: Request):
    data = await request.json()

    if SECRET and data.get("secret") != SECRET:
        log.warning("Неверный secret: %s", data)
        return PlainTextResponse("forbidden", status_code=403)

    event_type = data.get("type")

    # VK при подключении сервера присылает confirmation и ждёт код обратно
    if event_type == "confirmation":
        return PlainTextResponse(CONFIRMATION_CODE)

    log.info("VK event: type=%s group_id=%s event_id=%s object=%s",
             event_type, data.get("group_id"), data.get("event_id"), data.get("object"))

    # На любое событие нужно ответить ровно "ok" и быстро (до ~5 сек),
    # иначе VK будет слать событие повторно
    return PlainTextResponse("ok")
