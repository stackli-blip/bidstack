#!/usr/bin/env python3
"""BidStack local-playbook clause & NDA deviation router (stdlib only).

Clean-room pattern inspired by Apache-2.0 contract/NDA triage workflows. Evaluates
observed clause trigger tags against a local playbook JSON (default:
bidstack-clause-playbook.template.json), checks cross-clause interaction traps,
and routes each item plus the overall document to GREEN / YELLOW / RED.

Not legal advice; outputs routing checklists and fallback talking points for counsel.

Input JSON format:
  {
    "document": "Sample MSA / NDA",
    "clauses": [
      {"clause_id": "limitation_of_liability", "triggers": ["cap_above_12mo_fees"]},
      {"clause_id": "nda_traps", "triggers": ["non_solicit_embedded"]}
    ]
  }

Usage:
  py bidstack_clause_triage.py --selftest
  py bidstack_clause_triage.py --input clauses.json [--playbook bidstack-clause-playbook.template.json] [--json]
"""
import argparse
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PLAYBOOK = os.path.join(HERE, "bidstack-clause-playbook.template.json")
TIER_RANK = {"GREEN": 0, "YELLOW": 1, "RED": 2}


def triage_clauses(doc, playbook):
    pb_map = {c["id"]: c for c in playbook.get("clauses", [])}
    seen_pairs = set()
    items = []
    overall = "GREEN"
    unknown_ids = []

    for entry in doc.get("clauses", []):
        cid = str(entry.get("clause_id") or "").strip()
        triggers = [str(t).strip() for t in (entry.get("triggers") or []) if str(t).strip()]
        if cid not in pb_map:
            unknown_ids.append(cid)
            items.append({
                "clause_id": cid,
                "label": cid,
                "tier": "YELLOW",
                "matched_red": [],
                "matched_yellow": [],
                "unrecognized_triggers": triggers,
                "fallback": "Clause not in local playbook; route to contracts/legal for classification.",
            })
            if TIER_RANK["YELLOW"] > TIER_RANK[overall]:
                overall = "YELLOW"
            continue

        spec = pb_map[cid]
        reds = set(spec.get("red_triggers") or [])
        yellows = set(spec.get("yellow_triggers") or [])
        m_red = sorted(t for t in triggers if t in reds)
        m_yel = sorted(t for t in triggers if t in yellows)
        m_unk = sorted(t for t in triggers if t not in reds and t not in yellows)

        for t in triggers:
            seen_pairs.add(f"{cid}:{t}")

        if m_red:
            tier = "RED"
        elif m_yel or m_unk:
            tier = "YELLOW"
        else:
            tier = "GREEN"

        if TIER_RANK[tier] > TIER_RANK[overall]:
            overall = tier

        items.append({
            "clause_id": cid,
            "label": spec.get("label", cid),
            "tier": tier,
            "matched_red": m_red,
            "matched_yellow": m_yel,
            "unrecognized_triggers": m_unk,
            "standard": spec.get("standard", ""),
            "fallback": spec.get("fallback", ""),
        })

    interactions = []
    for ix in playbook.get("cross_clause_interactions", []):
        req = set(ix.get("when_all_present") or [])
        if req and req.issubset(seen_pairs):
            sev = str(ix.get("severity") or "YELLOW").upper()
            if sev not in TIER_RANK:
                sev = "YELLOW"
            if TIER_RANK[sev] > TIER_RANK[overall]:
                overall = sev
            interactions.append({
                "id": ix.get("id"),
                "severity": sev,
                "matched_pairs": sorted(req),
                "note": ix.get("note", ""),
            })

    return {
        "document": doc.get("document") or "unnamed",
        "overall_tier": overall,
        "routing_guidance": playbook.get("tiers", {}).get(overall, ""),
        "counts": {
            "GREEN": sum(1 for i in items if i["tier"] == "GREEN"),
            "YELLOW": sum(1 for i in items if i["tier"] == "YELLOW"),
            "RED": sum(1 for i in items if i["tier"] == "RED"),
        },
        "unknown_clause_ids": unknown_ids,
        "cross_clause_alerts": interactions,
        "items": items,
    }


def to_markdown(res):
    lines = [
        f"# Clause & NDA Playbook Triage: {res['document']}",
        "",
        f"- **Overall Route:** **`{res['overall_tier']}`** ({res['routing_guidance']})",
        f"- **Counts:** `GREEN {res['counts']['GREEN']}` | `YELLOW {res['counts']['YELLOW']}` | `RED {res['counts']['RED']}`",
        "- *Disclaimer: Operational routing aid only; not legal advice.*",
        "",
        "| Clause | Tier | Red / Yellow / Unknown Triggers | Fallback / Note |",
        "|---|---|---|---|",
    ]
    for it in res["items"]:
        trigs = []
        if it["matched_red"]:
            trigs.append("RED: " + ", ".join(it["matched_red"]))
        if it["matched_yellow"]:
            trigs.append("YELLOW: " + ", ".join(it["matched_yellow"]))
        if it["unrecognized_triggers"]:
            trigs.append("UNK: " + ", ".join(it["unrecognized_triggers"]))
        t_str = "; ".join(trigs) if trigs else "standard position"
        lines.append(f"| `{it['clause_id']}` ({it['label']}) | **`{it['tier']}`** | {t_str} | {it['fallback']} |")
    if res["cross_clause_alerts"]:
        lines += ["", "## Cross-Clause Interaction Alerts", ""]
        for ix in res["cross_clause_alerts"]:
            lines.append(f"- **`{ix['severity']}` `{ix['id']}`**: {ix['note']} (pairs: {', '.join(ix['matched_pairs'])})")
    return "\n".join(lines) + "\n"


def _selftest():
    pb = json.load(open(DEFAULT_PLAYBOOK, encoding="utf-8"))
    green_doc = {"document": "Clean Mutual NDA", "clauses": [{"clause_id": "nda_traps", "triggers": []}]}
    r_g = triage_clauses(green_doc, pb)

    mix_doc = {
        "document": "Sample Buyer MSA",
        "clauses": [
            {"clause_id": "limitation_of_liability", "triggers": ["cap_above_12mo_fees"]},
            {"clause_id": "indemnification", "triggers": ["indemnify_any_breach"]},
            {"clause_id": "unknown_clause", "triggers": ["odd_term"]},
        ],
    }
    r_m = triage_clauses(mix_doc, pb)
    ok = (
        r_g["overall_tier"] == "GREEN"
        and r_m["overall_tier"] == "RED"
        and r_m["counts"]["RED"] == 1
        and r_m["counts"]["YELLOW"] == 2
        and len(r_m["cross_clause_alerts"]) == 1
        and r_m["cross_clause_alerts"][0]["id"] == "indemnity_bypasses_cap"
    )
    print(f"SELFTEST {'PASS' if ok else 'FAIL'} (clean={r_g['overall_tier']}, mix={r_m['overall_tier']}, alerts={len(r_m['cross_clause_alerts'])})")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--input", help="JSON file of observed clause triggers")
    ap.add_argument("--playbook", default=DEFAULT_PLAYBOOK)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        raise SystemExit(_selftest())
    if not args.input:
        raise SystemExit("need --input (or --selftest)")
    pb = json.load(open(args.playbook, encoding="utf-8"))
    doc = json.load(open(args.input, encoding="utf-8"))
    res = triage_clauses(doc, pb)
    print(json.dumps(res, indent=2) if args.json else to_markdown(res))


if __name__ == "__main__":
    main()
