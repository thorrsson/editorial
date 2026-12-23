---
hide:
  - navigation
  - toc
---

<nav class="home-toc" aria-label="On this page">
  <span class="home-toc__label">On this page</span>
  <a href="#workflow">How it works</a>
  <a href="#editors">The editors</a>
  <a href="#trust">Why trust it</a>
  <a href="#limits">Honest limits</a>
  <a href="#start">Start here</a>
  <a class="home-toc__cta" href="getting-started/">Getting started →</a>
</nav>

<div class="home-hero">
  <div class="home-hero__copy">
    <p class="eyebrow">A self-hosted editorial fleet</p>
    <h1>Every pass.<br>One clear gate.</h1>
    <p class="lead">Upload a manuscript and a set of specialised editorial passes go to work — a story bible, a developmental letter, a line-edit gate, continuity guards, reader fit, fact claims, copy, and LLM-style signals. Nothing reaches the manuscript without a human accepting it.</p>
    <div class="home-actions">
      <a class="btn btn--primary" href="getting-started/">Get started</a>
      <a class="btn btn--secondary" href="editors/">Meet the editors</a>
    </div>
    <p class="hero-meta">SQLite or PostgreSQL · Any OpenAI-compatible model · Deterministic stub mode built in</p>
  </div>
  <aside class="story-card" aria-label="Illustrative review-gate proposal">
    <p class="eyebrow">Proposals, not rewrites</p>
    <h2>The review gate.</h2>
    <p class="manuscript">“The letter arrived <span class="edit-del">thirty years late</span><span class="edit-ins">on a Tuesday</span>.”</p>
    <span class="status">Awaiting your decision</span>
    <p class="small">Every finding carries the quote and paragraph it came from. Accept, reject, or check the bible before anything becomes a tracked change.</p>
  </aside>
</div>

<section class="home-section" id="workflow">
  <p class="eyebrow">From manuscript to decisions</p>
  <h2>One manuscript in. A reviewed editorial packet out.</h2>
  <div class="pipeline" role="group" aria-label="Editorial workflow: a DOCX manuscript is ingested with stable paragraph IDs and scenes; specialist passes for story bible, developmental read, continuity and fact claims feed a human review gate with line edit and copy; outputs are a tracked-changes DOCX, reader fit, AI signals and a report packet.">
    <div class="pipeline__stage">
      <span class="pipeline__num">01</span>
      <h3>Ingest</h3>
      <div class="pipeline__stack">
        <div class="pipeline__node pipeline__node--input">
          <strong>DOCX manuscript</strong>
          <span>stable paragraph IDs + scenes</span>
        </div>
      </div>
    </div>
    <div class="pipeline__stage">
      <span class="pipeline__num">02</span>
      <h3>Specialist passes</h3>
      <div class="pipeline__stack">
        <div class="pipeline__node">
          <strong>Story bible</strong>
          <span>claims, disputes</span>
        </div>
        <div class="pipeline__node">
          <strong>Developmental read</strong>
          <span>cards → letter → Gate A queries</span>
        </div>
        <div class="pipeline__node">
          <strong>Continuity</strong>
          <span>prose vs. canonical facts</span>
        </div>
        <div class="pipeline__node">
          <strong>Fact claims</strong>
          <span>non-fiction assertions</span>
        </div>
      </div>
    </div>
    <div class="pipeline__stage">
      <span class="pipeline__num">03</span>
      <h3>Human review gate</h3>
      <div class="pipeline__stack">
        <div class="pipeline__node pipeline__node--accent">
          <strong>Line edit / copy</strong>
          <span>accept, reject, check bible</span>
        </div>
        <div class="pipeline__node">
          <strong>Reader fit · AI signals</strong>
          <span>evidence for every decision</span>
        </div>
      </div>
    </div>
    <div class="pipeline__stage">
      <span class="pipeline__num">04</span>
      <h3>Outputs</h3>
      <div class="pipeline__stack">
        <div class="pipeline__node pipeline__node--output">
          <strong>Tracked-changes DOCX</strong>
          <span>clean copy alongside</span>
        </div>
        <div class="pipeline__node">
          <strong>Reports packet</strong>
          <span>DOCX · Markdown · facts CSV</span>
        </div>
      </div>
    </div>
  </div>
  <div class="home-cta">
    <div>
      <p class="eyebrow">Ready to try it?</p>
      <h3>Run the whole fleet on the sample manuscript.</h3>
      <p>Install locally, generate the fixtures, and run every pass in stub mode — no model key needed.</p>
    </div>
    <div class="home-cta__actions">
      <a class="btn btn--primary" href="getting-started/">Getting started →</a>
    </div>
  </div>
