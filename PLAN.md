> **Historical planning document.** Milestone labels (M0–M4) describe the original plan.
> Current documentation lives in [`docs/`](docs/index.md) and at https://thorrsson.github.io/editorial/.

# Editorial Fleet — Implementation Plan

Status: draft v0.1 · 2026-12-10
Scope: internal tool for a publishing house. Fiction and non-fiction, manuscripts up to 200k+ words.
Stack: Python 3.12+, LangGraph (checkpointed state machine), FastAPI, Postgres + pgvector, DOCX in/out.
Autonomy: gated. Nothing reaches the manuscript without a human accepting it.

---

## 1. The honest reframe

The draft gets the *shape* right — specialized passes, a shared knowledge base, macro before micro, diffs for humans. Two things in it will hurt if built as written:

1. **"Agents" should be *passes in a graph*, not a conversation.** Free-running agents that talk to each other are non-deterministic, 5–10× the token cost, and impossible to regression-test. Every step here has a well-defined input, output schema, and gate. That's a `StateGraph`, not a crew.
2. **Editors don't rewrite; they query and propose.** The draft's Line Editor "suggests rewrites" — in a real house that's a *query* plus a *tracked change with rationale*. Modeling this as first-class data (not prose in a chat log) is what makes the tool trustworthy, auditable, and resistant to voice erasure.

| Draft says | Change to | Why |
|---|---|---|
| Orchestrator = managing editor | Split: **Orchestrator** (mechanical routing, retries, budget) vs **Managing Editor** (editorial judgment, conflict resolution, author comms) | One is a job queue, the other is a person's taste. Don't put taste in the router. |
| Story Bible as mutable JSON | **Append-only claims ledger** + derived entity views | A mutable bible silently overwrites contradictions. An append-only ledger *surfaces* them. |
| Dev editor reads chapter summaries | Dev editor reads **whole-book synopsis + per-chapter structural cards**, and may pull any chapter | Summaries-only critique is where generic feedback comes from. |
| 7 agents, all LLM | Deterministic lint layer first (Vale + LanguageTool), LLM only for judgment | Copyedit is ~80% mechanical. Cheaper, consistent, testable. |
| "Beta reader argues with line editor" | **Scored rubric pass**, no debate | Debate personas are a demo. A rubric with a fixed output schema is a measurement. |
| Beta reader = sensitivity check | Two separate things: **Reader-fit** (does the target reader stay engaged) and **Sensitivity review** (bias/blind spots, needs a human owner) | Never let an LLM be the sign-off on cultural harm. It can only flag. |
| One output | Two artifacts per run: **editorial letter** (prose) and **edit set** (structured, machine-applied) | Authors read letters. Systems apply edits. Conflating them loses both. |

---

## 2. Principles

- **Vertical slice before roster.** Prove DOCX → edits → tracked-changes DOCX → accept/reject on one chapter before adding a second agent. The diff/anchoring layer is the hard part; the agents are the easy part.
- **Everything is a proposal.** The system never mutates manuscript text. It emits `Edit` and `Query` objects; application is a separate, audited step.
- **Provenance on every assertion.** Every bible claim, flag, and edit stores the paragraph ID and character span it came from. An editor must be able to click a flag and land on the sentence.
- **Budgeted, resumable runs.** A 200k-word book is a multi-hour, multi-dollar job. Every run has a token budget, per-stage caps, checkpointing, and idempotent retries.
- **Tiered models.** Cheap model for extraction, classification, and mechanical checks; frontier model for the dev letter, line edits, and conflict resolution. Never frontier everywhere.
- **The editorial SME is a dependency, not a reviewer.** Someone in the house owns the style sheet, the gold set, and the accept/reject calibration. Without them this ships vibes.

---

## 3. Architecture

