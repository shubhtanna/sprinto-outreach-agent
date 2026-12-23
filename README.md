# Sprinto outreach agent

Finds Series A-C B2B SaaS companies, checks them against Sprinto's ICP with evidence, finds the right person and drafts a personal
email. You approve and send. After that the agent reads every reply, answers on its own, books a 30-minute call and updates the CRM.
Everything shows live on one page.

## Try it without any keys

```bash
pip install -r requirements.txt
python -m evals.practice        # open http://127.0.0.1:8000 and click Start process
```

This is the real app with a simulated web, mailbox and prospects. The page says "PRACTICE MODE".

## Go live

1. **Database:** create a free Neon project and copy its connection string into `DATABASE_URL`.
2. **AI:** set `OPENAI_API_KEY` or `GEMINI_API_KEY`. With only an OpenAI key, `gpt-5.4-mini` reads and writes and `gpt-4.1` gives the second opinion; change them with `LLM_MODEL` and `JUDGE_MODEL`.
3. **Google:** in Google Cloud, enable the Gmail API and Calendar API, and create an OAuth client of type *Desktop app*. Put its id and
   secret in `.env`, then run `python -m app.google_login` on your computer and copy the printed `GOOGLE_REFRESH_TOKEN`.
   While the consent screen is in *Testing*, the token stops working after 7 days.
4. **Hunter:** set `HUNTER_API_KEY`.
5. **Deploy:** on Railway, *New Project > Deploy from GitHub repo*, add a PostgreSQL database, set `DATABASE_URL` to
   `${{Postgres.DATABASE_URL}}` and add the other values under *Variables*. Render works too (*New > Blueprint*); use a plan that doesn't sleep.
6. **Start clean:** set `RESET_ID` to any new word to wipe all data once (counters back to 0). Restarts with the same word change nothing.
7. Open `/healthz`: it should say mail `ready` and llm `ready`.

## How it works

| Step | Code |
|---|---|
| Discover: funding news or pasted websites | `app/discovery` |
| Research loop: at most 4 extra pages, failure detection | `app/research` |
| ICP decision: exact reasons, soft size band, second pass if fewer than 3 fit | `app/icp`, `app/pipeline.py` |
| Contact: compliance, security, CTO, CEO | `app/contacts` |
| Draft: every claim checked against its source | `app/drafting` |
| Send: exactly once, always to the hard-coded address | `app/mail`, `app/constants.py` |
| Replies: read, decide, answer, log deliberate silence | `app/agent` |
| Booking: 30 min, weekdays 10:00-18:00 IST, never back to back | `app/booking` |
| Learning from your edits | `app/learning` |
| Tool failure rules | `app/tools.py` |

The model reads and writes text. Code decides the recipient, the times, the state and whether anything is sent. See `DECISIONS.md`.

## Cost
Every paid call is recorded and priced in `app/costs.py` (list prices, checked 23 Dec 2026). The Live page shows the total, the cost per fit
company, per conversation and per meeting. Measured with the real AI over 36 test conversations: about Rs 1.70 to write one first email and
about Rs 1 to handle one conversation. Not included: hosting. Free credits make the real bill lower. Set `USD_INR` to change the rate.

## Tests and evals

```bash
python -m pytest -q -n auto     # unit tests, whole conversations, random conversations with injected failures
python -m evals                 # the test table by decision point; the report appears on the Evals tab
```

`python -m evals` uses the real model when an AI key is set, and the keyword fallback when it isn't. The report says which.
To measure agreement with your own judgement, fill `evals/my_labels.csv` (`website,fit,right_website`) and add `--label-set`.

## Two real inboxes

`python -m evals.two_inbox` plays 8 prospects from a second Gmail against the agent's real Gmail and Calendar, checks every turn and writes
`evals/reports/two_inbox_real.md`. It needs `PROSPECT_EMAIL` and `PROSPECT_REFRESH_TOKEN`. Add `--offline` to rehearse without them.
