# Bid / No-Bid Decision Flow — Structured (legacy process-flow reconstruction)

> **Source:** `Bid_No-Bid_Decision_Flow_02-01-10_FOR_PRINT1.pdf` (a visual swim-lane flowchart).
> **Method (the "Tier-3" step that finishes the marker path):** `markdown_ingest.ps1` Tier-2 (marker) extracted the diagram as a figure image (`_page_0_Figure_1.jpeg`) but — as expected for a pure flowchart — could not reconstruct its logic. This file is the **LLM-Vision pass** over that figure (Claude vision, 2026-07-05), turning the picture into machine-actionable text.
> **Fidelity note:** phase names, gate questions, the Cisco/Other split, the remediation loops, and the two terminals are read directly from the image. Some *within-phase* arrow routing is inferred from arrow colour/position (🟢 = proceed, 🔴 = toward No-Bid) and should be validated against the authoritative source before operational use.

## The model in one line
A sequential **7-phase qualification gate**. At each diamond, **Yes (🟢) advances** toward **BID**; **No (🔴) drops toward NO BID** — except where a "No" first routes to a **remediation question** (can we fix it / partner / mitigate). One late gate can even pull a No-Bid *back* to Bid.

## Phases & gates (in order)

**1 — Qualification / Strategic Fit**
- Core Competency? → Fits Strategic Direction? → Any Contractual Issues? → Should We Proceed?

**2 — PRICING**
- Pricing Registered? → Is it Registered to Us?
  - 🔴 not registered to us → **remediation:** Do We Have a Pricing Strategy? → Should We Proceed?
- Do We Know the Budget? → Can We Get Information? → Is It Profitable? → Should We Proceed?

**3 — RELATIONSHIP**
- Strong Client Relationship?
  - 🔴 no → Can We Alone Improve It?
    - 🔴 no → Will a Partner Improve Our Odds? → Partnership Strategy? → Should We Proceed?
- Have Competitive Advantage? → Should We Proceed?

**4 — TECHNICAL**
- Qualified by Pre-sales Engineer? → Should We Proceed?

**5 — SOLUTION SPECIFIC**
- Know the Client Issues? → Can We Get Access to the Information? → Should We Proceed?
- Is the Solution **Cisco** or **Other**?  *(branch)*
  - **Cisco →** Is it Majority Advanced Technology? → Purchasing Smartnet on all Products? → Should We Proceed?
  - **Other →** Do We Have Product Advantage? → Are the Services Profitable? → Should We Proceed?

**6 — RESOURCES**
- Bid Time Period Feasible? → Is the Project Time Period Feasible? → Should We Proceed?
- Resources / Skills Available? → Can We Get What We Need in Time? → Should We Proceed?

**7 — RISK**
- Acceptable Overall Risk?
  - 🔴 no → **remediation:** Can We Mitigate The Risk? → Should We Proceed?
- **Override gate:** Significant Impact to Other Business if no Bid? — 🟢 Yes can route a would-be No-Bid **back to BID**.

## Terminals
- 🟢 all gates pass → **BID**
- 🔴 any unremediated gate → **NO BID** (unless the RISK override pulls it back)

## Why this is useful (BidStack / evalStack)
This flowchart is a **weighted qualification gate** — exactly Rubric's-Cube shaped. As structured text it can now feed **BidStack** (auto-run the gate against a discovered opportunity) and **evalStack** (score each gate 1–5, weight by phase, require "proceed" at every phase or a documented remediation). The remediation loops (pricing-strategy / partner / risk-mitigation) are the "don't reflexively No-Bid" logic worth preserving. Model routing for auto-running it: Sonnet/Opus for the judgment gates; the conversion itself is free CPU tooling.
