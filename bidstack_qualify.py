#!/usr/bin/env python3
"""BidStack qualify engine (do-now #7) — RFx in -> pre-qualification GATE + weighted bid/no-bid score +
GNG gate + compliance checklist + first-pass response outline.

Ports ProposalBrain's fit-engine pattern (weighted-rubric -> threshold -> structured JSON report) to the
RFP pursuit decision. Two complementary halves of a real bid/no-bid, run in order:
  1. PRE-QUALIFICATION GATE (bidstack-gate.json) — the legacy 7-phase pass/fail SCREEN (reconstructed by
     LLM-Vision from the legacy Bid/No-Bid decision-flow diagram). Screens OUT opportunities that fail a hard
     qualifying gate before any point-scoring. Verdict: QUALIFIED / QUALIFIED-WITH-CONDITIONS / DISQUALIFIED
     (or MGMT-OVERRIDE-REVIEW when a No-Bid would strategically hurt other business).
  2. WIN-PROBABILITY SCORE (bidstack-rubric.json) — the 7 weighted factors from Daniel's Excel, with the GNG
     thresholds (>=75 Go / 50-74 Conditional / <50 No-Go). The factor ratings are the bid manager's judgment.
BidStack adds the automation the spreadsheets never had: deterministic gate + score, a COMPLIANCE CHECKLIST
auto-extracted from the RFP text (every shall/must/required clause), and a first-pass RESPONSE OUTLINE.
RFP text comes from an .md/.txt/.html file (do-now #8, marker-pdf/markitdown turns a PDF RFP into .md).

Usage:
  py bidstack_qualify.py --selftest
  py bidstack_qualify.py --rfp "<rfp.md>" --ratings ratings.json [--gate gate-answers.json] [--out out_dir]
  py bidstack_qualify.py --rfp "<rfp.md>"            # compliance + outline only (no ratings/gate)
ratings.json      = {"customer_relations":4,...}                       (0-5 per factor id in the rubric)
gate-answers.json = {"qualification":{"primary":true}, "pricing":{"primary":false,"remediation":true}, ...,
                     "strategic_impact":false}                         (per phase id in the gate; see bidstack-gate.json)
"""
import os, re, sys, json, argparse
try: sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception: pass
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RUBRIC = os.path.join(HERE, "bidstack-rubric.json")
DEFAULT_GATE   = os.path.join(HERE, "bidstack-gate.json")

# mandatory-requirement cues for the compliance scan (case-insensitive, word-boundary)
_MANDATORY = re.compile(r"\b(shall|must|is required to|are required to|required to|mandatory|at a minimum|"
                        r"the (?:offeror|vendor|contractor|bidder) (?:shall|must|will))\b", re.I)
_STD_TABS = ["Executive Summary", "Technical Approach / Solution", "Management Approach & Staffing",
             "Past Performance / References", "Pricing / Cost Proposal", "Compliance Matrix (this checklist)",
             "Required Forms, Certs & Attachments"]


def load_rubric(path):
    return json.load(open(path, encoding="utf-8"))


def score_opportunity(rubric, ratings):
    """Weighted bid/no-bid score (0-100) from 0-5 factor ratings. Returns (pct, breakdown, gate)."""
    factors = rubric["factors"]
    total_w = sum(f["weight"] for f in factors) or 1
    earned = 0.0
    breakdown = []
    for f in factors:
        r = ratings.get(f["id"])
        if r is None:
            breakdown.append({"factor": f["name"], "rating": None, "weight": f["weight"], "contribution": None, "note": "NOT RATED"})
            continue
        r = max(0, min(5, float(r)))
        contrib = (r / 5.0) * f["weight"]
        earned += contrib
        breakdown.append({"factor": f["name"], "rating": r, "weight": f["weight"], "contribution": round(contrib, 1)})
    rated = [b for b in breakdown if b["rating"] is not None]
    # percentage is of the FULL rubric weight (an unrated factor counts as 0 — you can't bid on unknowns)
    pct = round(earned / total_w * 100, 1)
    th = rubric["thresholds"]
    gate = "GO" if pct >= th["go"] else ("CONDITIONAL-GO" if pct >= th["conditional_go"] else "NO-GO")
    return pct, breakdown, gate, len(rated), len(factors)


