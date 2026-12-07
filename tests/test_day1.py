import hashlib
import hmac
import json
from fastapi.testclient import TestClient
from src.api import app
from src.database import init_db


def _sign(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def test_webhook_verification_success_and_failure(monkeypatch):
    monkeypatch.setenv("META_VERIFY_TOKEN", "test_verify_123")
    client = TestClient(app)

    ok = client.get(
        "/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "test_verify_123", "hub.challenge": "998877"},
    )
    assert ok.status_code == 200
    assert ok.text == "998877"

    bad = client.get(
        "/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "998877"},
    )
    assert bad.status_code == 403


def test_post_rejects_invalid_signature(monkeypatch, tmp_path):
    monkeypatch.setenv("META_APP_SECRET", "super_secret")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    init_db()
    client = TestClient(app)

    res = client.post(
        "/webhook",
        content=b'{"entry": []}',
        headers={"X-Hub-Signature-256": "sha256=badsignature", "Content-Type": "application/json"},
    )
    assert res.status_code == 403


def test_post_deduplicates_meta_message_id(monkeypatch, tmp_path):
    monkeypatch.setenv("META_APP_SECRET", "super_secret")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    init_db()

    sent_calls = []

    def fake_send(to_phone: str, text: str):
        sent_calls.append((to_phone, text))
        return {"ok": True}

    monkeypatch.setattr("src.api.send_whatsapp_text", fake_send)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "id": "wamid.TEST_UNIQUE_001",
                                    "from": "201000000000",
                                    "type": "text",
                                    "text": {"body": "مرحبا"},
                                }
                            ]
                        }
                    }
                ]
            }
        ],
    }
    raw = json.dumps(payload).encode("utf-8")
    sig = _sign(raw, "super_secret")
    client = TestClient(app)

    r1 = client.post("/webhook", content=raw, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})
    r2 = client.post("/webhook", content=raw, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert len(sent_calls) == 1
