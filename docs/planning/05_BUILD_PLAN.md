# Build plan, phase by phase (our own project)

**Rule for every phase:** before building, read the matching part of the reference repo (`deepsleepisgood/leadengine`) to check our design isn't missing an edge case or doing something wrong. **We never copy code.** After building, compare behaviour against its tests/specs and note any deliberate differences in `DECISIONS.md`.

**Stack:**
- Backend: Python 3.12 + FastAPI.
- Database: Postgres (Neon), with SQLAlchemy.
- Background work: a worker thread (asyncio) inside the app.
- LLM: Gemini (a 2nd model for the disagreement judge).
- Integrations: Gmail API (send + read), Google Calendar API, Hunter.io.
- Frontend: a React (Vite) Live page with SSE.
- Hosting: deploy on Railway/Render.

**Timeline:** Demo Day is 23 Dec, so build P0 first, end to end, and deploy early. The ⭐ phases are Demo Day critical.

---

## Phase 0: Setup and skeleton ⭐ (≈1 h)
- **Build:**
  - the repo, folder structure, `.env.example`, config;
  - a Postgres schema with migrations;
  - FastAPI health check;
  - `RECIPIENT = "info@dayoneconsulting.in"` as a code constant + its test;
  - a deploy pipeline (push → live URL).
- **Reference check:** `BLUEPRINT.md §3–5, §11, §13, §14` (stack, layout, data model, config, secrets).
- **Done when:** the public URL returns health OK; the DB is connected; secrets are only in env vars.
- **Evals:** F04 (hard-coded recipient), P04 (no secrets).

## Phase 1: Discovery (Step 1) ⭐ (≈2 h)
- **Build:**
  - a `runs` table + run lock;
  - triggers: **Start button**, **paste websites**, **8 AM weekday cron**;
  - RSS sources (TechCrunch, Google News), funding-headline filter, dedupe;
  - LLM Stage-1 extraction (company, round, B2B) with a rule fallback;
  - Stage-1 filter (A–C, B2B, not a competitor, not seen before);
  - website resolution (name + context match);
  - an **event emitter** (every step pushes `shortlisted += 1`).
- **Reference check:** `sources.py`, `discovery.py`, `scheduler.py`, `pipeline.py`, `BLUEPRINT §6.1–6.5`, `DECISIONS` (namesake, chunking lessons).
- **Done when:** clicking Start produces 10–20 candidates with websites; duplicates and seed/D+ are filtered with reasons.
- **Evals:** A01–A11, ICP-01/08 (stage).

## Phase 2: Research loop + Evidence Map (Step 2) ⭐ (≈3 h)
- **Build:**
  - a fetcher (timeouts 20 s, size cap, robots, redirects);
  - a **failure detector** (bot wall, CAPTCHA, login, parked, soft-404, JS-only → Playwright fallback);
  - the evidence map `{value, quote, url}`;
  - the loop: homepage → extract (LLM + rules) → sufficient? → next page (trust/careers/pricing/about), **max 4 extra pages**;
  - a **quote-substring check** (a quote must exist on the page);
  - ATS APIs (Greenhouse/Lever/Ashby) for hiring.
- **Reference check:** `scraper.py`, `evidence.py`, `fetch.py`, `signals.py`, `BLUEPRINT §6.6–6.8` (the merge rules, "absence is evidence", ATS authoritative).
- **Done when:** each company ends `qualified` / `dropped` / `flagged` / `error` with evidence.
- **Evals:** B01–B20, C17–C18, DP2/DP3 partitions.

## Phase 3: ICP decision + scoring (Step 3) ⭐ (≈2 h)
- **Build:**
  - code rules: stage, B2B, certified, **size 50–200 soft band (45/220 accept, 600 reject)**, competitor, existing customer;
  - **exact reason strings**;
  - "why now" score for ranking; tiers;
  - an LLM reasoning note for the soft-band cases;
  - an **automatic re-qualification pass if fit < 3**;
  - `icp_fit += 1` events.
