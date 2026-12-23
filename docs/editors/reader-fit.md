# Reader fit

The pass reads a chapter as the person the book is for, not as an editor. Set
**Target reader** in Book setup (e.g. “literary fiction readers, adult trade”;
`PATCH /api/books/{id}` with `audience`). Scoring and prose judgement are
separate prompts and separate passes.

Prompt: `reader_fit.v1.md`.

## Scores

Each chapter gets five 1–5 scores:

| Score | Question |
|---|---|
| **engagement** | do you want to keep reading? |
| **clarity** | do you always know what is happening and who is speaking? |
| **tension** | is there pressure, a question, or a cost? |
| **emotional impact** | did anything land? |
| **hook** | does the end make you turn the page? |

The report also quotes up to three **confusion** passages and three **stop**
passages per chapter. Confusion means “I lost the thread”; stop means “I
understood it and still put the book down”.

The prompt forbids rewriting, craft notes, and persona chat. This is a scored
reaction, not a workshop.

## Resume and generations

Each chapter checkpoints after it is scored. The report is a generation; only a
successful run is published. Scores are not carried across revisions — a new
draft should be re-measured.

## Commands

```bash
./ed reader salt
./ed reader salt --live
./ed reader salt --show
```

API: `POST /api/books/{id}/reader`, `GET /api/books/{id}/reader`.

## Caveats

- One simulated reader, not a panel. Use it to find friction, not to settle
  whether a book works.
- The stub scores length and sentence shape deterministically. It is a fixture,
  not a reader.
