import logging
from contextlib import asynccontextmanager
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field
from src.config import settings
from src.database import init_db, mark_message_if_new
from src.policy_engine import _detect_language_fallback, handle_customer_message
from src.security import verify_meta_signature as _verify_meta_signature
from src.review import router as review_router
from src.whatsapp_client import send_whatsapp_text

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Demo Store KSA WhatsApp Support Agent", lifespan=lifespan)
app.include_router(review_router)


def verify_meta_signature(raw_body: bytes, signature_header: str | None) -> bool:
    return _verify_meta_signature(
        raw_body,
        signature_header.strip() if signature_header else None,
        settings.META_APP_SECRET,
    )


def process_incoming_message(from_phone: str, body_text: str, msg_id: str) -> None:
    """Background worker wrapped in fail-closed try/except."""
    logger.info("Processing message %s from user", msg_id)
    try:
        decision = handle_customer_message(from_phone, body_text, persist=True)
        logger.info(
            "Decision for %s -> action=%s | rules=%s | escalation=%s | esc_id=%s | model=%s",
            msg_id,
            decision.action,
            decision.rule_ids,
            decision.escalation_code,
            decision.escalation_id,
            decision.model_used,
        )
        send_whatsapp_text(from_phone, decision.reply_text)
        logger.info("Agent reply sent for %s", msg_id)
    except Exception as exc:
        logger.exception("Unhandled error while processing %s: %s", msg_id, exc)
        lang = _detect_language_fallback(body_text)
        fallback_msg = (
            "نعتذر عن حدوث خلل تقني مؤقت أثناء معالجة طلبك. "
            "تم تحويل رسالتك إلى فريق الدعم البشري للمتابعة معك في أقرب وقت."
            if lang == "ar"
            else "We apologize for a temporary technical issue while processing your request. "
            "Your message has been escalated to our human support team, who will follow up shortly."
        )
        try:
            send_whatsapp_text(from_phone, fallback_msg)
        except Exception as send_exc:
            logger.exception("Failed to send SYSTEM_FAILURE fallback for %s: %s", msg_id, send_exc)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "demo-store-ksa-whatsapp-agent",
        "llm_model": settings.LLM_MODEL,
    }


@app.get("/webhook")
def verify_webhook(
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
):
    if hub_mode == "subscribe" and hub_verify_token == settings.META_VERIFY_TOKEN:
        logger.info("Meta webhook verified successfully.")
        return PlainTextResponse(content=hub_challenge or "", status_code=200)
    logger.warning("Webhook verification failed.")
    raise HTTPException(status_code=403, detail="Verification failed")


@app.post("/webhook")
async def receive_webhook(request: Request, background_tasks: BackgroundTasks):
    raw_body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256")
    if not verify_meta_signature(raw_body, signature):
        logger.warning("Rejected webhook request with invalid signature.")
        raise HTTPException(status_code=403, detail="Invalid signature")

    payload = await request.json()
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})

            for st in value.get("statuses", []):
                logger.warning(
                    "META DELIVERY STATUS -> status=%s | recipient=%s | errors=%s",
                    st.get("status"),
                    st.get("recipient_id"),
                    st.get("errors"),
                )

            for msg in value.get("messages", []):
                msg_id = msg.get("id", "")
                from_phone = msg.get("from", "")
                msg_type = msg.get("type", "")

                if not mark_message_if_new(msg_id):
                    logger.info("Duplicate message ignored: %s", msg_id)
                    continue

                if msg_type == "text":
                    body_text = msg.get("text", {}).get("body", "").strip()
                    if body_text and from_phone:
                        background_tasks.add_task(
                            process_incoming_message, from_phone, body_text, msg_id
                        )
                else:
                    logger.info("Non-text message type '%s' received for %s", msg_type, msg_id)

    return {"status": "accepted"}


class WebChatRequest(BaseModel):
    session_id: str = Field(default="demo-session", min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=2000)


@app.post("/api/web-chat")
def web_chat_message(req: WebChatRequest):
    decision = handle_customer_message(
        f"web:{req.session_id.strip()}",
        req.message.strip(),
        persist=True,
    )
    return decision.model_dump()