- **Reference check:** `rubric.py`, `BLUEPRINT §6.10` (disqualifiers, competitor list, ranking). Note our deliberate differences: certified = reject, plus the size band.
- **Done when:** the ranked list has ≥3 fits, each showing reasons + source links.
- **Evals:** ICP-01…16, C01–C20 (partitions: stage / size / B2B / certified × in / boundary / far / missing).

## Phase 4: Person + research (Step 4) ⭐ (≈1.5 h)
- **Build:**
  - role ladder; Hunter domain-search / finder / verifier with caching and credit protection (stop on 401/403/429);
  - website team page + search-snippet fallback;
  - testimonial filter; a PoC brief (role, priorities, recent news).
- **Reference check:** `contacts.py`, `BLUEPRINT §6.11` (testimonial bug, credit protection, tier sorting).
- **Done when:** each fit has a contact + designation + email (badge "Demo only").
- **Evals:** D01–D13, TOOL-09.

## Phase 5: Drafting + grounding (Step 5) ⭐ (≈2.5 h)
- **Build:**
  - approved facts file `knowledge/sprinto.md` + allowed claims + forbidden phrases;
  - the draft prompt (opener from evidence → problem → 1 fact → one 30-min ask; company name in the subject and body);
  - JSON output with `claims[{text, evidence_id}]`;
  - **code validators** (claim ↔ quote, numbers ⊆ evidence ∪ facts, forbidden phrases, 1 ask, length);
  - a template fallback; versioning.
- **Reference check:** `outreach/drafter.py`, `grounding.py`, `knowledge/*`, `BLUEPRINT §7.1–7.3, §9.4` (only positive signals indexed, the number check).
- **Done when:** a grounded draft exists for every fit, and invented facts are held.
- **Evals:** E01–E16, EM-02/03, V17–V20.

## Phase 6: Live page + HITL send (Step 6) ⭐ (≈3 h)
- **Build:**
  - the **Live page in sir's exact layout** (8 panels), with SSE `/api/stream`, no refresh;
  - Panel 1 (fits table) → click → Panel 2 (editable draft, **Approve and send**, button locks);
  - Gmail OAuth (web flow; refresh token in env), sending from your Gmail;
  - an **outbox with a unique step key** (exactly-once);
  - store threadId / Message-ID;
  - counters; the action log.
- Keep the other pages (companies, runs, learning, evals) as tabs.
- **Reference check:** `outreach/sending.py`, `senders/`, `guardrails.py`, `static/dashboard.html` (UX ideas), `BLUEPRINT §7.4–7.5`, `flow/outbox.py`.
- **Done when:** 3 sequential clicks send 3 real emails to info@dayoneconsulting.in, and the page updates live.
- **Evals:** F01–F12, EM-01/04, TOOL-03/06.

## Phase 7: Reply agent (Step 7) ⭐ (≈4 h, the most important)
- **Build:**
  - an inbox poller (every 5 s, Gmail history id) and dedupe by Message-ID;
  - match by threadId → In-Reply-To → company token;
  - strip quotes / HTML / hidden text; detect auto-replies (headers);
  - a **rule pre-filter** (unsubscribe / legal / hostile / injection);
  - an **LLM classifier** → `{label, reason, evidence_quote (verified substring), confidence, risk_flags}`;
  - labels: Interested / Needs more info / Hesitant / Not interested / Ambiguous (→ HITL) + sub-types;
  - a **thread state machine** (code-owned, event log);
  - a reply writer (approved facts only) → validators → verifier → outbox → send;
  - **silent decisions logged**;
  - a **second-model label check → disagreement 0–1**;
  - per-thread suppression; follow-up timer for no reply; leases (one worker per thread); a watchdog.
- **Reference check:** `flow/inbound.py`, `classifier.py`, `state.py`, `engine.py`, `validators.py`, `prompts/*.md`, `tests/prompts/classifier_cases.json`, `docs/phase-4-5-spec.md §1–5, §10`. Note our deliberate differences: autonomous by default, ambiguous → HITL, fast polling, no 24 h gap or send window in demo mode.
- **Done when:** a simulated reply → our reply in < 60 s with the right label, reason and quote shown in Panels 4/5/6/8.
- **Evals:** H01–H13, I01–I30, J01–J10, RPL-01…14, V01–V16, V24, S01–S15.

