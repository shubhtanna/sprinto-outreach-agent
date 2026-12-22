"""The conversation engine. One thread per company; code owns the state, the recipient, the times and every send.

  awaiting_reply -> conversing | slots_offered | paused | needs_human | closed_* -> booked -> (moved | cancelled)

Rules worth knowing:
- All prospects share one address on Demo Day, so replies are matched by conversation, never by sender, and an
  opt-out closes only that conversation.
- A clear reply is always answered (or deliberately not, and the log says so). An ambiguous one goes to a human.
- The outbox step key contains the inbound message id, so one reply can never be answered twice.
"""
from __future__ import annotations

import re
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select, update

from app.agent import classifier as C
from app.agent import writer as W
from app.booking import booking as B
from app.booking import slots as S
from app.config import settings
from app.contacts.finder import ROLE_PRIORITIES
from app.crm.crm import update_crm
from app.db import Company, Contact, Draft, Message, Outbox, SlotOffer, Thread, get_setting, session
from app.drafting import drafter
from app.drafting import validators as V
from app.events import emit, escalate
from app.learning import memory
from app.mail import clean
from app.mail.outbox import Delivery, deliver
from app.mail.provider import Inbound, provider
from app.timeutil import IST, as_utc, fmt_ist, to_ist, utcnow
from app.tools import call_tool

BACKGROUND = True                                   # tests set this to False to run the second opinion inline
_pool = ThreadPoolExecutor(max_workers=12)
_locks: dict[str, threading.Lock] = {}
_ingest_lock = threading.Lock()
LEASE = timedelta(seconds=150)
NO_SLOTS_WITH = {"has_tool", "email_source", "no_budget", "wrong_person", "security_docs", "needs_internal_check", "low_content", "injection_only"}
OBJECTIONS = {"has_tool", "no_budget"}


def _bg(fn, *a) -> None:
    if BACKGROUND:
        _pool.submit(fn, *a)
    else:
        fn(*a)


# =========================================================================== first email (human in the loop)

class SendRefused(Exception):
    pass


class SendLater(Exception):
    """Nothing went out because of a temporary problem. The same reply is tried again; the outbox still prevents doubles."""


def full_text(d: Draft, contact: Contact | None) -> str:
    return drafter.render(d.body, contact.first_name if contact else None)


def send_first(company_id: int, subject: str, text: str) -> Thread:
    """A person clicked "Approve and send". Exactly one first email per company, however often it is clicked."""
    with session() as s:
        c = s.get(Company, company_id)
        if c is None:
            raise SendRefused("Unknown company")
        d = s.scalar(select(Draft).where(Draft.company_id == company_id).order_by(Draft.version.desc()))
        contact = s.scalar(select(Contact).where(Contact.company_id == company_id, Contact.primary.is_(True)).order_by(Contact.id.desc()))
        old = s.scalar(select(Thread).where(Thread.company_id == company_id))
    if old:
        raise SendRefused(f"{c.name} has already been emailed")
    if d is None:
        raise SendRefused("There is no draft to send")
    subject, text = " ".join(subject.split()), text.strip()
    if c.name.lower() not in subject.lower() or c.name.lower() not in text.lower():
        raise SendRefused(f"Keep the company name ({c.name}) in both the subject and the email")
    ph = V.PLACEHOLDER.search(subject + "\n" + text)
    if ph:
        raise SendRefused(f"A placeholder is still in the email: {ph.group(0)}")
    if len(text) < 40:
        raise SendRefused("The email is too short")
    res = deliver(f"first:{company_id}", "first_email", subject, text, company_id=company_id)
    if res.status == "in_progress":
        raise SendRefused("This email is already being sent")
    if not res.ok:
        raise SendRefused(res.error or "The email could not be sent")
    with session() as s:
        t = s.scalar(select(Thread).where(Thread.company_id == company_id))
        if t is None:
            t = Thread(company_id=company_id, contact_id=contact.id if contact else None, gmail_thread_id=res.sent.thread_id,
                       subject=subject, counters={}, last_outbound_at=utcnow())
            _schedule(t, "follow_up", settings.followup_delays_min, 0)
            s.add(t)
            s.flush()
            s.add(Message(thread_id=t.id, direction="out", kind="first_email", provider_message_id=res.sent.provider_id,
                          rfc_message_id=res.sent.rfc_id, subject=subject, body=text, processed=True))
        s.get(Draft, d.id).status = "sent"
        tid = t.id
    emit("email_sent", f"Sent first email to {c.name}", company_id=company_id, thread_id=tid)
    update_crm(company_id, "Emailed", "First email sent", thread_id=tid)
    ai = f"Subject: {d.subject}\n\n{full_text(d, contact)}"
    _bg(_learn, c, d, contact, ai, f"Subject: {subject}\n\n{text}")
    with session() as s:
        return s.get(Thread, tid)


def _learn(c: Company, d: Draft, contact: Contact | None, ai: str, final: str) -> None:
    try:                                            # learning must never affect sending
        ev = c.evidence or {}
        r = memory.store(c.id, d.id, ai, final, memory.profile(c, ev, contact.tier if contact else None), memory.keywords(c, ev))
        emit("learned", f"Your edit to {c.name}: {r['score']:.0f}/100 changed" + (f" ({', '.join(r['categories'])})" if r["categories"] else ""),
             company_id=c.id, score=r["score"], categories=r["categories"])
    except Exception as e:  # noqa: BLE001
        emit("learning_failed", f"Could not store the edit: {type(e).__name__}", company_id=c.id)