WEB_CHAT_HTML = """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Demo Store KSA — Backup Web Chat</title>
  <style>
    :root { --ocean: #0b4f6c; --ocean-dark: #07364a; --accent: #0ea5e9; --bg: #f1f5f9; --card: #ffffff; }
    * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Tahoma, sans-serif; }
    body { margin: 0; background: var(--bg); color: #0f172a; display: flex; justify-content: center; padding: 24px 12px; }
    .wrap { width: 100%; max-width: 780px; background: var(--card); border-radius: 14px; box-shadow: 0 10px 30px rgba(11,79,108,.12); overflow: hidden; display: flex; flex-direction: column; height: 88vh; }
    header { background: linear-gradient(135deg, var(--ocean), var(--ocean-dark)); color: #fff; padding: 16px 20px; display: flex; justify-content: space-between; align-items: center; gap: 12px; }
    header h1 { margin: 0; font-size: 18px; }
    header small { opacity: .85; font-size: 12px; }
    .session-bar { display: flex; gap: 8px; align-items: center; }
    .session-bar input { width: 120px; padding: 6px 8px; border-radius: 6px; border: 1px solid rgba(255,255,255,.35); background: rgba(255,255,255,.15); color: #fff; font-size: 12px; }
    .presets { padding: 10px 16px; background: #e0f2fe; border-bottom: 1px solid #bae6fd; display: flex; flex-wrap: wrap; gap: 6px; }
    .presets button { background: #fff; color: var(--ocean); border: 1px solid #7dd3fc; border-radius: 999px; padding: 5px 10px; font-size: 12px; cursor: pointer; }
    .presets button:hover { background: var(--ocean); color: #fff; }
    #messages { flex: 1; padding: 16px; overflow-y: auto; display: flex; flex-direction: column; gap: 12px; }
    .msg { max-width: 82%; padding: 12px 14px; border-radius: 12px; line-height: 1.6; white-space: pre-wrap; font-size: 14px; }
    .user { align-self: flex-start; background: var(--ocean); color: #fff; border-bottom-right-radius: 4px; }
    .bot { align-self: flex-end; background: #f8fafc; border: 1px solid #cbd5e1; border-bottom-left-radius: 4px; }
    .meta { margin-top: 8px; padding-top: 6px; border-top: 1px dashed #cbd5e1; font-size: 11px; color: #475569; direction: ltr; text-align: left; }
    .badge { display: inline-block; background: #e0f2fe; color: var(--ocean); padding: 2px 6px; border-radius: 4px; margin-right: 4px; font-weight: 600; }
    .badge.esc { background: #fee2e2; color: #991b1b; }
    form { display: flex; gap: 8px; padding: 12px 16px; border-top: 1px solid #e2e8f0; background: #fff; }
    form input { flex: 1; padding: 10px 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 14px; }
    form button { background: var(--ocean); color: #fff; border: none; border-radius: 8px; padding: 10px 18px; font-weight: 600; cursor: pointer; }
    form button:disabled { opacity: .5; }
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div>
        <h1>المتجر السعودي — Demo Store KSA</h1>
        <small>Backup Web Chat • Same Deterministic Policy Engine as WhatsApp</small>
      </div>
      <div class="session-bar">
        <a href="/review" style="background:rgba(255,255,255,.18);color:#fff;text-decoration:none;padding:6px 10px;border-radius:6px;font-size:12px;font-weight:600">لوحة المراجعة</a>
        <label style="font-size:12px">Session:</label>
        <input id="sessionId" value="demo-1" />
      </div>
    </header>
    <div class="presets">
      <button onclick="sendPreset('السلام عليكم أبي أرجع طلب KSA-1001 الجاكيت جديد ما لبسته وببطاقاته')">1) عربي داخل السياسة</button>
      <button onclick="sendPreset('Hi, I want to return my sneakers from order KSA-1002, never worn')">2) إنجليزي خارج المدة</button>
      <button onclick="sendPreset('مرحبا ابغى ارجع طلبي لو سمحت')">3) ناقص رقم الطلب</button>
      <button onclick="sendPreset('انتم نصابين وبشتكيكم لوزارة التجارة الحين!')">4) غاضب/قانوني</button>
      <button onclick="sendPreset('أريد إرجاع الطلب KSA-1004 المعطف جديد وبكل التاقات')">5) فوق 500 ر.س (R6)</button>
    </div>
    <div id="messages"></div>
    <form id="chatForm">
      <input id="msgInput" placeholder="اكتب رسالتك بالعربي أو الإنجليزي..." autocomplete="off" />
      <button id="sendBtn" type="submit">إرسال</button>
    </form>
  </div>
  <script>
    const messagesEl = document.getElementById('messages');
    const formEl = document.getElementById('chatForm');
    const inputEl = document.getElementById('msgInput');
    const sendBtn = document.getElementById('sendBtn');

    function addBubble(text, role, meta) {
      const div = document.createElement('div');
      div.className = 'msg ' + role;
      div.dir = 'auto';
      div.textContent = text;
      if (meta) {
        const m = document.createElement('div');
        m.className = 'meta';
        const escHtml = meta.escalation_code ? `<span class="badge esc">${meta.escalation_code}${meta.escalation_id ? ' #' + meta.escalation_id : ''}</span>` : '';
        const rulesHtml = (meta.rule_ids && meta.rule_ids.length) ? `<span class="badge">${meta.rule_ids.join(', ')}</span>` : '';
        m.innerHTML = `<span class="badge">${meta.action}</span>${rulesHtml}${escHtml}<span>model: ${meta.model_used || 'n/a'}</span>`;
        div.appendChild(m);
      }
      messagesEl.appendChild(div);
      messagesEl.scrollTop = messagesEl.scrollHeight;
    }

    async function sendText(text) {
      if (!text.trim()) return;
      addBubble(text, 'user');
      inputEl.value = '';
      sendBtn.disabled = true;
      try {
        const res = await fetch('/api/web-chat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            session_id: document.getElementById('sessionId').value || 'demo-1',
            message: text
          })
        });
        const data = await res.json();
        addBubble(data.reply_text || JSON.stringify(data), 'bot', data);
      } catch (err) {
        addBubble('Connection error: ' + err, 'bot');
      } finally {
        sendBtn.disabled = false;
        inputEl.focus();
      }
    }

    function sendPreset(text) { sendText(text); }
    formEl.addEventListener('submit', (e) => { e.preventDefault(); sendText(inputEl.value); });
  </script>
</body>
</html>
"""


@app.get("/web-chat", response_class=HTMLResponse)
def web_chat_page():
    return HTMLResponse(content=WEB_CHAT_HTML)
