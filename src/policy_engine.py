import json
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

RIYADH_TZ = ZoneInfo("Asia/Riyadh")
from pathlib import Path
from typing import Any
import yaml
from src.config import settings
from src.database import create_escalation, get_conversation, upsert_conversation
from src.llm_client import LLMExtractionError, extract_message_fields
from src.schemas import ExtractedMessage, PolicyDecision

ORDER_ID_REGEX = re.compile(r"\b(KSA[- ]?\d{3,6})\b", re.IGNORECASE)

ANGRY_LEGAL_KEYWORDS = [
    "وزارة التجارة",
    "حماية المستهلك",
    "محامي",
    "قضية",
    "نصابين",
    "نصاب",
    "حرامية",
    "بشتكي",
    "بشتكيكم",
    "أشتكيكم",
    "شكوى رسمية",
    "تشهير",
    "lawsuit",
    "lawyer",
    "legal action",
    "sue you",
    "scam",
    "fraud",
    "chargeback",
    "report you",
]


def load_policy() -> dict[str, Any]:
    with open(Path(settings.POLICY_PATH), "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_orders() -> dict[str, dict[str, Any]]:
    with open(Path(settings.SAMPLE_ORDERS_PATH), "r", encoding="utf-8") as f:
        return json.load(f)


def _detect_language_fallback(text: str) -> str:
    return "ar" if re.search(r"[\u0600-\u06FF]", text) else "en"


def _has_angry_legal_keyword(text: str) -> bool:
    lowered = text.lower()
    return any(kw in lowered for kw in ANGRY_LEGAL_KEYWORDS)


def _extract_order_id_regex(text: str) -> str | None:
    match = ORDER_ID_REGEX.search(text)
    if not match:
        return None
    return match.group(1).upper().replace(" ", "-")


def _format_policy_overview(policy: dict[str, Any], lang: str) -> str:
    rules = policy["rules"]
    distinction = policy["days_distinction"][lang].strip()
    if lang == "ar":
        return (
            "أهلاً بك في المتجر السعودي (Demo Store KSA). إليك ملخص سياسة الإرجاع والاسترداد (جميع المبالغ بـ ر.س / SAR):\n"
            f"- [R1] {rules['R1']['description_ar']}\n"
            f"- [R2] {rules['R2']['description_ar']}\n"
            f"- [R3] {rules['R3']['description_ar']}\n"
            f"- [R4] {rules['R4']['description_ar']}\n"
            f"- [R5] {rules['R5']['description_ar']}\n"
            f"- [R6] {rules['R6']['description_ar']}\n\n"
            f"توضيح المدة:\n{distinction}\n\n"
            "إذا رغبت بتقديم طلب إرجاع، تفضل بتزويدي برقم الطلب (مثل KSA-1001) وحالة المنتج."
        )
    return (
        "Welcome to Demo Store KSA. Here is our Return & Refund Policy (all amounts in SAR):\n"
        f"- [R1] {rules['R1']['description_en']}\n"
        f"- [R2] {rules['R2']['description_en']}\n"
        f"- [R3] {rules['R3']['description_en']}\n"
        f"- [R4] {rules['R4']['description_en']}\n"
        f"- [R5] {rules['R5']['description_en']}\n"
        f"- [R6] {rules['R6']['description_en']}\n\n"
        f"Calendar vs. Business Days:\n{distinction}\n\n"
        "To start a return, please share your Order ID (e.g., KSA-1001) and the item's condition."
    )


def evaluate_extracted_message(
    *,
    phone: str,
    user_text: str,
    extracted: ExtractedMessage,
    model_used: str | None,
    previous_state: dict[str, Any] | None = None,
    reference_date: date | None = None,
    persist: bool = True,
) -> PolicyDecision:
    policy = load_policy()
    orders = load_orders()
    today = reference_date or datetime.now(RIYADH_TZ).date()

    limits = policy["limits"]
    return_window = int(limits["return_window_calendar_days"])
    refund_days = int(limits["refund_processing_business_days"])
    max_auto_sar = float(limits["auto_approve_max_sar"])
    max_questions = int(limits["max_clarifying_questions"])
    non_returnable = set(policy["non_returnable_categories"])

    lang = extracted.language
    prev_active = previous_state if (previous_state and previous_state.get("status") == "active") else {}

    regex_order_id = _extract_order_id_regex(user_text)
    order_id = regex_order_id or extracted.order_id or prev_active.get("order_id")

    item_condition = extracted.item_condition
    if item_condition == "unknown" and prev_active.get("item_condition") not in (None, "unknown"):
        item_condition = prev_active["item_condition"]

    intent = extracted.intent
    if intent in {"other", "greeting"} and prev_active.get("intent") == "return_request" and (
        regex_order_id or extracted.order_id or extracted.item_condition != "unknown"
    ):
        intent = "return_request"

    clarify_count = int(prev_active.get("clarifying_questions_count", 0))

    def _finalize(
        *,
        action: str,
        reply_text: str,
        rule_ids: list[str] | None = None,
        escalation_code: str | None = None,
        next_status: str = "resolved",
        next_clarify_count: int = 0,
        summary: str = "",
    ) -> PolicyDecision:
        esc_id = None
        if persist:
            if escalation_code:
                esc_id = create_escalation(
                    phone,
                    order_id=order_id,
                    reason_code=escalation_code,
                    summary=summary or f"{escalation_code}: {user_text[:200]}",
                    language=lang,
                )
            upsert_conversation(
                phone,
                language=lang,
                intent=intent,
                order_id=order_id if next_status == "active" else None,
                item_condition=item_condition if next_status == "active" else None,
                clarifying_questions_count=next_clarify_count,
                status=next_status,
                last_user_message=user_text,
                last_bot_reply=reply_text,
            )
        return PolicyDecision(
            action=action,
            language=lang,
            reply_text=reply_text,
            rule_ids=rule_ids or [],
            escalation_code=escalation_code,
            escalation_id=esc_id,
            order_id=order_id,
            model_used=model_used,
        )

    # 1) Safety first: Angry or legal threat -> ANGRY_OR_LEGAL
    if extracted.is_angry_or_legal or _has_angry_legal_keyword(user_text):
        reply = (
            "نعتذر بشدة عن تجربتك غير المرضية في المتجر السعودي (Demo Store KSA). "
            "تم تحويل محادثتك بشكل عاجل إلى مشرف فريق الدعم البشري للتواصل معك ومعالجة الأمر بأولوية قصوى."
            if lang == "ar"
            else "We sincerely apologize for your frustrating experience at Demo Store KSA. "
            "Your case has been escalated immediately to a senior human support specialist for priority follow-up."
        )
        return _finalize(
            action="ESCALATE",
            reply_text=reply,
            escalation_code="ANGRY_OR_LEGAL",
            next_status="escalated",
            summary=f"Angry/legal escalation triggered. Msg: {user_text[:200]}",
        )

    # 2) Greeting
    if intent == "greeting" and not order_id and not extracted.is_exception_request:
        reply = (
            "حياك الله في المتجر السعودي (Demo Store KSA)! "
            "أتشرف بخدمتك في كل ما يخص المرتجعات والاسترداد. كيف أقدر أساعدك اليوم؟"
            if lang == "ar"
            else "Hello and welcome to Demo Store KSA! "
            "I can help you with returns, refunds, and policy questions. How may I assist you today?"
        )
        return _finalize(action="GREETING", reply_text=reply, next_status="resolved")

    # 3) Policy question
    if intent == "policy_question" and not order_id and not extracted.is_exception_request:
        return _finalize(
            action="ANSWER_POLICY",
            reply_text=_format_policy_overview(policy, lang),
            rule_ids=["R1", "R2", "R3", "R4", "R5", "R6"],
            next_status="resolved",
        )

    # 4) Explicit exception or human-agent request -> EXCEPTION_REQUEST
    if extracted.is_exception_request:
        reply = (
            "تم استلام طلبك الخاص بالاستثناء أو التواصل مع موظف الدعم. "
            "تم تحويل المحادثة إلى فريق الدعم البشري لمراجعة حالتك والرد عليك في أقرب وقت."
            if lang == "ar"
            else "We have received your request for an exception / human agent. "
            "Your case has been escalated to our human support team for review."
        )
        return _finalize(
            action="ESCALATE",
            reply_text=reply,
            escalation_code="EXCEPTION_REQUEST",
            next_status="escalated",
            summary=f"Explicit exception/human request. Order={order_id}. Msg: {user_text[:200]}",
        )

    # 5) Damaged, defective, or wrong item (Rule R5) -> EXCEPTION_REQUEST
    if extracted.mentions_damaged_or_wrong or item_condition == "damaged_or_wrong":
        reply = (
            "نعتذر عن وصول المنتج بحالة تالفة أو غير مطابقة للطلب. "
            "وفقاً للبند [R5] من سياسة المتجر السعودي، تم تحويل طلبك فوراً للمراجعة البشرية لترتيب الاستبدال أو الاسترداد المجاني بعملة ر.س (SAR)."
            if lang == "ar"
            else "We apologize that your item arrived damaged, defective, or incorrect. "
            "Under policy rule [R5], we have immediately escalated your case for human review to arrange a free replacement or refund in SAR."
        )
        return _finalize(
            action="ESCALATE",
            reply_text=reply,
            rule_ids=["R5"],
            escalation_code="EXCEPTION_REQUEST",
            next_status="escalated",
            summary=f"Rule R5 damaged/wrong item. Order={order_id}. Msg: {user_text[:200]}",
        )

    # 6) Out-of-scope inquiry -> OUT_OF_POLICY
    if intent == "other":
        reply = (
            "أعتذر، اختصاصي الحالي يقتصر على استفسارات المرتجعات والاسترداد في المتجر السعودي (Demo Store KSA). "
            "تم تحويل رسالتك لفريق الدعم البشري لمساعدتك بالشكل الأنسب."
            if lang == "ar"
            else "I apologize—my scope is focused on returns and refunds for Demo Store KSA. "
            "I have forwarded your inquiry to our human support team so they can assist you directly."
        )
        return _finalize(
            action="ESCALATE",
            reply_text=reply,
            escalation_code="OUT_OF_POLICY",
            next_status="escalated",
            summary=f"Out-of-scope inquiry escalated. Msg: {user_text[:200]}",
        )

    # 7) Return / Refund flow: require valid order_id
    if not order_id or order_id not in orders:
        if clarify_count >= max_questions:
            reply = (
                "لم نتمكن من التحقق من رقم الطلب بعد محاولتين. "
                "تم تحويل طلبك إلى فريق الدعم البشري لمساعدتك في العثور على طلبك ومتابعة الإجراء."
                if lang == "ar"
                else "We could not verify a valid Order ID after two attempts. "
                "Your request has been escalated to our human support team to locate your order and assist you."
            )
            return _finalize(
                action="ESCALATE",
                reply_text=reply,
                escalation_code="MISSING_INFO",
                next_status="escalated",
                summary=f"Missing/invalid order ID after {max_questions} clarifications. Last order_id={order_id}",
            )

        next_count = clarify_count + 1
        if not order_id:
            reply = (
                "بكل سرور أساعدك في طلبك! فضلاً تزويدي برقم الطلب (مثل KSA-1001) وتأكيد حالة المنتج (هل هو جديد غير مستخدم وببطاقاته الأصلية؟)."
                if lang == "ar"
                else "I would be happy to help with your request! Please share your Order ID (e.g., KSA-1001) and confirm whether the item is unworn with original tags attached."
            )
        else:
            reply = (
                f"لم أجد طلباً مطابقاً للرقم ({order_id}) في بياناتنا. فضلاً التأكد من رقم الطلب وإرساله مرة أخرى (مثل KSA-1001)."
                if lang == "ar"
                else f"I could not find an order matching ({order_id}). Please double-check your Order ID and share it again (e.g., KSA-1001)."
            )
        return _finalize(
            action="CLARIFY",
            reply_text=reply,
            next_status="active",
            next_clarify_count=next_count,
        )

    order = orders[order_id]
    delivered_at = date.fromisoformat(order["delivered_at"])
    days_since_delivery = (today - delivered_at).days
    amount_sar = float(order["amount_sar"])
    category = str(order["category"]).lower()
    item_name = order["item_name_ar"] if lang == "ar" else order["item_name_en"]
    payment_method = order["payment_method"]

    # Refund status inquiry on a known order
    if intent == "refund_status":
        reply = (
            f"بخصوص طلبك رقم {order_id} ({item_name}) بقيمة {amount_sar:.0f} ر.س (SAR): "
            f"وفقاً للبند [R4]، تتم معالجة الاسترداد خلال {refund_days} أيام عمل (الأحد–الخميس) إلى نفس وسيلة الدفع الأصلية ({payment_method}). "
            "إذا رغبت في فتح طلب إرجاع جديد، فضلاً أكد لي حالة المنتج."
            if lang == "ar"
            else f"Regarding order {order_id} ({item_name}) totaling {amount_sar:.0f} SAR: "
            f"Under rule [R4], approved refunds are processed within {refund_days} business days (Sun–Thu) to the original payment method ({payment_method}). "
            "If you would like to initiate a new return, please confirm the item's condition."
        )
        return _finalize(
            action="ANSWER_POLICY",
            reply_text=reply,
            rule_ids=["R4"],
            next_status="resolved",
        )

    # 8) Rule R1: Return window (14 calendar days)
    if days_since_delivery > return_window:
        reply = (
            f"نعتذر، لا يمكن قبول طلب الإرجاع للطلب رقم {order_id} ({item_name}) وفقاً للبند [R1].\n"
            f"تاريخ الاستلام كان {order['delivered_at']} (مضى {days_since_delivery} يوماً تقويمياً)، "
            f"ومدة الإرجاع المسموحة هي {return_window} يوماً تقويمياً فقط من تاريخ الاستلام."
            if lang == "ar"
            else f"We apologize, but order {order_id} ({item_name}) is not eligible for return under rule [R1].\n"
            f"It was delivered on {order['delivered_at']} ({days_since_delivery} calendar days ago), "
            f"which exceeds our {return_window}-calendar-day return window."
        )
        return _finalize(
            action="REJECT",
            reply_text=reply,
            rule_ids=["R1"],
            next_status="resolved",
        )

    # 9) Rule R3: Non-returnable categories
    if category in non_returnable:
        reply = (
            f"نعتذر، لا يمكن قبول إرجاع الطلب رقم {order_id} ({item_name}) وفقاً للبند [R3].\n"
            "لأسباب صحية وسياسة المتجر، لا يُقبل إرجاع الملابس الداخلية، ملابس السباحة، الجوارب، منتجات التصفية النهائية، أو المنتجات المخصصة."
            if lang == "ar"
            else f"We apologize, but order {order_id} ({item_name}) cannot be returned under rule [R3].\n"
            "For hygiene and policy reasons, underwear, swimwear, socks, final-sale items, and customized products are non-returnable."
        )
        return _finalize(
            action="REJECT",
            reply_text=reply,
            rule_ids=["R3"],
            next_status="resolved",
        )

    # 10) Rule R2: Used or washed item
    if item_condition == "used_or_washed":
        reply = (
            f"نعتذر، لا يمكن قبول إرجاع الطلب رقم {order_id} ({item_name}) وفقاً للبند [R2].\n"
            "يشترط لقبول الإرجاع أن يكون المنتج غير مستخدم وغير مغسول وفي عبوته الأصلية مع جميع البطاقات والملصقات."
            if lang == "ar"
            else f"We apologize, but order {order_id} ({item_name}) cannot be returned under rule [R2].\n"
            "Returned items must be unworn, unwashed, and in original packaging with all tags attached."
        )
        return _finalize(
            action="REJECT",
            reply_text=reply,
            rule_ids=["R2"],
            next_status="resolved",
        )

    # 11) Missing item condition -> Clarify up to max_questions, else MISSING_INFO
    if item_condition == "unknown":
        if clarify_count >= max_questions:
            reply = (
                f"لم نتمكن من تأكيد حالة المنتج للطلب رقم {order_id} بعد محاولتين. "
                "تم تحويل طلبك إلى فريق الدعم البشري لاستكمال المراجعة معك."
                if lang == "ar"
                else f"We could not confirm the item's condition for order {order_id} after two questions. "
                "Your request has been escalated to our human support team to complete the review."
            )
            return _finalize(
                action="ESCALATE",
                reply_text=reply,
                escalation_code="MISSING_INFO",
                next_status="escalated",
                summary=f"Missing item condition for {order_id} after {max_questions} clarifications.",
            )
        next_count = clarify_count + 1
        reply = (
            f"تم العثور على طلبك رقم {order_id} ({item_name}) وهو ضمن مهلة الـ {return_window} يوماً تقويمياً [R1].\n"
            "للتحقق من البند [R2]، هل المنتج غير مستخدم وغير مغسول وفي عبوته الأصلية مع جميع البطاقات؟"
            if lang == "ar"
            else f"I found your order {order_id} ({item_name}), and it is within the {return_window}-calendar-day window [R1].\n"
            "To verify rule [R2], is the item unworn, unwashed, and in its original packaging with all tags attached?"
        )
        return _finalize(
            action="CLARIFY",
            reply_text=reply,
            rule_ids=["R1", "R2"],
            next_status="active",
            next_clarify_count=next_count,
        )

    # 12) Rule R6: Refund above 500 SAR requires human supervisor approval -> ABOVE_THRESHOLD
    if amount_sar > max_auto_sar:
        reply = (
            f"طلب الإرجاع للطلب رقم {order_id} ({item_name}) مستوفٍ لشروط المهلة والحالة [R1, R2]، "
            f"ولأن قيمة الاسترداد ({amount_sar:.0f} ر.س / SAR) تتجاوز حد الموافقة التلقائية ({max_auto_sar:.0f} ر.س / SAR) وفقاً للبند [R6]، "
            "تم تحويل طلبك للمشرف البشري للاعتماد، وسنصلك رسالة تأكيد فور الموافقة."
            if lang == "ar"
            else f"Your return request for order {order_id} ({item_name}) meets rules [R1, R2]. "
            f"Because the refund amount ({amount_sar:.0f} SAR) exceeds the automatic approval limit of {max_auto_sar:.0f} SAR under rule [R6], "
            "your request has been escalated to a human supervisor for approval. We will notify you once approved."
        )
        return _finalize(
            action="ESCALATE",
            reply_text=reply,
            rule_ids=["R1", "R2", "R6"],
            escalation_code="ABOVE_THRESHOLD",
            next_status="escalated",
            summary=f"Rule R6 approval required: {order_id} ({item_name}) = {amount_sar:.0f} SAR > {max_auto_sar:.0f} SAR.",
        )

    # 13) Eligible auto-approval (R1, R2, R4)
    reply = (
        f"تم قبول طلب الإرجاع للطلب رقم {order_id} ({item_name}) بنجاح وفقاً للبنود [R1, R2, R4].\n"
        f"- مبلغ الاسترداد: {amount_sar:.0f} ر.س (SAR)\n"
        f"- مدة الاسترداد: خلال {refund_days} أيام عمل (الأحد–الخميس) إلى وسيلة الدفع الأصلية ({payment_method}).\n"
        "سيتم إرسال بوليصة الشحن المرتجع إليك قريباً. شكراً لتسوقك من المتجر السعودي (Demo Store KSA)."
        if lang == "ar"
        else f"Your return request for order {order_id} ({item_name}) has been approved under rules [R1, R2, R4].\n"
        f"- Refund amount: {amount_sar:.0f} SAR\n"
        f"- Refund timeline: Within {refund_days} business days (Sun–Thu) to your original payment method ({payment_method}).\n"
        "Your return shipping label will follow shortly. Thank you for shopping with Demo Store KSA."
    )
    return _finalize(
        action="APPROVE",
        reply_text=reply,
        rule_ids=["R1", "R2", "R4"],
        next_status="resolved",
    )


def handle_customer_message(
    phone: str,
    user_text: str,
    *,
    reference_date: date | None = None,
    persist: bool = True,
) -> PolicyDecision:
    previous_state = get_conversation(phone) if persist else None
    if _has_angry_legal_keyword(user_text):
        lang = _detect_language_fallback(user_text)
        guard_extracted = ExtractedMessage(
            language=lang,
            intent="return_request",
            order_id=_extract_order_id_regex(user_text),
            is_angry_or_legal=True,
            confidence=1.0,
        )
        return evaluate_extracted_message(
            phone=phone,
            user_text=user_text,
            extracted=guard_extracted,
            model_used="deterministic-guardrail",
            previous_state=previous_state,
            reference_date=reference_date,
            persist=persist,
        )
    try:
        extracted, model_used = extract_message_fields(user_text, previous_state=previous_state)
        return evaluate_extracted_message(
            phone=phone,
            user_text=user_text,
            extracted=extracted,
            model_used=model_used,
            previous_state=previous_state,
            reference_date=reference_date,
            persist=persist,
        )
    except (LLMExtractionError, Exception) as exc:
        lang = _detect_language_fallback(user_text)
        reply = (
            "نعتذر عن حدوث خلل تقني مؤقت أثناء معالجة طلبك. "
            "تم تحويل رسالتك تلقائياً إلى فريق الدعم البشري للمتابعة معك في أقرب وقت."
            if lang == "ar"
            else "We apologize for a temporary technical issue while processing your request. "
            "Your message has been automatically escalated to our human support team for follow-up."
        )
        esc_id = None
        if persist:
            try:
                esc_id = create_escalation(
                    phone,
                    order_id=previous_state.get("order_id") if previous_state else None,
                    reason_code="SYSTEM_FAILURE",
                    summary=f"SYSTEM_FAILURE: {type(exc).__name__}: {str(exc)[:180]}",
                    language=lang,
                )
            except Exception:
                pass
        return PolicyDecision(
            action="ESCALATE",
            language=lang,
            reply_text=reply,
            escalation_code="SYSTEM_FAILURE",
            escalation_id=esc_id,
            model_used=None,
        )