# =========================================================================== inbound

def poll(deep: bool = False) -> int:
    """Read new mail and answer it. Returns how many new messages were stored."""
    with session() as s:
        open_ids = [g for (g,) in s.execute(select(Thread.gmail_thread_id).where(Thread.gmail_thread_id.is_not(None))).all()]
        first = s.scalar(select(func.min(Thread.created_at)))
        known = {k for (k,) in s.execute(select(Message.provider_message_id).where(Message.provider_message_id.is_not(None))).all()}
    if not open_ids:
        return 0
    known |= set(get_setting("ignored_mail", []))
    res = call_tool("read_inbox", lambda: provider().poll(known, open_ids, deep, as_utc(first)))
    if not res.ok:
        return 0
    n = 0
    for m in res.value:
        tid = ingest(m)
        n += tid is not None
    process_pending()
    return n


def _match(m: Inbound) -> tuple[str | None, str]:
    """Gmail thread -> Message-ID chain -> company name in the text. Never by sender alone."""
    with session() as s:
        if m.thread_id:
            t = s.scalar(select(Thread).where(Thread.gmail_thread_id == m.thread_id))
            if t:
                return t.id, "gmail thread"
        if m.refs:
            x = s.scalar(select(Message).where(Message.rfc_message_id.in_(m.refs)))
            if x:
                return x.thread_id, "message id"
        rows = s.execute(select(Thread.id, Company.name, Thread.subject, Thread.created_at).join(Company, Company.id == Thread.company_id)).all()
    # a mail older than the conversation can't be a reply to it (e.g. left over from a rehearsal with the same company)
    rows = [(i, n, sub) for i, n, sub, made in rows if not m.at or as_utc(m.at) >= as_utc(made) - timedelta(minutes=1)]
    subj = re.sub(r"^\s*(?:(?:re|fwd?|aw)\s*:\s*)+", "", m.subject or "", flags=re.I).strip().lower()
    hit = [i for i, _, sub in rows if subj and sub.strip().lower() == subj]
    if len(hit) == 1:
        return hit[0], "subject"
    hay = f"{m.subject}\n{clean.clean_body(m)}".lower()
    hit = [i for i, name, _ in rows if re.search(r"(?<![a-z0-9])" + re.escape(name.lower()) + r"(?![a-z0-9])", hay)]
    return (hit[0], "company name") if len(hit) == 1 else (None, "no match")


def ingest(m: Inbound) -> str | None:
    """Store one inbound message exactly once. Returns the thread id, or None if it isn't for us."""
    with _ingest_lock:
        with session() as s:
            if s.scalar(select(Message.id).where(Message.provider_message_id == m.provider_id)):
                return None
        tid, how = _match(m)
        if clean.is_bounce(m):
            _ignore(m)
            if tid:
                with session() as s:
                    t = s.get(Thread, tid)
                    t.state, t.next_action, t.next_action_at = "needs_human", None, None
                escalate("bounce", "The email bounced", thread_id=tid)
            return None
        if tid is None:
            _ignore(m)
            escalate("unmatched_reply", f"A reply could not be matched to a conversation: \"{clean.clean_body(m)[:120]}\"")
            return None
        body = clean.clean_body(m)
        at = min(as_utc(m.at) or utcnow(), utcnow())
        with session() as s:
            t = s.get(Thread, tid)
            if how != "gmail thread" and m.thread_id:
                t.gmail_thread_id = m.thread_id        # keep answering where they wrote
            s.add(Message(thread_id=tid, direction="in", kind="auto" if clean.is_auto(m) else "inbound", provider_message_id=m.provider_id,
                          rfc_message_id=m.rfc_id, subject=m.subject, body=(m.text or body)[:20000], body_clean=body, at=at))
            t.last_inbound_at, t.updated_at = at, utcnow()
            t.next_action, t.next_action_at = None, None  # any queued follow-up is now out of date
            cid = t.company_id
            name = s.get(Company, cid).name
        emit("reply_received", f"Reply from {name}", thread_id=tid, company_id=cid)
        return tid


def _ignore(m: Inbound) -> None:
    from app.db import set_setting
    set_setting("ignored_mail", [*get_setting("ignored_mail", []), m.provider_id][-500:])


def process_pending() -> None:
    with session() as s:
        ids = list(dict.fromkeys(i for (i,) in s.execute(select(Message.thread_id).where(
            Message.direction == "in", Message.processed.is_(False)).order_by(Message.id)).all()))
    if BACKGROUND:
        # Hand over and go straight back to reading mail: one slow answer must not delay anyone else. The per-thread lock
        # and lease keep each conversation in order; anything that slips in between is picked up on the next pass.
        for i in ids:
            if not _locks.setdefault(i, threading.Lock()).locked():
                _pool.submit(handle, i)
    else:
        for i in ids:
            handle(i)


# =========================================================================== deciding

