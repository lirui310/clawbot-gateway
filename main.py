"""
Clawbot Gateway — 微信 iLink Bot 扫码登录 + 消息推送 Demo
"""
import logging
import logging.handlers
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from sse_starlette.sse import EventSourceResponse

import ilink
import store

load_dotenv()

# ---------- 日志 ----------

DATA_DIR = Path(__file__).parent / "data"
DATA_DIR.mkdir(exist_ok=True)

_fmt = logging.Formatter(
    fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
_fh = logging.handlers.RotatingFileHandler(
    DATA_DIR / "app.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
)
_fh.setFormatter(_fmt)
_ch = logging.StreamHandler()
_ch.setFormatter(_fmt)
logging.basicConfig(level=logging.INFO, handlers=[_fh, _ch])
log = logging.getLogger("main")


# ---------- 生命周期 ----------

@asynccontextmanager
async def lifespan(app: FastAPI):
    await store.init_db()
    await ilink.restore_all()
    log.info("服务启动")
    yield
    ilink.stop_all()
    log.info("服务停止")


app = FastAPI(title="Clawbot Gateway", lifespan=lifespan)


# ---------- 路由 ----------

@app.post("/api/qrcode")
async def get_qrcode():
    """获取微信登录二维码"""
    try:
        data = await ilink.api_get("/ilink/bot/get_bot_qrcode", params={"bot_type": "3"})
    except httpx.HTTPError as e:
        raise HTTPException(502, f"iLink 请求失败: {e}")
    scan_url = data.get("qrcode_img_content", "")
    data["qrcode_img_content"] = ilink.make_qr_b64(scan_url)
    log.info("二维码已生成 qrcode=%s", data.get("qrcode", "")[:20])
    return data


@app.get("/api/qrcode/stream")
async def qrcode_stream(request: Request, qrcode: str):
    """SSE：轮询扫码状态，直到 confirmed / expired"""

    async def gen():
        while True:
            if await request.is_disconnected():
                break
            try:
                data = await ilink.api_get(
                    "/ilink/bot/get_qrcode_status", params={"qrcode": qrcode}
                )
            except Exception as e:
                yield {"event": "error", "data": str(e)}
                break

            status = data.get("status", "wait")

            if status == "confirmed":
                session_id = uuid.uuid4().hex
                await store.save_session(session_id, data.get("bot_token", ""), data.get("baseurl", ilink.BASE_URL))
                ilink.start_poll(session_id)
                log.info("扫码登录成功 session=%s", session_id[:12])
                yield {"event": "confirmed", "data": session_id}
                break
            elif status == "expired":
                yield {"event": "expired", "data": "二维码已过期"}
                break
            else:
                yield {"event": status, "data": status}
                import asyncio; await asyncio.sleep(1.5)

    return EventSourceResponse(gen())


@app.get("/api/session/{session_id}")
async def check_session(session_id: str):
    """检查 session 是否有效（页面刷新时调用）"""
    s = await store.get_session(session_id)
    if not s:
        raise HTTPException(404, "session 不存在")
    return {"id": s["id"], "ready": bool(s["from_user_id"])}


@app.get("/api/messages/{session_id}")
async def get_messages(session_id: str):
    """获取收件箱消息"""
    if not await store.get_session(session_id):
        raise HTTPException(404, "session 不存在")
    return await store.get_messages(session_id)


@app.post("/api/push")
async def push_message(body: dict):
    """推送消息到微信"""
    session_id = body.get("session_id", "")
    content    = body.get("content", "").strip()
    if not content:
        raise HTTPException(400, "content 不能为空")

    s = await store.get_session(session_id)
    if not s:
        raise HTTPException(404, "session 不存在，请重新扫码登录")
    if not s["from_user_id"] or not s["context_token"]:
        raise HTTPException(400, "请先让用户在微信发一条消息")

    try:
        result = await ilink.api_post(
            "/ilink/bot/sendmessage",
            {
                "msg": {
                    "from_user_id":  "",
                    "to_user_id":    s["from_user_id"],
                    "client_id":     f"clawbot-{uuid.uuid4().hex}",
                    "message_type":  2,
                    "message_state": 2,
                    "context_token": s["context_token"],
                    "item_list": [{"type": 1, "text_item": {"text": content}}],
                }
            },
            token=s["bot_token"],
            base=s["baseurl"],
        )
    except httpx.HTTPError as e:
        raise HTTPException(502, f"推送失败: {e}")

    log.info("[push] session=%s to=%s text=%r", session_id[:12], s["from_user_id"][:20], content[:80])
    return result


@app.post("/api/logout")
async def logout(body: dict):
    sid = body.get("session_id", "")
    ilink.stop_poll(sid)
    await store.delete_session(sid)
    log.info("退出登录 session=%s", sid[:12])
    return {"ok": True}


# ---------- 前端 ----------

@app.get("/", response_class=HTMLResponse)
async def index():
    return HTML


HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Clawbot Gateway</title>
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#f0f2f5;
       min-height:100vh;display:flex;align-items:center;justify-content:center}
  .card{background:#fff;border-radius:16px;padding:36px;width:460px;
        box-shadow:0 4px 24px rgba(0,0,0,.08)}
  h1{font-size:20px;color:#1a1a1a;margin-bottom:4px}
  .sub{font-size:13px;color:#888;margin-bottom:24px}
  .qr-box{border:2px dashed #e0e0e0;border-radius:12px;height:210px;
          display:flex;align-items:center;justify-content:center;
          flex-direction:column;gap:10px;margin-bottom:18px}
  .qr-box img{width:175px;height:175px;object-fit:contain}
  .qr-hint{font-size:13px;color:#bbb}
  .bar{font-size:13px;padding:8px 14px;border-radius:8px;margin-bottom:14px;
       display:none;align-items:center;gap:8px}
  .bar.wait  {background:#fff7e6;color:#d46b08;display:flex}
  .bar.scaned{background:#e6f4ff;color:#0958d9;display:flex}
  .bar.ok    {background:#f6ffed;color:#389e0d;display:flex}
  .bar.err   {background:#fff2f0;color:#cf1322;display:flex}
  .dot{width:8px;height:8px;border-radius:50%;background:currentColor;flex-shrink:0}
  button{width:100%;padding:11px;border-radius:8px;border:none;cursor:pointer;
         font-size:15px;font-weight:500;transition:opacity .15s}
  button:hover{opacity:.85} button:disabled{opacity:.4;cursor:not-allowed}
  #btn-get{background:#07c160;color:#fff}
  #panel{display:none;margin-top:6px}
  .sec{font-size:14px;font-weight:600;color:#333;margin:20px 0 8px}
  .msgs{border:1px solid #f0f0f0;border-radius:8px;max-height:130px;overflow-y:auto;
        padding:8px 12px;font-size:12px;margin-bottom:14px}
  .msg-item{padding:4px 0;border-bottom:1px solid #f7f7f7;color:#333}
  .msg-item:last-child{border:none}
  .msg-from{color:#aaa;font-size:11px;margin-bottom:1px}
  .no-msg{color:#bbb;font-size:12px}
  textarea{width:100%;border:1px solid #e0e0e0;border-radius:8px;padding:10px 12px;
           font-size:14px;resize:vertical;min-height:80px;outline:none;
           transition:border-color .15s;margin-bottom:12px}
  textarea:focus{border-color:#07c160}
  #btn-push{background:#1677ff;color:#fff}
  #btn-logout{background:#f5f5f5;color:#666;margin-top:10px}
  .log-box{margin-top:14px;max-height:120px;overflow-y:auto;border:1px solid #f0f0f0;
           border-radius:8px;padding:8px 12px;font-size:12px}
  .li{padding:3px 0;border-bottom:1px solid #f7f7f7;color:#555}
  .li:last-child{border:none} .li.ok{color:#389e0d} .li.err{color:#cf1322}
  .spinner{display:inline-block;width:14px;height:14px;border:2px solid #07c160;
           border-top-color:transparent;border-radius:50%;animation:spin .7s linear infinite}
  @keyframes spin{to{transform:rotate(360deg)}}
</style>
</head>
<body>
<div class="card">
  <h1>🤖 Clawbot Gateway</h1>
  <p class="sub">微信 Bot 扫码登录 + 消息推送 Demo</p>

  <div class="qr-box" id="qr-box">
    <span class="qr-hint">点击下方按钮获取二维码</span>
  </div>
  <div class="bar" id="bar"><span class="dot"></span><span id="bar-text"></span></div>
  <button id="btn-get" onclick="startLogin()">获取登录二维码</button>

  <div id="panel">
    <p class="sec">📥 收到的消息</p>
    <div class="msgs" id="msgs"><span class="no-msg">等待用户在微信发消息…</span></div>
    <p class="sec">📤 推送消息</p>
    <textarea id="msg-input" placeholder="输入要推送到微信的内容…"></textarea>
    <button id="btn-push" onclick="pushMsg()">发送到微信</button>
    <button id="btn-logout" onclick="doLogout()">退出登录</button>
    <div class="log-box" id="log-box"></div>
  </div>
</div>

<script>
let sid = null, sse = null, pollTimer = null;
const $ = id => document.getElementById(id);

function bar(cls, text) {
  const b = $('bar'); b.className = 'bar ' + cls; $('bar-text').textContent = text;
}
function addLog(text, type = '') {
  const d = document.createElement('div');
  d.className = 'li ' + type;
  d.textContent = new Date().toLocaleTimeString() + '  ' + text;
  $('log-box').prepend(d);
}
function esc(s) { return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }

function renderMsgs(msgs) {
  if (!msgs.length) { $('msgs').innerHTML = '<span class="no-msg">等待用户在微信发消息…</span>'; return; }
  $('msgs').innerHTML = [...msgs].reverse().map(m =>
    `<div class="msg-item"><div class="msg-from">${esc((m.from||'').split('@')[0])}</div>${esc(m.text)}</div>`
  ).join('');
}

function showPanel() {
  $('qr-box').style.display  = 'none';
  $('bar').style.display     = 'none';
  $('btn-get').style.display = 'none';
  $('panel').style.display   = 'block';
}

async function resumeSession(savedSid) {
  const r = await fetch('/api/session/' + savedSid);
  if (!r.ok) { localStorage.removeItem('clawbot_sid'); return; }
  sid = savedSid;
  showPanel();
  addLog('已恢复登录状态', 'ok');
  pollTimer = setInterval(fetchMsgs, 2000);
  fetchMsgs();
}

async function startLogin() {
  const btn = $('btn-get');
  btn.disabled = true; btn.innerHTML = '<span class="spinner"></span>';
  if (sse) { sse.close(); sse = null; }
  try {
    const r = await fetch('/api/qrcode', {method:'POST'});
    if (!r.ok) throw new Error(await r.text());
    const d = await r.json();
    $('qr-box').innerHTML = `<img src="${d.qrcode_img_content}" alt="WeChat QR"/>`;
    bar('wait', '等待扫码…');
    openSSE(d.qrcode);
  } catch(e) {
    bar('err', '获取失败: ' + e.message);
    btn.disabled = false; btn.textContent = '重新获取';
  }
}

function openSSE(qrcode) {
  sse = new EventSource('/api/qrcode/stream?qrcode=' + encodeURIComponent(qrcode));
  sse.addEventListener('scaned', () => bar('scaned', '已扫码，请在微信确认…'));
  sse.addEventListener('confirmed', e => {
    sid = e.data;
    localStorage.setItem('clawbot_sid', sid);
    showPanel();
    addLog('登录成功', 'ok');
    sse.close(); sse = null;
    pollTimer = setInterval(fetchMsgs, 2000);
  });
  sse.addEventListener('expired', () => { bar('err','二维码已过期'); resetBtn(); sse.close(); });
  sse.addEventListener('error',   e => { bar('err','错误: '+(e.data||'')); resetBtn(); sse.close(); });
  sse.onerror = () => { if(sse&&sse.readyState===EventSource.CLOSED){bar('err','连接断开');resetBtn();} };
}

function resetBtn() {
  const b=$('btn-get'); b.disabled=false; b.textContent='重新获取二维码';
}

async function fetchMsgs() {
  if (!sid) return;
  try { const r=await fetch('/api/messages/'+sid); if(r.ok) renderMsgs(await r.json()); } catch{}
}

async function pushMsg() {
  const content = $('msg-input').value.trim();
  if (!content || !sid) return;
  const btn = $('btn-push');
  btn.disabled=true; btn.textContent='发送中…';
  try {
    const r = await fetch('/api/push', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({session_id:sid, content}),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail||JSON.stringify(j));
    addLog('推送成功: ' + content, 'ok');
    $('msg-input').value = '';
  } catch(e) {
    addLog('推送失败: ' + e.message, 'err');
  } finally {
    btn.disabled=false; btn.textContent='发送到微信';
  }
}

async function doLogout() {
  clearInterval(pollTimer);
  if (sid) {
    await fetch('/api/logout', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({session_id:sid})});
    localStorage.removeItem('clawbot_sid');
  }
  sid=null;
  $('panel').style.display  = 'none';
  $('qr-box').style.display = 'block';
  $('qr-box').innerHTML     = '<span class="qr-hint">点击下方按钮获取二维码</span>';
  $('bar').className        = 'bar';
  $('bar').style.display    = '';
  resetBtn();
  $('btn-get').style.display = 'block';
  addLog('已退出登录');
}

(async () => {
  const saved = localStorage.getItem('clawbot_sid');
  if (saved) await resumeSession(saved);
})();
</script>
</body>
</html>"""


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=False)
