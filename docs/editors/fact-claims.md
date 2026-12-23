# Non-fiction claims

The claims pass extracts assertions a reader could ask you to source: numbers,
percentages, dates, names, quotations, and causal claims presented as fact. It
deliberately does not extract opinions, arguments, predictions, metaphors, or
the author's own thesis.

Prompt: `facts.v1.md`.

## Every claim starts unsupported

Each `FactClaim` records the verbatim quote, the paragraph and chapter, a
checkable statement, a kind (`number`, `date`, `name`, `quote`, `causal`,
`other`), and a status:

| Status | Meaning |
|---|---|
| `unsupported` | no source recorded yet |
| `supported` | an editor attached a source (required, non-empty) |
| `disputed` | the source contradicts the claim |

The headline metric is the **unsourced rate**: unsupported ÷ total claims.

In the UI, **Fact claims → Open** filters to “To source” by default. Type a
source and press **Supported**; or **Dispute** with a note. The source is free
text (archive, book, URL, interviewee). The tool records evidence; it does not
browse or validate citations.

## Resume, carry-forward, generations

Chapters checkpoint. On a rebuild, supported/disputed status and sources carry
forward when the quote is unchanged. Only a successful run is published.

## Commands

```bash
./ed facts build salt-trade
./ed facts build salt-trade --live
./ed facts show salt-trade
./ed facts support <fact_id> --source "British Newspaper Archive, 12 March 1742" --url https://…
./ed facts dispute <fact_id> --note "The source gives 1743."
./ed facts unsupport <fact_id>
```

API: `POST /api/books/{id}/facts`, `GET /api/books/{id}/facts`,
`POST /api/facts/{id}` with
`{"action": "support" | "dispute" | "unsupport", "source": "…", "source_url": "…", "note": "…"}`.

`support` without a source returns `400`. The facts CSV in the
[report packet](../reports.md) is designed for spreadsheet fact-checking.

## The sample

`sample/the-salt-trade.docx` has six checkable assertions (dates, tonnages,
a wage). The stub extractor catches years, numbers, and quotations only; the
live extractor is much broader.

## Caveats

- Claims are surfaced, not verified. A source is a note, not a proof of
  correctness.
- Quote-based carry-forward means a materially rewritten sentence loses its
  source link and must be re-verified.
