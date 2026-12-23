#!/usr/bin/env python3
"""BidStack qualify engine (do-now #7) — RFx in -> pre-qualification GATE + weighted bid/no-bid score +
GNG gate + compliance checklist + first-pass response outline.

Ports ProposalBrain's fit-engine pattern (weighted-rubric -> threshold -> structured JSON report) to the
RFP pursuit decision. Two complementary halves of a real bid/no-bid, run in order:
  1. PRE-QUALIFICATION GATE (bidstack-gate.json) — the 7-phase pass/fail SCREEN (reconstructed by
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
DEFAULT_WIRED  = os.path.join(HERE, "bidstack-wired-check.json")
DEFAULT_PROFILE = os.path.join(HERE, "bidstack-rfp-profile.json")
DEFAULT_SAAS    = os.path.join(HERE, "bidstack-saas-redflags.json")
VALID_STAGES = ("lead_id", "qual", "intel", "post_rfp")

# mandatory-requirement cues for the compliance scan (case-insensitive, word-boundary)
_MANDATORY = re.compile(r"\b(shall|must|is required to|are required to|required to|mandatory|at a minimum|"
                        r"the (?:offeror|vendor|contractor|bidder) (?:shall|must|will))\b", re.I)
_MANDATORY_EXT = re.compile(r"\b(shall|must|will|should|cdrl|is required to|are required to|required to|mandatory|"
                            r"at a minimum|the (?:offeror|vendor|contractor|bidder) (?:shall|must|will|should))\b", re.I)
_REF_PAT = re.compile(r"\b(?:Section\s+|PWS\s+|SOW\s+|CDRL\s+)?([LMCHB]\.\d+(?:\.\d+)*|[A-Z]\d{3})\b", re.I)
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
    """7-phase pre-qualification screen. answers = {phase_id: {'primary': bool, 'remediation': bool}} plus an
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


def extract_compliance_extended(rfp_text):
    """Extended full-quote compliance matrix rows: captures shall/must/will/should/CDRL and
    preserves section references (e.g., L.4.3, M.2.1, PWS C.5.2, CDRL A003) without summarizing."""
    raw = re.split(r"(?<=[.?!])\s+|\n+", rfp_text)
    seen, rows = set(), []
    for s in raw:
        t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)).strip(" -*\t")
        if len(t) < 12 or len(t) > 600:
            continue
        m = _MANDATORY_EXT.search(t)
        if not m:
            continue
        key = t.lower()[:140]
        if key in seen:
            continue
        seen.add(key)
        refs = sorted(set(r.upper() for r in _REF_PAT.findall(t)))
        rows.append({
            "id": f"C{len(rows) + 1}",
            "ref": ", ".join(refs) if refs else "",
            "cue": m.group(1).lower(),
            "text": t,
            "owner": "",
            "status": "GAP: unreviewed",
        })
    return rows


def evaluate_economics(bid_cost, est_profit, win_probability_pct=None):
    """Implements Bids x Cost < Profit x Wins -> breakeven win probability = bid_cost / est_profit."""
    bid_cost = float(bid_cost)
    est_profit = float(est_profit)
    breakeven = round((bid_cost / est_profit) * 100.0, 1) if est_profit > 0 else None
    ev = None
    viable = None
    if win_probability_pct is not None and est_profit > 0:
        ev = round(est_profit * (float(win_probability_pct) / 100.0) - bid_cost, 2)
        viable = ev > 0
    return {
        "bid_cost_usd": round(bid_cost, 2),
        "est_profit_usd": round(est_profit, 2),
        "breakeven_pwin_pct": breakeven,
        "expected_net_usd_at_score": ev,
        "viable_at_score": viable,
    }


def evaluate_stage(stage, gate_decision=None):
    """Continuum reminder: pre-RFP reviews can decline with certainty, never issue a final GO before RFP release."""
    st = str(stage).strip().lower()
    if st not in VALID_STAGES:
        raise ValueError(f"invalid stage {stage!r}; expected one of {VALID_STAGES}")
    if st == "post_rfp":
        note = "Post-RFP final gate: solicitation terms, clauses, and pricing risk are visible."
    else:
        note = ("Pre-RFP readiness gate: a NO-GO can be final now, but a GO remains provisional "
                "until the actual RFP is released and mandatory terms are checked.")
    return {"stage": st, "final_bid_allowed": (st == "post_rfp"), "gate_at_stage": gate_decision, "note": note}


