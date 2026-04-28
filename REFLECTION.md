# One-Page Reflection

## What I Would Build Differently With 3 Months

**Real LLM calls with proper prompt engineering.** The prototype uses Gemma 2B via Ollama — a deliberate choice for a free, local, zero-dependency setup. But Gemma 2B is a weak model. Its JSON reliability is inconsistent, its accounting reasoning is shallow, and its confidence scores are not calibrated. In production I would use a frontier model (Claude Sonnet or GPT-4) with few-shot examples drawn from this company's historical COA mappings, so the model learns the specific conventions of this entity rather than generic accounting knowledge.

**A human-in-the-loop review UI.** Right now, ambiguous accounts and low-confidence mappings land in a JSON file. That is not a usable interface for a finance team closing the books under deadline pressure. In production, these items would surface in a structured review queue — one card per item, with the AI's suggestion pre-populated and a one-click approve/override/reject action. Every human decision feeds back into a fine-tuning dataset, so the system improves with each close cycle.

**Idempotency store.** The prototype computes a `run_id` and input hash but does not persist them. In production, before processing any inputs, the system would check whether this exact input set was already processed and return the cached result. This prevents double-posting adjustments if the pipeline is re-triggered mid-close.

**Proper money type throughout.** We fixed `float` → `Decimal` in this version, but a production system would enforce `Decimal` at the data ingestion boundary — the moment a CSV row is parsed — so no float ever enters the pipeline, not just at computation time.

## Where the Prototype Would Break at Scale

**Thousands of accounts.** The orphan-mapping prompt currently sends the entire COA to Gemma. At 1,000+ accounts this exceeds context limits and becomes expensive. The fix is semantic search over COA embeddings: embed every COA entry once, then retrieve the 10 nearest neighbours for each unmapped account rather than sending the full list.

**Multi-entity consolidation.** The prototype handles one entity. Consolidation requires matching intercompany receivables against intercompany payables across entities and eliminating them before producing group-level statements. This needs an entity registry, a cross-entity matching pass, and a separate elimination agent. The circular IC entry we detected (JE-008) is a symptom of this problem — in a multi-entity system it would be caught by the IC reconciliation layer, not just flagged as a bad journal entry.

**Concurrent closes.** Multiple entities closing simultaneously need locking on shared data (FX rates, COA master). The current architecture has no concurrency model.

## How I Used AI Tools

I used Claude as a collaborative design partner throughout, in three distinct modes.

Where it genuinely helped: drafting the initial architecture, generating the validation logic quickly, writing plain-English rejection explanations, and sanity-checking accounting treatments I was unfamiliar with (e.g. confirming the correct CF category treatment for intercompany payables).

Where I had to override it: Claude initially suggested a more complex multi-agent topology with separate FX and Reconciliation agents. I pushed back because the assignment explicitly penalises over-engineering — those are 20-line functions, not judgment problems. I kept them as steps within the mapper, not promoted to agents.

Where I stayed honest: I used Claude to write code I couldn't write myself from scratch. The reflection section of the assignment asks for this disclosure explicitly, and I would rather be honest about it than pretend otherwise. The judgment calls — which slice to build, which bugs matter most, where the confidence threshold should sit — those were mine.

## One Thing I Think Is Being Underestimated

**The human review queue becoming a rubber stamp.**

The architecture correctly routes low-confidence mappings to human review. But in a real month-end close, the finance controller has 48 hours, three deliverables, and no patience for a queue with 15 ambiguous items. If the system escalates too aggressively, people start clicking approve without reading — and the safety mechanism becomes theatre.

The real design problem is calibrating the confidence threshold dynamically: high during onboarding when the model doesn't know this company's conventions, lower as it builds a track record on this specific entity's data. A static 0.85 threshold is a starting point, not a production parameter. The system needs to earn its own autonomy over time — and the product needs a way to measure whether human reviewers are actually reading the AI's reasoning or just clicking through.

## Known Gaps in This Submission (Self-Assessed)

- Statement assembly (P&L, BS, CF, SOCIE) not implemented — this slice covers mapping only
- FX translation arithmetic not implemented — flagged rows need rates applied downstream
- Multi-entity intercompany elimination out of scope
- Gemma 2B LLM calls will fall back to heuristics if Ollama is not running — the fallback is safe but the AI judgment is not exercised in that case
- Idempotency demonstrated via run_id/hash logging but not enforced via a persistence layer
