import logging
from typing import Literal
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from src.database import (
    decrypt_phone,
    get_escalation,
    list_escalations,
    update_escalation_status,
)
from src.whatsapp_client import send_whatsapp_text

logger = logging.getLogger(__name__)
router = APIRouter()


class ReviewDecisionRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    reviewer_note: str = Field(default="", max_length=500)


def _safe_decrypt(token: str) -> str | None:
    try:
        return decrypt_phone(token)
    except Exception as exc:
        logger.warning("Failed to decrypt phone token: %s", exc)
        return None


def mask_phone(raw_phone: str | None) -> str:
    if not raw_phone:
        return "unavailable"
    if raw_phone.startswith("web:"):
        return raw_phone
    if len(raw_phone) > 7:
        return f"{raw_phone[:4]}****{raw_phone[-3:]}"
    return "****"


def _serialize_escalation(row: dict) -> dict:
    raw_phone = _safe_decrypt(row["phone_encrypted"])
    channel = "web" if (raw_phone and raw_phone.startswith("web:")) else "whatsapp"
    return {
        "id": row["id"],
        "channel": channel,
        "phone_masked": mask_phone(raw_phone),
        "order_id": row["order_id"],
        "reason_code": row["reason_code"],
        "summary": row["summary"],
        "language": row["language"],
        "status": row["status"],
        "reviewer_note": row["reviewer_note"] or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def build_decision_reply(esc: dict, decision: str, reviewer_note: str) -> str:
    lang = esc.get("language", "ar")
    order_id = esc.get("order_id")
    reason_code = esc.get("reason_code", "")
    note = reviewer_note.strip()

    if lang == "ar":
        order_ref = f" للطلب رقم {order_id}" if order_id else ""
        if decision == "approved":
            extra = (
                " وسيتم تحويل مبلغ الاسترداد بعملة ر.س (SAR) خلال 7 أيام عمل (الأحد–الخميس) إلى وسيلة الدفع الأصلية."
                if reason_code in {"ABOVE_THRESHOLD", "EXCEPTION_REQUEST"}
                else " وسيتم استكمال الإجراء معك الآن."
            )
            msg = f"مرحباً، نود إبلاغك بأن فريق الدعم البشري في المتجر السعودي (Demo Store KSA) قد وافق على طلبك{order_ref}.{extra}"
        else:
            msg = (
                f"مرحباً، بعد مراجعة فريق الدعم البشري في المتجر السعودي (Demo Store KSA) لطلبك{order_ref}، "
                "نعتذر عن عدم إمكانية قبول الطلب وفقاً لسياسة المتجر."
            )
        if note:
            msg += f"\nملاحظة المشرف: {note}"
        return msg

    order_ref = f" for order {order_id}" if order_id else ""
    if decision == "approved":
        extra = (
            " Your refund in SAR will be processed within 7 business days (Sun–Thu) to your original payment method."
            if reason_code in {"ABOVE_THRESHOLD", "EXCEPTION_REQUEST"}
            else " Our team will finalize the next steps with you."
        )
        msg = f"Hello! Our human support team at Demo Store KSA has approved your request{order_ref}.{extra}"
    else:
        msg = (
            f"Hello, after reviewing your request{order_ref}, our human support team at Demo Store KSA "
            "is unable to approve it under our store policy."
        )
    if note:
        msg += f"\nSupervisor note: {note}"
    return msg


@router.get("/api/escalations")
def api_list_escalations(
    status: str = Query(default="pending", pattern="^(pending|approved|rejected|all)$")
):
    rows = list_escalations(None if status == "all" else status)
    return {"items": [_serialize_escalation(r) for r in rows]}


@router.post("/api/escalations/{escalation_id}/decision")
def api_decide_escalation(escalation_id: int, req: ReviewDecisionRequest):
    esc = get_escalation(escalation_id)
    if not esc:
        raise HTTPException(status_code=404, detail="Escalation not found")
    if esc["status"] != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Escalation #{escalation_id} is already {esc['status']}",
        )

    updated = update_escalation_status(
        escalation_id, req.decision, req.reviewer_note.strip()
    )
    reply_text = build_decision_reply(esc, req.decision, req.reviewer_note)
    raw_phone = _safe_decrypt(esc["phone_encrypted"])

    whatsapp_sent = False
    whatsapp_error: str | None = None

    if not raw_phone:
        whatsapp_error = "Phone number could not be decrypted with current key."
    elif raw_phone.startswith("web:"):
        whatsapp_error = "Web chat session (no WhatsApp number to notify)."
    else:
        try:
            send_whatsapp_text(raw_phone, reply_text)
            whatsapp_sent = True
            logger.info(
                "Sent %s notification via WhatsApp for escalation #%s",
                req.decision,
                escalation_id,
            )
        except Exception as exc:
            whatsapp_error = f"WhatsApp send failed (check 24h window / token): {exc}"
            logger.warning(
                "Escalation #%s updated to %s, but WhatsApp send failed: %s",
                escalation_id,
                req.decision,
                exc,
            )

    return {
        "escalation": _serialize_escalation(updated),
        "reply_text": reply_text,
        "whatsapp_sent": whatsapp_sent,
        "whatsapp_error": whatsapp_error,
    }


