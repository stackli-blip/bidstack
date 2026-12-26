#!/usr/bin/env python3
"""BidStack dual-view pipeline report (stdlib only).

Reports active opportunities by BOTH Readiness Stage AND Due-Date Quarter, displaying
opportunity COUNT alongside DOLLAR VALUE (plus weighted pipeline = value * pwin) so a
single large long-shot cannot mask a thin quarter or under-positioned pipeline.

Input JSON format: list of objects (or {"opportunities": [...]}) with keys:
  id, name, stage (lead_id|qual|intel|post_rfp|submitted), due_quarter (e.g. "2027-Q1"),
  value_usd (number), pwin_pct (0-100, optional; defaults to 0 if unknown),
  target_close_days (optional int), gaps (optional list of {id, label, status:
  done|in_motion|blocking, owner_group, depends_on: [...], eta_days})

Usage:
  py bidstack_pipeline.py --selftest
  py bidstack_pipeline.py --input pipeline.json [--target-usd 5000000] [--json]
"""
import argparse
import collections
import json
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

STAGE_ORDER = ("lead_id", "qual", "intel", "post_rfp", "submitted")


def analyze_advance_gaps(opp):
    """Forward blocker-only critical-path analysis (clean-room KWP #3 pattern).

    Separates already-in-motion items (do not re-ask) from blocking gaps,
    computes critical-path duration over blocking dependencies, and flags when
    the earliest credible close exceeds target_close_days.
    """
    gaps = opp.get("gaps") or []
    if not gaps:
        return None
    by_id = {str(g["id"]): g for g in gaps if "id" in g}
    blocking = [g for g in gaps if str(g.get("status") or "").strip().lower() == "blocking"]
    in_motion = [g for g in gaps if str(g.get("status") or "").strip().lower() == "in_motion"]

    memo = {}
    visiting = set()

    def depth(gid):
        if gid in memo:
            return memo[gid]
        if gid in visiting or gid not in by_id:
            return 0.0
        g = by_id[gid]
        if str(g.get("status") or "").strip().lower() != "blocking":
            return 0.0
        visiting.add(gid)
        deps = [str(d) for d in (g.get("depends_on") or []) if str(d) in by_id]
        prev = max((depth(d) for d in deps), default=0.0)
        visiting.discard(gid)
        total = prev + float(g.get("eta_days") or 0.0)
        memo[gid] = total
        return total

    crit_days = round(max((depth(str(g["id"])) for g in blocking if "id" in g), default=0.0), 1)
    by_owner = collections.Counter(str(g.get("owner_group") or "unspecified") for g in blocking)
    target_days = opp.get("target_close_days")
    date_at_risk = (target_days is not None) and (crit_days > float(target_days))
    parallel_roots = [str(g.get("id")) for g in blocking if not any(str(d) in {str(b.get("id")) for b in blocking} for d in (g.get("depends_on") or []))]

    return {
        "id": opp.get("id"),
        "name": opp.get("name"),
        "blocking_count": len(blocking),
        "in_motion_count": len(in_motion),
        "critical_path_days": crit_days,
        "target_close_days": float(target_days) if target_days is not None else None,
        "date_at_risk": date_at_risk,
        "blocking_by_owner": dict(sorted(by_owner.items())),
        "next_parallel_unblockers": parallel_roots,
        "in_motion_labels": [str(g.get("label") or g.get("id")) for g in in_motion],
    }