```
                     ┌──────────────────────────────┐
   DOCX upload ─────▶ │ Ingest & Anchor              │
                     │ parse → chapters → scenes    │
                     │ → paragraphs w/ stable IDs   │
                     └──────────────┬───────────────┘
                                    ▼
                     ┌──────────────────────────────┐
                     │ Pass 1: MACRO                │
                     │ bible build → dev card deck  │
                     │ → dev letter + structural    │
                     │   queries                    │
                     └──────────────┬───────────────┘
                          GATE A: structural plan approved
                                    ▼
                     ┌──────────────────────────────┐
                     │ Pass 2: MICRO (per scene)    │◀──┐
                     │ line edit → continuity →     │   │ retry on
                     │ lint/copy → reader-fit       │   │ conflict
                     └──────────────┬───────────────┘   │
                          GATE B: per-edit accept/reject ┘
                                    ▼
                     ┌──────────────────────────────┐
                     │ Pass 3: ASSEMBLY             │
                     │ apply accepted edits →       │
                     │ tracked-changes DOCX +       │
                     │ change log + style sheet     │
                     └──────────────┬───────────────┘
                          GATE C: editor sign-off / export
```

Runtime shape:

- **LangGraph `StateGraph`**, one graph per *pass*, composed as subgraphs. `PostgresSaver` checkpointer keyed by `(run_id, thread_id)` so a crashed job resumes mid-chapter.
- **Fan-out with `Send`** over scenes (bounded concurrency, e.g. 4) — scenes are independent until the continuity check, which is a barrier.
- **Interrupts** (`interrupt()`) at Gates A/B/C; resume via `Command(resume=decisions)`. The graph holds no UI state; the API is the source of truth for pending decisions.
- **Long-term memory** in the LangGraph store (namespaced by `imprint/book`): style sheet, voice samples, adjudicated bible claims, prior run feedback. This is what makes run #5 better than run #1.
- **No agent-to-agent chat.** Each node returns a typed Pydantic object. The graph routes.

---

## 4. Data model (the part that decides whether this works)

```python
Manuscript   id, title, author_id, imprint_id, genre, word_count, source_docx, status
Chapter      id, manuscript_id, seq, title, text, word_count
Scene        id, chapter_id, seq, text, pov, location_id, cast_ids, para_range
Paragraph    id (stable: hash of book_id + chapter_seq + para_seq + normalized text)
             chapter_id, seq, text, style, docx_path        # docx_path → OOXML anchor

Entity       id, book_id, type: character|place|org|item|concept|event
             canonical_name, aliases[], attributes{}          # derived, rebuildable
Claim        id, book_id, subject_id, predicate, value,
             source: paragraph_id + char_span,
             asserted_at_chapter, confidence,
             status: canonical|disputed|superseded|nonfiction_claim
             supersedes: claim_id?                          # append-only
Source       id, book_id, citation_text, url/doi, retrieved_at, verified_by   # non-fiction
Edit         id, run_id, paragraph_id, char_span, original, replacement,
             category: structural|line|copy|continuity|fact,
             rationale, confidence, status: proposed|accepted|rejected|stale,
             superseded_by: edit_id?
Query        id, run_id, paragraph_id?, kind: clarification|flag|sensitivity|citation,
             question, blocking: bool, answer, answered_by
ReviewRun    id, book_id, pass, model_config, token_budget, tokens_used, state, timings
Decision     id, run_id, actor_id, target_type, target_id, action, reason, created_at
```

Two non-obvious choices:

- **`Paragraph.id` is content-derived and stable.** Edits survive re-ingest of a re-uploaded DOCX (as long as the paragraph text is unchanged) and can be re-anchored when it isn't. Without this, accepting 400 edits across a revision cycle is a full manual re-do.
- **`Claim` is append-only.** Contradictions are `disputed` rows pointing at each other, adjudicated by a human into `canonical`. This is the difference between "eye color: green" silently winning and "ch. 4 says grey, ch. 19 says green — which is right?" being asked.

---

## 5. Roster

### v1 (build this)

