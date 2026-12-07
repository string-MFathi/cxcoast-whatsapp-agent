# Demo Store KSA — Deterministic WhatsApp Support Agent

A fail-closed WhatsApp customer support agent for a simulated Saudi clothing & footwear store (**Demo Store KSA / المتجر السعودي**), handling bilingual (Arabic & English) return and refund inquiries over **Meta WhatsApp Cloud API**.

> **Engineering Principle:** Policy decisions do **not** depend on the LLM. The LLM is strictly restricted to Pydantic-validated JSON extraction, while a deterministic Python engine enforces `config/policy.yaml` rules (`R1–R6`) and six explicit fail-closed escalation codes. Extraction accuracy is measured empirically via a 120-trial evaluation suite (`eval/`).

---

## Architecture

```mermaid
flowchart TD
    WA[Customer on WhatsApp] -->|HTTPS POST + X-Hub-Signature-256| NG[ngrok Fixed Domain / Tunnel]
    NG --> API[FastAPI Webhook Gateway<br/>src/api.py]
    API -->|Verify HMAC-SHA256<br/>Invalid -> 403| DEDUPE[SQLite Atomic Dedupe<br/>processed_messages UNIQUE]
    DEDUPE -->|200 OK Immediate| BG[BackgroundTasks Worker<br/>Fail-Closed try/except]
    BG --> GUARD{Pre-LLM Safety Guardrail<br/>Angry / Legal Keywords?}
    GUARD -->|Yes| ESC1[Immediate ESCALATE<br/>ANGRY_OR_LEGAL]
    GUARD -->|No| LLM[LLM Structured Extractor<br/>src/llm_client.py + Pydantic]
    LLM -->|API / Schema Error| ESC2[Fail-Closed ESCALATE<br/>SYSTEM_FAILURE]
    LLM -->|Validated ExtractedMessage| ENGINE[Deterministic Policy Engine<br/>src/policy_engine.py + policy.yaml]
    ENGINE --> DB[(SQLite WAL Mode<br/>conversations, escalations<br/>Fernet-encrypted phones)]
    ENGINE --> REPLY[Meta Graph API Client<br/>src/whatsapp_client.py]
    REPLY --> WA

    SUP[Human Supervisor] --> REV[Review Dashboard<br/>GET /review]
    REV -->|Approve / Reject + Note| DB
    REV -->|Notify within 24h window| REPLY
    TEST[Local Evaluator / Fallback] --> WC[Backup Web Chat<br/>GET /web-chat]
    WC --> ENGINE
```

---

## Key Features

- **Real Meta WhatsApp Cloud API Integration:** Full bidirectional webhook (`GET /webhook`, `POST /webhook`), HMAC-SHA256 signature verification (`403` on tampered payloads), atomic message deduplication, and permanent System User Token support.
- **Deterministic Policy Engine (`config/policy.yaml`):**
  - Explicit **SAR (`ر.س`)** currency across all amounts and replies.
  - Explicit distinction between **14 calendar days** (return window) and **7 business days** (Sun–Thu refund processing).
  - Numbered rules **`R1`–`R6`** cited directly in customer replies.
  - Multi-turn conversation memory in SQLite with a strict cap of **2 clarifying questions** before escalating (`MISSING_INFO`).
- **6 Fail-Closed Escalation Codes:** `OUT_OF_POLICY`, `MISSING_INFO`, `ANGRY_OR_LEGAL`, `EXCEPTION_REQUEST`, `ABOVE_THRESHOLD` (> 500 SAR), and `SYSTEM_FAILURE`.
- **Human-in-the-Loop Review Dashboard (`/review`):** Lists pending escalations with masked phone numbers (`9665****123`), prevents duplicate decisions (`409 Conflict`), updates SQLite, and sends approval/rejection updates straight to the customer's WhatsApp.
- **Backup Web Chat (`/web-chat`):** Runs the exact same policy engine and database for rapid local testing and demos.
- **Privacy by Design:** Customer phone numbers are hashed (`HMAC-SHA256`) for lookup and encrypted at rest using `Fernet`.

---

## Evaluation Results (40 Messages × 3 Runs = 120 Trials)

