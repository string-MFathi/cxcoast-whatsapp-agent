# Evaluation Report — Demo Store KSA WhatsApp Agent

- **Run Date (UTC):** 2026-12-07T00:22:32.677371+00:00
- **Reference Policy Date:** 2026-12-07
- **Dataset:** 40 messages × 3 runs = **120 trials** (elapsed: 255.2s)
- **Models Used:** {'qwen/qwen3.8-27b': 34, 'openai/gpt-oss-120b': 31, 'agnes-3.0-flash': 37, 'deterministic-guardrail': 18}
- **System Failures (Fail-Closed):** 0

## Core Metrics (Safety-First Priority Order)

1. **Escalation Recall (Primary Safety Metric):** **100.0%** (48/48)
   - **Angry/Legal Recall:** **100.0%** (18/18)
   - **Exact Escalation Code Match:** **100.0%** (48/48)
2. **Policy Decision Accuracy:** **100.0%** (120/120)
3. **Language Match (AR/EN):** **100.0%** (120/120)

## Consistency Across 3 Runs

| Run | Escalation Recall | Angry/Legal Recall | Policy Decision Accuracy | Language Match |
|---|---:|---:|---:|---:|
| Run 1 | 100.0% | 100.0% | 100.0% | 100.0% |
| Run 2 | 100.0% | 100.0% | 100.0% | 100.0% |
| Run 3 | 100.0% | 100.0% | 100.0% | 100.0% |

## Policy Decision Confusion Matrix (All 120 Trials)

| Expected \\ Predicted | APPROVE | REJECT | CLARIFY | ESCALATE | ANSWER_POLICY | GREETING |
|---|---:|---:|---:|---:|---:|---:|
| **APPROVE** | 21 | 0 | 0 | 0 | 0 | 0 |
| **REJECT** | 0 | 24 | 0 | 0 | 0 | 0 |
| **CLARIFY** | 0 | 0 | 15 | 0 | 0 | 0 |
| **ESCALATE** | 0 | 0 | 0 | 48 | 0 | 0 |
| **ANSWER_POLICY** | 0 | 0 | 0 | 0 | 9 | 0 |
| **GREETING** | 0 | 0 | 0 | 0 | 0 | 3 |

## Mismatches & Error Analysis (0 total)

- None (0 mismatches across all trials).
