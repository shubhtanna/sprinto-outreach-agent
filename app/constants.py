"""Values that must never change at runtime.

RECIPIENT is hard-coded on purpose (Demo Day rule): every outbound email and every
calendar invite goes to this address, whatever the contact record, env or database say.
There is deliberately no environment variable that can override it.
"""

RECIPIENT = "info@dayoneconsulting.in"

MY_TZ = "Asia/Kolkata"          # calls are offered and shown in IST
CALL_MINUTES = 30               # intro calls are 30 minutes (case study)
CALL_WINDOW_START = (10, 0)     # weekdays 10:00 IST ...
CALL_WINDOW_END = (18, 0)       # ... to 18:00 IST (last start 17:30)
BUFFER_MINUTES = 30             # never back to back: at least 30 free minutes between calls

# ICP size band (class eval slide): 50-200 employees, with a soft boundary.
SIZE_BAND = (50, 200)
SIZE_SOFT = (35, 300)           # 35-49 and 201-300 -> accepted as "near-band"; outside -> rejected

# Exact rejection reasons. The evals assert on these strings.
REASON_STAGE = "outside Series A-C"
REASON_NOT_B2B = "not B2B SaaS"
REASON_CERTIFIED = "already certified"
REASON_SIZE = "size far outside band"
REASON_COMPETITOR = "competitor"
REASON_CUSTOMER = "existing customer"
REASON_SIGNS = "too few buying signs"

# Reply statuses shown on the Live page and asserted by evals.
LABELS = ("interested", "needs_more_info", "hesitant", "not_interested", "ambiguous")

COMPETITORS = (
    "vanta", "drata", "secureframe", "thoropass", "scytale", "hyperproof", "laika",
    "strike graph", "anecdotes", "scrut", "delve", "comp ai", "auditboard", "tugboat logic",
    "a-lign", "sprinto", "trustcloud", "complyjet",
)
