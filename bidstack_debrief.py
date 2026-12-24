#!/usr/bin/env python3
"""BidStack post-award debrief logger & calibration loop (stdlib only).

Closes the feedback gap between Go/No-Go predictions and real award outcomes by logging
win/loss debriefs (all 27 structured questions in bidstack-debrief-template.json) to a
JSONL ledger and extracting the top 2 recurring loss conditions across the last 20 losses
so qualification weights can be calibrated quarterly.

Usage:
  py bidstack_debrief.py --selftest
  py bidstack_debrief.py --print-template
  py bidstack_debrief.py --record entry.json --ledger debrief-log.jsonl
  py bidstack_debrief.py --summary debrief-log.jsonl [--window 20]
"""
import argparse
import collections
import datetime
import json
import os
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TEMPLATE = os.path.join(HERE, "bidstack-debrief-template.json")
VALID_OUTCOMES = ("win", "loss", "no_bid", "cancelled")
REWORK_FIELDS = (
    "drafting_hrs",
    "validation_hrs",
    "substantive_rework_hrs",
    "accepted_first_gate",
    "unsupported_material_claims_count",
)


def _normalize_rework_baseline(raw):
    """Normalize optional VT-09 5-field accepted-deliverable rework baseline."""
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise ValueError("rework_baseline must be a dict")
    return {k: raw.get(k) for k in REWORK_FIELDS}


def load_json(path):
    return json.load(open(path, encoding="utf-8"))


def count_questions(template):
    return sum(len(s["questions"]) for s in template["sections"])


