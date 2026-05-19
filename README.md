# Clawbot Gateway

微信 iLink Bot 扫码登录 + 消息推送 Demo。

通过逆向分析 [@tencent-weixin/openclaw-weixin](https://www.npmjs.com/package/@tencent-weixin/openclaw-weixin) 源码，还原了微信官方开放的 **iLink Bot 协议**，用 Python 实现了完整的扫码登录和消息收发流程。

> 本项目仅供学习研究，请遵守微信《ClawBot功能使用条款》。

---

## 功能

- 微信扫码登录，获取 Bot 凭证
- 实时接收用户发来的消息（长轮询）
- 后台主动推送消息到微信（支持连续发送多条）
- Session 持久化，重启服务 / 刷新页面不丢登录状态

## 项目结构

```
clawbot-gateway/
├── main.py           # FastAPI 路由 + 前端页面
├── ilink.py          # iLink API 客户端 + 后台长轮询
├── store.py          # SQLite 持久化
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── data/             # 运行时自动创建
    ├── sessions.db   # 持久化 session
    └── app.log       # 滚动日志
```

---

## 快速开始

### Docker（推荐）

```bash
docker compose up -d
```

访问 `http://localhost:8000`，扫码登录即可。

日志和 session 数据持久化在 `./data/` 目录，容器重启不丢失。

### 本地运行

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

---

## 使用流程

1. 打开 `http://localhost:8000`
2. 点击「获取登录二维码」，用微信扫码
3. 扫码确认后，页面切换到消息面板
4. 微信用户先发一条消息，收件箱出现后即可连续推送

---

## iLink Bot 协议说明

微信于 2026 年通过 [OpenClaw](https://docs.openclaw.ai) 开放了合法的个人微信 Bot API，底层协议称为 **iLink**，服务端为 `ilinkai.weixin.qq.com`。

### 接口一览

| 接口 | 方法 | 功能 |
|------|------|------|
| `/ilink/bot/get_bot_qrcode` | GET | 获取登录二维码（`?bot_type=3`）|
| `/ilink/bot/get_qrcode_status` | GET | 轮询扫码状态（`?qrcode=xxx`）|
| `/ilink/bot/getupdates` | POST | 长轮询接收消息 |
| `/ilink/bot/sendmessage` | POST | 发送消息 |

### 鉴权请求头（登录后）

```http
Content-Type: application/json
AuthorizationType: ilink_bot_token
X-WECHAT-UIN: <base64(str(random_uint32))>
Authorization: Bearer <bot_token>
```

`X-WECHAT-UIN` 每次请求随机生成，起防重放作用。

### 发送消息

```json
{
  "msg": {
    "from_user_id":  "",
    "to_user_id":    "xxx@im.wechat",
    "client_id":     "clawbot-<uuid>",
    "message_type":  2,
    "message_state": 2,
    "context_token": "<来自用户最新一条消息>",
    "item_list": [
      { "type": 1, "text_item": { "text": "消息内容" } }
    ]
  }
}
```

---

## 踩坑记录

调试过程中遇到两个容易踩的坑，记录在此：

**1. `context_token` 被 bot 回显覆盖**

`getupdates` 在返回用户消息的同时，也会把 bot 自己发出的消息回显（`message_type=2`）。回显消息的 `from_user_id` 是 **bot 自身 ID**（`xxx@im.bot`），若不加区分地更新 session，后续推送的 `to_user_id` 就变成了 bot 自己，消息无法送达用户。

**解决**：只从 `message_type=1`（用户消息）更新 `from_user_id` 和 `context_token`。

**2. 缺少 `client_id` 导致第二条消息静默丢失**

官方 SDK 每条 `sendmessage` 请求都包含唯一的 `client_id`，服务端用它做消息去重。若不传此字段，同一 `context_token` 下的第二条请求会被服务端静默丢弃——API 返回 200，但消息不会送达微信。

**解决**：每次推送时生成唯一 `client_id`（格式：`clawbot-<uuid>`）。

---

## License

MIT