def run_gate(gate_def, answers):
    """Legacy 7-phase pre-qualification screen. answers = {phase_id: {'primary': bool, 'remediation': bool}} plus an
    optional top-level {'strategic_impact': bool} risk-override. Returns (verdict, phase_results, override_used).
    Per phase: primary Yes = PASS; primary No + remediation Yes = PASS-WITH-REMEDIATION; else FAIL.
    Overall: any FAIL -> DISQUALIFIED (or MGMT-OVERRIDE-REVIEW if strategic_impact); any remediation used ->
    QUALIFIED-WITH-CONDITIONS; else QUALIFIED."""
    results, any_fail, any_remed = [], False, False
    for ph in gate_def["phases"]:
        a = answers.get(ph["id"]) or {}
        primary = bool(a.get("primary", False))
        has_remed = ph.get("remediation") is not None
        if primary:
            status = "PASS"
        elif has_remed and bool(a.get("remediation")):
            status = "PASS-WITH-REMEDIATION"; any_remed = True
        else:
            status = "FAIL"; any_fail = True
        results.append({"phase": ph["name"], "id": ph["id"], "status": status,
                        "question": ph["primary"],
                        "remediation": ph.get("remediation") if status == "PASS-WITH-REMEDIATION" else None})
    override_id = gate_def.get("risk_override", {}).get("id", "strategic_impact")
    override = bool(answers.get(override_id, False))
    if any_fail:
        verdict = "MGMT-OVERRIDE-REVIEW" if override else "DISQUALIFIED"
    elif any_remed:
        verdict = "QUALIFIED-WITH-CONDITIONS"
    else:
        verdict = "QUALIFIED"
    return verdict, results, override


def extract_compliance(rfp_text):
    """Deterministic compliance checklist: every sentence/line carrying a mandatory cue."""
    # split into candidate statements (sentence-ish + line-ish), keep ones with a mandatory cue
    raw = re.split(r"(?<=[.;:])\s+|\n+", rfp_text)
    seen, items = set(), []
    for s in raw:
        t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)).strip(" -*\t")   # strip any embedded HTML tags
        if len(t) < 12 or len(t) > 400:
            continue
        if _MANDATORY.search(t):
            key = t.lower()[:120]
            if key not in seen:
                seen.add(key); items.append(t)
    return items


_SECT = re.compile(r"^(SECTION|ARTICLE|TAB|PART|APPENDIX|ATTACHMENT|EXHIBIT|SCHEDULE|VOLUME)\b", re.I)

def build_outline(rfp_text):
    """First-pass response outline: the RFP's own section headers + standard tabs. Catches markdown
    headers, SECTION/ARTICLE/TAB/APPENDIX lines, numbered N / N.N sections, and ALL-CAPS heading lines."""
    heads = []
    for ln in rfp_text.splitlines():
        s = ln.strip()
        if not s:
            continue
        m = re.match(r"^\s{0,3}#{1,4}\s+(.+)$", ln)                                  # markdown headers
        if m and len(m.group(1).strip()) <= 90: heads.append(m.group(1).strip()); continue
        if _SECT.match(s) and len(s) <= 90: heads.append(s.rstrip('.')); continue    # SECTION 1. SCOPE / ATTACHMENT B ...
        m = re.match(r"^\s*(\d+(?:\.\d+){0,3}\.?)\s+([A-Za-z][^.]{2,80})$", ln)       # 3. Submission / 2.1 Scope
        if m: heads.append((m.group(1) + " " + m.group(2)).strip()); continue
        letters = re.sub(r"[^A-Za-z]", "", s)                                         # ALL-CAPS heading line
        if 3 <= len(s) <= 70 and " " in s and letters and (sum(1 for c in letters if c.isupper()) / len(letters)) >= 0.8:
            heads.append(s.rstrip('.'))
    seen, rfp_sections = set(), []
    for h in heads:
        k = h.lower()
        if k not in seen: seen.add(k); rfp_sections.append(h)
    return rfp_sections[:40]