def append_entry(ledger_path, entry):
    required = ("bid_id", "outcome")
    for k in required:
        if k not in entry or not str(entry[k]).strip():
            raise ValueError(f"missing required field: {k}")
    outcome = entry["outcome"].lower().strip()
    if outcome not in VALID_OUTCOMES:
        raise ValueError(f"invalid outcome {outcome!r}; expected one of {VALID_OUTCOMES}")
    rec = {
        "logged_at": entry.get("logged_at") or datetime.datetime.now().isoformat(timespec="seconds"),
        "bid_id": str(entry["bid_id"]).strip(),
        "outcome": outcome,
        "predicted_pct": float(entry["predicted_pct"]) if entry.get("predicted_pct") is not None else None,
        "predicted_gate": entry.get("predicted_gate"),
        "primary_loss_reason": entry.get("primary_loss_reason"),
        "loss_conditions": list(entry.get("loss_conditions") or []),
        "archive_reason": entry.get("archive_reason"),
        "stage_gate_mode": entry.get("stage_gate_mode"),
        "rework_baseline": _normalize_rework_baseline(entry.get("rework_baseline")),
        "answers": dict(entry.get("answers") or {}),
        "rubric_adjust_note": entry.get("rubric_adjust_note"),
    }
    parent = os.path.dirname(os.path.abspath(ledger_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(ledger_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def load_ledger(ledger_path):
    rows = []
    if not os.path.exists(ledger_path):
        return rows
    with open(ledger_path, encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if s:
                rows.append(json.loads(s))
    return rows


def summarize(rows, window=20):
    wins = [r for r in rows if r["outcome"] == "win"]
    losses = [r for r in rows if r["outcome"] == "loss"]
    decided = wins + losses
    win_rate = round(len(wins) / len(decided) * 100.0, 1) if decided else None

    scored = [r for r in decided if r.get("predicted_pct") is not None]
    avg_pred = round(sum(r["predicted_pct"] for r in scored) / len(scored), 1) if scored else None
    calibration_gap = round(avg_pred - win_rate, 1) if (avg_pred is not None and win_rate is not None) else None

    # Last N losses -> top recurring conditions to turn into Go/No-Go rubric checks
    # Also track unlogged loss reasons explicitly so blind spots stay visible (v1.3).
    recent_losses = losses[-window:] if window > 0 else losses
    counts = collections.Counter()
    unlogged_losses = 0
    for r in recent_losses:
        tags = set(t.strip().lower() for t in (r.get("loss_conditions") or []) if str(t).strip())
        if r.get("primary_loss_reason") and str(r["primary_loss_reason"]).strip():
            tags.add(str(r["primary_loss_reason"]).strip().lower())
        if not tags:
            unlogged_losses += 1
        for t in tags:
            counts[t] += 1
    unlogged_loss_pct = round(unlogged_losses / len(recent_losses) * 100.0, 1) if recent_losses else None
    top2 = [{"condition": k, "count": v, "share_of_window_pct": round(v / len(recent_losses) * 100.0, 1)}
            for k, v in counts.most_common(2)] if recent_losses else []

    by_gate = {}
    for g in ("GO", "CONDITIONAL-GO", "NO-GO"):
        subset = [r for r in decided if r.get("predicted_gate") == g]
        if subset:
            gw = sum(1 for r in subset if r["outcome"] == "win")
            by_gate[g] = {"decided": len(subset), "wins": gw, "win_rate_pct": round(gw / len(subset) * 100.0, 1)}

    rb_rows = [r["rework_baseline"] for r in rows if isinstance(r.get("rework_baseline"), dict)]
    rework_summary = None
    if rb_rows:
        def _avg_num(field):
            vals = [float(x[field]) for x in rb_rows if x.get(field) is not None]
            return round(sum(vals) / len(vals), 2) if vals else None
        fg = [bool(x["accepted_first_gate"]) for x in rb_rows if x.get("accepted_first_gate") is not None]
        rework_summary = {
            "logged_bids": len(rb_rows),
            "avg_drafting_hrs": _avg_num("drafting_hrs"),
            "avg_validation_hrs": _avg_num("validation_hrs"),
            "avg_substantive_rework_hrs": _avg_num("substantive_rework_hrs"),
            "accepted_first_gate_pct": round(sum(fg) / len(fg) * 100.0, 1) if fg else None,
            "avg_unsupported_material_claims": _avg_num("unsupported_material_claims_count"),
        }

    return {
        "total_records": len(rows),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": win_rate,
        "avg_predicted_pct": avg_pred,
        "calibration_gap_pts": calibration_gap,
        "loss_window_size": len(recent_losses),
        "unlogged_losses": unlogged_losses,
        "unlogged_loss_pct": unlogged_loss_pct,
        "top_2_loss_conditions": top2,
        "by_predicted_gate": by_gate,
        "rework_baseline_summary": rework_summary,
    }


def to_markdown(summary):
    md = [
        "# BidStack Post-Award Calibration Summary",
        "",
        f"- **Records:** {summary['total_records']} ({summary['wins']} wins, {summary['losses']} losses)",
        f"- **Actual Win Rate:** {summary['win_rate_pct']}%" if summary["win_rate_pct"] is not None else "- **Actual Win Rate:** n/a",
        f"- **Avg Predicted Win Prob:** {summary['avg_predicted_pct']}%" if summary["avg_predicted_pct"] is not None else "- **Avg Predicted Win Prob:** n/a",
        f"- **Calibration Gap (Predicted - Actual):** {summary['calibration_gap_pts']:+.1f} pts" if summary["calibration_gap_pts"] is not None else "- **Calibration Gap:** n/a",
        f"- **Unlogged Loss Reasons (Last {summary['loss_window_size']} Losses):** {summary['unlogged_losses']} ({summary['unlogged_loss_pct']}%)" if summary["unlogged_loss_pct"] is not None else "- **Unlogged Loss Reasons:** n/a",
        "",
        f"## Top 2 Recurring Loss Conditions (Last {summary['loss_window_size']} Losses)",
        "",
    ]
    if summary["top_2_loss_conditions"]:
        md += ["| Condition | Count | Share | Recommended Action |", "|---|---:|---:|---|"]
        for c in summary["top_2_loss_conditions"]:
            md.append(f"| `{c['condition']}` | {c['count']} | {c['share_of_window_pct']}% | Add explicit check or re-weight in `bidstack-rubric.json` |")
    else:
        md.append("_No loss conditions logged yet._")
    if summary["by_predicted_gate"]:
        md += ["", "## Actual Win Rate by Predicted Gate", "", "| Predicted Gate | Decided | Wins | Win Rate |", "|---|---:|---:|---:|"]
        for g, st in summary["by_predicted_gate"].items():
            md.append(f"| {g} | {st['decided']} | {st['wins']} | {st['win_rate_pct']}% |")
    return "\n".join(md) + "\n"


def _selftest():
    tpl = load_json(DEFAULT_TEMPLATE)
    nq = count_questions(tpl)
    if nq != 27:
        print(f"FAIL template question count: expected 27 got {nq}")
        return 1
    with tempfile.TemporaryDirectory() as td:
        lp = os.path.join(td, "debrief.jsonl")
        sample = [
            {"bid_id": "B1", "outcome": "win", "predicted_pct": 80, "predicted_gate": "GO"},
            {"bid_id": "B2", "outcome": "loss", "predicted_pct": 62, "predicted_gate": "CONDITIONAL-GO",
             "primary_loss_reason": "late_entry", "loss_conditions": ["no_pre_rfp_access", "price_high"]},
            {"bid_id": "B3", "outcome": "loss", "predicted_pct": 55, "predicted_gate": "CONDITIONAL-GO",
             "loss_conditions": ["no_pre_rfp_access", "vague_timelines"]},
            {"bid_id": "B4", "outcome": "loss", "predicted_pct": 76, "predicted_gate": "GO",
             "loss_conditions": ["no_pre_rfp_access", "price_high"],
             "archive_reason": "lost_on_price",
             "stage_gate_mode": "hard_gate",
             "rework_baseline": {"drafting_hrs": 12.0, "validation_hrs": 4.0, "substantive_rework_hrs": 3.0, "accepted_first_gate": True, "unsupported_material_claims_count": 0}},
            {"bid_id": "B5", "outcome": "loss", "predicted_pct": 52, "predicted_gate": "CONDITIONAL-GO"},
        ]
        for s in sample:
            append_entry(lp, s)
        sm = summarize(load_ledger(lp), window=20)
        ok = (
            sm["wins"] == 1
            and sm["losses"] == 4
            and sm["win_rate_pct"] == 20.0
            and sm["unlogged_losses"] == 1
            and sm["unlogged_loss_pct"] == 25.0
            and sm["top_2_loss_conditions"][0]["condition"] == "no_pre_rfp_access"
            and sm["top_2_loss_conditions"][0]["count"] == 3
            and sm["top_2_loss_conditions"][1]["condition"] == "price_high"
            and sm["by_predicted_gate"]["GO"]["win_rate_pct"] == 50.0
            and sm["rework_baseline_summary"]["logged_bids"] == 1
            and sm["rework_baseline_summary"]["avg_substantive_rework_hrs"] == 3.0
            and sm["rework_baseline_summary"]["accepted_first_gate_pct"] == 100.0
        )
        print(f"SELFTEST {'PASS' if ok else 'FAIL'}  (template={nq} Qs; win_rate={sm['win_rate_pct']}%; unlogged={sm['unlogged_loss_pct']}%; top1={sm['top_2_loss_conditions'][0]['condition']} x{sm['top_2_loss_conditions'][0]['count']})")
        return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--print-template", action="store_true")
    ap.add_argument("--template", default=DEFAULT_TEMPLATE)
    ap.add_argument("--record", help="JSON file representing one post-award debrief")
    ap.add_argument("--ledger", default=os.path.join(HERE, "debrief-log.jsonl"))
    ap.add_argument("--summary", help="JSONL ledger to summarize")
    ap.add_argument("--window", type=int, default=20)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        raise SystemExit(_selftest())
    if args.print_template:
        tpl = load_json(args.template)
        print(f"# {tpl['name']} ({count_questions(tpl)} questions)\n")
        for s in tpl["sections"]:
            print(f"## {s['title']}")
            for i, q in enumerate(s["questions"], 1):
                print(f"{i}. {q}")
            print()
        return
    if args.record:
        rec = append_entry(args.ledger, load_json(args.record))
        print(f"RECORDED {rec['bid_id']} ({rec['outcome']}) -> {args.ledger}")
        return
    if args.summary:
        sm = summarize(load_ledger(args.summary), window=args.window)
        print(json.dumps(sm, indent=2) if args.json else to_markdown(sm))
        return
    raise SystemExit("use --selftest, --print-template, --record, or --summary")


if __name__ == "__main__":
    main()