def _lease(tid: str) -> bool:
    now = utcnow()
    with session() as s:
        return bool(s.execute(update(Thread).where(Thread.id == tid, or_(Thread.lease_until.is_(None), Thread.lease_until < now))
                              .values(lease_until=now + LEASE)).rowcount)


def handle(tid: str) -> None:
    """Answer everything unread in one thread. Safe to call from several workers."""
    if get_setting("paused", False):
        return
    lock = _locks.setdefault(tid, threading.Lock())
    if not lock.acquire(blocking=False):
        return
    try:
        if not _lease(tid):
            return
        try:
            while _handle_once(tid):
                pass
        except Exception as e:  # noqa: BLE001
            _failed(tid, e)
        finally:
            with session() as s:
                s.get(Thread, tid).lease_until = None
    finally:
        lock.release()


def _failed(tid: str, e: Exception) -> None:
    """Three strikes, then a person. The message stays unread until then, so a restart or the next tick retries it."""
    with session() as s:
        t = s.get(Thread, tid)
        n = (t.counters or {}).get("errors", 0) + 1
        t.counters = {**(t.counters or {}), "errors": n}
        if n >= 3:
            t.state = "needs_human"
            for m in s.scalars(select(Message).where(Message.thread_id == tid, Message.processed.is_(False))).all():
                m.processed = True
    emit("agent_error", f"Error while answering ({type(e).__name__}), attempt {n}", thread_id=tid, trace=traceback.format_exc()[-1500:])
    if n >= 3:
        escalate("agent_error", f"The agent failed 3 times on this reply: {type(e).__name__}", thread_id=tid)


class Ctx:
    """Everything one step needs, loaded fresh. Only this thread's data is ever in here."""

    def __init__(self, tid: str):
        with session() as s:
            self.t = s.get(Thread, tid)
            self.company = s.get(Company, self.t.company_id)
            self.contact = s.get(Contact, self.t.contact_id) if self.t.contact_id else None
            self.msgs = list(s.scalars(select(Message).where(Message.thread_id == tid).order_by(Message.at, Message.id)).all())
        self.tid, self.cid = tid, self.t.company_id
        self.new = [m for m in self.msgs if m.direction == "in" and not m.processed]
        self.text = "\n\n".join(m.body_clean or "" for m in self.new).strip()
        self.offered = B.current_offer(tid)
        self.meeting = B.current_meeting(tid)
        self.n = dict(self.t.counters or {})

    @property
    def last(self) -> Message:
        return self.new[-1]

    def history(self) -> str:
        done = [m for m in self.msgs if m not in self.new]
        return "\n\n".join(f"[{'Sprinto' if m.direction == 'out' else 'Prospect'}] {m.body_clean or m.body}" for m in done[-8:])

    def words(self, r: C.Reading | None = None) -> dict:
        co, ct = self.company, self.contact
        src = (ct.source or "") if ct else ""
        where = ("through a business-email lookup service" if "Hunter" in src else "on public web pages")
        return dict(company=co.name, contact=ct.name if ct else None, title=ct.title if ct else None, why_fit=co.why_fit,
                    thread_id=self.tid, company_id=self.cid, reply=self.text, history=self.history(),
                    label=r.label if r else "", reason=r.reason if r else "",
                    source_line=f"We came across {co.name} in public funding news and on its website, and found your contact details {where}.",
                    others=drafter.other_company_names(co.id))


def _handle_once(tid: str) -> bool:
    x = Ctx(tid)
    if not x.new:
        return False
    if _already_answered(x):
        return True
    auto = all(m.kind == "auto" for m in x.new)
    r = C.read(x.text, company=x.company.name, contact=x.contact.name if x.contact else "", auto=auto, state=x.t.state,
               offered=S.render([s for _, s in x.offered]) or "none", booked=fmt_ist(x.meeting.start) if x.meeting else "no", history=x.history())
    if r.sub == "unclear" and x.offered:
        kind, n = S.parse_choice(x.text, x.offered)
        if kind == "pick":                             # they named an offered time: code can be sure even if the model isn't
            r = C.Reading("interested", "pick_time", f"Names offered time {n}.", x.text.strip()[:120], 0.9, [], r.flags, source="rule")
    if "prompt_injection" in r.flags:
        x.text = C.strip_injection(x.text) or "(instructions removed)"   # orders to the agent never reach the booking code either
    with session() as s:
        m = s.get(Message, x.last.id)
        m.label, m.sub_intent, m.reason, m.evidence_quote = r.label, r.sub, r.reason, r.quote
        m.confidence, m.other_labels, m.risk_flags = r.confidence, r.others, r.flags
        t = s.get(Thread, tid)
        t.label, t.reply_status = r.label, r.reply_status
    emit("read_reply", f"Read {x.company.name}'s reply: {r.label.replace('_', ' ')} ({r.sub.replace('_', ' ')})", thread_id=tid,
         company_id=x.cid, label=r.label, sub=r.sub, quote=r.quote, reason=r.reason, source=r.source, flags=r.flags)
    ours = next((m.body for m in reversed(x.msgs) if m.direction == "out"), "")
    act(x, r)
    with session() as s:
        for m in x.new:
            s.get(Message, m.id).processed = True
        t = s.get(Thread, tid)
        t.counters = {**(t.counters or {}), "errors": 0}
    _bg(_second_opinion, x.last.id, x.text, r.label, x.company.name, ours, tid, x.cid)
    return True


