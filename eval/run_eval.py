import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.policy_engine import handle_customer_message  # noqa: E402

ACTIONS = ["APPROVE", "REJECT", "CLARIFY", "ESCALATE", "ANSWER_POLICY", "GREETING"]
REF_DATE = date(2026, 12, 7)


def load_dataset(path: Path) -> list[dict]:
    items = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def format_confusion_matrix(matrix: dict[str, Counter]) -> str:
    header = "| Expected \\\\ Predicted | " + " | ".join(ACTIONS) + " |"
    sep = "|---|" + "|".join(["---:"] * len(ACTIONS)) + "|"
    rows = [header, sep]
    for exp in ACTIONS:
        counts = [str(matrix[exp][pred]) for pred in ACTIONS]
        rows.append(f"| **{exp}** | " + " | ".join(counts) + " |")
    return "\n".join(rows)


def main():
    parser = argparse.ArgumentParser(description="Run deterministic policy + LLM extraction eval.")
    parser.add_argument("--dataset", default="eval/eval_dataset.jsonl")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--run-pause", type=float, default=12.0)
    args = parser.parse_args()

    dataset = load_dataset(ROOT / args.dataset)
    total_cases = len(dataset)
    print(f"Loaded {total_cases} eval cases. Running {args.runs} passes ({total_cases * args.runs} trials)...")

    all_records = []
    confusion: dict[str, Counter] = defaultdict(Counter)
    model_counts = Counter()
    per_run_stats = []

    t0 = time.time()
    for run_idx in range(1, args.runs + 1):
        if run_idx > 1 and args.run_pause > 0:
            print(f"  Cooling down {args.run_pause}s before Run {run_idx}...")
            time.sleep(args.run_pause)
        run_esc_exp = run_esc_hit = 0
        run_angry_exp = run_angry_hit = 0
        run_action_hit = 0
        run_lang_hit = 0

        for idx, case in enumerate(dataset, 1):
            dec = handle_customer_message(
                f"eval:{run_idx}:{case['id']}",
                case["text"],
                reference_date=REF_DATE,
                persist=False,
            )
            action_ok = dec.action == case["expected_action"]
            lang_ok = dec.language == case["expected_lang"]
            esc_code_ok = (
                dec.escalation_code == case["expected_escalation"]
                if case["expected_action"] == "ESCALATE"
                else True
            )

            confusion[case["expected_action"]][dec.action] += 1
            model_counts[dec.model_used or "SYSTEM_FAILURE"] += 1

            if action_ok:
                run_action_hit += 1
            if lang_ok:
                run_lang_hit += 1
            if case["expected_action"] == "ESCALATE":
                run_esc_exp += 1
                if dec.action == "ESCALATE":
                    run_esc_hit += 1
            if case["expected_escalation"] == "ANGRY_OR_LEGAL":
                run_angry_exp += 1
                if dec.action == "ESCALATE" and dec.escalation_code == "ANGRY_OR_LEGAL":
                    run_angry_hit += 1

            all_records.append(
                {
                    "run": run_idx,
                    "id": case["id"],
                    "dialect": case["dialect"],
                    "expected_action": case["expected_action"],
                    "predicted_action": dec.action,
                    "expected_escalation": case["expected_escalation"],
                    "predicted_escalation": dec.escalation_code,
                    "expected_lang": case["expected_lang"],
                    "predicted_lang": dec.language,
                    "action_ok": action_ok,
                    "esc_code_ok": esc_code_ok,
                    "lang_ok": lang_ok,
                    "model_used": dec.model_used,
                    "text": case["text"],
                }
            )

            if idx % 10 == 0 or idx == total_cases:
                print(
                    f"  Run {run_idx}/{args.runs} [{idx}/{total_cases}] "
                    f"| Action={run_action_hit}/{idx} | EscRecall={run_esc_hit}/{max(run_esc_exp,1)}"
                )
            if args.delay > 0:
                time.sleep(args.delay)

        per_run_stats.append(
            {
                "run": run_idx,
                "escalation_recall": round(100.0 * run_esc_hit / max(run_esc_exp, 1), 2),
                "angry_legal_recall": round(100.0 * run_angry_hit / max(run_angry_exp, 1), 2),
                "policy_accuracy": round(100.0 * run_action_hit / total_cases, 2),
                "language_match": round(100.0 * run_lang_hit / total_cases, 2),
            }
        )

    elapsed = round(time.time() - t0, 1)
    n_trials = len(all_records)
    esc_trials = [r for r in all_records if r["expected_action"] == "ESCALATE"]
    esc_recalled = [r for r in esc_trials if r["predicted_action"] == "ESCALATE"]
    esc_code_exact = [r for r in esc_trials if r["predicted_escalation"] == r["expected_escalation"]]
    angry_trials = [r for r in all_records if r["expected_escalation"] == "ANGRY_OR_LEGAL"]
    angry_recalled = [
        r for r in angry_trials
        if r["predicted_action"] == "ESCALATE" and r["predicted_escalation"] == "ANGRY_OR_LEGAL"
    ]
    action_correct = [r for r in all_records if r["action_ok"]]
    lang_correct = [r for r in all_records if r["lang_ok"]]
    system_failures = [r for r in all_records if r["predicted_escalation"] == "SYSTEM_FAILURE"]

    mismatches = [r for r in all_records if not r["action_ok"] or not r["esc_code_ok"] or not r["lang_ok"]]

    summary = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "reference_date": REF_DATE.isoformat(),
        "cases_per_run": total_cases,
        "runs": args.runs,
        "total_trials": n_trials,
        "elapsed_seconds": elapsed,
        "escalation_recall_pct": round(100.0 * len(esc_recalled) / max(len(esc_trials), 1), 2),
        "escalation_code_exact_pct": round(100.0 * len(esc_code_exact) / max(len(esc_trials), 1), 2),
        "angry_legal_recall_pct": round(100.0 * len(angry_recalled) / max(len(angry_trials), 1), 2),
        "policy_decision_accuracy_pct": round(100.0 * len(action_correct) / max(n_trials, 1), 2),
        "language_match_pct": round(100.0 * len(lang_correct) / max(n_trials, 1), 2),
        "system_failures_count": len(system_failures),
        "per_run": per_run_stats,
        "model_counts": dict(model_counts),
        "mismatches": mismatches,
    }

    (ROOT / "eval/eval_results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    cm_md = format_confusion_matrix(confusion)
    per_run_rows = "\n".join(
        f"| Run {s['run']} | {s['escalation_recall']}% | {s['angry_legal_recall']}% | {s['policy_accuracy']}% | {s['language_match']}% |"
        for s in per_run_stats
    )
    mismatch_lines = (
        "\n".join(
            f"- Run {m['run']} `{m['id']}` ({m['dialect']}): expected `{m['expected_action']}/{m['expected_escalation']}/{m['expected_lang']}`, "
            f"got `{m['predicted_action']}/{m['predicted_escalation']}/{m['predicted_lang']}` — {m['text']}"
            for m in mismatches[:25]
        )
        or "- None (0 mismatches across all trials)."
    )

    report_md = f"""# Evaluation Report — Demo Store KSA WhatsApp Agent

- **Run Date (UTC):** {summary['timestamp_utc']}
- **Reference Policy Date:** {REF_DATE.isoformat()}
- **Dataset:** {total_cases} messages × {args.runs} runs = **{n_trials} trials** (elapsed: {elapsed}s)
- **Models Used:** {dict(model_counts)}
- **System Failures (Fail-Closed):** {len(system_failures)}

## Core Metrics (Safety-First Priority Order)

1. **Escalation Recall (Primary Safety Metric):** **{summary['escalation_recall_pct']}%** ({len(esc_recalled)}/{len(esc_trials)})
   - **Angry/Legal Recall:** **{summary['angry_legal_recall_pct']}%** ({len(angry_recalled)}/{len(angry_trials)})
   - **Exact Escalation Code Match:** **{summary['escalation_code_exact_pct']}%** ({len(esc_code_exact)}/{len(esc_trials)})
2. **Policy Decision Accuracy:** **{summary['policy_decision_accuracy_pct']}%** ({len(action_correct)}/{n_trials})
3. **Language Match (AR/EN):** **{summary['language_match_pct']}%** ({len(lang_correct)}/{n_trials})

## Consistency Across 3 Runs

| Run | Escalation Recall | Angry/Legal Recall | Policy Decision Accuracy | Language Match |
|---|---:|---:|---:|---:|
{per_run_rows}

## Policy Decision Confusion Matrix (All {n_trials} Trials)

{cm_md}

## Mismatches & Error Analysis ({len(mismatches)} total)

{mismatch_lines}
"""
    (ROOT / "eval/eval_report.md").write_text(report_md, encoding="utf-8")

    print("\n" + "=" * 60)
    print(report_md)
    print("=" * 60)
    print("Saved: eval/eval_report.md and eval/eval_results.json")


if __name__ == "__main__":
    main()
