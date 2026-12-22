# Decisions

| # | Decision | Instead of | Why |
|---|---|---|---|
| 1 | Code decides recipient, times, state and sending; the model only reads and writes text | An agent that calls tools freely | A wrong time or recipient can't be taken back. Prompt injection can change words, never actions |
| 2 | Already certified = rejected | Scoring certified companies lower | Class Evidence Map: they already have what we sell |
| 3 | Size 50-200, with 35-49 and 201-300 accepted as near-band | A hard cut-off | Class eval: 45 and 220 pass, 600 doesn't. The exact soft limits (35, 300) are ours |
| 4 | Replies matched by conversation, opt-outs per conversation | Matching by sender address | On Demo Day every prospect shares one address |
| 5 | Clear no = silence, logged. Ambiguous = a person decides, and the prospect gets one no-pressure line | Guessing a label, or silence | Class evals: not force-classified, routed to a human. One polite line costs nothing and silence feels rude |
| 6 | Price, "are you a bot?", "who gave you my email?" use fixed wording | Letting the model improvise | These are where a wrong sentence costs most |
| 7 | A blocked AI draft is replaced by a safe template | Holding every blocked reply for a person | A clear reply still gets an answer within seconds |
| 8 | Two disagreement scores: second model vs agent label (0-1), and your edits vs the draft | One of them | The mock-up defines the first, the case study needs the second |
| 9 | One process, one worker, state in Postgres | Queues and several services | Fewer parts to break in a live demo; a restart picks up where it stopped |
| 10 | Fewer than 3 fits after 2 extra passes = tell the user | Adding weaker companies | Every company on the list must be defensible |

Not built: LinkedIn scraping (login wall; search snippets only), Dealroom (paid), an external CRM (the CRM is a table in our database).
