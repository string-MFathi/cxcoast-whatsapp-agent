from datetime import date
from fastapi.testclient import TestClient
from src.api import app
from src.database import init_db, list_escalations
from src.llm_client import LLMExtractionError
from src.policy_engine import evaluate_extracted_message, handle_customer_message
from src.schemas import ExtractedMessage

REF_DATE = date(2026, 12, 7)


def _setup_db(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "day2.db"))
    init_db()


def test_r1_r2_r4_auto_approve_ar(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    ext = ExtractedMessage(
        language="ar",
        intent="return_request",
        order_id="KSA-1001",
        item_condition="unworn_with_tags",
    )
    res = evaluate_extracted_message(
        phone="966500000001",
        user_text="أبي أرجع KSA-1001 جديد ببطاقاته",
        extracted=ext,
        model_used="mock",
        reference_date=REF_DATE,
    )
    assert res.action == "APPROVE"
    assert res.rule_ids == ["R1", "R2", "R4"]
    assert "280 ر.س (SAR)" in res.reply_text
    assert "7 أيام عمل" in res.reply_text


def test_r1_reject_outside_14_calendar_days_en(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    ext = ExtractedMessage(
        language="en",
        intent="return_request",
        order_id="KSA-1002",
        item_condition="unworn_with_tags",
    )
    res = evaluate_extracted_message(
        phone="966500000002",
        user_text="Return KSA-1002 unworn",
        extracted=ext,
        model_used="mock",
        reference_date=REF_DATE,
    )
    assert res.action == "REJECT"
    assert res.rule_ids == ["R1"]
    assert "14-calendar-day" in res.reply_text


def test_r3_reject_non_returnable_category(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    ext = ExtractedMessage(
        language="ar",
        intent="return_request",
        order_id="KSA-1003",
        item_condition="unworn_with_tags",
    )
    res = evaluate_extracted_message(
        phone="966500000003",
        user_text="أبغى أرجع KSA-1003",
        extracted=ext,
        model_used="mock",
        reference_date=REF_DATE,
    )
    assert res.action == "REJECT"
    assert res.rule_ids == ["R3"]


def test_r2_reject_used_item(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    ext = ExtractedMessage(
        language="en",
        intent="return_request",
        order_id="KSA-1005",
        item_condition="used_or_washed",
    )
    res = evaluate_extracted_message(
        phone="966500000004",
        user_text="I wore it once",
        extracted=ext,
        model_used="mock",
        reference_date=REF_DATE,
    )
    assert res.action == "REJECT"
    assert res.rule_ids == ["R2"]


def test_r5_damaged_item_escalates_exception_request(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    ext = ExtractedMessage(
        language="ar",
        intent="return_request",
        order_id="KSA-1005",
        item_condition="damaged_or_wrong",
        mentions_damaged_or_wrong=True,
    )
    res = evaluate_extracted_message(
        phone="966500000005",
        user_text="الحذاء وصلني مقطوع وتالف KSA-1005",
        extracted=ext,
        model_used="mock",
        reference_date=REF_DATE,
    )
    assert res.action == "ESCALATE"
    assert res.escalation_code == "EXCEPTION_REQUEST"
    assert res.rule_ids == ["R5"]
    assert res.escalation_id is not None


def test_r6_above_500_sar_escalates_above_threshold(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    ext = ExtractedMessage(
        language="ar",
        intent="return_request",
        order_id="KSA-1004",
        item_condition="unworn_with_tags",
    )
    res = evaluate_extracted_message(
        phone="966500000006",
        user_text="أرجع KSA-1004 جديد",
        extracted=ext,
        model_used="mock",
        reference_date=REF_DATE,
    )
    assert res.action == "ESCALATE"
    assert res.escalation_code == "ABOVE_THRESHOLD"
    assert "R6" in res.rule_ids


def test_angry_legal_guardrail_overrides_llm(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    ext = ExtractedMessage(
        language="ar",
        intent="return_request",
        order_id="KSA-1001",
        is_angry_or_legal=False,
    )
    res = evaluate_extracted_message(
        phone="966500000007",
        user_text="بشتكيكم لوزارة التجارة على طول!",
        extracted=ext,
        model_used="mock",
        reference_date=REF_DATE,
    )
    assert res.action == "ESCALATE"
    assert res.escalation_code == "ANGRY_OR_LEGAL"


def test_out_of_policy_escalates(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    ext = ExtractedMessage(language="en", intent="other")
    res = evaluate_extracted_message(
        phone="966500000008",
        user_text="Do you have job openings in Riyadh?",
        extracted=ext,
        model_used="mock",
        reference_date=REF_DATE,
    )
    assert res.action == "ESCALATE"
    assert res.escalation_code == "OUT_OF_POLICY"


def test_missing_info_escalates_after_two_clarifications(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    phone = "966500000009"
    ext = ExtractedMessage(language="ar", intent="return_request", order_id=None)

    monkeypatch.setattr(
        "src.policy_engine.extract_message_fields",
        lambda text, previous_state=None: (ext, "mock"),
    )

    r1 = handle_customer_message(phone, "أبغى أرجع طلبي", reference_date=REF_DATE)
    r2 = handle_customer_message(phone, "ما أعرف رقم الطلب", reference_date=REF_DATE)
    r3 = handle_customer_message(phone, "لسه ما لقيته", reference_date=REF_DATE)

    assert r1.action == "CLARIFY"
    assert r2.action == "CLARIFY"
    assert r3.action == "ESCALATE"
    assert r3.escalation_code == "MISSING_INFO"


def test_fail_closed_system_failure(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)

    def _boom(*args, **kwargs):
        raise LLMExtractionError("simulated outage")

    monkeypatch.setattr("src.policy_engine.extract_message_fields", _boom)
    res = handle_customer_message("966500000010", "أبي أرجع KSA-1001", reference_date=REF_DATE)

    assert res.action == "ESCALATE"
    assert res.escalation_code == "SYSTEM_FAILURE"
    assert len(list_escalations("pending")) == 1


def test_web_chat_endpoints(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    ext = ExtractedMessage(
        language="en",
        intent="return_request",
        order_id="KSA-1001",
        item_condition="unworn_with_tags",
    )
    monkeypatch.setattr(
        "src.policy_engine.extract_message_fields",
        lambda text, previous_state=None: (ext, "mock-model"),
    )

    client = TestClient(app)
    page = client.get("/web-chat")
    assert page.status_code == 200
    assert "Demo Store KSA" in page.text

    resp = client.post("/api/web-chat", json={"session_id": "s1", "message": "Return KSA-1001 unworn"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["action"] == "APPROVE"
    assert data["rule_ids"] == ["R1", "R2", "R4"]


def test_angry_legal_survives_llm_outage(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)

    def _boom(*args, **kwargs):
        raise LLMExtractionError("simulated 429 outage")

    monkeypatch.setattr("src.policy_engine.extract_message_fields", _boom)
    res = handle_customer_message(
        "966500000011",
        "انتم نصابين وبشتكيكم لوزارة التجارة!",
        reference_date=REF_DATE,
    )
    assert res.action == "ESCALATE"
    assert res.escalation_code == "ANGRY_OR_LEGAL"
    assert res.model_used == "deterministic-guardrail"