def qualify(rubric, ratings, rfp_text, rfp_name, gate_def=None, gate_answers=None):
    report = {"rfp": rfp_name, "rubric": rubric["name"]}
    # 1. Pre-qualification GATE (screen) runs first — a DISQUALIFIED opportunity should not be pursued even if
    #    it could score well on the remaining (nice-to-have) factors.
    if gate_def is not None and gate_answers is not None:
        verdict, phase_results, override = run_gate(gate_def, gate_answers)
        report["prequalification_gate"] = {"name": gate_def["name"], "verdict": verdict,
                                            "override_review": override, "phases": phase_results}
    # 2. Weighted Win-Probability score
    if ratings:
        pct, breakdown, gate, n_rated, n_factors = score_opportunity(rubric, ratings)
        report["win_probability_pct"] = pct
        report["gate"] = gate
        report["factors_rated"] = f"{n_rated}/{n_factors}"
        report["factor_breakdown"] = breakdown
    report["compliance_checklist"] = extract_compliance(rfp_text) if rfp_text else []
    report["response_outline"] = {"from_rfp": build_outline(rfp_text) if rfp_text else [], "standard_tabs": _STD_TABS}
    return report


def to_markdown(rep):
    md = [f"# BidStack Qualification — {rep['rfp']}", ""]
    if "prequalification_gate" in rep:
        g = rep["prequalification_gate"]
        flag = "  (⚠ management-override review — a No-Bid here would hurt other business)" if g["override_review"] else ""
        md += [f"## Pre-Qualification Gate: {g['verdict']}{flag}", ""]
        md += ["| Phase | Status | Remediation applied |", "|---|---|---|"]
        for p in g["phases"]:
            md.append(f"| {p['phase']} | {p['status']} | {p['remediation'] or ''} |")
        md += ["", "_Only a QUALIFIED / QUALIFIED-WITH-CONDITIONS opportunity should proceed to the Win-Probability score below._", ""]
    if "gate" in rep:
        emoji = {"GO": "[GO]", "CONDITIONAL-GO": "[CONDITIONAL]", "NO-GO": "[NO-GO]"}[rep["gate"]]
        md += [f"## Decision: {emoji} {rep['gate']}  ({rep['win_probability_pct']}% win-probability, {rep['factors_rated']} factors rated)", ""]
        md += ["| Factor | Rating (0-5) | Weight | Contribution |", "|---|---|---|---|"]
        for b in rep["factor_breakdown"]:
            md.append(f"| {b['factor']} | {b['rating'] if b['rating'] is not None else 'NOT RATED'} | {b['weight']} | {b['contribution']} |")
        md.append("")
    md += [f"## Compliance Checklist ({len(rep['compliance_checklist'])} mandatory items auto-extracted)", ""]
    for i, c in enumerate(rep["compliance_checklist"], 1):
        md.append(f"- [ ] **C{i}.** {c}")
    md += ["", "## First-Pass Response Outline", "", "**From the RFP's own structure:**"]
    for s in rep["response_outline"]["from_rfp"]:
        md.append(f"- {s}")
    md += ["", "**Standard proposal tabs to cover:**"]
    for s in rep["response_outline"]["standard_tabs"]:
        md.append(f"- {s}")
    return "\n".join(md) + "\n"