def evaluate_wired(wired_def, answers):
    """14-indicator structural tilt check: outputs LOW (0-2) / ELEVATED (3-5) / HIGH (6+) count and guidance."""
    triggered = []
    for ind in wired_def["indicators"]:
        if bool(answers.get(ind["id"], False)):
            triggered.append({"id": ind["id"], "label": ind["label"]})
    cnt = len(triggered)
    level, guidance = "LOW", ""
    for b in wired_def["bands"]:
        if b["min"] <= cnt <= b["max"]:
            level, guidance = b["id"], b["guidance"]
            break
    return {
        "name": wired_def["name"],
        "count": cnt,
        "total": len(wired_def["indicators"]),
        "level": level,
        "guidance": guidance,
        "triggered": triggered,
    }


def evaluate_rfp_profile(profile_def, answers):
    """7-modifier solicitation context profile -> reuse-safety classification."""
    flags = {m["id"]: bool(answers.get(m["id"], False)) for m in profile_def["modifiers"]}
    if not flags.get("has_rfp") or not flags.get("written_criteria"):
        verdict = "CUSTOM-DRAFT-REQUIRED"
    elif flags.get("consistent_rfps"):
        verdict = "SAFE-FOR-REUSE"
    else:
        verdict = "CONTEXT-SPLIT-REQUIRED"
    return {
        "name": profile_def["name"],
        "reuse_verdict": verdict,
        "guidance": profile_def["reuse_guidance_rules"][verdict],
        "flags": flags,
    }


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


def evaluate_support_tier(win_prob, days_to_due=None, binding=True, gen_ai_clause=False):
    """Recommend FULL / LIMITED / QA_SELF_SERVE support tier without exposing revenue cutoffs."""
    override_required = False
    reasons = []
    if days_to_due is not None and int(days_to_due) < 10:
        override_required = True
        reasons.append(f"Only {int(days_to_due)} business days remaining (<10d committee override).")
    if gen_ai_clause:
        reasons.append("Generative AI clause flagged for specialist security/legal review.")
    if win_prob is not None and win_prob < 50:
        tier = "NO_SUPPORT_NO_BID"
        reasons.append("Score below threshold; hold support unless leadership grants override.")
    elif binding and (days_to_due is None or int(days_to_due) >= 10):
        tier = "FULL"
        reasons.append("Binding solicitation with >=10 business days runway.")
    elif binding and int(days_to_due) < 10:
        tier = "LIMITED"
        reasons.append("Binding solicitation compressed under 10 business days.")
    else:
        tier = "QA_SELF_SERVE"
        reasons.append("Non-binding RFI/market inquiry: route to QA review plus self-serve library assets.")
    return {
        "tier": tier,
        "committee_override_required": override_required,
        "gen_ai_review_required": bool(gen_ai_clause),
        "days_to_due": int(days_to_due) if days_to_due is not None else None,
        "binding": bool(binding),
        "reasons": reasons,
        "hidden_threshold_note": "Keep exact internal deal-size/ACV cutoffs private from requestors to prevent inflation.",
    }


def evaluate_saas_redflags(saas_def, answers):
    """Map triggered generic multi-tenant SaaS clause booleans across 5 reusable buckets."""
    bmap = {b["id"]: b for b in saas_def["buckets"]}
    triggered = []
    for cl in saas_def["clauses"]:
        if bool(answers.get(cl["id"], False)):
            b = bmap[cl["bucket"]]
            triggered.append({"id": cl["id"], "bucket": b["label"], "label": cl["label"], "guidance": b["guidance"]})
    return {
        "triggered_count": len(triggered),
        "total_checked": len(saas_def["clauses"]),
        "triggered": triggered,
    }


