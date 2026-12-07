import hashlib
import hmac
import logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from cryptography.fernet import Fernet
from src.config import settings

logger = logging.getLogger(__name__)

_EPHEMERAL_FERNET: Fernet | None = None


def _get_db_path() -> str:
    return os.getenv("DATABASE_PATH", settings.DATABASE_PATH)


def _get_fernet() -> Fernet:
    global _EPHEMERAL_FERNET
    key = os.getenv("PHONE_ENCRYPTION_KEY", settings.PHONE_ENCRYPTION_KEY).strip()
    if key and not key.startswith("your_"):
        return Fernet(key.encode("utf-8"))
    if _EPHEMERAL_FERNET is None:
        logger.warning("PHONE_ENCRYPTION_KEY is not set; using ephemeral key for this process.")
        _EPHEMERAL_FERNET = Fernet(Fernet.generate_key())
    return _EPHEMERAL_FERNET


def hash_phone(phone: str) -> str:
    secret = (os.getenv("PHONE_ENCRYPTION_KEY", settings.PHONE_ENCRYPTION_KEY) or "cxcoast-salt").encode("utf-8")
    return hmac.new(secret, phone.strip().encode("utf-8"), hashlib.sha256).hexdigest()


def encrypt_phone(phone: str) -> str:
    return _get_fernet().encrypt(phone.strip().encode("utf-8")).decode("utf-8")


def decrypt_phone(token: str) -> str:
    return _get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")


def get_connection() -> sqlite3.Connection:
    db_path = _get_db_path()
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db() -> None:
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS processed_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                meta_message_id TEXT UNIQUE NOT NULL,
                received_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                phone_hash TEXT PRIMARY KEY,
                phone_encrypted TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'ar',
                intent TEXT,
                order_id TEXT,
                item_condition TEXT,
                clarifying_questions_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                last_user_message TEXT,
                last_bot_reply TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS escalations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone_hash TEXT NOT NULL,
                phone_encrypted TEXT NOT NULL,
                order_id TEXT,
                reason_code TEXT NOT NULL,
                summary TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'ar',
                status TEXT NOT NULL DEFAULT 'pending',
                reviewer_note TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def mark_message_if_new(meta_message_id: str) -> bool:
    """Atomically insert meta_message_id. Returns True if new, False if duplicate."""
    if not meta_message_id:
        return False
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO processed_messages (meta_message_id, received_at) VALUES (?, ?)",
                (meta_message_id, _utc_now()),
            )
            conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False


def get_conversation(phone: str) -> dict[str, Any] | None:
    p_hash = hash_phone(phone)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM conversations WHERE phone_hash = ?", (p_hash,)
        ).fetchone()
    return dict(row) if row else None


def upsert_conversation(
    phone: str,
    *,
    language: str,
    intent: str | None,
    order_id: str | None,
    item_condition: str | None,
    clarifying_questions_count: int,
    status: str,
    last_user_message: str,
    last_bot_reply: str,
) -> None:
    p_hash = hash_phone(phone)
    p_enc = encrypt_phone(phone)
    now = _utc_now()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO conversations (
                phone_hash, phone_encrypted, language, intent, order_id,
                item_condition, clarifying_questions_count, status,
                last_user_message, last_bot_reply, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(phone_hash) DO UPDATE SET
                phone_encrypted=excluded.phone_encrypted,
                language=excluded.language,
                intent=excluded.intent,
                order_id=excluded.order_id,
                item_condition=excluded.item_condition,
                clarifying_questions_count=excluded.clarifying_questions_count,
                status=excluded.status,
                last_user_message=excluded.last_user_message,
                last_bot_reply=excluded.last_bot_reply,
                updated_at=excluded.updated_at
            """,
            (
                p_hash,
                p_enc,
                language,
                intent,
                order_id,
                item_condition,
                clarifying_questions_count,
                status,
                last_user_message,
                last_bot_reply,
                now,
            ),
        )
        conn.commit()


def create_escalation(
    phone: str,
    *,
    order_id: str | None,
    reason_code: str,
    summary: str,
    language: str,
) -> int:
    p_hash = hash_phone(phone)
    p_enc = encrypt_phone(phone)
    now = _utc_now()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO escalations (
                phone_hash, phone_encrypted, order_id, reason_code,
                summary, language, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (p_hash, p_enc, order_id, reason_code, summary, language, now, now),
        )
        conn.commit()
        return int(cursor.lastrowid)


def list_escalations(status: str | None = None) -> list[dict[str, Any]]:
    with get_connection() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM escalations WHERE status = ? ORDER BY id DESC", (status,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM escalations ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def update_escalation_status(
    escalation_id: int, status: str, reviewer_note: str = ""
) -> dict[str, Any] | None:
    now = _utc_now()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE escalations
            SET status = ?, reviewer_note = ?, updated_at = ?
            WHERE id = ?
            """,
            (status, reviewer_note, now, escalation_id),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM escalations WHERE id = ?", (escalation_id,)
        ).fetchone()
    return dict(row) if row else None


def get_escalation(escalation_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM escalations WHERE id = ?", (escalation_id,)
        ).fetchone()
    return dict(row) if row else None