Evaluated across Gulf/Saudi Arabic, Egyptian Arabic, MSA, and English (`eval/eval_dataset.jsonl`), including 6 angry/legal test cases and 10 other escalation cases per run, at **zero API cost during testing on free-tier model quotas**.

### Error-Driven Iteration (Safety First)
1. **Initial Run (Baseline):** Achieved **100% logic accuracy on all 97 non-error responses**, but rapid bursts (`0.25s` delay) triggered upstream `429 Too Many Requests` and `300`-token JSON truncation on reasoning fallbacks, causing 23 fail-closed `SYSTEM_FAILURE` escalations and dropping exact `ANGRY_OR_LEGAL` recall to **72.22%**.
2. **Fixes Applied:**
   - Moved deterministic `ANGRY_OR_LEGAL` safety guardrail **ahead of LLM extraction** so legal/angry escalations survive complete LLM outages.
   - Increased `max_tokens` to `1024` and added a single `4s` backoff retry on `429` before failing closed.
   - Added polite eval pacing (`--delay 1.0 --run-pause 12`).

### Post-Fix Metrics (Priority Order)

| Priority | Metric | Result (3 Runs / 120 Trials) |
|---|---|---:|
| **1 (Safety)** | **Escalation Recall** | **100.0%** (48/48) |
| **1a (Safety)** | **Angry / Legal Exact Recall** | **100.0%** (18/18) |
| **1b (Safety)** | **Exact Escalation Code Match** | **100.0%** (48/48) |
| **2** | **Policy Decision Accuracy** | **100.0%** (120/120) |
| **3** | **Language Match (AR / EN)** | **100.0%** (120/120) |
| — | **System Failures (Fail-Closed)** | **0** |

### Policy Decision Confusion Matrix (120 Trials)

| Expected \ Predicted | APPROVE | REJECT | CLARIFY | ESCALATE | ANSWER_POLICY | GREETING |
|---|---:|---:|---:|---:|---:|---:|
| **APPROVE** | 21 | 0 | 0 | 0 | 0 | 0 |
| **REJECT** | 0 | 24 | 0 | 0 | 0 | 0 |
| **CLARIFY** | 0 | 0 | 15 | 0 | 0 | 0 |
| **ESCALATE** | 0 | 0 | 0 | 48 | 0 | 0 |
| **ANSWER_POLICY** | 0 | 0 | 0 | 0 | 9 | 0 |
| **GREETING** | 0 | 0 | 0 | 0 | 0 | 3 |

### Evaluation Scope & Caveats
- **Synthetic Single-Turn Dataset:** The 40 evaluation messages, policy (`config/policy.yaml`), and orders (`config/sample_orders.json`) are author-created sample data evaluated in single-turn trials without a separate held-out test set.
- **Dialect Register:** Arabic dialect comprehension (Saudi/Gulf, Egyptian, MSA) is exercised across inputs, while output dialect/register tone is verified manually rather than scored automatically.

Full generated reports are saved in `eval/eval_report.md` and `eval/eval_results.json`.

---

## Quick Start (Local)

```bash
# 1. Clone and create virtual environment
git clone https://github.com/string-MFathi/cxcoast-whatsapp-agent.git
cd cxcoast-whatsapp-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Configure environment
cp .env.example .env
# Fill in Meta WhatsApp credentials, LLM API key (Groq or local OpenAI-compatible router),
# and generate PHONE_ENCRYPTION_KEY:
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# 3. Run automated tests (19 deterministic tests, no network required)
pytest -v

# 4. Start the server
uvicorn src.api:app --reload --port 8001

# 5. Expose webhook (in a second terminal)
ngrok http --url=<your-fixed-domain>.ngrok-free.dev 8001
```

### Key Endpoints
- `GET /health` — Service health & active LLM model.
- `GET /webhook` & `POST /webhook` — Meta WhatsApp Cloud API webhook.
- `GET /web-chat` — Local backup web chat with 5 quick-test presets.
- `GET /review` — Human supervisor escalation review & approval dashboard.

### Run Evaluation Suite
```bash
python3 eval/run_eval.py --runs 3 --delay 1.0 --run-pause 12
```

