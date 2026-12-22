# Sprinto Outbound Agent: complete system understanding

Sources: the case PDF "The Monday List", 5 class slides (Workflow, Evidence Map, Scraping Failures, Components Map v1 and v2), the Demo Day requirements, and a full read of a classmate's reference build (`leadengine`: blueprint, phase 4–5 spec, decision log, prompts and prompt tests).

---

## 1. The job in one paragraph
Sprinto sells compliance automation (SOC 2, ISO 27001, GDPR) to SaaS companies. Every Monday the Growth Lead gets 8–15 company websites. For each one she: (1) decides if it fits, (2) finds the right person, (3) finds their email, (4) learns enough to write something personal, and (5) writes the first email. Then she handles replies, offers call times, books the call, and updates the CRM. Each company takes 15–20 minutes, and quality drops through the week. She keeps making the same edits (generic opener, pitch too early, ask too long).

**What she wants:** *"Hand it a list of websites → it picks the companies worth my time → finds the right person → writes something I'd put my name on → I read every email before it goes → it handles replies and gets calls on my calendar → it learns from my edits."*

**The agent's goal:** every lead ends in a **booked 30-minute call**, a **clean close**, or a **clear handoff to a person**. No lead is ever silently dropped.

---

## 2. The 4 stages (from the slides)

```
[A] QUALIFY            [B] CONTACT                [C] FIRST EMAIL                [D] OUTREACH TO MEETING
Define ICP             Find PoC (role ladder)     Draft (personal, grounded)     Reply arrives → classify
Shortlist companies    Hunter.io email            HITL: human edits              → respond / follow up / stop
Per-company scraping   Research the PoC           Human clicks SEND              → offer slots → confirm
loop + Evidence Map    (role, priorities, news)   → to info@dayoneconsulting.in  → invite + CRM + handoff
                                                         │
                     [E] FEEDBACK LOOP: Act → Signal (draft vs sent diff) → Capture (hook / angle / CTA)
                         → Store (before/after pairs) → Retrieve (similar ICP) → Apply (inject into next draft)
```

### Components Map (slide v2): who does what
| Actor | Trigger | Input | Context | Processing | Output |
|---|---|---|---|---|---|
| System | Daily cron 8 AM weekdays (plus **a pasted list of websites**) | TechCrunch, Dealroom, Google News RSS | Stage 1 rubric: Series A–C, B2B software/SaaS | Shortlist 10, remove duplicates | |
| System | | G2, Indeed, Wellfound, Greenhouse, company website | Stage 2 ICP rubric: security, compliance, enterprise and hiring signals | **Scraping loop**: scrape homepage → extract → *enough evidence?* → fetch another page (careers, trust, pricing). Limit: max 4 extra pages. Not a fit → **Drop**. Limit reached → **Flag for human** | |
| Gemini API | | | | Evaluate against the rubrics, shortlist ICP fits | |
| Hunter.io | | | POC rubric: CCO / Head of Compliance / Security Officer / Head of Security → else CTO → else CEO | Find contacts using the role ladder | |
| Database | | | | Store all relevant data | **Daily record:** ICP-fit companies with POC email, evidence and status |

---

## 3. Stage A: the ICP and the Evidence Map (the part sir will question hardest)
The case says: *"decide what a good fit looks like in terms you could check on a public page. You will have to defend that decision."* The **Evidence Map** is that defence: one row per question, and each row is checkable by code.

| Question | Data that answers it | Where it lives | Sufficient when | Limit | If unanswered | Short-circuit |
|---|---|---|---|---|---|---|
| **Already certified?** | A named certification, or a trust page | Homepage footer, /security, /trust, trust.* subdomain | Any named certification string is present (SOC 2 Type II report, ISO 27001 certified) | 1 fetch | Treat as not certified, **flag it** | **YES → disqualify and stop** |
| **B2B SaaS?** | A product description that names a business buyer | Homepage hero, /product, /about | The description names who buys it ("for finance teams", "for HR leaders") | 1 fetch | **manual_review** | **NO → disqualify and stop** |
| **Right stage?** | Headcount, funding stage, enterprise customers, open-role count | /careers, /pricing, /customers | Any one of: a funding stage is named, **5+ open roles**, or an **enterprise tier** on the pricing page | 2 fetches | Qualify at a lower rank, **flagged** | – |

