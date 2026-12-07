from fastapi.testclient import TestClient
from src.api import app
from src.database import create_escalation, init_db


def _setup_db(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "review.db"))
    init_db()


def test_review_page_and_masked_phone(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    create_escalation(
        "966500000123",
        order_id="KSA-1004",
        reason_code="ABOVE_THRESHOLD",
        summary="750 SAR coat return",
        language="ar",
    )

    client = TestClient(app)
    html = client.get("/review")
    assert html.status_code == 200
    assert "Demo Store KSA" in html.text

    res = client.get("/api/escalations?status=pending")
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) == 1
    assert items[0]["channel"] == "whatsapp"
    assert items[0]["phone_masked"] == "9665****123"
    assert "966500000123" not in res.text


def test_approve_whatsapp_escalation_sends_message_and_blocks_duplicate(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    esc_id = create_escalation(
        "966500000123",
        order_id="KSA-1004",
        reason_code="ABOVE_THRESHOLD",
        summary="750 SAR coat return",
        language="ar",
    )

    sent_calls = []
    monkeypatch.setattr(
        "src.review.send_whatsapp_text",
        lambda phone, text: sent_calls.append((phone, text)) or {"ok": True},
    )

    client = TestClient(app)
    res = client.post(
        f"/api/escalations/{esc_id}/decision",
        json={"decision": "approved", "reviewer_note": "تم الاعتماد بنجاح"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["whatsapp_sent"] is True
    assert data["escalation"]["status"] == "approved"
    assert len(sent_calls) == 1
    assert sent_calls[0][0] == "966500000123"
    assert "KSA-1004" in sent_calls[0][1]
    assert "SAR" in sent_calls[0][1]

    # Duplicate decision must be blocked with 409
    dup = client.post(
        f"/api/escalations/{esc_id}/decision",
        json={"decision": "rejected"},
    )
    assert dup.status_code == 409


def test_reject_web_escalation_updates_without_whatsapp(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    esc_id = create_escalation(
        "web:demo-1",
        order_id="KSA-1002",
        reason_code="EXCEPTION_REQUEST",
        summary="Outside 14-day window",
        language="en",
    )

    called = False

    def _should_not_call(*args, **kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr("src.review.send_whatsapp_text", _should_not_call)

    client = TestClient(app)
    res = client.post(
        f"/api/escalations/{esc_id}/decision",
        json={"decision": "rejected", "reviewer_note": "Exceeded 14 calendar days."},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["whatsapp_sent"] is False
    assert data["escalation"]["status"] == "rejected"
    assert called is False
    assert "KSA-1002" in data["reply_text"]


def test_whatsapp_send_failure_still_updates_db(monkeypatch, tmp_path):
    _setup_db(monkeypatch, tmp_path)
    esc_id = create_escalation(
        "966500000123",
        order_id="KSA-1004",
        reason_code="ABOVE_THRESHOLD",
        summary="Over 500 SAR",
        language="en",
    )

    def _fail(*args, **kwargs):
        raise RuntimeError("Outside 24h window")

    monkeypatch.setattr("src.review.send_whatsapp_text", _fail)

    client = TestClient(app)
    res = client.post(
        f"/api/escalations/{esc_id}/decision",
        json={"decision": "approved"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["escalation"]["status"] == "approved"
    assert data["whatsapp_sent"] is False
    assert "Outside 24h window" in data["whatsapp_error"]