### Run with Docker
```bash
docker build -t cxcoast-whatsapp-agent .
docker run --env-file .env -p 8001:8001 cxcoast-whatsapp-agent
```

---

## Sample Orders for Testing (`config/sample_orders.json`)

| Order ID | Item | Category | Amount (SAR) | Delivered | Expected Policy Behavior (as of 2026-12-07) |
|---|---|---|---:|---|---|
| `KSA-1001` | Men's Winter Jacket | `outerwear` | 280 SAR | 2026-12-03 | `APPROVE` (`R1, R2, R4`) if unworn with tags |
| `KSA-1002` | Running Sneakers | `footwear` | 350 SAR | 2026-11-15 | `REJECT` (`R1` — 22 calendar days > 14) |
| `KSA-1003` | Cotton Socks Pack | `socks` | 95 SAR | 2026-12-04 | `REJECT` (`R3` — non-returnable hygiene item) |
| `KSA-1004` | Luxury Wool Coat | `outerwear` | 750 SAR | 2026-12-04 | `ESCALATE` (`ABOVE_THRESHOLD` / `R6` > 500 SAR) |
| `KSA-1005` | Classic Leather Shoes | `footwear` | 420 SAR | 2026-12-05 | `APPROVE` (`R1, R2, R4`) or `ESCALATE` (`R5` if damaged) |
| `KSA-1006` | Evening Dress | `dresses` | 620 SAR | 2026-11-10 | `REJECT` (`R1` — outside 14-day window) |

---

## Project Structure

```text
cxcoast-whatsapp-agent/
├── config/
│   ├── policy.yaml             # Authoritative return/refund rules (R1–R6, SAR)
│   └── sample_orders.json      # Sample KSA orders covering all policy branches
├── eval/
│   ├── eval_dataset.jsonl      # 40 bilingual/multi-dialect evaluation messages
│   ├── run_eval.py             # Multi-run evaluator (Recall, Accuracy, Confusion Matrix)
│   ├── eval_report.md          # Generated markdown summary report
│   └── eval_results.json       # Raw machine-readable trial logs
├── src/
│   ├── api.py                  # FastAPI webhook, signature check, dedupe, /web-chat
│   ├── config.py               # Dynamic environment settings loader
│   ├── database.py             # SQLite WAL, 3 tables, Fernet phone encryption
│   ├── llm_client.py           # OpenAI-compatible JSON extractor + fallback + 429 retry
│   ├── policy_engine.py        # Pre-LLM guardrail + deterministic R1–R6 engine
│   ├── review.py               # /review supervisor dashboard & approval API
│   └── whatsapp_client.py      # Meta WhatsApp Cloud API Graph client
├── tests/
│   ├── test_day1.py            # Webhook verify, 403 signature, deduplication
│   ├── test_day2.py            # R1–R6, 6 escalation codes, guardrail, /web-chat
│   └── test_day3_review.py     # /review masking, approval/rejection, 409 idempotency
├── Dockerfile
├── .env.example
├── requirements.txt
├── spec.md
└── README.md
```

---

## What's Missing Before Production (Honest POC Boundaries)

1. **Durable Background Queue:** In-process FastAPI `BackgroundTasks` will drop in-flight jobs on server restart. Production requires Redis/Celery or SQS with retry/backoff and a Dead-Letter Queue.
2. **Meta 24-Hour Service Window:** Supervisor replies sent from `/review` use free-form text, which Meta only delivers within 24 hours of the customer's last message. Beyond 24 hours, pre-approved **WhatsApp Message Templates** are required.
3. **Meta Sandbox Recipient Limit:** The test number only messages up to 5 registered numbers; production requires Business Verification and a dedicated production phone number.
4. **Authentication & RBAC:** `/review` and `/web-chat` are unauthenticated for local POC review. Production requires SSO/JWT login, role-based access control, and immutable audit logging.
5. **Database & Migrations:** SQLite WAL fits single-node POCs; multi-worker production requires PostgreSQL with Alembic schema migrations.
6. **Observability & Compliance:** Production needs OpenTelemetry tracing, secret rotation via a managed vault, and real OMS/ERP order API integration in place of `sample_orders.json`.
