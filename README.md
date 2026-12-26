# BidStack

Bid/no-bid qualification for RFx pursuits. `bidstack_qualify.py` takes a solicitation and runs the two halves of a
bid decision in order, then extracts what the response will have to comply with.

1. **Pre-qualification gate** (`bidstack-gate.json`). Seven phases in sequence: qualification and strategic fit,
   pricing, relationship, technical, solution, resources, risk. A phase can fail outright or pass through a
   remediation question (a pricing strategy, a partner, a risk mitigation), because a reflexive No-Bid is its own
   failure mode. One late gate can pull a No-Bid back for review when declining would hurt other business. The
   report still shows the score for a disqualified opportunity, under a note that it should not proceed.
2. **Win-probability score** (`bidstack-rubric.json`). Seven weighted factors rated 0 to 5 by the bid manager:
   customer relations (20), program understanding, competition, past performance and price (15 each), resources
   required and strategy to win (10 each). 75 or more is Go, 50 to 74 Conditional Go, under 50 No-Go.
3. **Compliance checklist and outline.** Every shall, must and required clause in the solicitation, and a
   first-pass response outline. Pass `--extended-compliance` for a full-quote compliance matrix capturing
   `will`/`should`/`CDRL` cues and section references (`L.x`/`M.x`/`C.x`/`PWS`) with owner/status columns.
4. **Optional v1.1 diagnostics (all additive, backwards-compatible).**
   - **Bid economics & continuum stage:** `--bid-cost`, `--est-profit`, and `--stage` (`lead_id|qual|intel|post_rfp`) compute break-even win probability (`bid_cost / est_profit`) and flag provisional pre-RFP verdicts.
   - **Wired-opportunity odds check (`bidstack-wired-check.json`):** `--wired <answers.json>` scores 14 structural-tilt indicators (`LOW 0-2 / ELEVATED 3-5 / HIGH 6+`).
   - **Solicitation reuse-safety profile (`bidstack-rfp-profile.json`):** `--rfp-profile <profile.json>` flags whether reuse is safe (`SAFE-FOR-REUSE / CONTEXT-SPLIT-REQUIRED / CUSTOM-DRAFT-REQUIRED`).
   - **Post-award debrief & calibration (`bidstack_debrief.py` + `bidstack-debrief-template.json`):** 27 debrief questions (win or lose) logged to JSONL, summarizing calibration gap and the top 2 recurring conditions across the last 20 losses.
   - **Dual-view pipeline report (`bidstack_pipeline.py`):** groups opportunities by Readiness Stage AND Due-Date Quarter showing both count and dollar value (plus concentration warning if one pursuit holds >=50% of dollars).
5. **Optional v1.2 operational routing (all additive, backwards-compatible).**
   - **Support-tier recommender:** `--days-to-due`, `--gen-ai-clause`, and `--non-binding` route pursuits to `FULL`, `LIMITED`, `QA_SELF_SERVE`, or `NO_SUPPORT_NO_BID`, flagging `<10`-day overrides and keeping internal revenue cutoffs private.
   - **Multi-tenant SaaS red-flag taxonomy (`bidstack-saas-redflags.json`):** `--saas-clauses <answers.json>` maps 25 standard clause archetypes across 5 reusable buckets (Personnel, Not-SaaS, Tailored Security, Legal/Contractual, Not Offered).
   - **Past-bid library tags (`bidstack-library-tags.json`):** reusable boolean flags plus a staggered renewal-cadence schema.
6. **Optional v1.3 logged-evidence & calibration hygiene (all additive, backwards-compatible).**
   - **Binary logged-evidence pre-RFx check:** `--pre-rfx-logged yes|no` and `--core-fit yes|no` replace subjective readiness claims with explicit boolean gates; `--core-fit no` triggers a `-90` kill-weight override review. Pass `--partner-bid` to attach the public-assets-only No-Bid partner boundary and the 7-item technical/SE review checklist.
   - **Unlogged loss-reason tracking (`bidstack_debrief.py`):** reports `unlogged_losses` and `unlogged_loss_pct` across the recent loss window so missing post-mortem reasons stay visible rather than disappearing from calibration. Also accepts optional `rework_baseline` (5-field accepted-deliverable hours/first-gate/unsupported-claims rollup), `archive_reason`, and `stage_gate_mode` fields on debrief records.
   - **Clean compliance-matrix reminder:** `--extended-compliance` notes that compliant standard rows stay uncluttered when evaluators request comments on exceptions only.
7. **Optional v1.4 forward-gap & playbook routing (all additive, backwards-compatible).**
   - **Blocker-only critical path (`bidstack_pipeline.py`):** optional `gaps` arrays per opportunity (`done` | `in_motion` | `blocking`, `owner_group`, `depends_on`, `eta_days`, `target_close_days`) render View 3 separating already-in-motion items from parallel/sequential blockers and flagging close dates at risk.
   - **Local-playbook clause & NDA router (`bidstack_clause_triage.py` + `bidstack-clause-playbook.template.json`):** routes contract, RFP T&C, and NDA deviation triggers into `GREEN` / `YELLOW` / `RED` with fallback talking points and cross-clause interaction alerts (not legal advice).

The gate and the score are deterministic. The judgment stays with the bid manager, who supplies the ratings and gate
answers; the tool makes the decision explicit, repeatable and auditable.

## Run it

```
python bidstack_qualify.py --selftest
python bidstack_debrief.py --selftest
python bidstack_pipeline.py --selftest
python bidstack_clause_triage.py --selftest
python bidstack_qualify.py --rfp examples/commonwealth-of-pa-rfp.html --ratings examples/ratings.json --gate examples/gate-answers.json --out examples
```

The example solicitation is fictional and says so in its own text. With the sample ratings and gate answers it
returns **QUALIFIED-WITH-CONDITIONS** at the gate and **Conditional Go at 59.0%**, with 41 compliance items; the
report is in `examples/`. Standard library only.

## The framework it grew out of

`framework/` holds the qualification practice the engine encodes.

- **`Unified-RFx-AI-Qualification-Master-v4.xlsx`**: the synthesis. A master rubric (0 to 5 per question, blocker
  flags, weighted categories, escalation thresholds), decision bands, a win-theme engine, and an agent workflow for
  automating it. Its Source Map sheet names the tools below.
- **`Bid_No-Bid_Decision_Flow_02-01-10_FOR_PRINT1.pdf`** and **`Bid_No-Bid_Decision_Flow_STRUCTURED.md`**: the
  seven-phase decision flow behind the gate, and a structured text reconstruction of it.
- **`templates/`**: five earlier tools. A qualification grid with a high-risk business case and an RFx shred
  checklist, a go/no-go matrix for account-executive and sales-engineering review, a decision scoresheet with
  override factors, a qualification scorecard, and a win-probability calculator.

The earlier tools are published de-identified: organization names, internal links, saved-file paths, document
metadata, hidden working sheets and reviewer comments are removed. The questions and scoring logic are otherwise
unchanged.

---

Daniel Buchanan · [Stackli](https://github.com/stackli-blip) · Licensed under the [Apache License 2.0](LICENSE)