def evaluate_pre_rfx_evidence(pre_rfx_logged=None, core_fit_ootb=None, partner_bid=False):
    """Binary logged-evidence pre-RFx readiness check (v1.3 clean-room pattern).

    Replaces subjective pre-RFx readiness claims with explicit boolean checks tied to
    logged CRM activity and out-of-the-box product fit. A non-fit triggers a -90 hard
    kill-weight review flag; declining/No-Bid partner bids are capped at public assets.
    """
    kill_weight = 0
    flags = []
    status = "PASS"
    if pre_rfx_logged is False:
        flags.append("NO-LOGGED-PRE-RFX-ENGAGEMENT: no recent discovery/demo recorded on the opportunity.")
        status = "CAUTION"
    if core_fit_ootb is False:
        kill_weight = -90
        flags.append("NON-FIT-BLOCKER (-90 kill-weight): core requirements exceed out-of-the-box scope; leadership override required.")
        status = "OVERRIDE-REQUIRED"
    partner_rule = (
        "No-Bid partner boundary: eligible partners may proceed using publicly available approved assets only "
        "(no internal bid-team support, no extra reseller discount)."
        if partner_bid else None
    )
    return {
        "status": status,
        "pre_rfx_logged": pre_rfx_logged,
        "core_fit_ootb": core_fit_ootb,
        "kill_weight": kill_weight,
        "partner_bid": bool(partner_bid),
        "partner_rule": partner_rule,
        "flags": flags,
        "se_review_checklist": [
            "SE scorecard",
            "Solution fit %",
            "Initial BOM",
            "Specialist support needed",
            "Estimated effort",
            "Red flags",
            "Proceed recommendation",
        ],
    }