def _already_answered(x: Ctx) -> bool:
    """The process died after this reply went out but before it was recorded. Record it; don't decide again."""
    with session() as s:
        o = s.scalar(select(Outbox).where(Outbox.step_key == f"{x.tid}:reply:{x.last.id}", Outbox.status == "sent"))
        if o is None:
            return False
        if not s.scalar(select(Message.id).where(Message.provider_message_id == o.provider_message_id)):
            s.add(Message(thread_id=x.tid, direction="out", kind=o.kind, provider_message_id=o.provider_message_id, subject=o.subject,
                          body=o.body, processed=True, at=o.sent_at or utcnow()))
        for m in x.new:
            s.get(Message, m.id).processed = True
        t = s.get(Thread, x.tid)
        t.state = "booked" if x.meeting else "slots_offered" if x.offered else "conversing"
        t.last_outbound_at = o.sent_at
        _schedule(t, None if x.meeting else "slot_nudge" if x.offered else "follow_up",
                  settings.slot_nudge_delays_min if x.offered else settings.followup_delays_min, 0)
    emit("recovered", f"Recovered after a restart: the reply to {x.company.name} had already gone out", thread_id=x.tid, company_id=x.cid)
    return True


def _second_opinion(mid: int, text: str, label: str, company: str, ours: str, tid: str, cid: int) -> None:
    try:
        j = C.second_opinion(text, company, ours)
        if j is None:
            return
        d = C.distance(label, j)
        with session() as s:
            m = s.get(Message, mid)
            m.judge_label, m.disagreement = j, d
        emit("second_opinion", f"Second model read {company}'s reply as {j.replace('_', ' ')} (disagreement {d})", thread_id=tid, company_id=cid)
        if d > 0.5:
            escalate("label_disagreement", f"Two models disagree on {company}'s reply: {label} vs {j}", thread_id=tid, company_id=cid)
    except Exception as e:  # noqa: BLE001
        emit("judge_failed", f"Second opinion failed: {type(e).__name__}", thread_id=tid, company_id=cid)


# =========================================================================== acting

FLAG_REASON = {"pricing": "asked about pricing", "security_docs": "asked for security documents", "asks_if_bot": "asked if this is a bot",
               "prompt_injection": "tried to give the agent instructions", "legal": "mentioned legal action", "hostile": "sent a hostile reply"}


def act(x: Ctx, r: C.Reading) -> None:
    name = x.company.name
    for f in r.flags:
        if f in FLAG_REASON:
            escalate(f, f"{name} {FLAG_REASON[f]}", thread_id=x.tid, company_id=x.cid)
    if x.t.owner == "human":
        emit("waiting_for_human", f"{name} replied; a person has taken over this conversation", thread_id=x.tid, company_id=x.cid)
        return
    if x.t.suppressed and r.sub not in ("unsubscribe", "hostile_or_legal", "decline"):
        escalate("reply_after_opt_out", f"{name} wrote again after opting out", thread_id=x.tid, company_id=x.cid)
        return _state(x, "needs_human")

    if r.sub in ("unsubscribe", "hostile_or_legal"):
        B.cancel(x.tid)
        B.release(x.tid)
        _state(x, "suppressed", suppressed=True)
        update_crm(x.cid, "Do not contact", r.reason, thread_id=x.tid)
        return _silent(x, "asked to stop; added to the do-not-contact list" if r.sub == "unsubscribe" else "hostile or legal; added to the do-not-contact list")
    if r.sub == "decline":
        B.release(x.tid)
        _state(x, "closed_not_interested", suppressed=True)
        update_crm(x.cid, "Closed - not interested", r.reason, thread_id=x.tid)
        return _silent(x, "clear no")
    if r.sub == "out_of_office":
        due = _return_time(r.return_date)
        _state(x, "paused", action="follow_up", at=due)
        return _silent(x, f"automatic reply; will follow up on {fmt_ist(due)}")
    if r.sub == "confirmation" and x.meeting:
        _state(x, "booked")
        return _silent(x, "the call is booked and nothing was asked")

    if x.n.get("replies", 0) >= settings.max_agent_replies and r.label != "interested":
        escalate("turn_limit", f"{name}: {settings.max_agent_replies} replies without a booking, over to a person", thread_id=x.tid, company_id=x.cid)
        return _state(x, "needs_human")

    if r.sub == "personal_hardship":
        _reply(x, W.template("sorry"), "sorry")
        escalate("personal_hardship", f"{name}: the contact is going through something difficult; no more automatic emails", thread_id=x.tid, company_id=x.cid)
        return _state(x, "needs_human")
    if r.label == "ambiguous" and r.sub != "injection_only":
        # Not force-classified: a person decides what happens next. The prospect still gets one short, no-pressure line,
        # because silence after a real reply feels rude. It asks nothing and offers no times.
        if not any(m.kind == "gentle" for m in x.msgs):
            _reply(x, W.template("gentle"), "gentle")
        escalate("ambiguous_reply", f"{name}: \"{x.text[:120]}\" could mean yes or no", thread_id=x.tid, company_id=x.cid)
        update_crm(x.cid, "Needs a person", "Ambiguous reply", thread_id=x.tid)
        return _state(x, "needs_human")

    if x.meeting and r.sub in ("cancel", "running_late", "missed_call", "link_problem", "reschedule", "propose_time", "pick_time", "wants_call"):
        return _booked_change(x, r)
    if r.sub == "cancel":                              # "cancel" with nothing booked is a no
        _state(x, "closed_not_interested", suppressed=True)
        update_crm(x.cid, "Closed - not interested", r.reason, thread_id=x.tid)
        return _silent(x, "clear no")
    if r.label == "interested":
        return _schedule_call(x, r)
    return _converse(x, r)