</section>

<section class="home-section" id="editors">
  <p class="eyebrow">The editors</p>
  <h2>Specialised passes, one shared review gate.</h2>
  <div class="card-grid card-grid--editors">
    <a class="editor-card" href="editors/line-edit/">
      <div class="editor-card__meta"><span class="pill">Model yes · or stub</span></div>
      <h3>Line edit</h3>
      <p>Sentence-level edits with rationale; accepted edits become Word tracked changes.</p>
      <span class="editor-card__more">Read the guide →</span>
    </a>
    <a class="editor-card" href="editors/story-bible/">
      <div class="editor-card__meta"><span class="pill">Model yes · or stub</span></div>
      <h3>Story bible</h3>
      <p>Entities and an append-only claims ledger; contradictions marked <code>disputed</code>.</p>
      <span class="editor-card__more">Read the guide →</span>
    </a>
    <a class="editor-card" href="editors/developmental/">
      <div class="editor-card__meta"><span class="pill">Model yes · or stub</span></div>
      <h3>Developmental read</h3>
      <p>Chapter cards → editorial letter → structured queries → Gate A.</p>
      <span class="editor-card__more">Read the guide →</span>
    </a>
    <a class="editor-card" href="editors/continuity/">
      <div class="editor-card__meta"><span class="pill">Model yes · or stub</span></div>
      <h3>Continuity</h3>
      <p>Flags where prose contradicts canonical facts; per-edit “Check bible”.</p>
      <span class="editor-card__more">Read the guide →</span>
    </a>
    <a class="editor-card" href="editors/reader-fit/">
      <div class="editor-card__meta"><span class="pill">Model yes · or stub</span></div>
      <h3>Reader fit</h3>
      <p>Per-chapter engagement, clarity, tension, impact, hook; confusion and stop points.</p>
      <span class="editor-card__more">Read the guide →</span>
    </a>
    <a class="editor-card" href="editors/fact-claims/">
      <div class="editor-card__meta"><span class="pill">Model yes · or stub</span></div>
      <h3>Non-fiction claims</h3>
      <p>Every checkable assertion with a required source and an unsourced rate.</p>
      <span class="editor-card__more">Read the guide →</span>
    </a>
    <a class="editor-card" href="editors/copy/">
      <div class="editor-card__meta"><span class="pill">Deterministic · no model</span></div>
      <h3>Copy pass</h3>
      <p>Deterministic mechanics; optional local LanguageTool / Vale adapters.</p>
      <span class="editor-card__more">Read the guide →</span>
    </a>
    <a class="editor-card" href="editors/ai-signals/">
      <div class="editor-card__meta"><span class="pill">Deterministic · no model</span></div>
      <h3>AI-writing signals</h3>
      <p>Heuristic patterns associated with LLM prose, with evidence.</p>
      <span class="editor-card__more">Read the guide →</span>
    </a>
  </div>
  <div class="home-cta">
    <div>
      <p class="eyebrow">Five-minute local tour</p>
      <h3>See a pass from ingest to review.</h3>
      <p>Ingest a manuscript, run the passes you want, review proposals, and export tracked changes.</p>
    </div>
    <div class="home-cta__actions">
      <a class="btn btn--primary" href="getting-started/#five-minute-local-tour">Getting started →</a>
    </div>
  </div>