def qualify(rubric, ratings, rfp_text, rfp_name, gate_def=None, gate_answers=None,
            bid_cost=None, est_profit=None, stage=None, wired_def=None, wired_answers=None,
            profile_def=None, profile_answers=None, extended_compliance=False,
            days_to_due=None, gen_ai_clause=False, binding=True,
            saas_def=None, saas_answers=None,
            pre_rfx_logged=None, core_fit_ootb=None, partner_bid=False):
    report = {"rfp": rfp_name, "rubric": rubric["name"]}
    # 1. Pre-qualification GATE (screen) runs first — a DISQUALIFIED opportunity should not be pursued even if
    #    it could score well on the remaining (nice-to-have) factors.
    if gate_def is not None and gate_answers is not None:
        verdict, phase_results, override = run_gate(gate_def, gate_answers)
        report["prequalification_gate"] = {"name": gate_def["name"], "verdict": verdict,
                                            "override_review": override, "phases": phase_results}
    # 2. Weighted Win-Probability score
    win_prob = None
    gate_label = None
    if ratings:
        pct, breakdown, gate, n_rated, n_factors = score_opportunity(rubric, ratings)
        win_prob, gate_label = pct, gate
        report["win_probability_pct"] = pct
        report["gate"] = gate
        report["factors_rated"] = f"{n_rated}/{n_factors}"
        report["factor_breakdown"] = breakdown
    # 3. Optional continuum stage, economics, wired check, and reuse-safety profile
    if stage is not None:
        report["pursuit_stage"] = evaluate_stage(stage, gate_label)
    if bid_cost is not None and est_profit is not None:
        report["bid_economics"] = evaluate_economics(bid_cost, est_profit, win_prob)
    if wired_def is not None and wired_answers is not None:
        report["wired_check"] = evaluate_wired(wired_def, wired_answers)
    if profile_def is not None and profile_answers is not None:
        report["rfp_profile"] = evaluate_rfp_profile(profile_def, profile_answers)
    if days_to_due is not None or gen_ai_clause or not binding:
        report["support_tier"] = evaluate_support_tier(win_prob, days_to_due=days_to_due, binding=binding, gen_ai_clause=gen_ai_clause)
    if saas_def is not None and saas_answers is not None:
        report["saas_redflags"] = evaluate_saas_redflags(saas_def, saas_answers)
    if pre_rfx_logged is not None or core_fit_ootb is not None or partner_bid:
        report["pre_rfx_evidence"] = evaluate_pre_rfx_evidence(
            pre_rfx_logged=pre_rfx_logged,
            core_fit_ootb=core_fit_ootb,
            partner_bid=partner_bid,
        )
    if extended_compliance:
        report["compliance_matrix_extended"] = extract_compliance_extended(rfp_text) if rfp_text else []
        report["compliance_checklist"] = [r["text"] for r in report["compliance_matrix_extended"]]
    else:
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
    if "pursuit_stage" in rep:
        ps = rep["pursuit_stage"]
        md += [f"## Pursuit Stage: `{ps['stage']}` (final bid allowed: {ps['final_bid_allowed']})", "", ps["note"], ""]
    if "bid_economics" in rep:
        ec = rep["bid_economics"]
        ev_str = f"${ec['expected_net_usd_at_score']:,.0f} (viable: {ec['viable_at_score']})" if ec["expected_net_usd_at_score"] is not None else "n/a (no score)"
        md += [
            "## Bid Economics (Bids x Cost < Profit x Wins)", "",
            f"- **Estimated Bid Cost:** ${ec['bid_cost_usd']:,.0f}",
            f"- **Estimated Profit if Won:** ${ec['est_profit_usd']:,.0f}",
            f"- **Break-Even Win Probability:** {ec['breakeven_pwin_pct']}%" if ec["breakeven_pwin_pct"] is not None else "- **Break-Even Win Probability:** n/a",
            f"- **Expected Net Value at Score:** {ev_str}", "",
        ]
    if "wired_check" in rep:
        wc = rep["wired_check"]
        md += [f"## Wired-Opportunity Risk: {wc['level']} ({wc['count']}/{wc['total']} indicators)", "", wc["guidance"], ""]
        for t in wc["triggered"]:
            md.append(f"- [x] `{t['id']}`: {t['label']}")
        if wc["triggered"]:
            md.append("")
    if "rfp_profile" in rep:
        rp = rep["rfp_profile"]
        md += [f"## Solicitation Reuse Profile: {rp['reuse_verdict']}", "", rp["guidance"], ""]
    if "support_tier" in rep:
        st = rep["support_tier"]
        md += [f"## Support Tier Recommendation: `{st['tier']}` (override={st['committee_override_required']}, gen_ai_review={st['gen_ai_review_required']})", ""]
        for r in st["reasons"]:
            md.append(f"- {r}")
        md += [f"- _{st['hidden_threshold_note']}_", ""]
    if "saas_redflags" in rep:
        sr = rep["saas_redflags"]
        md += [f"## Multi-Tenant SaaS Red-Flag Clauses ({sr['triggered_count']}/{sr['total_checked']} flagged)", ""]
        for t in sr["triggered"]:
            md.append(f"- [x] `{t['id']}` ({t['bucket']}): {t['label']} -> {t['guidance']}")
        if sr["triggered"]:
            md.append("")
    if "pre_rfx_evidence" in rep:
        pe = rep["pre_rfx_evidence"]
        md += [f"## Pre-RFx Logged Evidence Check: `{pe['status']}` (kill-weight: {pe['kill_weight']})", ""]
        md.append(f"- **Logged pre-RFx discovery/demo:** {pe['pre_rfx_logged']}")
        md.append(f"- **Core requirements fit out of the box:** {pe['core_fit_ootb']}")
        for fl in pe["flags"]:
            md.append(f"- [!] {fl}")
        if pe["partner_rule"]:
            md.append(f"- _{pe['partner_rule']}_")
        md += [f"- **Technical/SE Review Tab items ({len(pe['se_review_checklist'])}):** " + ", ".join(pe["se_review_checklist"]), ""]
    if "compliance_matrix_extended" in rep:
        rows = rep["compliance_matrix_extended"]
        md += [f"## Full-Quote Compliance Matrix ({len(rows)} rows, extended cues)", "",
               "_Note: if buyer instructions request comments only on exceptions/customizations, leave compliant standard rows uncluttered._", "",
               "| ID | Ref | Cue | Requirement (verbatim) | Owner | Status |", "|---|---|---|---|---|---|"]
        for r in rows:
            safe_txt = r["text"].replace("|", "/")
            md.append(f"| {r['id']} | {r['ref']} | `{r['cue']}` | {safe_txt} | {r['owner']} | {r['status']} |")
    else:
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
    # B1 economics & stage tests
    ec = evaluate_economics(25_000, 100_000, 76.0)
    if ec["breakeven_pwin_pct"] != 25.0 or ec["viable_at_score"] is not True:
        print(f"FAIL economics: {ec}"); ok = False
    st_pre = evaluate_stage("intel", "GO")
    if st_pre["final_bid_allowed"] is not False:
        print(f"FAIL stage pre-RFP: {st_pre}"); ok = False
    # B2 wired-RFP 14-indicator tests
    wired_def = load_rubric(DEFAULT_WIRED)
    if len(wired_def["indicators"]) != 14:
        print(f"FAIL wired count: {len(wired_def['indicators'])}"); ok = False
    wc = evaluate_wired(wired_def, {"rehire_ban": True, "abnormal_weights": True, "late_bulk_qa": True})
    if wc["level"] != "ELEVATED" or wc["count"] != 3:
        print(f"FAIL wired band: {wc}"); ok = False
    # B3 extended compliance & 7-modifier RFP profile tests
    prof_def = load_rubric(DEFAULT_PROFILE)
    if len(prof_def["modifiers"]) != 7:
        print(f"FAIL profile count: {len(prof_def['modifiers'])}"); ok = False
    rp = evaluate_rfp_profile(prof_def, {"has_rfp": True, "written_criteria": True, "consistent_rfps": False})
    if rp["reuse_verdict"] != "CONTEXT-SPLIT-REQUIRED":
        print(f"FAIL profile verdict: {rp}"); ok = False
    ext = extract_compliance_extended("Under L.4.3 and PWS C.5.2, the Contractor shall deliver Transition Plan (CDRL A003) in 60 days.")
    if not ext or "L.4.3" not in ext[0]["ref"] or "C.5.2" not in ext[0]["ref"]:
        print(f"FAIL extended compliance: {ext}"); ok = False
    # v1.2 support-tier & SaaS red-flag tests
    st_comp = evaluate_support_tier(76.0, days_to_due=6, binding=True, gen_ai_clause=True)
    if st_comp["tier"] != "LIMITED" or not st_comp["committee_override_required"] or not st_comp["gen_ai_review_required"]:
        print(f"FAIL support_tier compressed: {st_comp}"); ok = False
    st_rfi = evaluate_support_tier(76.0, days_to_due=15, binding=False)
    if st_rfi["tier"] != "QA_SELF_SERVE":
        print(f"FAIL support_tier RFI: {st_rfi}"); ok = False
    saas_def = load_rubric(DEFAULT_SAAS)
    sr = evaluate_saas_redflags(saas_def, {"source_code_escrow": True, "gen_ai_disclosure": True})
    if len(saas_def["clauses"]) != 25 or sr["triggered_count"] != 2:
        print(f"FAIL saas_redflags: total={len(saas_def['clauses'])} trig={sr['triggered_count']}"); ok = False
    # v1.3 binary logged-evidence pre-RFx & non-fit kill-weight tests
    pe_bad = evaluate_pre_rfx_evidence(pre_rfx_logged=False, core_fit_ootb=False, partner_bid=True)
    if pe_bad["status"] != "OVERRIDE-REQUIRED" or pe_bad["kill_weight"] != -90 or not pe_bad["partner_rule"] or len(pe_bad["flags"]) != 2:
        print(f"FAIL pre_rfx_evidence bad: {pe_bad}"); ok = False
    pe_ok = evaluate_pre_rfx_evidence(pre_rfx_logged=True, core_fit_ootb=True)
    if pe_ok["status"] != "PASS" or pe_ok["kill_weight"] != 0:
        print(f"FAIL pre_rfx_evidence pass: {pe_ok}"); ok = False
    print(f"SELFTEST {'PASS' if ok else 'FAIL'}  (score {rep['win_probability_pct']}% -> {rep['gate']}; "
          f"{len(comp)} compliance items; {len(rep['response_outline']['from_rfp'])} outline sections; "
          f"gate={run_gate(gate_def, ga_pass)[0]}; breakeven={ec['breakeven_pwin_pct']}%; wired={wc['level']}; profile={rp['reuse_verdict']}; "
          f"tier={st_comp['tier']}; saas={sr['triggered_count']}/{sr['total_checked']}; pre_rfx={pe_bad['status']})")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--rfp", help="RFP text file (.md/.txt/.html)")
    ap.add_argument("--ratings", help="JSON file of 0-5 factor ratings (omit for compliance+outline only)")
    ap.add_argument("--rubric", default=DEFAULT_RUBRIC)
    ap.add_argument("--gate", help="JSON file of gate answers -> runs the 7-phase pre-qualification screen")
    ap.add_argument("--gate-def", default=DEFAULT_GATE, help="gate definition (default bidstack-gate.json)")
    ap.add_argument("--bid-cost", type=float, help="estimated bid/pursuit cost in USD (optional)")
    ap.add_argument("--est-profit", type=float, help="estimated profit if won in USD (optional)")
    ap.add_argument("--stage", choices=VALID_STAGES, help="pursuit continuum stage (optional)")
    ap.add_argument("--wired", help="JSON file of 14 wired-indicator booleans (optional)")
    ap.add_argument("--wired-def", default=DEFAULT_WIRED)
    ap.add_argument("--rfp-profile", help="JSON file of 7 solicitation context booleans (optional)")
    ap.add_argument("--profile-def", default=DEFAULT_PROFILE)
    ap.add_argument("--days-to-due", type=int, help="business days until submission (<10 triggers override)")
    ap.add_argument("--gen-ai-clause", action="store_true", help="flag Generative AI requirement for specialist review")
    ap.add_argument("--non-binding", action="store_true", help="mark as RFI/market inquiry for QA_SELF_SERVE tier routing")
    ap.add_argument("--saas-clauses", help="JSON file of multi-tenant SaaS red-flag booleans (optional)")
    ap.add_argument("--saas-def", default=DEFAULT_SAAS)
    ap.add_argument("--pre-rfx-logged", choices=("yes", "no"), help="binary: was pre-RFx discovery/demo logged in CRM? (v1.3)")
    ap.add_argument("--core-fit", choices=("yes", "no"), help="binary: do core requirements fit out of the box? no triggers -90 flag (v1.3)")
    ap.add_argument("--partner-bid", action="store_true", help="include No-Bid partner public-assets-only boundary note (v1.3)")
    ap.add_argument("--extended-compliance", action="store_true", help="full-quote matrix with will/should/CDRL & section refs")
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
    wired_def = load_rubric(args.wired_def) if args.wired else None
    wired_answers = json.load(open(args.wired, encoding="utf-8")) if args.wired else None
    profile_def = load_rubric(args.profile_def) if args.rfp_profile else None
    profile_answers = json.load(open(args.rfp_profile, encoding="utf-8")) if args.rfp_profile else None
    saas_def = load_rubric(args.saas_def) if args.saas_clauses else None
    saas_answers = json.load(open(args.saas_clauses, encoding="utf-8")) if args.saas_clauses else None
    name = os.path.splitext(os.path.basename(args.rfp))[0]
    rep = qualify(
        rubric, ratings, rfp_text, name, gate_def, gate_answers,
        bid_cost=args.bid_cost, est_profit=args.est_profit, stage=args.stage,
        wired_def=wired_def, wired_answers=wired_answers,
        profile_def=profile_def, profile_answers=profile_answers,
        extended_compliance=args.extended_compliance,
        days_to_due=args.days_to_due, gen_ai_clause=args.gen_ai_clause,
        binding=not args.non_binding, saas_def=saas_def, saas_answers=saas_answers,
        pre_rfx_logged=(None if args.pre_rfx_logged is None else args.pre_rfx_logged == "yes"),
        core_fit_ootb=(None if args.core_fit is None else args.core_fit == "yes"),
        partner_bid=args.partner_bid,
    )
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