def build_report(opps, target_usd=None):
    by_stage = collections.defaultdict(lambda: {"count": 0, "value_usd": 0.0, "weighted_usd": 0.0})
    by_quarter = collections.defaultdict(lambda: {"count": 0, "value_usd": 0.0, "weighted_usd": 0.0})
    total_val = 0.0
    total_weighted = 0.0
    largest = None
    gap_summaries = []

    for o in opps:
        val = float(o.get("value_usd") or 0.0)
        pwin = max(0.0, min(100.0, float(o.get("pwin_pct") or 0.0)))
        wt = val * (pwin / 100.0)
        st = str(o.get("stage") or "lead_id").strip().lower()
        q = str(o.get("due_quarter") or "UNSCHEDULED").strip()

        by_stage[st]["count"] += 1
        by_stage[st]["value_usd"] += val
        by_stage[st]["weighted_usd"] += wt

        by_quarter[q]["count"] += 1
        by_quarter[q]["value_usd"] += val
        by_quarter[q]["weighted_usd"] += wt

        total_val += val
        total_weighted += wt
        if largest is None or val > largest["value_usd"]:
            largest = {"id": o.get("id"), "name": o.get("name"), "value_usd": val}
        gs = analyze_advance_gaps(o)
        if gs is not None:
            gap_summaries.append(gs)

    concentration_pct = round((largest["value_usd"] / total_val) * 100.0, 1) if (largest and total_val > 0) else 0.0
    whale_warning = concentration_pct >= 50.0 and len(opps) > 1
    gap_usd = round(float(target_usd) - total_weighted, 2) if target_usd is not None else None

    ordered_stages = [s for s in STAGE_ORDER if s in by_stage] + sorted(s for s in by_stage if s not in STAGE_ORDER)
    return {
        "total_opportunities": len(opps),
        "total_value_usd": round(total_val, 2),
        "total_weighted_usd": round(total_weighted, 2),
        "target_usd": float(target_usd) if target_usd is not None else None,
        "target_gap_usd": gap_usd,
        "largest_opportunity": largest,
        "largest_share_pct": concentration_pct,
        "concentration_warning": whale_warning,
        "by_stage": {k: {"count": by_stage[k]["count"],
                         "value_usd": round(by_stage[k]["value_usd"], 2),
                         "weighted_usd": round(by_stage[k]["weighted_usd"], 2)} for k in ordered_stages},
        "by_quarter": {k: {"count": by_quarter[k]["count"],
                           "value_usd": round(by_quarter[k]["value_usd"], 2),
                           "weighted_usd": round(by_quarter[k]["weighted_usd"], 2)} for k in sorted(by_quarter)},
        "advance_gaps": gap_summaries,
    }


def _fmt(v):
    return f"${v:,.0f}"


def to_markdown(rep):
    md = [
        "# BidStack Dual-View Pipeline Report",
        "",
        f"- **Total Opportunities:** {rep['total_opportunities']}",
        f"- **Total Unweighted Value:** {_fmt(rep['total_value_usd'])}",
        f"- **Total Weighted Value (Value x PWin):** {_fmt(rep['total_weighted_usd'])}",
    ]
    if rep["target_usd"] is not None:
        status = "AHEAD" if rep["target_gap_usd"] <= 0 else "SHORTFALL"
        md.append(f"- **Target vs Weighted Pipeline:** {_fmt(rep['target_usd'])} target -> {status} ({_fmt(abs(rep['target_gap_usd']))})")
    if rep["concentration_warning"]:
        lg = rep["largest_opportunity"]
        md.append(f"- **Concentration Alert:** `{lg['name'] or lg['id']}` holds **{rep['largest_share_pct']}%** of pipeline dollars; check opportunity count below.")
    md += [
        "",
        "## View 1: By Readiness Stage (Positioning Health)",
        "",
        "| Stage | Count | Unweighted Value | Weighted Value |",
        "|---|---:|---:|---:|",
    ]
    for st, d in rep["by_stage"].items():
        md.append(f"| `{st}` | {d['count']} | {_fmt(d['value_usd'])} | {_fmt(d['weighted_usd'])} |")
    md += [
        "",
        "## View 2: By Due-Date Quarter (Calendar Load)",
        "",
        "| Quarter | Count | Unweighted Value | Weighted Value |",
        "|---|---:|---:|---:|",
    ]
    for q, d in rep["by_quarter"].items():
        md.append(f"| `{q}` | {d['count']} | {_fmt(d['value_usd'])} | {_fmt(d['weighted_usd'])} |")
    if rep.get("advance_gaps"):
        md += [
            "",
            "## View 3: Critical-Path Advance Gaps (Blocker-Only)",
            "",
            "| Opportunity | Blocking | In Motion | Critical Path (d) | Target (d) | Date Risk | Start Now |",
            "|---|---:|---:|---:|---:|---|---|",
        ]
        for gs in rep["advance_gaps"]:
            tgt = f"{gs['target_close_days']:.0f}" if gs["target_close_days"] is not None else "-"
            risk = "**AT RISK**" if gs["date_at_risk"] else "OK"
            roots = ", ".join(gs["next_parallel_unblockers"]) or "-"
            md.append(f"| `{gs['name'] or gs['id']}` | {gs['blocking_count']} | {gs['in_motion_count']} | {gs['critical_path_days']:.1f} | {tgt} | {risk} | {roots} |")
    return "\n".join(md) + "\n"


