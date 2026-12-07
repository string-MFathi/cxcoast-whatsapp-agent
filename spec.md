# Technical Specification — Demo Store KSA WhatsApp Support Agent

## 1. Scope & Identity
- **Store:** Demo Store KSA (`المتجر السعودي`) — simulated clothing & footwear e-commerce store operating on sample orders (`config/sample_orders.json`).
- **Domain:** Returns & refunds support over Meta WhatsApp Cloud API (+ local `/web-chat` fallback and `/review` human approval dashboard).
- **Currency:** Explicitly **SAR (`ر.س`)** across policy, sample orders, and replies to avoid ambiguity across GCC currencies.
- **Languages & Tone:** Understands Gulf/Saudi Arabic, Egyptian Arabic, MSA, and English. Responds in polite, neutral Gulf-friendly MSA for Arabic inputs and clear English for English inputs (strict language match).

## 2. Policy Rules (`config/policy.yaml`)
- **Calendar vs. Business Days:** Return eligibility window is **14 calendar days** from delivery date (including weekends); refund processing is **7 business days** (Sunday–Thursday, excluding Friday, Saturday, and public holidays).
- **Rules R1–R6:**
  - `R1`: Return window — 14 calendar days from delivery.
  - `R2`: Item condition — unworn, unwashed, original packaging with all tags attached.
  - `R3`: Non-returnable exceptions — `underwear`, `swimwear`, `socks`, `final_sale`, `customized`.
  - `R4`: Refund timeline — within 7 business days to original payment method in SAR (`ر.س`).
  - `R5`: Damaged, defective, or wrong item — immediate escalation to human review (`EXCEPTION_REQUEST`).
  - `R6`: High-value refund threshold — refunds strictly above **500 SAR (`500 ر.س`)** require human supervisor approval (`ABOVE_THRESHOLD`).

## 3. Fail-Closed Architecture
1. **Webhook Security & Idempotency (`src/api.py`):**
   - `GET /webhook`: Verifies `hub.verify_token`.
   - `POST /webhook`: Validates `X-Hub-Signature-256` HMAC-SHA256 signature (`403` on mismatch) -> atomic deduplication via `UNIQUE(meta_message_id)` in SQLite -> immediate `200 OK` -> async execution in FastAPI `BackgroundTasks` wrapped in fail-closed `try/except`.
2. **Pre-LLM Safety Guardrail (`src/policy_engine.py`):**
   - High-risk legal/angry triggers (e.g., Ministry of Commerce / `وزارة التجارة`, consumer protection, lawyer/lawsuit, scam/fraud, chargeback) short-circuit before LLM invocation and escalate immediately as `ANGRY_OR_LEGAL`.
3. **Separation of Extraction & Decision (`src/schemas.py`, `src/llm_client.py`, `src/policy_engine.py`):**
   - The LLM performs **JSON structured extraction only**, validated strictly against Pydantic `ExtractedMessage`.
   - Pure Python evaluates `config/policy.yaml` + `config/sample_orders.json` + SQLite conversation state (max 2 clarifying questions) to produce deterministic `PolicyDecision` actions (`APPROVE`, `REJECT`, `CLARIFY`, `ESCALATE`, `ANSWER_POLICY`, `GREETING`).
4. **Six Explicit Escalation Codes:**
   - `OUT_OF_POLICY` — inquiry outside returns/refunds scope.
   - `MISSING_INFO` — missing/invalid Order ID or item condition after 2 clarifying questions.
   - `ANGRY_OR_LEGAL` — abusive language, legal threats, consumer protection, or chargeback.
   - `EXCEPTION_REQUEST` — damaged/wrong item (`R5`), explicit policy exception, or human-agent request.
   - `ABOVE_THRESHOLD` — eligible return above `500 SAR` (`R6`).
   - `SYSTEM_FAILURE` — LLM outage, malformed schema, or unhandled runtime error (polite apology + escalation; never guesses).

## 4. Storage & Privacy (`src/database.py`)
- SQLite in **WAL mode** with 3 tables:
  1. `processed_messages` (`meta_message_id UNIQUE`)
  2. `conversations` (`phone_hash PRIMARY KEY`, `phone_encrypted`, active turn state & `clarifying_questions_count`)
  3. `escalations` (`id`, `phone_hash`, `phone_encrypted`, `order_id`, `reason_code`, `summary`, `status`, `reviewer_note`)
- Phone numbers are indexed via `HMAC-SHA256` (`phone_hash`) and encrypted at rest using Fernet (`PHONE_ENCRYPTION_KEY`). The `/review` UI displays masked numbers only (e.g., `9665****123`).

## 5. Known POC Boundaries & Missing Before Production
- **In-Process Background Tasks:** FastAPI `BackgroundTasks` runs inside the web worker; production requires durable job queues (Redis/Celery, RQ, or SQS) with dead-letter queues and retries.
- **Meta 24-Hour Customer Service Window:** Free-form WhatsApp replies from `/review` only succeed within 24 hours of the customer's last message; outside 24 hours, pre-approved Meta Message Templates are required.
- **Meta Test Environment Limits:** Sandbox test numbers allow up to 5 verified recipient phone numbers until business verification and production number onboarding are completed.
- **Dashboard Authentication:** `/review` and `/web-chat` have no authentication or RBAC in this local POC; production requires SSO/JWT, role permissions, and audit trails.
- **Database Scaling:** SQLite WAL is single-node; multi-instance production deployments require PostgreSQL + Alembic migrations.
- **Observability & Secrets Management:** Production requires structured tracing (OpenTelemetry), centralized secret stores (AWS Secrets Manager / Vault), and rate-limit monitoring.
