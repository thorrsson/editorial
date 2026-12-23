# AI-writing signals

!!! warning "Signals, not proof of authorship"
    These are lexical and rhythm heuristics. Formal, translated, templated, or
    heavily edited human prose trips them too. Use the report to decide where
    to look, never as the sole basis for an authorship decision.

## What it is

A local, deterministic pass — no model call, no network. Each paragraph gets a
0–100 score and the evidence behind it. The UI and the exported report carry the
disclaimer above.

## Categories

| Category | What triggers it |
|---|---|
| `formatting` | leftover Markdown (`**bold**`, `##`, bullets, code spans), citation brackets, zero-width characters, emoji, a bare `Introduction`/`Conclusion` paragraph |
| `stock_phrase` | “it is important to note”, “delve into”, “ever-evolving landscape”, “a testament to”, “seamless”, “multifaceted”, … |
| `fiction_cliche` | “couldn't help but”, “heart raced”, “took a deep breath”, “mind racing”, “voice trembling”, “stepped forward”, … |
| `near_duplicate` | a paragraph that shares 30%+ of its 5-grams (and at least three) with an earlier paragraph |
| `repetition` | two or more 5-grams that already appeared in a different paragraph |
| `tidy_prose` | “a wave of”, “a sense of”, “palpable”, “everything changed”, … |
| `abstract_prose` | high nominalization density (`-tion`, `-ment`, `-ity`, …) |
| `filter_words` | high density of “felt”, “realized”, “noticed”, “seemed”, “watched”, “knew” |
| `adverb_density` | high density of `-ly` adverbs |
| `rhetorical_symmetry` | “not only … but also”, “not X, but Y”, three consecutive sentences with the same opening |
| `trailing_participle` | “, leaving everything changed” constructions |
| `em_dash_density` | three or more em dashes (or more than 1.2 per 100 words) |
| `formulaic_openings` | 20%+ of sentences start with “As he/she/they/I” |
| `uniform_rhythm` | four or more sentences with very similar lengths |
| `one_line_beat` | a short paragraph after a long one |

## Scoring and book level

- Formatting artifacts add 30; fiction clichés 12 each (cap 36); strong stock
  phrases 15 each (cap 45); trailing participles 15 each (cap 30); near-duplicates
  40; repetition 6 per repeated 5-gram (cap 30); most style signals 8–10.
- A paragraph is flagged at **25**. A single em-dash cluster or a single weak
  connective does not flag; stacked evidence does.
- The report also computes a **book-level** average and the share of flagged
  paragraphs. A book is `elevated` at an average of 18+ or 15%+ flagged
  paragraphs. A manuscript can be elevated even when no single paragraph crosses
  the threshold.

Calibration on real text:

| Text | Flagged | Average | Book level |
|---|---|---|---|
| A fully LLM-written 890-word fiction sample | 11 / 19 | 41.1 | elevated |
| Curated human fiction sample | 0 / 7 | 5.7 | low |
| Non-fiction sample | 0 / 2 | 10.0 | low |
| Deliberately AI-flavoured sample (`sample/ai-draft.docx`) | 3 / 4 | 36.0 | elevated |

## Commands

```bash
./ed ingest sample/ai-draft.docx --book ai-draft
./ed ai ai-draft
./ed ai ai-draft --show
```

API: `POST /api/books/{id}/ai`, `GET /api/books/{id}/ai`. The UI section is
**AI signals**.

## Caveats

- This pass re-scans the whole book on every run; it is cheap and has no
  checkpoints.
- The lexicon will always lag new model fashions. Absence of signals proves
  nothing.