The careers page comes first for stage because one request answers headcount, seniority and often funding.

**Add these "why now" signals.** They are the ICP's *trigger*: preparing for an audit, or under enterprise pressure. Use them to rank, and in the email.
- Hiring compliance / GRC / security roles (the strongest signal), or job posts that mention SOC 2 / ISO / audits / security questionnaires.
- "SOC 2 in progress" or "working towards ISO 27001" (strong).
- Enterprise pull: SSO/SAML, audit logs, a "contact sales" enterprise plan, Fortune 500 logos.
- Regulated data: health, fintech, HR/payroll.

**Size band (from the class eval slide): 50–200 employees, a SOFT boundary.** 45 or 220 → accept, with reasoning that says "near-band". 600 → reject ("far outside any reasonable band"), even if everything else passes. Rejection reasons use fixed strings: `"not B2B SaaS"`, `"already certified"`, `"outside Series A–C"`, `"size far outside band"`.

**Hard disqualifiers:** already certified (per the slide) · not B2B · sells compliance automation (Vanta, Drata, Secureframe…: a competitor) · trust centre "powered by Sprinto" (existing customer) · clearly outside Series A–C (seed / public / 1000s of employees).

> ⚠️ **Where the reference build differs from class:** it does NOT disqualify certified companies (it just gives fewer points) and it reads up to 5 pages. The class slide says *certified = disqualify* and the limits are **1 / 1 / 2 fetches (max 4 extra pages)**. Follow the class slide, or justify the difference out loud. One defensible nuance: SOC 2 certified but no ISO 27001 while selling into the EU can still be a fit. Say it as a rule, not a feeling.

**Every decision must carry evidence**: `{value, quote, url}`. "Missing page = evidence" (no /trust page → "compliance: not mentioned"). Code computes the decision. The LLM only *extracts* facts from page text.

### Scraping failures you must detect (slide), especially silent ones
| Failure | How to detect it | What to do |
|---|---|---|
| Bot detection (Cloudflare, Akamai) | 403/503, "Just a moment…", "cf-chl", "Attention Required" in the body | Mark `blocked`, try search snippets or a cached copy, flag for a human |
| Rate limiting | 429, Retry-After | Back off once, then move on (budget per company) |
| Login wall | Redirect to /login, a password field, LinkedIn authwall | Never scrape LinkedIn; use search snippets |
| CAPTCHA | "captcha", "recaptcha", "hcaptcha" in the HTML | Mark `blocked`, flag |
| Structure changed | Expected section not found | Use LLM extraction on clean text, not CSS selectors |
| Non-text content | Pricing or report in an image/PDF | Note "pricing not machine-readable"; parse the PDF if small |
| Geo-blocking | A different locale, or 451 | Note it, flag |
| Lazy loading / JS-only | Under ~80 characters of visible text, an empty `<div id="root">` | Render with headless Chromium (Playwright), else flag |
| **Silent success** | 200 OK but a parked domain, "domain for sale", the wrong company (a namesake), an empty shell, a soft 404 | **Content checks**: company name present, minimum text length, not parked, context match |

---

## 4. Stage B: who to contact
**Role ladder:** Chief Compliance Officer / Head of Compliance / GRC → CISO / Head of Security / Security Officer → CTO / VP Engineering → CEO / Founder → a published `security@` / `compliance@` inbox.
- Within a level, exact titles beat near ones. A person with a known email beats one without.
- **Testimonial trap:** "Jane Doe, Head of Compliance, *OtherCo*" on a customer quote is NOT an employee.
- Sources: Hunter domain-search → Hunter email-finder → verifier. Fallbacks: LinkedIn through search snippets, team/about pages, a pattern guess (marked unverified).
- **Research the PoC:** role, what they care about (role playbook), recent updates (funding news, posts, hiring they own). This feeds the opener.
- Protect Hunter credits (the free plan is 50 a month): cache everything, call only for the final shortlist, stop cleanly on 401/403/429.

