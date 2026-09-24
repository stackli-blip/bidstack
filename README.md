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
   first-pass response outline.

The gate and the score are deterministic. The judgment stays with the bid manager, who supplies the ratings and gate
answers; the tool makes the decision explicit, repeatable and auditable.

## Run it

```
python bidstack_qualify.py --selftest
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

Daniel Buchanan · [Stackli](https://github.com/stackli-blip) · shared for review; all rights reserved