| Role | Kind | Input | Output | Model tier |
|---|---|---|---|---|
| **Orchestrator** | deterministic | run config | stage transitions, retries, budget enforcement | none |
| **Ingestor** | deterministic + small LLM | DOCX | chapters/scenes/paragraphs, scene cards (POV, cast, place, time) | cheap |
| **Archivist** | LLM extraction | scene text + existing canonical claims | new `Claim`s, `disputed` flags, entity merges | cheap |
| **Developmental Editor** | LLM, strong | dev cards + synopsis + bible | dev letter, structural `Query`s, chapter-level `Edit` proposals (move/cut/expand) | frontier |
| **Line Editor** | LLM, strong | scene text + relevant bible slice + voice samples + style sheet | sentence-level `Edit`s w/ rationale | frontier |
| **Continuity Checker** | LLM, cheap, structured | proposed `Edit`s + bible slice + full claim ledger for scene | `disputed` claims, `continuity` edits, confidence | cheap |
| **Copy Layer** | deterministic | scene text + Vale rules + style sheet | Vale/LanguageTool findings; LLM only for judgment calls | none/cheap |
| **Managing Editor** | LLM, frontier, low volume | all proposed edits for a chapter + conflicts | resolution decisions, author-facing summary | frontier |

### v2 (add when v1 is trusted)

- **Reader-Fit**: rubric-scored per chapter (tension, clarity, want-to-continue), no persona chat.
- **Sensitivity Reviewer**: flags only, routes to a named human owner, never auto-applies.
- **Fact & Citation (non-fiction)**: claim → source matching, quote verification, anachronism checks.
- **Production/Proof**: typography, front/back matter, chapter numbering, imprint boilerplate.

Explicitly *not* building: agent debate, autonomous rewrite-in-place, "AI beta reader" as sign-off.

---

## 6. Pipeline & gates

### Pass 0 — Ingest
Parse DOCX (keep styles, footnotes, comments), segment chapters by heading style, scenes by scene-break heuristic + LLM confirmation on ambiguous spans, emit stable paragraph IDs, store OOXML anchors. Detect already-tracked-changes and refuse to run (or strip to a base revision).

### Pass 1 — Macro (one shot, whole book)
1. Archivist walks chapters in order, emitting claims; entity resolution across aliases.
2. Build dev cards per chapter (≤400 words each) + a 2-page synopsis. This is the only artifact that has to fit in one context.
3. Dev Editor reads synopsis + all cards + bible, then *may* pull up to N full chapters for evidence.
4. Output: editorial letter (1–2 pages), structural queries, chapter-level edit proposals.

**Gate A** — the human editor accepts/edits the structural plan. Nothing proceeds on a rejected chapter.

### Pass 2 — Micro (per scene, same graph)
```
line_edit → continuity_check ─┬─ conflict → managing_editor → line_edit (max 2 loops)
                              └─ clean → copy_layer → assemble chapter
```
- Line Editor gets: scene text, the ~1.5k-token bible slice for *this scene's* cast/place, 3–5 voice samples from the author's own text, the style sheet, and its own prior rejections for this book (learning signal).
- Continuity Checker validates that *proposed replacements* don't contradict claims; it also re-scans scene text for claims the Archivist missed. It does not edit prose.
- Copy Layer runs Vale + LanguageTool; LLM is invoked only for the residual "judgment" class. Findings become `copy` edits.
- Chapter assembly dedupes overlapping spans, orders edits by position, and marks `stale` any edit whose anchor moved.

**Gate B** — per-edit accept/reject in a diff UI, with bulk actions by category and a keyboard-only mode. Expect 100–400 decisions per chapter; if that UI is slow the tool is dead.

### Pass 3 — Assembly
Apply accepted edits → tracked-changes DOCX (`w:ins`/`w:del` with author = agent role, date = run) + change log CSV + updated style sheet + open queries for the author. Editor signs off.

---

## 7. Non-fiction branch

Same skeleton, three substitutions:

- **Archivist → Claims & Evidence.** Every factual assertion becomes a `Claim` of type `nonfiction_claim` with a required `Source`. Unsupported claims are `Query(kind=citation)`, and *count* is a headline metric.
- **Dev Editor → Argument Editor.** Checks thesis consistency, chapter-level load-bearing claims, redundancy, missing counter-arguments, and whether the evidence actually supports the claim (not just that a source exists).
- **Continuity → Fact Check.** Verifies quotes against source text, dates/names/numbers across chapters, and cross-chapter consistency of terminology. Anachronism check only where the book makes temporal claims.

Non-fiction at 200k+ words also needs **hierarchical summarization with citation-bearing summaries** — a summary that loses its source paragraph is useless for fact-checking.

---

## 8. Long-manuscript strategy

- **Never put the book in a prompt.** Retrieval unit = scene. Context unit = scene + cast/location claims + style sheet + voice samples. Target ≤12k input tokens per micro call.
- **Bible injection is graph-scoped**: from the scene, hop to cast/location/event entities, then to their canonical claims. No vector search needed for continuity; vector search is for "where else did we discuss X."
- **Dev cards are the compression layer.** 200k words → ~80 cards × 350 words ≈ 28k tokens, fits one context. Regenerate cards only for chapters that changed.
- **Idempotency keys** on every LLM node `(stage, paragraph_id, prompt_hash, model)` so retries and re-runs don't re-bill.
- **Cost envelope** (order of magnitude, 100k-word fiction, gated flow): Pass 1 ≈ 0.3–0.8M tokens; Pass 2 ≈ 3–6M tokens across ~200 scenes; a full run is roughly *a few million tokens*, dominated by line edit + continuity, and ~2–4 hours wall clock at concurrency 4. Agents-in-conversation designs land 5–10× that. Put a hard `token_budget` on `ReviewRun` and abort loudly.

---

## 9. HITL, diffs, and DOCX (highest technical risk)

- **Anchoring**: store `(paragraph_id, char_span, original_text)`. On apply, verify `original_text` still matches at that span; otherwise mark `stale` and re-anchor by fuzzy match. Never apply blind.
- **Overlaps**: line and continuity edits can hit the same span. Resolve by precedence (continuity > line > copy) at assembly, not by letting agents negotiate.
- **DOCX tracked changes**: `python-docx` does not write revisions. Plan on direct OOXML manipulation (`w:ins`, `w:del`, `w:rPr/w:rPrChange`) or `redlines`-style markdown→docx, and **validate in the M0 spike**. Test matrix: comments present, footnotes present, nested lists, tables, existing revisions, Word + LibreOffice + Google Docs round-trip, and "accept all changes" produces byte-sane text.
- **Feedback capture**: every accept/reject is a training/eval signal. Store the reason when the editor gives one; feed recent rejections for the same book into the Line Editor's prompt.

---

## 10. Evals (build in week 2, not week 10)