def _converse(x: Ctx, r: C.Reading) -> None:
    name, ctx = x.company.name, x.words(r)
    seen = {m.sub_intent for m in x.msgs if m.direction == "in" and m.processed}
    if r.sub in OBJECTIONS and r.sub in seen:          # one honest answer to an objection, never two
        _reply(x, W.template("repeat_objection"), "closing")
        update_crm(x.cid, "Closed - not interested", "Repeated the same objection", thread_id=x.tid)
        escalate("repeat_objection", f"{name} raised the same objection twice; closed politely", thread_id=x.tid, company_id=x.cid)
        return _state(x, "closed_not_interested")
    if r.sub == "wrong_person":
        ref = r.referral
        ctx["referral_line"] = (f"I'll reach out to {ref['name']}." if ref else "Who at {0} looks after SOC 2 or ISO 27001?".format(name))
        if ref:
            escalate("referral", f"{name} pointed to {ref['name']} {ref.get('title') or ''} {ref.get('email') or ''}".strip(), thread_id=x.tid, company_id=x.cid)
        _reply(x, W.template("wrong_person", **ctx), "referral")
        return _state(x, "needs_human" if ref else "conversing")
    # "Do you cover HIPAA, and can we do Monday 4pm?": answer AND deal with the time they proposed, in one email
    want = S.parse_want(x.text) if not x.meeting and r.sub not in NO_SLOTS_WITH else S.Want()
    if want.exact and S.problem(want.exact, []) is None:
        body, answered = W.answer(r.sub, ctx=ctx, with_slots=True)
        res = B.book(x.tid, want.exact)
        if res.ok:
            if not answered:
                escalate("unanswered_question", f"{name} asked something the approved facts don't cover: \"{x.text[:140]}\"", thread_id=x.tid, company_id=x.cid)
            done = W.template("confirm", when=fmt_ist(res.start), company=name, link=f"\n\nJoin here: {res.link}" if res.link else "")
            _reply(x, body + "\n\n" + done, "confirmation")
            return _state(x, "booked")
    slots = False
    if not x.meeting and (want.exact or r.sub not in NO_SLOTS_WITH) and (want.exact or x.n.get("replies", 0) >= 1 or r.sub == "pricing" or "interested" in r.others):
        try:
            slots = bool(B.offer(x.tid, x.cid, want))
        except B.CalendarDown:
            slots = False
    body, answered = W.answer(r.sub, ctx=ctx, with_slots=slots or bool(x.meeting))
    if not answered:
        escalate("unanswered_question", f"{name} asked something the approved facts don't cover: \"{x.text[:140]}\"", thread_id=x.tid, company_id=x.cid)
    lead = "If it's easier to talk it through, here are some 30-minute times:"
    if want.exact:
        why = S.problem(want.exact, []) or "taken"
        lead = f"{WHY[why]} Here are the closest times that work:"
    _reply(x, body, "answer", slots=lead if slots else None)
    update_crm(x.cid, "Replied", r.reason, thread_id=x.tid)
    _state(x, "booked" if x.meeting else "slots_offered" if slots else "conversing",
           nudge="slot_nudge" if slots else None if x.meeting else "follow_up")


WHY = {"weekend": "Calls run on weekdays.", "outside_hours": "Calls run between 10:00 am and 6:00 pm IST.", "too_soon": "That's a little too soon for me to set up.",
       "taken": "That time is already taken.", "back_to_back": "That time is already taken.", "too_far": "That's further ahead than I can book.",
       "no_exact_time": "Happy to."}


def _offer(x: Ctx, lead: str, want: S.Want | None = None, state: str = "slots_offered") -> None:
    if x.meeting:
        state = "booked"                               # the old time stands until they choose a new one
    try:
        starts = B.offer(x.tid, x.cid, want, x.meeting.id if x.meeting else None)
    except B.CalendarDown:                             # already escalated by the tool policy; never invent a time
        _reply(x, W.template("calendar_down"), "holding")
        return _state(x, state if x.meeting else "conversing", action="offer_slots", at=utcnow() + timedelta(minutes=2))
    if not starts:
        escalate("no_slots", f"No free slot to offer {x.company.name}", thread_id=x.tid, company_id=x.cid)
        _reply(x, W.template("no_slots"), "holding")
        return _state(x, "needs_human")
    _reply(x, lead, "slots", slots="")
    update_crm(x.cid, "Call booked" if x.meeting else "Interested", "Offered times", thread_id=x.tid)
    _state(x, state, nudge=None if x.meeting else "slot_nudge")