</section>

<section class="home-section" id="trust">
  <p class="eyebrow">What makes it trustworthy</p>
  <h2>Nothing changes without a decision.</h2>
  <div class="card-grid card-grid--features">
    <div class="trust-card">
      <h3>Proposals, not rewrites</h3>
      <p>The system never mutates manuscript text; edits are proposed, decided, and applied in a separate, audited step.</p>
    </div>
    <div class="trust-card">
      <h3>Evidence on everything</h3>
      <p>Claims, flags, queries, and reader points quote the paragraph they came from.</p>
    </div>
    <div class="trust-card">
      <h3>Human gates</h3>
      <p>Structural queries (Gate A), line/copy edits, bible disputes, continuity flags, and fact sources all require a decision.</p>
    </div>
    <div class="trust-card">
      <h3>Decisions carry forward</h3>
      <p>Bible adjudications, accepted queries, and dismissed flags survive a new revision.</p>
    </div>
    <div class="trust-card">
      <h3>Resumable runs</h3>
      <p>Long model passes checkpoint each chapter; a restart picks up where it stopped.</p>
    </div>
    <div class="trust-card">
      <h3>Portable storage</h3>
      <p>SQLite locally, PostgreSQL for a deployment. The same schema and API.</p>
    </div>
  </div>
  <p>All passes emit typed records that go through a human gate. Snapshots are <strong>generations</strong>: only a successful run is published, and a failed run leaves the previous one intact.</p>
  <div class="home-cta">
    <div>
      <p class="eyebrow">Start with your own pages</p>
      <h3>Every decision stays auditable.</h3>
      <p>Run Editorial against the sample manuscript, or point it at your own DOCX in five minutes.</p>
    </div>
    <div class="home-cta__actions">
      <a class="btn btn--primary" href="getting-started/">Getting started →</a>
      <a class="btn btn--secondary" href="docker/">Docker quick start</a>
    </div>
  </div>
</section>

<section class="home-section" id="limits">
  <p class="eyebrow">Honest limits</p>
  <h2>Clear about what it does not do.</h2>
  <div class="limit-grid">
    <div class="limit-card">
      <strong>AI-writing signals are not authorship detection.</strong>
      <p>They are lexical and rhythm heuristics with false positives. Use them to decide where to look, never as the sole basis for a decision.</p>
    </div>
    <div class="limit-card">
      <strong>Reader fit is one simulated reader.</strong>
      <p>Not a panel.</p>
    </div>
    <div class="limit-card">
      <strong>Fact claims are surfaced, not verified.</strong>
      <p>The tool records sources and measures the unsourced rate; it does not browse the web for you.</p>
    </div>
    <div class="limit-card">
      <strong>Files live on disk.</strong>
      <p>Or the <code>appdata</code> Docker volume. Blob storage is the next step for multi-instance Azure.</p>
    </div>
  </div>
</section>

<section class="home-section" id="start">
  <p class="eyebrow">Start here</p>
  <h2>Run it locally in five minutes.</h2>
  <div class="start-grid">
    <a class="start-card start-card--featured" href="getting-started/">
      <strong>Getting started</strong>
      <span>Install, generate the samples, and run the five-minute local tour.</span>
    </a>
    <a class="start-card" href="docker/">
      <strong>Docker</strong>
      <span>PostgreSQL plus the app with one command.</span>
    </a>
    <a class="start-card" href="configuration/">
      <strong>Configuration</strong>
      <span>Provider, database, auth, and linters.</span>
    </a>
    <a class="start-card" href="cli/">
      <strong>CLI reference</strong>
      <span>Every <code>ed</code> command, from ingest to export.</span>
    </a>
    <a class="start-card" href="api/">
      <strong>API reference</strong>
      <span>The HTTP routes the review UI uses.</span>
    </a>
    <a class="start-card" href="azure/">
      <strong>Azure notes</strong>
      <span>What works today and what is still missing.</span>
    </a>
  </div>
</section>