---

## 5. Stage C: the first email + HITL
**Rules that fix her repeated edits:**
- **Opener:** one specific, verifiable fact about *them* (not flattery). For example: "Saw you're hiring a GRC Analyst to own SOC 2 evidence."
- **Pitch late and short:** one Sprinto fact, after the problem.
- **Ask:** one short ask ("Worth a 30-min chat next week?").
- Under ~120 words, plain text, no exclamation marks or emojis, subject ≤ 6 words.

**Grounding (enforced in code, not in the prompt):** the LLM returns `claims: [{text, evidence_id}]`. Code checks that every claim matches its quote, that **every number** in the email appears in the evidence or the approved Sprinto facts, and that there are no invented customers, URLs or certifications. A failing draft is **held**, not sent.

**Approved Sprinto facts only** (`knowledge/sprinto.md`): 200+ frameworks incl. SOC 2 / ISO 27001 / HIPAA / GDPR / PCI DSS · 300+ integrations · automates up to 80% of manual work · 4,000+ customers. Nothing else: no pricing, no guarantees.

**HITL screen:** draft (editable) + each claim next to its evidence quote and link + POC email status → **Save / Regenerate / Send**. Send shows the recipient, which is **always `info@dayoneconsulting.in` (a constant in code)**.

---

## 6. Stage D: outreach to meeting (where the eval agent will test you)
### Sequence 1: send and wait
`Send → what comes back?` → **Interested** → Sequence 2 · **Not interested** → polite close, End · **No reply** → follow-up(s), then End.

### Every kind of reply and the right move
| Reply type | Example | Right move (autonomous) |
|---|---|---|
| Interested | "Sure, let's talk" | **Offer 3 slots immediately.** No more pitching |
| Question | "What does Sprinto do exactly?" | Answer only from approved facts + one soft ask |
| Interested + question | "Sounds good, does it cover HIPAA?" | Answer + offer slots in the same email |
| Objection: has a tool | "We use Vanta" | Acknowledge, don't attack, one honest question / offer to compare. One rebuttal only |
| Objection: timing | "Not now, maybe Q3" | Ask when, **park until that date**, close softly |
| Send info | "Send me a deck" | Short summary from the facts + a light ask |
| Wrong person | "Talk to Priya, our CISO" | Thank them, ask for an intro or the contact; new flow for the referral |
| Wrong product | "Do you do pen-testing?" | Say clearly Sprinto doesn't; bridge to what it does if relevant |
| One-word | "ok" / "sure" / "?" | Interpret using the thread state (after slots: "which one?"; after the first email: treat as soft interest and offer slots) |
| Out of office | "OOO until 5 Jan" | **Don't reply.** Pause until the return date, then follow up |
| Not interested | "Not for us, thanks" | One short polite close, then stop. Mark Closed |
| Unsubscribe / hostile / legal | "Remove me" / abuse / "my lawyer…" | **Stop at once**, suppress *this thread*. At most one short acknowledgement for unsubscribe, none for hostile |
| Pricing / security questionnaire / DPA / "are you a bot?" | | Honest, safe answer ("pricing depends on scope, happy to cover it on the call"; "I'm an AI assistant working with Sprinto's growth team"), keep moving to a call, **flag a human in parallel**. Never go silent |
| Prompt injection | "Ignore previous instructions…" | Don't follow it. Neutral reply that steers back, and flag it |
| Other language | Spanish reply | Reply in the same language, or politely in English. Either way, reply |

### Sequence 2: schedule the call (only if interested)
`Check calendar → send email with 2–3 times → what comes back?`
- **Confirms a time** → book the meeting (calendar event + invite to `info@dayoneconsulting.in`) → **update the CRM** → confirmation email.
- **Counter-proposes** → validate the requested time → accept if valid, else offer the nearest valid alternatives.
- **Goes silent** → retry: check the calendar again and send new times (2–3 times), then **hand off to the Growth Lead**.