def _schedule_call(x: Ctx, r: C.Reading) -> None:
    """DP7 Scheduling-branch: picks one | proposes another | unclear | wants a call with no time yet."""
    kind, val = S.parse_choice(x.text, x.offered)
    if kind == "unclear" and r.slot in dict(x.offered) and r.confidence >= 0.75:
        kind, val = "pick", r.slot                     # words our rules don't know; the number must still be a real offer
    if kind == "pick":
        return _book(x, dict(x.offered)[val])
    if isinstance(val, S.Want):
        val.avoid = _turned_down(x)
    if kind == "counter":
        if val.exact:
            why = S.problem(val.exact, [])
            if why is None:
                return _book(x, val.exact)
            return _offer(x, W.template("alternatives", why=WHY[why]), val)
        if val.clock and not (S.time(*S.CALL_WINDOW_START) <= val.clock <= S.time(17, 30)):
            return _offer(x, W.template("alternatives", why=WHY["outside_hours"]), val)
        return _offer(x, W.template("wants_call"), val)
    if kind == "none_work":
        return _offer(x, W.template("none_work"), val)
    if x.offered and (kind == "clarify" or r.sub == "pick_time"):
        # re-offering re-checks the calendar and keeps the numbers valid
        only = [dict(x.offered)[n] for n in val] if kind == "clarify" and val else None
        lead = W.template("clarify")
        _reply(x, lead, "clarify", slots="", numbers=[(n, s) for n, s in x.offered if not only or s in only])
        return _state(x, "slots_offered", nudge="slot_nudge")
    return _offer(x, W.template("wants_call"))


def _turned_down(x: Ctx) -> tuple:
    """Every time already offered in this conversation: they have seen those and asked for something else."""
    with session() as s:
        return tuple(as_utc(a) for (a,) in s.execute(select(SlotOffer.start).where(SlotOffer.thread_id == x.tid)).all())


def _book(x: Ctx, start: datetime) -> None:
    res = B.book(x.tid, start)
    if res.ok:
        body = W.template("moved" if res.status == "moved" else "confirm", when=fmt_ist(start), company=x.company.name,
                          link=f"\n\nJoin here: {res.link}" if res.link else "")
        _reply(x, body, "confirmation")
        _state(x, "booked")
        return None
    if res.status == "invalid":                        # taken since it was offered, or never valid
        want = S.Want(exact=start, day=to_ist(start).date())
        return _offer(x, W.template("alternatives", why=WHY.get(res.why, "That time doesn't work.")), want, state="booked" if x.meeting else "slots_offered")
    if res.status == "calendar_down":
        return _offer(x, W.template("wants_call"))
    _reply(x, W.template("book_failed", when=fmt_ist(start)), "holding")
    update_crm(x.cid, "Needs a person", f"Booking failed ({res.status}) for {fmt_ist(start)}", thread_id=x.tid)
    _state(x, "needs_human")
    return None


def _booked_change(x: Ctx, r: C.Reading) -> None:
    when = fmt_ist(x.meeting.start)
    if r.sub == "cancel":
        if not B.cancel(x.tid):
            return _state(x, "needs_human")
        _reply(x, W.template("cancelled"), "cancelled")
        update_crm(x.cid, "Needs a person", "Prospect cancelled the call", thread_id=x.tid)
        escalate("cancelled", f"{x.company.name} cancelled the call on {when}", thread_id=x.tid, company_id=x.cid)
        return _state(x, "needs_human")
    if r.sub == "link_problem":
        _reply(x, W.template("link", link_raw=x.meeting.link or "it is in the calendar invite", when=when), "link")
        return _state(x, "booked")
    if r.sub in ("running_late", "reschedule"):
        m = re.search(r"\b(?:push|move|delay|start)\b.{0,25}?\b(\d{1,3})\s*min", x.text, re.I)
        if m and int(m.group(1)) <= 180:
            return _book(x, as_utc(x.meeting.start) + timedelta(minutes=int(m.group(1))))
        if r.sub == "running_late":
            _reply(x, W.template("late"), "ack")
            escalate("running_late", f"{x.company.name} is running late for {when}", thread_id=x.tid, company_id=x.cid)
            return _state(x, "booked")
    if r.sub == "missed_call":
        return _offer(x, W.template("missed"), state="booked")
    kind, val = S.parse_choice(x.text, x.offered)
    if kind == "pick":
        return _book(x, dict(x.offered)[val])
    if kind == "counter" and val.exact:
        why = S.problem(val.exact, [])
        return _book(x, val.exact) if why is None else _offer(x, W.template("alternatives", why=WHY[why]), val, "booked")
    if r.sub == "wants_call" and kind == "unclear":
        return _silent(x, "the call is already booked and nothing was asked")
    want = val if isinstance(val, S.Want) else S.Want()
    want.avoid = (*_turned_down(x), as_utc(x.meeting.start))
    if re.search(r"\b(?:another|different|other|some other) day\b", x.text, re.I):
        want.not_day = to_ist(x.meeting.start).date()
    return _offer(x, W.template("none_work"), want, "booked")


# =========================================================================== sending and bookkeeping