## Phase 8: Booking (Step 8) ⭐ (≈3 h)
- **Build:**
  - Google Calendar free/busy;
  - a **slot engine in code**: 30 min, Mon–Fri, 10:00–18:00 IST, buffer (no back-to-back), min notice, 3 slots over ≥2 days;
  - holds so two leads never share a slot;
  - render times from data; a **time validator** (text times == offered set);
  - parse the choice (number / day+time / counter-proposal → validate → accept or nearest alternatives; ambiguous → clarify);
  - create the event + invite (attendee = the fixed address) + confirmation;
  - nudges on silence → handoff;
  - reschedule / cancel / late.
- **Failure policy:**
  - `check_calendar` → retry → escalate;
  - `book_meeting` permanent error → abort, 0 retries.
- **Reference check:** `flow/slots.py`, `booking.py`, `booked_change.py`, `calendar/*`, `tests/test_slots.py`, `tests/prompts/slot_reply_cases.json`, `spec §7, §7A`. Note our differences: 30 min, 10–18 IST.
- **Done when:** "2 works" → event + invite + Panel 7 row, and invalid times are never booked.
- **Evals:** K01–K28, L01–L10, BK-01…10, TOOL-01/02/04/12.

## Phase 9: CRM + failure policy (Step 9) (≈1 h)
- **Build:**
  - a CRM table + stage sync on every transition (idempotent);
  - **`update_crm` failing after a booking → escalate + alert the same cycle**;
  - an error classifier (transient / permanent / item / post-commit) shared by all tools;
  - a retry table.
- **Reference check:** `flow/crm/*`, `resilience.py`, `alerts.py`, `spec §8, §10.6`.
- **Evals:** N01–N05, TOOL-05, O01–O12.

## Phase 10: Learning loop (Step 10) (≈2 h)
- **Build:**
  - on send, store ai_text vs final_text;
  - edit disagreement 0–100 (diff + LLM judge with categories: hook / angle / CTA / tone);
  - store the pair + company profile;
  - retrieval (profile similarity + keywords) → top-3 into the next draft prompt;
  - style rules (approve to use);
  - a trend chart.
- **Reference check:** `outreach/disagreement.py`, `retrieval.py`, `learner.py`, `shadow.py`, `sim_learning.py`, `BLUEPRINT §8`.
- **Evals:** G01–G13, EM-05…07, DP4/DP5 partitions.

## Phase 11: Eval harness + evidence pack ⭐ (≈3 h, run throughout)
- **Build:**
  - `evals/cases/*.yaml` organised by **DP1–DP7 + the booking cluster**, using partitions, **~150+ cases**;
  - the harness: feed input via the agent interface (+ fault injection) → capture → code assertions + LLM judge → log → **report by severity** (Evals tab + JSON);
  - a **prospect simulator** (personas: warm, hesitant, info-seeker, polite decline, adversarial) for e2e;
  - a 20-company hand-labelled set → scraper accuracy X/20 and scoring alignment Y/20;
  - cost per run in ₹.
- **Reference check:** `tests/*` (property and flow tests), `tests/prompts/*.json`, `spec "Definition of done"`.
- **Done when:** 100% of Critical pass and the report is visible on the dashboard.

## Phase 12: Demo Day hardening ⭐ (≈2 h)
- Full rehearsal on the deployed URL:
  - Start → counters move → 3 sends → simulator replies → bookings;
  - restart mid-thread; double-click Send; slow LLM.
- A backup list of known-good websites; a global pause button.
- Pitch: problem → live run → 3 decisions with proof metrics.
- **Checklist (Q01–Q07)** passes on the morning of Demo Day.

---

## Critical path, if time is short
**0 → 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 12**, with the evals for each phase written alongside. **9, 10 and 11** go in a minimal version first: CRM table + escalation, edit capture + retrieval, the harness with the Critical/High cases. Then they are expanded.