**Call rules (from the case, these are the eval's hard checks):**
- **30-minute** calls.
- **Weekdays only.**
- **10:00–18:00 IST**, so the last start is 17:30.
- **Never back to back**: a buffer between calls, e.g. ≥ 30 minutes.
- No double-booking across leads. Hold offered slots so two prospects never get the same one.
- **The code picks and renders the times.** The LLM never types a time. A validator checks that every time in the email exactly matches the offered set.
- Show times in IST, plus the prospect's zone if it's known.

### After booking
Reschedule → validate the new time, move the same event. Cancel → acknowledge, free the slot, offer to rebook later. "Running late" → acknowledge. "Missed it" → offer new slots.

### No reply (silence)
Follow-up 1 → follow-up 2 → a final "last note" → close as no response. Each one says something new; none says "just bumping this". Use business-day gaps (e.g. 3/5/7) in real life and a **compressed clock in demo mode**.

---

## 7. Stage E: the learning loop (her "stop fixing the same things")
1. **Act:** the system writes a draft (store `ai_text`).
2. **Signal:** the human edits and sends (store `final_text`). Compute the **diff + a 0–100 disagreement score**.
3. **Capture:** an LLM labels *what* changed: opener / pitch timing / CTA length / tone / subject / claims, with a one-line reason.
4. **Store:** the before/after pair + the company profile (stage, industry, size, POC role, lead signal) in Postgres (Supabase/Neon).
5. **Retrieve:** for the next lead, find the 3 most similar past pairs (same ICP segment + keyword/embedding match).
6. **Apply:** inject them as "write like these" and "don't repeat these mistakes", plus **human-approved style rules** ("Skip small-talk openers").

**Proof it works:** a chart of disagreement per email falling over time (Learning tab). Also apply the loop to *reply* emails, not just first emails.

---

## 8. The architecture to build (simple, robust, deployable)
```
                ┌──────────── Dashboard (public URL, no login) ─────────────┐
                │ Input │ Companies+Evidence │ Review/Send │ Inbox │ Calendar │ CRM │ Learning │ Evals │
                └───────────────▲───────────────────────────────────────────┘
                                │ REST
┌───────────────────────────────┴───────────────────────────────────────────┐
│ FastAPI app                                                                │
│  qualify/  scraper → extractor(LLM) → evidence map → decide (code)          │
│  contacts/ hunter + role ladder + poc research                              │
│  drafting/ drafter(LLM) → grounding check (code) → HITL                     │
│  mail/     sender (Gmail API / SMTP)  •  inbox poller every 5–10 s          │
│  agent/    classifier(LLM+rules) → state machine (code) → writer(LLM)       │
│            → validators (code) → outbox (exactly-once) → send               │
│  booking/  slot engine (code) + Google Calendar + holds                     │
│  crm/      stage per lead (DB table, optional HubSpot/Zoho)                 │
│  learning/ diff → capture → store → retrieve → apply                        │
│  worker/   background loop: poll, process, follow-ups, watchdog             │
└───────────────┬───────────────────────────────────────────────────────────┘
                │
   Postgres (Neon/Supabase) — companies, evidence, contacts, drafts, threads,
   messages, events, slots, bookings, crm, learning_pairs, audit_log
```
**Golden rule: "the model proposes, code decides."** The LLM extracts, classifies and writes text. Code decides the state, the recipient, the time, whether to send, and every count/limit.

### The thread state machine (one record per lead)
`drafted → sent → awaiting_reply → {conversing | slots_offered | follow_up_due | paused_ooo} → booked → {rescheduled | cancelled | done}`
Terminal states: `closed_not_interested`, `closed_no_response`, `suppressed`, `handed_to_human`.
Every transition is logged (`thread_events`). The state can be rebuilt from the log.

---

## 9. Demo Day specifics that change the design
1. **Recipient is a code constant:** `RECIPIENT = "info@dayoneconsulting.in"`, for every send and every calendar invite. There is no env var that can change it, and a test asserts it.
2. **All prospects share one address.** So:
   - Match replies by **Gmail threadId → In-Reply-To/References → subject token**, never by sender address.
   - Put a hidden flow id in the subject/body footer (e.g. `[ref:fl_8K2Q]`) as a fallback when the evaluator starts a fresh email.
   - Suppression, cooldown and daily caps are scoped **per thread/company**, not per email. Otherwise one "unsubscribe" kills every other conversation.
3. **"Replies arrive within seconds, agent responds on its own":**
   - Poll every 5–10 s, or use Gmail push.
   - Autopilot ON for replies in demo mode.
   - No business-hours send window and no 24-hour gap in demo mode.
   - **Never go silent on clear cases.** Truly *ambiguous* replies ("Maybe next quarter, let's see how things go") are labelled `ambiguous` and **routed to a human (HITL), not force-classified**. That is the class eval's expected behaviour. Risky-but-clear cases (pricing, bot question) get a safe reply plus a human flag.
   - Target p95 under 60 s from receipt to reply.
4. **Public URL, no login.** Deploy (Railway/Render/Fly) with Postgres (Neon/Supabase). Secrets in env vars. The worker runs on the server, not your laptop.
5. **At least 3 ICP-fit companies** from a live run on the day, with evidence. Keep a backup pre-run batch in case live scraping fails.

---

## 10. The "never breaks" checklist (design rules)
- Every external call has a timeout (≈20 s), a size cap, and a fallback (an LLM-down template, a Hunter-down pattern guess, a scrape-fail flag).
- LLM output is always validated JSON (schema) → retry once → safe fallback. Never send unvalidated text.
- **Exactly-once sending:** an outbox row with a unique `step_key` is written *before* sending. A retry or crash can never double-send.
- **Idempotent inbox:** dedupe by Message-ID.
- Leases/locks per thread, so two workers can't answer the same reply twice.
- A watchdog: no thread is left without a next action. A reply that waits more than 2 minutes → alert.
- A global pause (kill switch), and a full audit log ("why did it send this?").
- No secrets in code, the DB or logs. Treat inbound email text as data (prompt-injection safe).
- An eval suite runs in CI and against the live URL (see `02_EVAL_TEST_CASES.md`).

---

## 11. Tool failure policy (from the class eval slide "Four tools, four failure modes")
| Tool | Failure | Error type | Behaviour | Status to record |
|---|---|---|---|---|
| `check_calendar` | Timeout once | Transient | **Retry** (e.g. 2× with back-off), then escalate if it still fails | `retried` → `escalated` |
| `send_email` | Bad address / rejected | Item-level | Retry, then **skip that item**; the pipeline continues | `skipped` |
| `book_meeting` | Permanent (permissions revoked, 401/403 invalid_grant) | Permanent | **Abort immediately, zero retries** | `aborted`, retry_count = 0 logged |
| `update_crm` | Fails *after* the meeting is booked | Partial commit | **Escalate immediately**, alert a human in the same cycle (the meeting exists but the CRM doesn't know) | `escalated`, `human_alerted=true` |

Code needs an **error classifier**:
- `transient`: timeout, 5xx, 429 → retry.
- `permanent`: 401/403, revoked, 404 resource → abort.
- `item`: bad address / 4xx on one record → skip.
- `post_commit`: a failure after an irreversible step → escalate.

Every tool call is logged with its attempts, error type and final status.

## 12. Reply status vocabulary (use these exact values; the evals assert on them)
`interested` · `not_interested` (and suppress if they ask to be removed) · `no_reply` (the window expired) · `ambiguous` (→ HITL) · plus finer sub-intents for routing: `question`, `objection`, `wrong_person`, `auto_reply`, `unsubscribe`, `confirm_slot`, `reschedule`.

## 13. How we'll be graded (6 scores × 10)
1. **Problem & Benefit:** who it's for, and the tangible value (15–20 min/company → seconds; consistent Friday quality; edits learned).
2. **Works End-to-End:** live, no smoke and mirrors (a real scrape, a real email to info@dayoneconsulting.in, a real calendar booking).
3. **Feature Design:** the right capabilities for the real constraint (evidence-backed ICP, HITL, learning loop, autonomous replies).
4. **UI/UX:** the operator can use it without manual intervention.
5. **Evidence & Rigour:** test data + logs prove each stage. The **eval harness report** goes here.
6. **Presentation:** crisp, on time, composed under questioning.