REVIEW_HTML = """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Demo Store KSA — Human Review & Approvals</title>
  <style>
    :root { --ocean: #0b4f6c; --ocean-dark: #07364a; --bg: #f1f5f9; --card: #ffffff; --border: #cbd5e1; }
    * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Tahoma, sans-serif; }
    body { margin: 0; background: var(--bg); color: #0f172a; padding: 24px 16px; }
    .container { max-width: 980px; margin: 0 auto; }
    header { background: linear-gradient(135deg, var(--ocean), var(--ocean-dark)); color: #fff; padding: 18px 22px; border-radius: 14px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }
    header h1 { margin: 0; font-size: 20px; }
    header small { opacity: .85; font-size: 12px; display: block; margin-top: 4px; }
    .nav-link { background: rgba(255,255,255,.18); color: #fff; text-decoration: none; padding: 8px 14px; border-radius: 8px; font-size: 13px; font-weight: 600; }
    .nav-link:hover { background: rgba(255,255,255,.28); }
    .notice { margin: 14px 0; padding: 12px 16px; border-radius: 10px; background: #e0f2fe; border: 1px solid #7dd3fc; color: #075985; font-size: 13px; line-height: 1.6; }
    .toolbar { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; margin: 16px 0; }
    .tabs { display: flex; gap: 8px; flex-wrap: wrap; }
    .tabs button, .refresh-btn { border: 1px solid var(--border); background: #fff; color: #334155; padding: 8px 14px; border-radius: 8px; cursor: pointer; font-size: 13px; font-weight: 600; }
    .tabs button.active { background: var(--ocean); color: #fff; border-color: var(--ocean); }
    .toast { display: none; margin-bottom: 14px; padding: 12px 16px; border-radius: 10px; font-size: 13px; font-weight: 600; }
    .toast.ok { display: block; background: #dcfce7; color: #166534; border: 1px solid #86efac; }
    .toast.warn { display: block; background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }
    .toast.err { display: block; background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }
    .grid { display: flex; flex-direction: column; gap: 14px; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; box-shadow: 0 4px 12px rgba(11,79,108,.06); }
    .card-top { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
    .badges { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; direction: ltr; }
    .badge { padding: 3px 8px; border-radius: 6px; font-size: 11px; font-weight: 700; }
    .b-id { background: #e2e8f0; color: #1e293b; }
    .b-reason { background: #fee2e2; color: #991b1b; }
    .b-wa { background: #dcfce7; color: #166534; }
    .b-web { background: #e0f2fe; color: #075985; }
    .b-status-pending { background: #fef3c7; color: #92400e; }
    .b-status-approved { background: #dcfce7; color: #166534; }
    .b-status-rejected { background: #fee2e2; color: #991b1b; }
    .meta-row { font-size: 13px; color: #475569; margin-bottom: 8px; display: flex; gap: 16px; flex-wrap: wrap; }
    .summary { background: #f8fafc; border: 1px solid #e2e8f0; padding: 10px 12px; border-radius: 8px; font-size: 14px; line-height: 1.5; margin-bottom: 12px; }
    .actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
    .actions input { flex: 1; min-width: 220px; padding: 9px 12px; border: 1px solid var(--border); border-radius: 8px; font-size: 13px; }
    .btn-approve { background: #0f766e; color: #fff; border: none; padding: 9px 16px; border-radius: 8px; font-weight: 600; cursor: pointer; }
    .btn-reject { background: #b91c1c; color: #fff; border: none; padding: 9px 16px; border-radius: 8px; font-weight: 600; cursor: pointer; }
    .btn-approve:disabled, .btn-reject:disabled { opacity: .5; cursor: not-allowed; }
    .empty { text-align: center; padding: 40px 16px; background: #fff; border: 1px dashed var(--border); border-radius: 12px; color: #64748b; }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>لوحة المراجعة والموافقات — Demo Store KSA</h1>
        <small>Human-in-the-Loop Escalation Queue • SQLite WAL + WhatsApp Notification</small>
      </div>
      <a class="nav-link" href="/web-chat">فتح الشات الاحتياطي (/web-chat)</a>
    </header>

    <div class="notice">
      <strong>ملاحظة حدود الـ POC:</strong> هذه اللوحة محلية بدون مصادقة (Auth) لأغراض العرض، وإرسال إشعار الموافقة/الرفض المباشر على واتساب يعمل ضمن <strong>نافذة خدمة العملاء 24 ساعة في Meta</strong> (خارج 24 ساعة يتطلب قوالب Template معتمدة في الإنتاج).
    </div>

    <div class="toolbar">
      <div class="tabs">
        <button id="tab-pending" class="active" onclick="setFilter('pending')">قيد المراجعة (Pending)</button>
        <button id="tab-approved" onclick="setFilter('approved')">موافق عليها (Approved)</button>
        <button id="tab-rejected" onclick="setFilter('rejected')">مرفوضة (Rejected)</button>
        <button id="tab-all" onclick="setFilter('all')">الكل (All)</button>
      </div>
      <button class="refresh-btn" onclick="loadEscalations()">تحديث القائمة</button>
    </div>

    <div id="toast" class="toast"></div>
    <div id="list" class="grid"></div>
  </div>

  <script>
    let currentFilter = 'pending';

    function escapeHtml(val) {
      return String(val ?? '').replace(/[&<>"']/g, ch => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;'
      }[ch]));
    }

    function showToast(msg, type) {
      const el = document.getElementById('toast');
      el.className = 'toast ' + type;
      el.textContent = msg;
    }

    function setFilter(status) {
      currentFilter = status;
      document.querySelectorAll('.tabs button').forEach(b => b.classList.remove('active'));
      document.getElementById('tab-' + status).classList.add('active');
      loadEscalations();
    }

    async function decide(id, decision) {
      const noteEl = document.getElementById('note-' + id);
      const note = noteEl ? noteEl.value : '';
      const btns = document.querySelectorAll(`[data-esc="${id}"]`);
      btns.forEach(b => b.disabled = true);

      try {
        const res = await fetch(`/api/escalations/${id}/decision`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ decision, reviewer_note: note })
        });
        const data = await res.json();
        if (!res.ok) {
          showToast(data.detail || 'فشل تحديث الطلب', 'err');
        } else if (data.whatsapp_sent) {
          showToast(`تم تحديث التصعيد #${id} إلى (${decision}) وإرسال إشعار واتساب للعميل بنجاح.`, 'ok');
        } else {
          showToast(`تم تحديث التصعيد #${id} إلى (${decision}) في قاعدة البيانات. ملاحظة الإرسال: ${data.whatsapp_error}`, 'warn');
        }
        await loadEscalations();
      } catch (err) {
        showToast('خطأ في الاتصال بالسيرفر: ' + err, 'err');
      } finally {
        btns.forEach(b => b.disabled = false);
      }
    }

    async function loadEscalations() {
      const listEl = document.getElementById('list');
      listEl.innerHTML = '<div class="empty">جاري تحميل الطلبات...</div>';
      try {
        const res = await fetch(`/api/escalations?status=${currentFilter}`);
        const data = await res.json();
        const items = data.items || [];
        if (!items.length) {
          listEl.innerHTML = '<div class="empty">لا توجد طلبات تصعيد ضمن هذا التصنيف حالياً.</div>';
          return;
        }
        listEl.innerHTML = items.map(item => {
          const safeId = Number(item.id);
          const chBadge = item.channel === 'whatsapp'
            ? '<span class="badge b-wa">WhatsApp</span>'
            : '<span class="badge b-web">Web Chat</span>';
          const safeStatus = ['pending', 'approved', 'rejected'].includes(item.status) ? item.status : 'pending';
          const statusClass = 'b-status-' + safeStatus;
          const actionBlock = safeStatus === 'pending'
            ? `<div class="actions">
                 <input id="note-${safeId}" placeholder="ملاحظة اختيارية تُرسل للعميل (مثلاً: تم اعتماد الاستثناء)..." />
                 <button class="btn-approve" data-esc="${safeId}" onclick="decide(${safeId}, 'approved')">موافقة وإرسال</button>
                 <button class="btn-reject" data-esc="${safeId}" onclick="decide(${safeId}, 'rejected')">رفض وإرسال</button>
               </div>`
            : `<div class="meta-row"><strong>ملاحظة المشرف:</strong> <span>${escapeHtml(item.reviewer_note || '—')}</span></div>`;

          return `
            <div class="card">
              <div class="card-top">
                <div class="badges">
                  <span class="badge b-id">#${safeId}</span>
                  <span class="badge b-reason">${escapeHtml(item.reason_code)}</span>
                  ${chBadge}
                  <span class="badge ${statusClass}">${escapeHtml(safeStatus.toUpperCase())}</span>
                </div>
                <small style="color:#64748b;direction:ltr">${escapeHtml(item.created_at)}</small>
              </div>
              <div class="meta-row">
                <span><strong>العميل:</strong> <code dir="ltr">${escapeHtml(item.phone_masked)}</code></span>
                <span><strong>رقم الطلب:</strong> <code dir="ltr">${escapeHtml(item.order_id || 'غير محدد')}</code></span>
                <span><strong>اللغة:</strong> ${escapeHtml((item.language || '').toUpperCase())}</span>
              </div>
              <div class="summary" dir="auto">${escapeHtml(item.summary)}</div>
              ${actionBlock}
            </div>
          `;
        }).join('');
      } catch (err) {
        listEl.innerHTML = `<div class="empty">تعذر تحميل الطلبات: ${escapeHtml(err)}</div>`;
      }
    }

    loadEscalations();
  </script>
</body>
</html>
"""


@router.get("/review", response_class=HTMLResponse)
def review_dashboard_page():
    return HTMLResponse(content=REVIEW_HTML)
