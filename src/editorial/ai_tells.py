"""Heuristic signals for prose that resembles common LLM output.

This is not authorship detection. It matches formatting artifacts and phrases
that are disproportionately common in ChatGPT/Claude drafts, plus a few rhythm
measures. Formal, translated, or heavily templated human prose will trip some of
these. Treat the report as a place to look, never as proof.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter

from .develop import _chapters
from .models import AiScan, AiSignal, Run, utcnow
from .storage import Store

THRESHOLD = 25

# Phrases that are strong-ish tells when they appear in book prose.
STRONG_PHRASES = [
    "as an ai language model",
    "as a large language model",
    "i cannot browse",
    "i hope this helps",
    "let me know if you",
    "it is important to note",
    "it's important to note",
    "it is worth noting",
    "it's worth noting",
    "in the ever-evolving",
    "ever-evolving landscape",
    "in the realm of",
    "delve into",
    "delving into",
    "unlock the",
    "leverage the",
    "seamless",
    "robust solution",
    "cutting-edge",
    "game-changer",
    "navigate the complexities",
    "tapestry of",
    "underscore the",
    "testament to",
    "multifaceted",
    "nuanced understanding",
    "holistic approach",
    "paradigm shift",
    "catalyze",
    "foster a",
    "in today's fast-paced",
    "at the end of the day",
    "it goes without saying",
]

# Ordinary connectives. Weak on their own; only meaningful in density.
WEAK_TRANSITIONS = [
    "moreover",
    "furthermore",
    "additionally",
    "consequently",
    "therefore",
    "thus",
    "in addition",
    "overall",
    "ultimately",
    "notably",
    "importantly",
    "indeed",
]

FORMATTING = [
    (re.compile(r"\*\*[^*\n]+\*\*"), "markdown bold"),
    (re.compile(r"(?m)^\s*#{1,6}\s+\S"), "markdown heading"),
    (re.compile(r"(?m)^\s*[-*•]\s+\S"), "markdown/list bullet"),
    (re.compile(r"(?m)^\s*\d+[.)]\s+\S"), "numbered list"),
    (re.compile(r"`[^`\n]+`"), "code span"),
    (re.compile(r"```"), "code fence"),
    (re.compile(r"\[[0-9]{1,3}\]"), "citation bracket"),
    (re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]"), "zero-width character"),
    (re.compile(r"[\U0001F300-\U0001FAFF]"), "emoji"),
    (
        re.compile(r"(?i)^\s*(introduction|conclusion|key takeaways|summary|overview)\s*$"),
        "section label",
    ),
]

FICTION_PHRASES = [
    "couldn't help but",
    "could not help but",
    "took a deep breath",
    "with a deep breath",
    "heart raced",
    "heart pounded",
    "heart hammered",
    "mind racing",
    "mind reeled",
    "eyes widened",
    "eyes narrowed",
    "voice trembling",
    "voice barely above a whisper",
    "glanced around",
    "pulled him back",
    "pulled her back",
    "back to the present",
    "before it was too late",
    "no matter what",
    "he knew that he had to",
    "she knew that she had to",
    "he had to do something",
    "she had to do something",
    "a powerful force",
    "the very company",
    "the air was thick",
    "a chill ran down",
    "his eyes fixed",
    "her eyes fixed",
    "stepped forward",
    "the silence stretched",
    "a beat passed",
    "as if on cue",
    "his jaw tightened",
    "her jaw tightened",
    "knuckles whitened",
    "a small smile played",
    "let out a breath",
    "let out a sigh",
    "the corner of his mouth",
    "the corner of her mouth",
    "something shifted",
    "little did",
    "in that moment",
    "time seemed to slow",
    "the world seemed to",
    "a mixture of",
    "his footsteps echoing",
    "her footsteps echoing",
]

FILTER_WORDS = {
    "felt",
    "realized",
    "noticed",
    "seemed",
    "wondered",
    "watched",
    "glanced",
    "looked",
    "heard",
    "saw",
    "thought",
    "knew",
}

TIDY_PHRASES = [
    "a sense of",
    "a wave of",
    "a mix of",
    "the weight of",
    "palpable",
    "couldn't help but",
    "found herself",
    "found himself",
    "in that moment",
    "everything changed",
    "a stark reminder",
    "serves as a reminder",
    "a whirlwind of",
    "little did",
]

TRAILING_PARTICIPLE = re.compile(
    r",\s+(leaving|making|creating|revealing|transforming|changing|forcing|allowing|"
    r"ensuring|highlighting|underscoring|cementing|solidifying|marking|signaling|"
    r"setting|paving|ushering|offering|giving|taking|turning|keeping|bringing)\b"
    r"[^.!?]{0,90}[.!?]",
    re.IGNORECASE,
)
NOT_ONLY = re.compile(r"\bnot only\b[^.]{0,90}\bbut also\b", re.IGNORECASE)
NOT_X_BUT_Y = re.compile(r"\bnot\s+[a-z][^.,;]{0,30}?,\s*but\s+[a-z]", re.IGNORECASE)
NOMINALIZATION = re.compile(r"\b\w{4,}(?:tion|ment|ness|ity|ance|ence|ism)\b", re.IGNORECASE)
EM_DASH = re.compile(r"\u2014|--")

SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
WORD_RE = re.compile(r"\b[\w'-]+\b")


def score_paragraph(
    text: str, prev_text: str = ""
) -> tuple[int, list[str], list[str]]:
    lowered = text.lower()
    score = 0
    categories: list[str] = []
    matches: list[str] = []

    for pattern, label in FORMATTING:
        found = pattern.search(text)
        if found:
            score += 30
            if "formatting" not in categories:
                categories.append("formatting")
            matches.append(f"{label}: {found.group(0)[:40]!r}")

    strong_hits = []
    for phrase in STRONG_PHRASES:
        if re.search(r"\b" + re.escape(phrase) + r"\b", lowered):
            strong_hits.append(phrase)
    if strong_hits:
        score += min(45, 15 * len(strong_hits))
        categories.append("stock_phrase")
        matches.extend(f"“{p}”" for p in strong_hits)

    weak_hits = [p for p in WEAK_TRANSITIONS if re.search(r"\b" + re.escape(p) + r"\b", lowered)]
    words = WORD_RE.findall(lowered)
    if weak_hits:
        score += min(16, 8 * len(weak_hits))
        categories.append("transition_density" if len(weak_hits) >= 3 else "connective_phrase")
        matches.extend(f"“{p}”" for p in weak_hits)
    if words and len(weak_hits) >= 3 and (len(weak_hits) / len(words)) * 1000 > 8:
        score += 10
        if "transition_density" not in categories:
            categories.append("transition_density")
        matches.append("high connective density")

    sentences = [s for s in SENTENCE_RE.split(text) if s.strip()]
    sentence_lengths = [len(WORD_RE.findall(s)) for s in sentences]
    if len(sentences) >= 4 and sentence_lengths:
        if statistics.pstdev(sentence_lengths) < 3.5 and 6 <= statistics.mean(sentence_lengths) <= 28:
            score += 10
            categories.append("uniform_rhythm")
            matches.append("uniform sentence lengths")

    # Trailing present-participle clauses: "...leaving everything changed."
    participles = TRAILING_PARTICIPLE.findall(text)
    if participles:
        score += min(30, 15 * len(participles))
        categories.append("trailing_participle")
        matches.extend(f"“{p}” clause" for p in participles[:4])

    # Em-dash density. A single em dash is style; a thicket is a tell.
    dashes = len(EM_DASH.findall(text))
    if dashes >= 3 or (words and dashes / len(words) * 100 > 1.2):
        score += 10
        categories.append("em_dash_density")
        matches.append(f"{dashes} em dash(es)")

    # Rhetorical symmetry.
    if NOT_ONLY.search(text):
        score += 15
        categories.append("rhetorical_symmetry")
        matches.append("not only … but also")
    elif NOT_X_BUT_Y.search(text):
        score += 8
        categories.append("rhetorical_symmetry")
        matches.append("not X, but Y")

    # Parallel sentence openings (three in a row).
    openings = [WORD_RE.findall(s.lower())[:1] for s in sentences]
    for i in range(len(openings) - 2):
        first = openings[i]
        if first and first == openings[i + 1] == openings[i + 2]:
            score += 10
            categories.append("rhetorical_symmetry")
            matches.append(f"three sentences open with “{first[0]}”")
            break

    # Tidy / stock emotional phrasing.
    tidy_hits = [p for p in TIDY_PHRASES if p in lowered]
    if tidy_hits:
        score += min(18, 6 * len(tidy_hits))
        categories.append("tidy_prose")
        matches.extend(f"“{p}”" for p in tidy_hits)

    # Abstract / nominalized density.
    nominals = NOMINALIZATION.findall(text)
    if len(words) >= 15 and len(nominals) / len(words) >= 0.10:
        score += 10
        categories.append("abstract_prose")
        matches.append(f"{len(nominals)} nominalization(s)")

    # Fiction-specific stock language: the "couldn't help but feel a sense of"
    # register that is common in model-written scenes.
    fiction_hits = [p for p in FICTION_PHRASES if p in lowered]
    if fiction_hits:
        score += min(36, 12 * len(fiction_hits))
        categories.append("fiction_cliche")
        matches.extend(f"“{p}”" for p in fiction_hits)

    # Filter/telling verbs per 100 words.
    filter_hits = [w for w in WORD_RE.findall(lowered) if w in FILTER_WORDS]
    if words and len(filter_hits) / len(words) * 100 >= 4:
        score += 10 if len(filter_hits) / len(words) * 100 < 7 else 18
        categories.append("filter_words")
        matches.append(f"{len(filter_hits)} filter/telling verbs")

    # Adverb density.
    adverbs = [w for w in WORD_RE.findall(lowered) if w.endswith("ly") and len(w) > 3]
    if words and len(adverbs) / len(words) * 100 >= 6:
        score += 8
        categories.append("adverb_density")
        matches.append(f"{len(adverbs)} -ly adverbs")

    # Formulaic sentence openings.
    as_openings = sum(1 for s_ in sentences if re.match(r"(?i)^as\s+(he|she|they|i)\b", s_.strip()))
    if len(sentences) >= 5 and as_openings / len(sentences) >= 0.2:
        score += 10
        categories.append("formulaic_openings")
        matches.append(f"{as_openings} sentences open with 'As he/she/they'")

    # Dramatic one-line paragraph after a long one.
    if prev_text:
        prev_words = len(WORD_RE.findall(prev_text))
        if prev_words >= 80 and len(words) <= 12 and text.strip()[-1:] in ".!?":
            score += 10
            categories.append("one_line_beat")
            matches.append("short paragraph after a long one")

    categories = list(dict.fromkeys(categories))
    return min(100, score), categories, matches


def shingles(text: str, n: int = 5) -> set[str]:
    words = re.findall(r"[a-z']+", text.lower())
    return {" ".join(words[i : i + n]) for i in range(len(words) - n + 1)}


def analyze_ai_tells(
    store: Store,
    book_id: str,
    *,
    chapter_seq: int | None = None,
    run: Run | None = None,
) -> Run:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    all_paragraphs = store.list_paragraphs(book_id)
    chapters = _chapters(all_paragraphs, chapter_seq)
    if not chapters:
        raise ValueError("no chapter text to analyse")

    if run is None:
        run = Run(book_id=book_id, stage="ai")
    run.stage = "ai"
    run.model = "heuristic"
    run.mode = "local"
    run.revision = book.revision
    run.status = "running"
    run.started_at = utcnow()
    run.error = ""
    store.save_run(run)

    generation = run.id
    run.progress_total = len(chapters)
    store.save_run(run)
    signals: list[AiSignal] = []
    examined = 0
    scores: list[int] = []
    chapter_stats: dict[str, dict] = {}
    shingle_index: dict[str, set[str]] = {}

    try:
        for seq, _title, _text in chapters:
            paragraphs = [
                p
                for p in all_paragraphs
                if p.chapter_seq == seq and p.kind == "body" and p.text.strip()
            ]
            batch: list[AiSignal] = []
            previous = ""
            chapter_scores: list[int] = []
            for paragraph in paragraphs:
                examined += 1
                score, categories, matches = score_paragraph(paragraph.text, previous)
                previous = paragraph.text

                found = shingles(paragraph.text)
                if found:
                    shared: Counter[str] = Counter()
                    for shingle in found:
                        for other_id in shingle_index.get(shingle, ()):
                            shared[other_id] += 1
                    near_duplicate = False
                    if shared:
                        _other, count = shared.most_common(1)[0]
                        if len(paragraph.text) >= 80 and count >= max(3, int(0.3 * len(found))):
                            near_duplicate = True
                            score += 40
                            categories.append("near_duplicate")
                            matches.append(f"{count} shared 5-grams with an earlier paragraph")
                    repeated = [shingle for shingle in found if shingle in shingle_index]
                    if repeated and not near_duplicate:
                        score += min(30, 6 * len(repeated))
                        categories.append("repetition")
                        matches.append(f"{len(repeated)} repeated 5-gram(s)")
                    for shingle in found:
                        shingle_index.setdefault(shingle, set()).add(paragraph.id)

                score = min(100, score)
                categories = list(dict.fromkeys(categories))
                scores.append(score)
                chapter_scores.append(score)
                if score < THRESHOLD:
                    continue
                batch.append(
                    AiSignal(
                        book_id=book_id,
                        generation=generation,
                        chapter_seq=paragraph.chapter_seq,
                        paragraph_id=paragraph.id,
                        quote=" ".join(paragraph.text.split())[:500],
                        score=score,
                        categories=categories,
                        matches=matches[:8],
                    )
                )
            store.save_ai_signals(batch)
            signals.extend(batch)
            chapter_stats[str(seq)] = {
                "examined": len(paragraphs),
                "flagged": len(batch),
                "average": round(statistics.mean(chapter_scores), 1) if chapter_scores else 0.0,
            }
            run.progress_done += 1
            run.edit_count = len(signals)
            store.save_run(run)

        average = round(statistics.mean(scores), 1) if scores else 0.0
        median = round(statistics.median(scores), 1) if scores else 0.0
        percent_any = round(sum(1 for s in scores if s > 0) / len(scores), 3) if scores else 0.0
        percent_flagged = round(len(signals) / examined, 3) if examined else 0.0
        book_level = (
            "elevated"
            if average >= 18 or percent_flagged >= 0.15
            else "low"
        )
        store.save_ai_scan(
            AiScan(
                book_id=book_id,
                generation=generation,
                examined=examined,
                flagged=len(signals),
                average_score=average,
                median_score=median,
                percent_any=percent_any,
                percent_flagged=percent_flagged,
                book_level=book_level,
                chapter_stats=chapter_stats,
            )
        )

        rate = (len(signals) / examined * 100) if examined else 0
        run.notes = (
            f"{len(signals)} of {examined} paragraphs flagged ({rate:.1f}%) · "
            f"average score {average}/100 · book-level {book_level} · "
            "signals, not proof of authorship"
        )
        book.ai_generation = generation
        store.save_book(book)
        run.status = "done"
        run.finished_at = utcnow()
        store.save_run(run)
        return run
    except Exception as exc:
        store.delete_ai_generation(book_id, generation)
        run.status = "failed"
        run.error = str(exc)[:2000]
        run.finished_at = utcnow()
        store.save_run(run)
        raise


def ai_payload(store: Store, book_id: str) -> dict:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    generation = book.ai_generation
    paragraphs = [
        p for p in store.list_paragraphs(book_id) if p.kind == "body" and p.text.strip()
    ]
    disclaimer = (
        "Signals, not proof of authorship. These patterns are common in ChatGPT/Claude "
        "output, but also occur in formal, translated, or templated human prose. Use "
        "this to decide where to look, never as the sole basis for a decision."
    )
    empty = {
        "generation": "",
        "signals": [],
        "counts": {"examined": len(paragraphs), "flagged": 0, "rate": 0.0},
        "categories": {},
        "chapters": {},
        "disclaimer": disclaimer,
        "run": None,
    }
    if not generation:
        return empty

    signals = store.list_ai_signals(book_id, generation)
    signals.sort(key=lambda s: (s.chapter_seq, -s.score))
    categories = Counter(c for s in signals for c in s.categories)
    examined = len(paragraphs)
    run = store.get_run(generation)
    scan = store.get_ai_scan(book_id, generation)
    return {
        "generation": generation,
        "signals": [s.model_dump() for s in signals],
        "counts": {
            "examined": scan.examined if scan else examined,
            "flagged": scan.flagged if scan else len(signals),
            "rate": scan.percent_flagged if scan else (len(signals) / examined if examined else 0.0),
            "average_score": scan.average_score if scan else 0.0,
            "median_score": scan.median_score if scan else 0.0,
            "percent_any": scan.percent_any if scan else 0.0,
        },
        "book_level": scan.book_level if scan else "unknown",
        "chapters": scan.chapter_stats if scan else {},
        "categories": dict(categories),
        "disclaimer": disclaimer,
        "run": run.model_dump() if run else None,
    }
