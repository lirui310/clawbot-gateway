"""iLink Bot API 客户端 + 后台长轮询管理"""
import asyncio
import base64
import io
import logging
import random
from typing import Optional

import httpx
import qrcode as _qrcode

import store

log = logging.getLogger("ilink")

BASE_URL = "https://ilinkai.weixin.qq.com"

# session_id -> asyncio.Task
_tasks: dict[str, asyncio.Task] = {}


# ---------- 工具 ----------

def make_qr_b64(url: str) -> str:
    img = _qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _headers(bot_token: str) -> dict:
    uin = base64.b64encode(str(random.randint(0, 2**32 - 1)).encode()).decode()
    return {
        "Content-Type":      "application/json",
        "AuthorizationType": "ilink_bot_token",
        "X-WECHAT-UIN":      uin,
        "Authorization":     f"Bearer {bot_token}",
    }


# ---------- HTTP ----------

async def api_get(path: str, params: Optional[dict] = None,
                  token: Optional[str] = None, base: str = BASE_URL) -> dict:
    url = base.rstrip("/") + path
    async with httpx.AsyncClient(timeout=40) as c:
        r = await c.get(url, params=params, headers=_headers(token) if token else {})
        if not r.is_success:
            log.warning("GET %s %s → %s", path, params, r.status_code)
        r.raise_for_status()
        return r.json()


async def api_post(path: str, payload: dict,
                   token: str, base: str = BASE_URL) -> dict:
    url = base.rstrip("/") + path
    async with httpx.AsyncClient(timeout=40) as c:
        r = await c.post(url, json=payload, headers=_headers(token))
        if not r.is_success:
            log.warning("POST %s → %s %s", path, r.status_code, r.text[:300])
        r.raise_for_status()
        return r.json()


# ---------- 长轮询 ----------

async def _poll_loop(session_id: str):
    session = await store.get_session(session_id)
    if not session:
        return

    token   = session["bot_token"]
    baseurl = session["baseurl"]
    buf     = ""
    log.info("[poll-start] session=%s", session_id[:12])

    while True:
        try:
            data = await api_post(
                "/ilink/bot/getupdates",
                {"get_updates_buf": buf, "base_info": {"channel_version": "1.0.2"}},
                token, base=baseurl,
            )
            buf = data.get("get_updates_buf") or buf

            raw_msgs = data.get("msgs") or []
            if raw_msgs:
                log.info("[getupdates] %d msg(s): %s",
                         len(raw_msgs),
                         [(m.get("message_type"), m.get("from_user_id","")[:16],
                           m.get("context_token","")[:16]) for m in raw_msgs])

            for msg in raw_msgs:
                msg_type = msg.get("message_type")
                from_uid = msg.get("from_user_id", "")
                ctx      = msg.get("context_token", "")

                if ctx:
                    if msg_type == 1:
                        await store.update_session(session_id, from_uid, ctx)
                        session["from_user_id"]  = from_uid
                        session["context_token"] = ctx
                        log.info("[ctx-update] type=1(user) from=%s ctx=%s", from_uid[:20], ctx[:20])
                    elif msg_type == 2:
                        await store.update_session(session_id, session["from_user_id"], ctx)
                        session["context_token"] = ctx
                        log.info("[ctx-update] type=2(bot-echo) ctx=%s", ctx[:20])
                else:
                    log.info("[getupdates-msg] type=%s from=%s NO-CTX", msg_type, from_uid[:20])

                if msg_type != 1:
                    continue

                items = msg.get("item_list") or []
                text  = next(
                    (i.get("text_item", {}).get("text", "")
                     for i in items if i.get("type") == 1),
                    "",
                )
                if text:
                    await store.add_message(session_id, from_uid, text)
                    log.info("[msg-in] session=%s from=%s text=%r",
                             session_id[:12], from_uid[:20], text[:80])

        except asyncio.CancelledError:
            log.info("[poll-stop] session=%s", session_id[:12])
            break
        except Exception as e:
            log.warning("[poll-err] session=%s error=%s", session_id[:12], e)
            await asyncio.sleep(3)


def start_poll(session_id: str):
    stop_poll(session_id)
    task = asyncio.create_task(_poll_loop(session_id))
    _tasks[session_id] = task
    log.debug("poll task created session=%s", session_id[:12])


def stop_poll(session_id: str):
    if task := _tasks.pop(session_id, None):
        task.cancel()


async def restore_all():
    """服务启动时恢复所有 session 的轮询任务"""
    sessions = await store.get_all_sessions()
    for s in sessions:
        start_poll(s["id"])
    if sessions:
        log.info("[restore] 恢复 %d 个 session", len(sessions))


def stop_all():
    for task in list(_tasks.values()):
        task.cancel()
    _tasks.clear()