def _selftest():
    opps = [
        {"id": "O1", "name": "Mega IDIQ", "stage": "lead_id", "due_quarter": "2027-Q2", "value_usd": 10_000_000, "pwin_pct": 15},
        {"id": "O2", "name": "County Cyber", "stage": "intel", "due_quarter": "2027-Q1", "value_usd": 2_000_000, "pwin_pct": 60,
         "target_close_days": 14,
         "gaps": [
             {"id": "G1", "label": "Security DDQ", "status": "blocking", "owner_group": "internal_security", "eta_days": 10},
             {"id": "G2", "label": "Legal redline", "status": "blocking", "owner_group": "internal_legal", "depends_on": ["G1"], "eta_days": 7},
             {"id": "G3", "label": "Pricing signoff", "status": "blocking", "owner_group": "internal_pricing", "eta_days": 5},
             {"id": "G4", "label": "Exec sponsor email", "status": "in_motion", "owner_group": "customer", "eta_days": 2},
         ]},
        {"id": "O3", "name": "State Portal", "stage": "post_rfp", "due_quarter": "2027-Q1", "value_usd": 1_500_000, "pwin_pct": 70},
        {"id": "O4", "name": "City Task Order", "stage": "submitted", "due_quarter": "2026-Q4", "value_usd": 500_000, "pwin_pct": 50},
    ]
    rep = build_report(opps, target_usd=5_000_000)
    gs = rep["advance_gaps"][0] if rep["advance_gaps"] else {}
    ok = (
        rep["total_opportunities"] == 4
        and rep["total_value_usd"] == 14_000_000.0
        and rep["total_weighted_usd"] == 4_000_000.0
        and rep["target_gap_usd"] == 1_000_000.0
        and rep["concentration_warning"] is True
        and rep["by_quarter"]["2027-Q1"]["count"] == 2
        and rep["by_stage"]["intel"]["value_usd"] == 2_000_000.0
        and gs.get("critical_path_days") == 17.0
        and gs.get("date_at_risk") is True
        and gs.get("in_motion_count") == 1
        and set(gs.get("next_parallel_unblockers") or []) == {"G1", "G3"}
    )
    print(f"SELFTEST {'PASS' if ok else 'FAIL'}  (n={rep['total_opportunities']}, unweighted={_fmt(rep['total_value_usd'])}, weighted={_fmt(rep['total_weighted_usd'])}, whale={rep['largest_share_pct']}%)")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--input", help="JSON file of opportunities")
    ap.add_argument("--target-usd", type=float)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        raise SystemExit(_selftest())
    if not args.input:
        raise SystemExit("need --input (or --selftest)")
    data = json.load(open(args.input, encoding="utf-8"))
    opps = data["opportunities"] if isinstance(data, dict) else data
    rep = build_report(opps, target_usd=args.target_usd)
    print(json.dumps(rep, indent=2) if args.json else to_markdown(rep))


if __name__ == "__main__":
    main()