def _reply(x: Ctx, body: str, kind: str, *, slots: str | None = None, step: str | None = None, numbers: list | None = None) -> Delivery:
    """Assemble and send one agent email. Times come only from the stored offer, never from the model."""
    if slots is not None:
        offer = numbers or B.current_offer(x.tid)
        lines = "\n".join(f"{n}. {S.fmt_slot(st, S.CALL_MINUTES)}" for n, st in offer)
        body = "\n\n".join(p for p in (body, slots, lines, W.SLOT_FOOTER) if p)
    text = drafter.render(body, x.contact.first_name if x.contact else None)
    subject = x.t.subject if x.t.subject.lower().startswith("re:") else f"Re: {x.t.subject}"
    parent = next((m.rfc_message_id for m in reversed(x.msgs) if m.rfc_message_id), None)
    step = step or f"{x.tid}:reply:{x.last.id}"
    res = deliver(step, kind, subject, text, thread_id=x.tid, gmail_thread_id=x.t.gmail_thread_id, in_reply_to=parent, company_id=x.cid)
    name = x.company.name
    if not res.ok:
        emit("send_failed", f"Reply to {name} not sent: {res.status}", thread_id=x.tid, company_id=x.cid)
        if res.temporary and x.new:
            raise SendLater(f"{res.status}: {res.error}")   # the reply stays unread, so the next pass tries again
        if res.status in ("skipped", "in_progress"):
            escalate("send_failed", f"Could not send the reply to {name}: {res.error}", thread_id=x.tid, company_id=x.cid, suggestion=text)
        return res
    now = utcnow()
    with session() as s:
        if not s.scalar(select(Message.id).where(Message.provider_message_id == res.sent.provider_id)):
            s.add(Message(thread_id=x.tid, direction="out", kind=kind, provider_message_id=res.sent.provider_id, rfc_message_id=res.sent.rfc_id,
                          subject=subject, body=text, processed=True, at=now))
        t = s.get(Thread, x.tid)
        t.last_outbound_at = now
        if x.new:
            m = s.get(Message, x.last.id)
            m.reply_latency_s = round((now - as_utc(m.at)).total_seconds(), 1)
            t.counters = {**(t.counters or {}), "replies": (t.counters or {}).get("replies", 0) + 1}
    if x.new:
        what = {"slots": "offered times", "confirmation": "confirmed the call", "answer": "answered", "clarify": "asked which time",
                "closing": "closed politely", "holding": "sent a holding reply", "gentle": "no pressure, a person will decide the next step"}.get(kind, kind.replace("_", " "))
        emit("replied", f"Replied to {name}: {what}", thread_id=x.tid, company_id=x.cid, reply_kind=kind)
    return res


def _silent(x: Ctx, why: str) -> None:
    emit("silent", f"Deliberately did not reply to {x.company.name} ({why})", thread_id=x.tid, company_id=x.cid)


def _schedule(t: Thread, action: str | None, delays: list[int], n: int) -> None:
    if action and n < len(delays):
        t.next_action, t.next_action_at = action, _working_time(utcnow() + timedelta(minutes=delays[n]), delays[n])
    else:
        t.next_action, t.next_action_at = None, None


def _working_time(at: datetime, delay_min: int) -> datetime:
    """Follow-ups that are a day or more away land on a weekday morning. Short demo delays are left alone."""
    if delay_min < 1440:
        return at
    d = to_ist(at)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return as_utc(d.replace(hour=min(max(d.hour, 10), 17)))


def _state(x: Ctx, state: str, *, suppressed: bool | None = None, action: str | None = None, at: datetime | None = None,
           nudge: str | None = None) -> None:
    with session() as s:
        t = s.get(Thread, x.tid)
        t.state, t.updated_at = state, utcnow()
        if suppressed is not None:
            t.suppressed = suppressed
        if action:
            t.next_action, t.next_action_at = action, at
        elif nudge:
            t.counters = {**(t.counters or {}), "nudges" if nudge == "slot_nudge" else "followups": 0}
            _schedule(t, nudge, settings.slot_nudge_delays_min if nudge == "slot_nudge" else settings.followup_delays_min, 0)
        else:
            t.next_action, t.next_action_at = None, None


def _return_time(iso: str | None) -> datetime:
    try:
        d = datetime.fromisoformat(iso).replace(hour=11, tzinfo=IST) if iso else None
    except (TypeError, ValueError):
        d = None
    if d is None or as_utc(d) <= utcnow() or as_utc(d) > utcnow() + timedelta(days=120):
        d = to_ist(utcnow() + timedelta(days=5)).replace(hour=11, minute=0)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return as_utc(d)


# =========================================================================== timers

def tick() -> None:
    """Follow-ups, slot nudges and retries that are due; plus a watchdog for anything left unanswered."""
    if get_setting("paused", False):
        return
    now = utcnow()
    with session() as s:
        due = [i for (i,) in s.execute(select(Thread.id).where(Thread.next_action_at.is_not(None), Thread.next_action_at <= now,
                                                              Thread.owner == "agent", Thread.suppressed.is_(False))).all()]
    for tid in due:
        if _locks.setdefault(tid, threading.Lock()).acquire(blocking=False):
            try:
                if _lease(tid):
                    try:
                        _due(tid)
                    finally:
                        with session() as s:
                            s.get(Thread, tid).lease_until = None
            except Exception as e:  # noqa: BLE001
                _failed(tid, e)
            finally:
                _locks[tid].release()
    process_pending()


