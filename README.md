# Demo Store KSA — Deterministic WhatsApp Support Agent

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Async%20Webhook-009688?logo=fastapi&logoColor=white)
![Pydantic](https://img.shields.io/badge/Pydantic-Strict%20Extraction-E92063?logo=pydantic&logoColor=white)
![Tests](https://img.shields.io/badge/Pytest-19%2F19%20Passed-2EA043)
![Eval](https://img.shields.io/badge/Policy%20Eval-120%2F120%20(100%25)-2EA043)

A production-minded Proof of Concept for a bilingual (**Arabic / English**) WhatsApp returns & refunds support agent built for Saudi e-commerce operations (**SAR**, **Asia/Riyadh** timezone, Sun–Thu business days).

**Core Architectural Principle:** The LLM is never allowed to make policy decisions, calculate dates, or improvise refunds. Its sole responsibility is structured JSON extraction via Pydantic (`ExtractedMessage`). Every business rule, safety guardrail, and escalation path is enforced deterministically in Python.

---

## System Architecture

```mermaid
flowchart LR
    A[WhatsApp User] --> B[Meta Cloud API Webhook]
    B --> C{HMAC-SHA256 &<br/>SQLite WAL Dedup}
    C -->|Invalid Signature| X[403 Forbidden]
    C -->|New Message| D{Pre-LLM Guardrail<br/>Angry / Legal}
    D -->|Match| E[Immediate Escalation<br/>ANGRY_OR_LEGAL]
    D -->|Clean| F[LLM Extractor<br/>Pydantic Schema Only]
    F -->|Error / Timeout| G[Fail-Closed Fallback<br/>SYSTEM_FAILURE]
    F -->|Structured JSON| H[Deterministic Policy Engine<br/>policy.yaml R1–R6]
    H -->|APPROVE / REJECT / CLARIFY| I[WhatsApp Reply<br/>Matching User Language]
    H -->|ESCALATE| J[(SQLite Encrypted Queue<br/>Fernet Phone Encryption)]
    J --> K[Human-in-the-Loop Dashboard<br/>/review]
    K -->|Approve / Reject + Note| I
```

---

## Key Engineering Highlights

* **Strict Separation of Concerns:** `src/llm_client.py` extracts structured fields into `ExtractedMessage` (`src/schemas.py`), while `src/policy_engine.py` evaluates `config/policy.yaml` rules (`R1`–`R6`) purely in Python and cites the exact rule IDs in every response.
* **Pre-LLM Safety Guardrail:** Angry or legal-threat keywords (e.g., Ministry of Commerce / fraud threats) are intercepted *before* invoking the LLM and routed straight to `ANGRY_OR_LEGAL`—continuing to work even during a full LLM outage.
* **Fail-Closed Reliability:** Any model timeout, malformed JSON, or unexpected runtime error triggers a polite bilingual apology and escalates as `SYSTEM_FAILURE`. The bot never guesses.
* **KSA Timezone & SLA Precision:** Return eligibility is calculated strictly in `Asia/Riyadh` (14 calendar days) while refund SLAs distinguish business days (7 business days, Sun–Thu) in `SAR`.
* **Webhook Security & Idempotency:** Every Meta webhook payload is verified via `X-Hub-Signature-256` (`src/security.py`, rejecting tampered requests with `403`), deduplicated in SQLite WAL mode (`mark_message_if_new`), and processed asynchronously via FastAPI `BackgroundTasks` after returning an immediate `200 OK`.
* **PII Protection at Rest:** Customer phone numbers are encrypted on disk using **Fernet** (`PHONE_ENCRYPTION_KEY`) and displayed masked in the review dashboard.

---

## Policy Rules & Escalation Matrix

Configured declaratively in [`config/policy.yaml`](config/policy.yaml) and tested against mock order records in [`config/sample_orders.json`](config/sample_orders.json):

| Rule / Code | Condition | Deterministic Action |
| :--- | :--- | :--- |
| **`R1`** | Delivery age > 14 calendar days (`Asia/Riyadh`) | Auto-**REJECT** (no human escalation) |
| **`R2`** | Item used / worn / missing original tags | Auto-**REJECT** |
| **`R3`** | Non-returnable product category | Auto-**REJECT** |
| **`R4`** | Eligible item ≤ 500 SAR | Auto-**APPROVE** (7 business days Sun–Thu refund SLA) |
| **`R5`** | Customer reports damaged/defective item | **ESCALATE** (`EXCEPTION_REQUEST`) |
| **`R6`** | Eligible return > 500 SAR auto-approval threshold | **ESCALATE** (`ABOVE_THRESHOLD`) |
| **`ANGRY_OR_LEGAL`** | Pre-LLM angry/legal keyword trigger | Immediate **ESCALATE** (bypasses LLM) |
| **`OUT_OF_POLICY`** | Non-return inquiry (e.g., job openings) | **ESCALATE** |
| **`MISSING_INFO`** | Missing/invalid order ID after 2 clarification turns | **ESCALATE** (prevents infinite loops) |
| **`SYSTEM_FAILURE`** | LLM or internal error | Fail-closed **ESCALATE** |

---

## Live Walkthrough (Meta WhatsApp Cloud API)

### 1. Bilingual Policy Execution, Guardrails & Live Human Approval
Real end-to-end WhatsApp conversation demonstrating Arabic auto-approval (`KSA-1001`, 280 SAR), English auto-approval (`KSA-1005`, 420 SAR), out-of-scope escalation (`OUT_OF_POLICY`), two-turn clarification cap (`MISSING_INFO`), high-value escalation above 500 SAR (`KSA-1004`, 750 SAR), and live supervisor approval dispatched back to WhatsApp:

| Part 1: AR/EN Approvals & Out-of-Scope | Part 2: Clarification Cap, >500 SAR & Live Approval |
| :---: | :---: |
| ![WhatsApp Live Demo Part 1](docs/images/whatsapp-live-demo.png) | ![WhatsApp Live Demo Part 2](docs/images/whatsapp-live-demo1.png) |

### 2. Human-in-the-Loop Escalation Dashboard (`/review`)
Local supervisor interface showing masked customer phone numbers, an explicit POC production-boundary banner, pending escalation cards, optional supervisor notes, and real-time WhatsApp dispatch confirmation:

![Human-in-the-Loop Review Dashboard](docs/images/review-dashboard.png)

---

## Verification & Evaluation Evidence

All quality claims are backed by raw, reproducible artifacts committed directly in this repository:

| Check | Result | Scope & Notes | Verifiable Artifacts |
| :--- | :---: | :--- | :--- |
| **Unit & Integration Tests** | **19 / 19 Passed** | Webhook HMAC validation, deduplication, `R1–R6` rules, pre-LLM angry/legal guardrail (survives LLM outage), fail-closed behavior, `/review` HITL workflow & phone masking | [`docs/pytest_report.txt`](docs/pytest_report.txt) |
| **Policy & Routing Evaluation** | **120 / 120 (100%)** | 40 synthetic single-turn Arabic/English test cases × 3 runs after moving the angry/legal guardrail pre-LLM | [`eval_report.md`](eval/eval_report.md) · [`eval_results.json`](eval/eval_results.json) · [`eval_dataset.jsonl`](eval/eval_dataset.jsonl) |

![Automated Test Suite Output](docs/images/tests-and-eval.png)

> **Evaluation Transparency:** The 40-case evaluation suite is an author-written, single-turn synthetic dataset designed to stress-test policy boundaries (`R1–R6`), Arabic/English parity, and escalation accuracy—not a substitute for live multi-turn production traffic monitoring.

---

## Project Structure

```text
cxcoast-whatsapp-agent/
├── config/
│   ├── policy.yaml              # Declarative store policy (limits, rules R1–R6, SLA)
│   └── sample_orders.json       # Mock KSA orders for local testing & demos
├── docs/
│   ├── images/                  # Live WhatsApp, /review UI, and pytest screenshots
│   └── pytest_report.txt        # Raw verifiable pytest output (19/19 passed)
├── eval/
│   ├── eval_dataset.jsonl       # 40 bilingual test cases
│   ├── eval_report.md           # Human-readable evaluation summary
│   ├── eval_results.json        # Machine-readable evaluation metrics
│   └── run_eval.py              # Reproducible multi-run evaluation runner
├── src/
│   ├── api.py                   # FastAPI app, Meta webhook, /health, /web-chat
│   ├── config.py                # Environment & settings loader
│   ├── database.py              # SQLite WAL setup, deduplication & encrypted escalations
│   ├── llm_client.py            # OpenAI-compatible structured extraction client
│   ├── policy_engine.py         # Pre-LLM guardrail, Asia/Riyadh math & R1–R6 engine
│   ├── review.py                # HITL /review HTML UI & escalation decision endpoints
│   ├── schemas.py               # Pydantic ExtractedMessage schema
│   ├── security.py              # Meta X-Hub-Signature-256 HMAC & Fernet encryption
│   └── whatsapp_client.py       # Meta WhatsApp Cloud API outbound messaging
├── tests/
│   ├── test_day1.py             # Webhook verification, HMAC security & deduplication
│   ├── test_day2.py             # Policy rules R1–R6, guardrails, fail-closed & web-chat
│   └── test_day3_review.py      # /review UI, phone masking & HITL WhatsApp notifications
├── .env.example                 # Required environment variables template
├── Dockerfile                   # Containerized deployment setup
├── requirements.txt             # Pinned Python dependencies
└── spec.md                      # Detailed technical & product specification
```

---

## Quick Start

### 1. Environment Setup
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```
Configure `.env` with your Meta Cloud API credentials (`META_ACCESS_TOKEN`, `META_PHONE_NUMBER_ID`, `META_APP_SECRET`, `META_VERIFY_TOKEN`), OpenAI-compatible LLM settings, and a generated Fernet key (`PHONE_ENCRYPTION_KEY`):
```bash
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### 2. Run the Server
```bash
uvicorn src.api:app --port 8001
```

| Endpoint | Description |
| :--- | :--- |
| `GET /health` | Service status and active LLM model check |
| `GET / POST /webhook` | Meta WhatsApp Cloud API verification & incoming message receiver |
| `GET /review` | Human-in-the-Loop escalation dashboard (Approve/Reject + WhatsApp notify) |
| `GET /web-chat` | Local fallback chat UI for testing without Meta Cloud API |

### 3. Reproduce Tests & Evaluation
```bash
pytest -v
python eval/run_eval.py
```

### 4. Run with Docker
```bash
docker build -t cxcoast-whatsapp-agent .
docker run --env-file .env -p 8001:8001 cxcoast-whatsapp-agent
```

---

## What's Missing Before Production

This repository is intentionally scoped as a clean, inspectable POC. Moving to production traffic requires:

1. **Authentication & RBAC on `/review`:** Add SSO/JWT authentication and audit-log actor identity before exposing the review dashboard beyond localhost.
2. **Meta Approved Message Templates:** Free-form WhatsApp replies from `/review` only succeed inside Meta's 24-hour customer service window; delayed human approvals require pre-approved Meta templates.
3. **Database & Queue Scaling:** Replace SQLite WAL + FastAPI `BackgroundTasks` with PostgreSQL + a persistent job queue (Redis/Celery or SQS) with retry/dead-letter handling.
4. **Live OMS/ERP Integration:** Replace `config/sample_orders.json` with authenticated order-management API calls and idempotent refund execution.
5. **Observability & Multi-Turn Evals:** Add structured metrics/tracing (OpenTelemetry), rate limiting, and continuous evaluation on anonymized real multi-turn transcripts.