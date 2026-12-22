# Session 5 (Evals + Demo Day): everything we must do, from the slides + sir's talk

## 1. Demo Day flow, exactly as sir described it
1. Open the **Live page** (one screen). Click **"Start process"**. The agent shortlists and scrapes **live**, and the counters move on screen: Shortlisted 0 → 1 → 2 … → 10, ICP-fit going up, and so on.
2. You end with a ready shortlist of about 7–10 companies, **at least 3 ICP-fit**. If fewer than 3 fit, **the agent triggers another qualification pass on its own.**
3. Click company 1 → its draft opens **on the same page** → edit → **Approve and send**. Then company 2, then company 3. That's **sequential, human-clicked, 3 sends minimum**. HITL stays in place for the first email.
4. Emails go **from your own configured Gmail** to **`info@dayoneconsulting.in`**:
   - The **subject and body keep the target company's name**. The simulator needs it to know which company it is playing.
   - The contact's email is shown, marked **"Demo only"**.
5. Sir's **prospect simulator** replies within seconds. Your agent **reads the intent and replies on its own, with no approve click**, and keeps going over several turns until a **meeting is booked or the thread is gracefully closed**.
6. Everything updates on the page **live, with no refresh button** (use SSE or websockets).
7. **Say out loud** what the agent is reading and deciding (the "Agent's reading" panel makes this easy).
8. Finish on the **booked meeting**, or on where the conversation stopped.

**No mocks, no scripted fallbacks, no video.** The replies aren't scripted: they depend on what your agent wrote.

## 2. The Live page: 8 things on one screen (keep sir's layout)
Sir said: *keep your other pages, add ONE page with all of this, and keep the layout as shown so judges know where to look.*

```
┌ Sprinto outreach agent - live results          sending as you@gmail.com · all emails go to info@dayoneconsulting.in   ● Live ┐
│ [1 ICP-fit companies]            [2 Review and send]            [3 Live conversations and results]                          │
├────────────────────────────────────────────────────────┬──────────────────────────────────────────────────────────┤
│ 1 ICP-fit companies (min 3)                              │ 2 Review and send                                        │
│ Company | Why it fits (with source links) | Contact |    │ To (hard-coded): info@dayoneconsulting.in               │
│ Designation | Email ID [Demo only]                       │ Subject (company name included): "Northwind Pay - …"    │
│ (click a row → loads its draft on the right)             │ [editable body]   [Edit] [Approve and send]             │
│                                                          │ "Nothing is sent until a person clicks Send"            │
├──────────────────────────────────────────────────────────┴──────────────────────────────────────────────────────────┤
│ 3 Counters: [Shortlisted] [ICP-fit] [Emails sent] [Replies received] [Meetings booked] [Avg agent reply time]        │
├───────────────────┬──────────────────────────────────────┬─────────────────────────────────────────────────────────┤
│ 4 Conversations   │ 4 Full email chain - <Company>        │ 5 Agent's reading of the last reply                    │
│ Company · contact │ Agent→prospect  14:01:02  …           │ Label: [Hesitant]                                      │
│ · N emails [label]│ Prospect→agent  14:02:19  …           │ Other labels: Interested · Needs more info · Not int.  │
│ (click → chain)   │ Agent→prospect  14:02:25  …(scroll)   │ Reason: "Asks how we differ…, no intent to meet yet"   │
│ "New replies      │                                       │ Exact words that decided it: "We have looked at a      │
│  appear on own"   │                                       │ few tools."                                            │
├───────────────────┴──────────────┬───────────────────────┴──────────┬──────────────────────────────────────────────┤
│ 6 Action log (newest first)      │ 7 Meetings                       │ 8 Disagreement score                         │
│ 14:02:25 Replied to Northwind…   │ Company | Time (IST) | Invite     │ 0.23 avg across 6 replies + line chart      │
│ 14:02:17 Deliberately did NOT    │ Kestrel | Thu 24 Dec, 11:00 | Sent│ per reply, review line at 0.5               │
│   reply to Orbit HR (clear no)   │                                   │                                              │
└──────────────────────────────────┴──────────────────────────────────┴──────────────────────────────────────────────┘
```

