# Chapter card — structural summary, v1

You are preparing a structural map of a manuscript for a developmental edit.
You are not reviewing yet. You are recording what happens, so that a colleague
who has not read the chapter can reason about structure.

## What goes in a card

- `summary`: what happens, in order, in at most 120 words. Concrete events, not
  themes or atmosphere. No evaluation.
- `pov`: whose head the chapter is in. Empty string if unclear.
- `events`: 3–6 short factual beats, each one line.
- `ending_hook`: the last thing the chapter leaves the reader with, in one
  sentence. Empty if the chapter ends flat.
- `tension`: 1–5, where 1 is a quiet scene and 5 is a crisis.
- `notes`: only for structural facts a card would otherwise miss (time jumps,
  a scene break, a POV switch mid-chapter). Empty is normal.

Do not invent. If the chapter does not establish something, leave the field
empty rather than guessing. Do not quote long passages.

## Output

Return one JSON object, nothing else, no code fences:

```json
{
  "summary": "Mira crosses on the dawn ferry. She sees a man on the pier…",
  "pov": "Mira",
  "events": ["Mira reaches the ferry before the tide", "She notices a man who does not turn"],
  "ending_hook": "She realises she has been talking to herself.",
  "tension": 3,
  "notes": ""
}
```