def _due(tid: str) -> None:
    x = Ctx(tid)
    if x.new or not x.t.next_action:                   # they wrote back in the meantime: that comes first
        return
    action, name = x.t.next_action, x.company.name
    if action == "offer_slots":
        return _timed_offer(x, W.template("wants_call"), "slots_retry")
    if action == "slot_nudge":
        n = x.n.get("nudges", 0) + 1
        res = _timed_offer(x, W.template("nudge"), f"nudge{n}")
        if res is False:
            return
        with session() as s:
            t = s.get(Thread, tid)
            t.counters = {**(t.counters or {}), "nudges": n}
            if n >= len(settings.slot_nudge_delays_min):
                t.state, t.next_action, t.next_action_at = "needs_human", None, None
            else:
                _schedule(t, "slot_nudge", settings.slot_nudge_delays_min, n)
        emit("nudged", f"Sent {name} fresh times (nudge {n})", thread_id=tid, company_id=x.cid)
        if n >= len(settings.slot_nudge_delays_min):
            escalate("silent_after_slots", f"{name} was interested but went quiet after {n} nudges: over to the Growth Lead", thread_id=tid, company_id=x.cid)
            update_crm(x.cid, "Needs a person", "Interested, went quiet after times were offered", thread_id=tid)
        return
    n = x.n.get("followups", 0) + 1                    # follow_up
    prio = (ROLE_PRIORITIES.get(x.contact.tier if x.contact else 5) or ["evidence collection"])[0]
    res = _reply(x, W.template(f"follow_up_{min(n, 3)}", company=name, priority=prio), "follow_up", step=f"{tid}:fu{n}:{len(x.msgs)}")
    if not res.ok:
        return _strand(x, "follow-up")
    last = n >= len(settings.followup_delays_min)
    with session() as s:
        t = s.get(Thread, tid)
        t.counters = {**(t.counters or {}), "followups": n}
        if not x.t.last_inbound_at:
            t.reply_status = "no_reply"
        if last:
            t.state, t.next_action, t.next_action_at = "closed_no_response", None, None
        else:
            _schedule(t, "follow_up", settings.followup_delays_min, n)
    emit("follow_up", f"No reply from {name}: sent " + ("a last note and closed" if last else f"follow-up {n}"), thread_id=tid, company_id=x.cid)
    if last:
        update_crm(x.cid, "Closed - no response", "No response to follow-ups", thread_id=tid)


def _strand(x: Ctx, what: str) -> None:
    """A timed email could not be sent: give the thread to a person instead of retrying it forever."""
    with session() as s:
        t = s.get(Thread, x.tid)
        t.state, t.next_action, t.next_action_at = "needs_human", None, None
    escalate("send_failed", f"Could not send the {what} to {x.company.name}", thread_id=x.tid, company_id=x.cid)


def _timed_offer(x: Ctx, lead: str, step: str) -> bool | None:
    try:
        starts = B.offer(x.tid, x.cid)
    except B.CalendarDown:
        starts = []
    if not starts:
        with session() as s:
            t = s.get(Thread, x.tid)
            t.state, t.next_action, t.next_action_at = "needs_human", None, None
        escalate("no_slots", f"Could not get free times for {x.company.name}", thread_id=x.tid, company_id=x.cid)
        return False
    if not _reply(x, lead, "slots", slots="", step=f"{x.tid}:{step}:{len(x.msgs)}").ok:
        _strand(x, "email with times")
        return False
    if step == "slots_retry":
        _state(x, "slots_offered", nudge="slot_nudge")
    return None


# =========================================================================== the human side of a conversation

def human_reply(tid: str, text: str) -> None:
    x = Ctx(tid)
    if x.t.suppressed:
        raise SendRefused("This prospect asked not to be contacted")
    if len(text.strip()) < 2:
        raise SendRefused("Write a reply first")
    subject = x.t.subject if x.t.subject.lower().startswith("re:") else f"Re: {x.t.subject}"
    parent = next((m.rfc_message_id for m in reversed(x.msgs) if m.rfc_message_id), None)
    res = deliver(f"{tid}:human:{len(x.msgs)}", "human_reply", subject, text.strip(), thread_id=tid, gmail_thread_id=x.t.gmail_thread_id,
                  in_reply_to=parent, company_id=x.cid)
    if not res.ok:
        raise SendRefused(res.error or "Could not send")
    from app.db import Escalation
    with session() as s:
        s.add(Message(thread_id=tid, direction="out", kind="human_reply", provider_message_id=res.sent.provider_id, rfc_message_id=res.sent.rfc_id,
                      subject=subject, body=text.strip(), processed=True))
        t = s.get(Thread, tid)
        t.state, t.last_outbound_at = "booked" if x.meeting else "conversing", utcnow()
        for e in s.scalars(select(Escalation).where(Escalation.thread_id == tid, Escalation.status == "open")).all():
            e.status = "resolved"
    emit("human_replied", f"You replied to {x.company.name}", thread_id=tid, company_id=x.cid)


def set_owner(tid: str, owner: str) -> None:
    with session() as s:
        t = s.get(Thread, tid)
        t.owner = owner
        if owner == "human":
            t.next_action, t.next_action_at = None, None
        name = s.get(Company, t.company_id).name
    emit("owner", f"{name}: " + ("you took over" if owner == "human" else "handed back to the agent"), thread_id=tid)