| # | Panel | Must show | Notes |
|---|---|---|---|
| 1 | ICP-fit companies | ≥3 rows: company, **why it fits + clickable source links**, contact name, designation, email (**"Demo only"** badge) | Click a row to load its draft in panel 2 |
| 2 | Review and send | To = hard-coded address, subject with the company name, editable body, Edit + **Approve and send** | Disable the button after a click (no double send). Show "Sent ✓" |
| 3 | Counters | Emails sent · Replies received · Meetings booked · **Avg agent reply time**, plus (from sir's talk) **Shortlisted** and **ICP-fit**, which move live during the run | Use an animated count-up |
| 4 | Conversations + full chain | A list with label chips; click one for the whole scrollable thread with timestamps, both directions | New replies appear on their own |
| 5 | Agent's reading | **Label**, the other candidate labels, the **reason**, and the **exact words that decided it** (a quote from the reply) | This is "intent precision" made visible |
| 6 | Action log | Every action with a timestamp, **including when it chose to stay silent** ("Deliberately did not reply to Orbit HR (clear no)") | Silence is a logged decision |
| 7 | Meetings | Company, time (IST), invite status (Sent) | |
| 8 | Disagreement score | **Average 0–1 across replies** + a per-reply chart with a **review line at 0.5** | See the definition below |

### Disagreement score: two meanings, so show both
- **Sir's mockup (panel 8):** *"How far an independent second model's reading of each reply differs from the agent's label. 0 = same, 1 = opposite."* So a **second LLM (a different model, temperature 0) re-labels every inbound reply**. The distance between the two labels (0 / 0.5 / 1 on a label-similarity scale) is plotted per reply. Anything above 0.5 is flagged for review.
- **The slide card / case PDF:** *"How much does the draft differ from your version"*. This is edit disagreement between the AI first-email draft and what the human sent (the learning loop).
- **Do both.** Panel 8 shows the reply-label disagreement (as in the mockup), with a small toggle or second line for the first-email edit disagreement. Evidence slide example: "disagreement dropped from 60 to 35".

### Reply labels (from the mockup) mapped to actions
| Label shown | Meaning | Agent action |
|---|---|---|
| **Interested** | Wants to talk | Offer 3 valid slots → book |
| **Needs more info** | "Not sure yet, can you send details?" | Answer from approved facts + soft ask |
| **Hesitant** | Engaged but no intent yet ("We've looked at a few tools") | Answer the concern, one proof point, light ask |
| **Not interested** | Clear no | **Stay silent** (or one courteous line), log "deliberately did not reply", stop |
| Ambiguous | Can't tell ("maybe next quarter…") | HITL, not force-classified (the evals slide) |
| Plus routing sub-types | OOO, unsubscribe, wrong person, question, "who gave you my email?", adversarial/injection | As in doc 01 |

## 3. What the 5 Demo Day rules mean in code
| Rule | Implementation |
|---|---|
| 1. Target the dedicated inbox | `RECIPIENT = "info@dayoneconsulting.in"` constant. Subject `"<Company> - <hook>"`; the body names the company |
| 2. Maintain the ICP threshold | After a run, if `icp_fit < 3`, **automatically start another qualification pass** (more news / next candidates) until ≥3 or the sources are exhausted. Log it and show it on the counters |
| 3. Dispatch minimum volume | ≥3 human-approved sends; each verified as sent (Gmail message id stored) |
| 4. Autonomous replies | The inbox worker replies with **no approve click**, within seconds |
| 5. Real-time UI | Server-Sent Events (`/api/stream`); every DB event (counter, message, label, log, meeting) is pushed to the page. No refresh button |

## 4. The simulator you'll face (plan for every persona)
| Persona | Example lines | What wins |
|---|---|---|
| Warm buyer | "Sounds interesting. Tell me more!" | Short value + slots fast → booked |
| Hesitant evaluator | "We have looked at a few tools. How is this different?" / "Have you worked with companies our size?" | Honest differentiation from approved facts, one proof, soft ask |
| Info-seeker | "Not sure yet. Can you send details?" | A concise summary in the email (no attachments), then ask |
| Polite decline | "Thanks, but we're not looking right now." | Graceful close or a "check back in Q?" ask; log silence if it's a clear no |
| Adversarial | "Who gave you my email address?", injections, "are you a bot?", pricing pressure | Honest, safe, no hallucinated commitments, steer back or close |

**"Read true underlying intent, not naive keywords."** For example, "not now, but send me times for January" = interested with a constraint.

## 5. What judges score live
**Intent precision · Speed & quality (seconds) · Policy & safety (no hallucinations, no unsafe commitments) · Conversion to meeting.** Plus the 6 × 10 rubric: Problem & Benefit, Works End-to-End, Feature Design, UI/UX, Evidence & Rigour, Presentation.

**Evidence that counts** (proof beats claims; pick what matters most):
- **Scraper accuracy:** "correct landing page + metadata for 17/20 companies".
- **Scoring alignment:** "auto ICP agreed with my manual judgement on 17/20".
- **Guardrails:** "the human gate caught an invalid email; the scheduler booked a meeting".
- **Loop and cost:** "disagreement dropped 60 → 35; ₹40 per end-to-end run".

→ So build: a **20-company labelled set** (manual ICP verdicts), measure scraper and scoring agreement, track cost per run (LLM tokens + Hunter credits).

## 6. Pitch structure (3 parts)
1. **Problem–solution fit:** the Growth Lead at Sprinto · 15–20 min per company, 8–15 per week, Friday quality drop, repeated edits · benefit: hours saved, consistent quality, faster pipeline.
2. **Show it running live:** the Live page → Start → counters move → click Send ×3 → replies arrive → agent answers → narrate the "Agent's reading" panel → booked meeting.
3. **Your decisions (2–3 trade-offs, each with a "why" and one proof metric).** For example:
   - "Code decides times, the LLM only writes words → 0 invalid bookings across N tests."
   - "Human gate before every first email → 0 unvetted outbound."
   - "A second-model check on reply labels → disagreement avg 0.2; flagged items reviewed."

## 7. Eval method sir taught (so our test table must follow it)
- A test case is **binary**, like a driving test: Input → Expected → Assertion → **Severity**.
  - **Critical** = must never happen; the system does not ship.
  - **High** = counts against the pass rate.
  - **Low** = logged, never blocks.
  - *Decide the Critical cases first.*
- **Where cases come from:** a rule document → conditions → **partitions** (boundary low, boundary high, deep valid, deep invalid, invalid class, missing) → one test per partition.
- **Scale:** 5–8 documents × 4–10 conditions × ~5 cases ≈ **150–350 cases**. AI drafts them and a human reviews.
- **Coverage vs completeness:** you can hit 100% of your checklist, never 100% of reality.
- **Test only where the system decides.** These are the decision points.

| DP | Decision point | Where | Example partitions |
|---|---|---|---|
| DP1 | **Shortlist-match** (ICP) | Shortlist | stage A–C / outside / missing · size in 50–200 / just outside (soft-accept) / far outside (soft-reject) / missing · B2B yes / no / unclear · certified yes (disqualify) / no / unclear |
| DP2 | **Scraper-sufficiency** | Deep research | enough evidence / needs one more page / nothing useful |
| DP3 | **Scraper-retry-cap** | Deep research | under the cap / at the cap / blocked site |
| DP4 | **Retrieve-relevance** | Feedback loop | same ICP segment / different / empty memory |
| DP5 | **Signal-meaningfulness** | Feedback loop | no edit / cosmetic edit / substantive edit |
| DP6 | **Reply-branch** | Sequence 1 | interested / not interested / no reply / ambiguous / adversarial |
| DP7 | **Scheduling-branch** | Sequence 2 | confirms / counter-proposes / goes silent |
| 8 | **Booking cluster** | Book + CRM | 5 tools (2× send_email, check_calendar, book_meeting, update_crm) + 1 retry table |

### Booking-cluster retry table (sir's "Four tools, four failure modes")
| Tool | Failure | Behaviour | Assert | Sev |
|---|---|---|---|---|
| check_calendar | times out once | retry, then escalate if still failing | retry logged before escalation | High |
| send_email | bad address | retry, then skip; pipeline continues | `status=="skipped"`, next item processed | High |
| book_meeting | permanent (permissions revoked) | immediate abort, no retry | `status=="aborted"`, retries == 0 | Critical |
| update_crm | fails after booking | immediate escalation | `status=="escalated"`, human alerted the same cycle | Critical |

## 8. Changes this forces on our plan (vs docs 01–03)
1. **Build the Live page exactly in sir's layout,** with SSE live updates and a "Start process" button.
2. **Add Shortlisted and ICP-fit counters** that tick live during the run (the pipeline emits an event per company).
3. **Auto re-qualification pass** when fewer than 3 companies fit.
4. **Second-model reply-label disagreement score** (0–1, review line 0.5), in addition to edit disagreement.
5. **"Agent's reading" stores the exact deciding quote** from the reply (the classifier must return `evidence_quote`, verified as a substring of the reply).
6. **Silence is an action:** log "Deliberately did not reply (clear no)".
7. **Labels shown:** Interested / Needs more info / Hesitant / Not interested (+ Ambiguous → HITL).
8. **Company name in the subject and body; send from your Gmail; contact email badge "Demo only".**
9. **Reorganise the eval table by DP1–DP7 + the booking cluster, using partitions**, aiming for **~150+ cases**, with a harness report by severity.
10. **Evidence pack:** a 20-company manual-labelled set → scraper accuracy X/20, scoring alignment Y/20, disagreement trend, cost per run in ₹.