- **Gold set**: 3 fiction + 2 non-fiction chapters, hand-edited by the house's own editors. Frozen. Never edited again.
- **Metrics**:
  - edit acceptance rate by category (target: line ≥55%, copy ≥90%, continuity flags precision ≥70%)
  - flag precision/recall against gold annotations
  - **voice drift**: pairwise human preference (agent-edited vs unedited vs editor-edited) + embedding distance from the author's baseline; treat "too many paragraphs touched" as a failure, not a success
  - query load per 1k words (a tool that asks 40 questions a chapter won't be used)
  - cost and wall-clock per 10k words
- **Regression suite**: any prompt/model change runs the gold set in CI and diffs the metrics. Prompts are code; version them, don't hot-edit them.
- **Shadow mode** for the first real book: agents produce edits, an editor works as normal, compare. Cheap way to earn trust before Gate B is switched on for real.

---

## 11. House requirements (internal tool = this is not optional)

- Per-imprint isolation; manuscripts encrypted at rest; **no provider training / zero-retention terms** confirmed in writing before any real manuscript goes in.
- RBAC: Author (sees own book, letters, queries) / Editor (runs, decides) / Managing Editor (style sheet, budgets) / Admin.
- Immutable audit log of every decision (`Decision`), every model call (`prompt_hash`, tokens, cost), every export. Publishing contracts and NDAs make "which model saw chapter 12" a question you must answer.
- Kill switch per book and per imprint; data retention policy; right-to-delete.
- Contracts/publicity-sensitive non-fiction may need a self-hosted model path. Keep the model behind an interface (`LLMClient`) so this is a config change, not a rewrite.

---

## 12. Repo layout

```
editor-team/
  pyproject.toml
  PLAN.md
  src/editorial/
    graph/          # LangGraph definitions: ingest, macro, micro, assembly
    agents/         # one module per role; prompt + schema + parser
    prompts/        # versioned, reviewable; no inline strings in agents/
    models/         # Pydantic: Edit, Claim, Query, Entity, Decision, ReviewRun
    ingest/         # docx parse, segmentation, stable IDs, OOXML anchors
    export/         # tracked-changes docx, change log, letters
    retrieval/      # bible slicing, entity graph, embeddings
    lint/           # Vale + LanguageTool adapters
    api/            # FastAPI: runs, gates, edits, auth
    evals/          # gold set harness, metrics, CI entrypoint
  web/              # diff/accept UI (thin; keyboard-driven)
  tests/
  eval_data/
```

---

## 13. Milestones

| # | Duration | Deliverable | Exit criteria |
|---|---|---|---|
| **M0** | 1 wk | Spike: DOCX in → one chapter line-edited → tracked-changes DOCX out → accept/reject in a minimal UI | Word opens output, accept-all is clean, 20 edits accepted end-to-end; anchoring survives a re-upload |
| **M1** | 2–3 wks | Ingest + Archivist + Dev Editor; fiction path on 3 chapters | Dev letter an editor would actually send; <10% of claims disputed by the SME |
| **M2** | 3 wks | Micro loop: line → continuity → copy, gates, resume-after-crash | Gold-set acceptance ≥50% line, ≥85% copy; 100% resumability |
| **M3** | 3 wks | Non-fiction branch (claims, sources, fact-check), 200k-word run | Full 200k book completes inside budget; citation queries resolve to spans |
| **M4** | ongoing | Evals in CI, reader-fit, sensitivity routing, v2 roles | Metrics tracked per release; shadow-mode book reviewed by editors |

Suggested staffing: 2 engineers (one graph/backend, one ingest/export/UI) + 0.5 editorial SME. The SME is on the critical path for the style sheet and gold set — book their time in M0.

---

## 14. Top risks

1. **DOCX round-trip** (M0). If tracked changes break on real manuscripts, the whole UX premise changes. De-risk first.
2. **Accept/reject fatigue**. 400 decisions/chapter is realistic; if the UI costs more than editing manually, editors won't use it. Measure time-to-review, not just edit quality.
3. **Voice erasure**. Mitigated by voice samples + "paragraphs touched" as a *penalized* metric + human gates, but this is the failure mode that kills trust.
4. **Continuity false positives**. A checker that cries wolf 40% of the time gets ignored. Precision over recall, and show the evidence span.
5. **Prompt drift**. Prompts without eval coverage degrade silently on model upgrades. Pin model versions; re-run gold set on any change.

---

## 15. Decisions still open

1. Does the **author** see the tool directly, or does the editor drive it and send DOCX + letter? (Changes RBAC and the review UI's complexity a lot.)
2. **House style sheet**: which imprints, CMS 18th or house-specific? Who owns the Vale rule set?
3. **Model policy**: single frontier provider, or a mixed fleet? Any imprints requiring self-hosted?
4. **Revision cycles**: do we support round 2/3 (edits against a revised manuscript) in v1, or defer? `Paragraph.id` was designed for it, but the re-anchoring UX is real work.
5. **Non-fiction source access**: do authors supply PDFs/source packets, or does the tool verify against the open web? (Determines whether fact-check is trustworthy or theater.)