def _selftest():
    rubric = load_rubric(DEFAULT_RUBRIC)
    rfp = ("SECTION 1. SCOPE\nThe Contractor shall provide 24x7 monitoring. The vendor must maintain SOC 2 Type II.\n"
           "## 2. Requirements\nOfferors are required to submit three references. Pricing is at a minimum a 5-year breakdown.\n"
           "The County has operated this program since 2015 across several departments.\n3. Submission\nThe bidder shall sign the cover form.")
    ratings = {"customer_relations": 5, "program_understanding": 4, "competition": 3, "past_performance": 4,
               "price": 3, "resources_required": 4, "strategy_to_win": 3}
    rep = qualify(rubric, ratings, rfp, "selftest-rfp")
    ok = True
    # weighted math: (5/5*20)+(4/5*15)+(3/5*15)+(4/5*15)+(3/5*15)+(4/5*10)+(3/5*10) = 20+12+9+12+9+8+6 = 76
    if rep["win_probability_pct"] != 76.0: print(f"FAIL score: expected 76.0 got {rep['win_probability_pct']}"); ok = False
    if rep["gate"] != "GO": print(f"FAIL gate: expected GO got {rep['gate']}"); ok = False
    comp = rep["compliance_checklist"]
    if len(comp) != 5: print(f"FAIL compliance: expected 5 mandatory items got {len(comp)} -> {comp}"); ok = False
    if any("no mandatory cue" in c for c in comp): print("FAIL: non-mandatory sentence captured"); ok = False
    if "SCOPE" not in " ".join(rep["response_outline"]["from_rfp"]).upper(): print("FAIL: outline missed SECTION 1 SCOPE"); ok = False
    # win-prob gate boundary check
    _, _, g_lo, _, _ = score_opportunity(rubric, {k: 2 for k in ratings})   # 40% -> NO-GO
    _, _, g_mid, _, _ = score_opportunity(rubric, {k: 3 for k in ratings})  # 60% -> CONDITIONAL
    if g_lo != "NO-GO" or g_mid != "CONDITIONAL-GO": print(f"FAIL gate boundaries: {g_lo}/{g_mid}"); ok = False
    # pre-qualification GATE tests
    gate_def = load_rubric(DEFAULT_GATE)
    ga_pass = {ph["id"]: {"primary": True} for ph in gate_def["phases"]}
    if run_gate(gate_def, ga_pass)[0] != "QUALIFIED": print("FAIL gate all-pass"); ok = False
    ga_rem = dict(ga_pass); ga_rem["pricing"] = {"primary": False, "remediation": True}
    if run_gate(gate_def, ga_rem)[0] != "QUALIFIED-WITH-CONDITIONS": print("FAIL gate remediation"); ok = False
    ga_fail = dict(ga_pass); ga_fail["technical"] = {"primary": False}   # technical has no remediation -> hard fail
    if run_gate(gate_def, ga_fail)[0] != "DISQUALIFIED": print("FAIL gate disqualify"); ok = False
    ga_ovr = dict(ga_fail); ga_ovr["strategic_impact"] = True
    if run_gate(gate_def, ga_ovr)[0] != "MGMT-OVERRIDE-REVIEW": print("FAIL gate override"); ok = False
    rep_g = qualify(rubric, ratings, rfp, "selftest-rfp", gate_def, ga_pass)
    if rep_g.get("prequalification_gate", {}).get("verdict") != "QUALIFIED": print("FAIL gate integration"); ok = False
    print(f"SELFTEST {'PASS' if ok else 'FAIL'}  (score {rep['win_probability_pct']}% -> {rep['gate']}; "
          f"{len(comp)} compliance items; {len(rep['response_outline']['from_rfp'])} outline sections; "
          f"gate all-pass -> {run_gate(gate_def, ga_pass)[0]})")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--rfp", help="RFP text file (.md/.txt/.html)")
    ap.add_argument("--ratings", help="JSON file of 0-5 factor ratings (omit for compliance+outline only)")
    ap.add_argument("--rubric", default=DEFAULT_RUBRIC)
    ap.add_argument("--gate", help="JSON file of gate answers -> runs the 7-phase pre-qualification screen")
    ap.add_argument("--gate-def", default=DEFAULT_GATE, help="gate definition (default bidstack-gate.json)")
    ap.add_argument("--out", default=HERE, help="output dir for the qualification report")
    args = ap.parse_args()
    if args.selftest:
        raise SystemExit(_selftest())
    if not args.rfp:
        raise SystemExit("need --rfp (or --selftest)")
    rubric = load_rubric(args.rubric)
    rfp_text = open(args.rfp, encoding="utf-8", errors="replace").read()
    if args.rfp.lower().endswith((".html", ".htm")):
        rfp_text = re.sub(r"<[^>]+>", " ", rfp_text)   # crude tag strip for HTML RFPs
    ratings = json.load(open(args.ratings, encoding="utf-8")) if args.ratings else None
    gate_def = load_rubric(args.gate_def) if args.gate else None
    gate_answers = json.load(open(args.gate, encoding="utf-8")) if args.gate else None
    name = os.path.splitext(os.path.basename(args.rfp))[0]
    rep = qualify(rubric, ratings, rfp_text, name, gate_def, gate_answers)
    base = os.path.join(args.out, f"bidstack-qual-{re.sub(r'[^A-Za-z0-9]+','-',name)[:60]}")
    json.dump(rep, open(base + ".json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    open(base + ".md", "w", encoding="utf-8").write(to_markdown(rep))
    gpref = f"GATE {rep['prequalification_gate']['verdict']} | " if "prequalification_gate" in rep else ""
    if "gate" in rep:
        print(f"{name}: {gpref}{rep['gate']} ({rep['win_probability_pct']}% win-prob) | {len(rep['compliance_checklist'])} compliance items | -> {base}.md")
    else:
        print(f"{name}: {gpref}compliance+outline only ({len(rep['compliance_checklist'])} mandatory items) | -> {base}.md")


if __name__ == "__main__":
    main()
