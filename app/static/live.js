"use strict";
// Everything from the server is inserted as text, never as HTML: replies and scraped pages are untrusted.
const $ = id => document.getElementById(id);
const h = (tag, props, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) e[k] = v; else if (k === "class") e.className = v; else if (k === "value") e.value = v; else e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...kids.flat(Infinity).filter(k => k != null && k !== false));
  return e;
};
const LABEL = {interested: "Interested", needs_more_info: "Needs more info", hesitant: "Hesitant", not_interested: "Not interested", ambiguous: "Ambiguous"};
const tag = l => h("span", {class: "tag " + (l || "plain")}, LABEL[l] || "Awaiting reply");
const say = s => (s || "").replaceAll("_", " ");
const link = u => /^https?:\/\//.test(u || "") ? u : null;
let S = null, tab = "Live", company = null, thread = null, threadData = null, chart = "labels", prev = {}, busy = {}, pinned = false;
const edits = {};
// Examples fill panels that have no data yet. They are always marked, never counted, never stored, and go away with the first real item.
let examples = true; try { examples = localStorage.getItem("examples") !== "off"; } catch {}
const ex = (empty, ...k) => [h("p", {class: "empty"}, empty), examples ? h("div", {class: "ex"}, h("span", {class: "exl"}, "Example, not real data"), h("div", {inert: true}, k)) : ""];
const EX_SCORES = [0, .33, .6, 0, 0, 0].map((score, i) => ({n: i + 1, score, company: "Example", agent: "interested", judge: score > .5 ? "hesitant" : score ? "needs_more_info" : "interested"}));

async function post(url, body) {
  const r = await fetch(url, {method: "POST", headers: {"content-type": "application/json", "x-app": "live"}, body: JSON.stringify(body || {})});
  if (!r.ok) { const e = await r.json().catch(() => ({})); toast(typeof e.detail === "string" ? e.detail : "That didn't work (" + r.status + ")"); return false; }
  return true;
}
let tt; function toast(t) { $("toast").textContent = t; $("toast").hidden = false; clearTimeout(tt); tt = setTimeout(() => $("toast").hidden = true, 6000); }

// ---------------------------------------------------------------- live connection
function connect() {
  const es = new EventSource("/api/stream");
  es.onmessage = e => { S = JSON.parse(e.data); conn(true); draw(); };
  es.onerror = () => { conn(false); if (es.readyState === 2) setTimeout(connect, 2000); };
}
function conn(ok) { $("conn").className = "pill" + (ok ? " on" : ""); $("conn").lastChild.textContent = ok ? "Live - updates without refresh" : "Reconnecting"; }

function draw() {
  $("sub").replaceChildren(S.student ? S.student + " · " : "", "sending as ", h("b", {}, S.sender), " · all emails go to " + S.recipient);
  $("setup").hidden = !S.setup.length; $("setup").textContent = S.setup.join(" · ");
  $("pause").textContent = S.paused ? "Resume sending" : "Pause sending";
  $("pause").onclick = () => post("/api/pause", {value: !S.paused});
  $("tabs").replaceChildren(...["Live", "Needs you", "All companies", "Learning", "Evals"].map(t =>
    h("button", {"aria-current": t === tab ? "page" : null, onclick: () => { tab = t; draw(); other(); }}, t, t === "Needs you" && S.escalations.length ? h("span", {class: "n"}, S.escalations.length) : "")));
  $("live").hidden = tab !== "Live"; $("other").hidden = tab === "Live";
  if (tab === "Needs you") other();
  if (tab !== "Live") return;
  $("start").disabled = $("startlist").disabled = S.running;
  $("start").textContent = S.running ? "Running…" : "Start process";
  const last = S.log.find(l => !["replied", "read_reply", "second_opinion"].includes(l.kind));
  $("bar").hidden = !S.running;
  const done = S.log.filter(l => ["icp_fit", "dropped", "manual_review", "research_failed"].includes(l.kind)).length;
  $("bar").firstChild.style.width = Math.min(96, 6 + S.counters.shortlisted * 5 + Math.min(done, S.counters.shortlisted) * 4) + "%";
  steps();
  $("runmsg").textContent = S.running && last ? last.text : S.run?.status === "failed" ? "The last run failed: " + S.run.error : S.run ? `Last run: ${S.run.stats.shortlisted ?? 0} shortlisted, ${S.run.stats.fits ?? 0} ICP fit` : "";
  if (!S.companies.some(c => c.id === company)) company = (S.companies.find(c => !c.thread_id && c.draft) || S.companies[0])?.id ?? null;
  if (!thread || !pinned) { const t = S.threads.at(-1); if (t && !thread) thread = t.id; }
  fits(); review(); counters(); lanes(); convs(); logs(); meets(); score(); loadThread();
}

function steps() {
  const c = S.counters, sent = S.threads.length, ready = S.companies.filter(x => x.draft && !x.thread_id).length;
  const items = [["ICP-fit companies", c.icp_fit >= 3, c.icp_fit ? c.icp_fit + " found" : S.running ? "researching" : "click Start process"],
    ["Review and send", sent >= 3, sent ? `${sent} sent` + (sent < 3 ? `, ${3 - sent} to go` : "") : ready ? ready + " drafts ready" : "waiting for drafts"],
    ["Live conversations and results", c.meetings > 0, c.meetings ? `${c.meetings} meeting${c.meetings > 1 ? "s" : ""} booked` : c.replies ? `${c.replies} repl${c.replies > 1 ? "ies" : "y"} answered` : sent ? "waiting for replies" : "starts after you send"]];
  $("steps").replaceChildren(...items.map(([t, ok, m], i) => h("li", {class: ok ? "done" : null}, h("b", {}, ok ? "✓" : i + 1), t, h("span", {}, m))));
}

// ---------------------------------------------------------------- 1 and 2
function fits() {
  const m = S.maybe || []; $("maybe").hidden = !m.length;
  $("maybe").replaceChildren(h("h3", {}, "Please check: not a clear yes or no", h("small", {}, "These fail one rule but have strong reasons, or something was unclear. Nothing is sent unless you add them.")), ...m.map(c => h("div", {class: "maybe"},
    h("div", {}, h("b", {}, c.name), h("span", {}, c.one_liner), h("span", {}, c.why), whyBtn(c)),
    h("div", {class: "row"}, [["Add to list", true, "btn gold small"], ["Not a fit", false, "btn small"]].map(([t, fit, cls]) => h("button", {class: cls, onclick: async e => { e.target.disabled = true; if (await post(`/api/companies/${c.id}/decide`, {fit})) toast(fit ? `${c.name} added. Writing its draft` : `${c.name} removed`); else e.target.disabled = false; }}, t))))));
  const a = S.second_look; $("again").hidden = !a?.checked;
  if (a?.checked) $("again").replaceChildren(h("b", {}, "A low score is not a no. "), `The agent looked again at ${a.checked} low scorer${a.checked === 1 ? "" : "s"} and found a new reason to buy at ${a.found || "none"}.` + (a.found ? ` ${a.saved} joined the list` + (a.found > a.saved ? `; ${a.found - a.saved} failed another check, such as already having SOC 2 or ISO 27001.` : ".") : ""));
  const b = $("fits").tBodies[0];
  b.replaceChildren(...(S.companies.length ? S.companies.map(c => h("tr", {class: c.id === company ? "sel" : null, onclick: () => pick(c)},
    h("td", {}, h("button", {}, c.name), h("span", {class: "fitlabel" + (c.label === "Please check" ? " check" : "")}, c.label), c.thread_id ? h("span", {class: "st ok"}, "✓ Email sent") : h("span", {class: "st"}, c.draft ? "Draft ready" : "Writing draft…")),
    h("td", {title: c.reasoning}, c.one_liner || "", h("div", {class: "chips"}, c.chips.map(x => h("span", {class: "chip"}, x))), h("span", {class: "src"}, c.sources.length ? "Sources: " : "", c.sources.filter(s => link(s.url)).flatMap((s, i) => [i ? ", " : "", h("a", {href: s.url, target: "_blank", rel: "noopener noreferrer", onclick: e => e.stopPropagation()}, s.label)])), h("div", {}, whyBtn(c))),
    h("td", {}, c.contact?.name || "-"), h("td", {}, c.contact?.title || "-"),
    h("td", {}, c.contact?.email ? [c.contact.email, h("br"), h("span", {class: "tag demo"}, "Demo only")] : "-")))
    : [h("tr", {}, h("td", {colspan: 5, class: "empty"}, S.running ? "Researching companies. Fits appear here as they are found." : ex("No companies yet. Click Start process.",
      h("b", {}, "Northlane Pay"), h("div", {}, "Payments platform for retailers"), h("div", {class: "chips"}, ["Series B", "120 staff", "Hiring for compliance", "No SOC 2 found"].map(x => h("span", {class: "chip"}, x))), h("div", {}, "Priya Nair, Head of Compliance"))))]));
}
function pick(c) { company = c.id; if (c.thread_id) { thread = c.thread_id; pinned = true; } draw(); }

// The checks pick a company; the points only put the picked ones in order. This window shows both, with the sentence behind every point.
const whyBtn = c => h("button", {class: "whybtn", onclick: e => { e.stopPropagation(); why(c.id); }}, `${c.signs} of 7 buying signs${c.extra ? ` + ${c.extra} found later` : ""}`, h("u", {}, "why?"));
const quoted = m => h("small", {class: "q"}, `“${m.quote}” `, link(m.url) && !m.url.includes("google.com/goto") ? h("a", {href: m.url, target: "_blank", rel: "noopener noreferrer"}, "source") : "");
// A low score means look again, not no.
const second = l => h("div", {class: "second" + (l.moments.length ? " found" : "")}, h("h4", {}, "Second look", h("span", {}, `${l.sources} more sources read`)),
  l.moments.length ? l.moments.map(m => h("div", {class: "moment"}, h("b", {}, m.label), quoted(m), m.say ? h("p", {}, h("em", {}, "What you can say: "), m.say) : "")) : h("p", {}, "The score was low, so the agent searched for a new big customer, a new market, or buyers asking for security proof. It found nothing it could prove, so it stays out."));
async function why(id) {
  const r = await fetch(`/api/companies/${id}/why`); if (!r.ok) return toast("This company has not been researched yet");
  const w = await r.json(), box = $("why"), unknown = w.checks.filter(c => c.result === "unknown").length, best = [...w.points].filter(p => !p.got).sort((a, b) => b.max - a.max)[0];
  const look = w.second_look, n = Math.round(w.score), passed = w.checks.filter(c => c.result === "pass").length;
  box.replaceChildren(
    h("header", {}, h("h2", {id: "why-title"}, w.fit ? `Why ${w.name} was picked` : w.status === "manual_review" ? `Why ${w.name} needs a person` : `Why ${w.name} was not picked`), h("button", {class: "btn small", onclick: () => box.close()}, "Close")),
    h("p", {class: "lead"}, w.accepted ? "It did not pass every rule, but you added it yourself."
      : !w.strong && w.fit ? `Please check this one. It passes the rules, but its reasons are only about sales. Nothing shows yet that its customers ask for security proof.`
      : w.saved ? `Its score is low, so the agent looked again and found a real reason to buy. Number ${w.rank} of ${w.fits} in line to be emailed.`
      : w.fit ? `It passed the basics and shows ${w.signs} real buying signs. Number ${w.rank} of ${w.fits} in line to be emailed.`
      : w.status === "manual_review" ? (w.reason ? `It fails one rule (${w.reason}) but has strong reasons to buy, so you decide.` : "One check could not be answered, so you decide.") : w.reason === "too few buying signs" ? `It matches the basics, but has only ${w.signs + (look?.moments.length || 0)} proven reason${w.signs + (look?.moments.length || 0) === 1 ? "" : "s"} to buy now. It needs at least 2.${look ? " The agent looked a second time and still found no more." : ""}` : `It failed a check: ${w.reason}. Nothing else can make up for that.`),
    h("div", {class: "whygrid"},
      h("section", {}, h("h3", {}, "1. Does it fit?", h("span", {}, `${passed} passed${unknown ? `, ${unknown} not found` : ""}`)), h("ul", {class: "checks"}, w.checks.map(c => h("li", {class: c.result}, h("i", {"aria-hidden": "true"}, {pass: "✓", fail: "✕", unknown: "?"}[c.result]), h("div", {}, h("b", {}, c.name), h("span", {}, c.text), c.quote ? quoted(c) : "")))), look ? second(look) : ""),
      h("section", {}, h("h3", {}, "2. Who first?", h("span", {}, `${n} of ${w.max} points`)), h("p", {class: "hint", style: "margin:0 0 8px"}, `${w.signs} of 7 buying signs found. A sign counts only if a sentence proves it.`),
        h("ul", {class: "points"}, w.points.map(p => h("li", {class: p.got ? "got" : null}, h("div", {}, h("b", {}, p.label), h("span", {}, p.got ? `+${p.got}` : `0 of ${p.max}`)), h("div", {class: "track", style: `width:${p.max * 4}%`}, h("i", {style: `width:${p.got ? 100 : 0}%`})),
          p.got && (p.quote || link(p.url)) ? h("small", {}, p.quote ? `“${p.quote}” ` : "", link(p.url) ? h("a", {href: p.url, target: "_blank", rel: "noopener noreferrer"}, "source") : "") : "")),
          w.minus.map(m => h("li", {class: "minus"}, h("div", {}, h("b", {}, m.label), h("span", {}, `−${m.points}`))))),
        best && w.fit ? h("p", {class: "hint"}, "The points only set the order. Few companies get near 100, because that needs every sign at once.") : "")));
  box.showModal();
}
$("why").onclick = e => { if (e.target === $("why")) $("why").close(); };

let shown = null;
function review() {
  const c = S.companies.find(x => x.id === company), box = $("review");
  const key = c ? [c.id, c.draft?.id, c.thread_id, busy[c.id], S.paused].join() : "none" + examples;
  if (key === shown) return;             // never redraw under someone who is typing
  shown = key;
  if (!c) return box.replaceChildren(...ex("Drafts appear here once a company fits.", h("b", {}, "Customer security checks at Northlane Pay"),
    h("p", {}, "Hi Priya,"), h("p", {}, "I saw Northlane Pay is hiring a Compliance Analyst."), h("p", {}, "I'd guess retailers ask who can see their payment data before they sign. Sprinto collects that proof automatically. Would you be open to a 30-minute call?")));
  const d = c.draft, sent = !!c.thread_id;
  if (!d) return box.replaceChildren(h("p", {class: "empty"}, "Writing the draft for " + c.name + "…"));
  const e = edits[c.id] ??= {id: d.id, subject: d.subject, text: d.text, open: false};
  if (e.id !== d.id) Object.assign(e, {id: d.id, subject: d.subject, text: d.text});
  const sub = h("input", {id: "subj", value: e.subject, "aria-label": "Subject", readonly: sent || !e.open, oninput: x => e.subject = x.target.value});
  const txt = h("textarea", {id: "body", "aria-label": "Email text", value: e.text, readonly: sent || !e.open, oninput: x => e.text = x.target.value});
  const edit = h("button", {class: "btn", onclick: () => { e.open = true; sub.readOnly = txt.readOnly = false; mail.classList.add("edit"); txt.focus(); txt.setSelectionRange(0, 0); edit.disabled = true; }}, "Edit");
  const go = h("button", {class: "btn gold", disabled: !!busy[c.id], onclick: async () => {
    busy[c.id] = true; go.disabled = true; go.textContent = "Sending…";
    const ok = await post(`/api/companies/${c.id}/send`, {subject: sub.value, text: txt.value});
    busy[c.id] = false; if (!ok) { go.disabled = false; go.textContent = "Approve and send"; return; }
    toast("Sent to " + S.recipient); pinned = false; thread = null; const next = S.companies.find(x => x.id !== c.id && !x.thread_id && x.draft); if (next) company = next.id;
  }}, "Approve and send");
  edit.disabled = e.open;
  const mail = h("div", {class: "mail" + (e.open && !sent ? " edit" : "")},
    h("div", {class: "f"}, h("span", {}, "To"), h("span", {}, S.recipient), h("small", {}, "hard-coded")),
    h("div", {class: "f"}, h("span", {}, "Subject"), sub), txt);
  box.replaceChildren(mail,
    sent ? h("div", {class: "row"}, h("span", {class: "tag good"}, "✓ Sent")) : h("div", {class: "row"}, edit, go,
      h("button", {class: "btn", onclick: async x => { x.target.disabled = true; x.target.textContent = "Writing…"; if (!await post(`/api/companies/${c.id}/regenerate`)) { x.target.disabled = false; x.target.textContent = "Rewrite"; } }}, "Rewrite")),
    d.problems.length && !sent ? h("p", {class: "warn"}, "Check before sending: " + d.problems.join("; ")) : "",
    h("p", {class: "hint"}, sent ? "The agent handles the replies from here." : (c.contact?.name ? "For " + c.contact.name + ", " + c.contact.title + ". " : "") + "Nothing is sent until a person clicks Send" + (d.learned_from ? ` · learned from ${d.learned_from} past edit(s)` : "")),
    d.claims.length ? h("details", {}, h("summary", {}, `Evidence behind this email (${d.claims.length})`), h("ul", {}, d.claims.map(k => h("li", {}, k.text + " ", link(k.url) ? h("a", {href: k.url, target: "_blank", rel: "noopener noreferrer"}, "source") : "", h("br"), h("small", {}, "“" + k.quote + "”"))))) : "");
}

// ---------------------------------------------------------------- 3
function counters() {
  const c = S.counters, items = [["shortlisted", "Shortlisted"], ["icp_fit", "ICP-fit companies"], ["emails_sent", "Emails sent"], ["replies", "Replies received"], ["meetings", "Meetings booked"], ["avg_reply_s", "Average agent reply time"]];
  $("counters").replaceChildren(...items.map(([k, l]) => h("div", {class: prev[k] !== undefined && prev[k] !== c[k] ? "up" : null}, h("strong", {}, k === "avg_reply_s" ? (c[k] == null ? "-" : Math.round(c[k]) + " s") : c[k]), h("span", {}, l, k === "avg_reply_s" && c[k] == null ? h("small", {class: "later"}, "measured from the first reply") : ""))));
  prev = {...c};
}
// ---------------------------------------------------------------- who handled each reply
const LANES = [["alone", "Agent, alone", "The meaning is clear, nothing is sensitive, and the approved facts and calendar rules cover it."],
  ["told", "Agent, and it told you", "It did its part, but you should know: pricing, security documents, a trick, or a question outside the approved facts."],
  ["stopped", "You", "Unclear, personal, cancelled or going in circles. The agent stops and waits for you."]];
const seen = new Set(); let laneKey = "", firstLanes = true;
let sentBefore = null;
function lanes() {
  if (sentBefore !== null && sentBefore < 3 && S.threads.length >= 3) $("lanes-card").scrollIntoView({behavior: "smooth", block: "start"});   // the third email is out: replies are next
  sentBefore = S.threads.length;
  const D = S.decisions, key = JSON.stringify(D); if (key === laneKey) return; laneKey = key;
  const done = D.filter(d => d.lane !== "deciding"), alone = done.filter(d => d.lane === "alone").length, now = D.filter(d => d.lane === "deciding");
  $("tally").textContent = now.length ? "Reading " + now.map(d => d.company).join(", ") + "…" : done.length ? `${alone} of ${done.length} needed nobody` : "Each reply lands in one of these three";
  $("lanes").replaceChildren(...LANES.map(([k, t, rule]) => { const L = done.filter(d => d.lane === k);
    return h("section", {class: "lane " + k}, h("h3", {}, t, h("b", {}, L.length)), h("p", {}, rule), h("div", {class: "cards"}, L.map(d => { const id = d.thread_id + d.at + k, fresh = !firstLanes && !seen.has(id); seen.add(id);
      return h("button", {class: fresh ? "new" : null, onclick: () => { thread = d.thread_id; pinned = true; threadData = null; draw(); }}, h("strong", {}, d.company), h("q", {}, d.said), h("span", {}, d.why), h("em", {}, d.did)); }))); }));
  firstLanes = false;
}

// ---------------------------------------------------------------- 4 and 5
function convs() {
  $("convs").replaceChildren(...(S.threads.length ? S.threads.map(t => h("button", {class: "conv" + (t.id === thread ? " sel" : ""), onclick: () => { thread = t.id; pinned = true; threadData = null; draw(); }},
    h("span", {}, h("b", {}, t.company), h("small", {}, `${t.contact || "Team"} · ${t.emails} email${t.emails === 1 ? "" : "s"}` + (t.state === "needs_human" ? " · needs you" : t.state === "booked" ? " · booked" : ""))), tag(t.label)))
    : ex("Conversations start after you send.", h("div", {class: "conv"}, h("span", {}, h("b", {}, "Northlane Pay"), h("small", {}, "Priya Nair · 3 emails")), tag("interested")))));
}
let inflight = false, again = false;
async function loadThread() {
  if (!thread) { chain(); return; }
  if (inflight) { again = true; return; }
  inflight = true;
  try { const id = thread, r = await fetch("/api/threads/" + id); if (r.ok && id === thread) { threadData = await r.json(); chain(); } } catch {}
  inflight = false; if (again) { again = false; loadThread(); }
}
let chainKey = "";
const exReading = t => ex(t, h("span", {class: "tag big interested"}, "Interested"), h("p", {class: "hint"}, "wants a call · 96% sure"), h("span", {class: "lab"}, "Reason"), h("div", {}, "Agrees to talk and asks for no details first."),
  h("span", {class: "lab"}, "Exact words that decided it"), h("blockquote", {}, "“let's talk”"), h("p", {class: "hint"}, "Second model: Interested · disagreement 0"));
function chain() {
  const t = threadData, box = $("chain"), rd = $("reading");
  $("chain-title").textContent = "Full email chain" + (t ? " - " + t.company : "");
  if (!t) { chainKey = ""; box.replaceChildren(...ex(S.threads.length ? "Select a conversation." : "The emails appear here after you send.",
      h("div", {class: "msg in"}, h("header", {}, "Prospect to agent"), h("p", {}, "Sounds good, let's talk.")), h("div", {class: "msg out"}, h("header", {}, "Agent to prospect"), h("p", {}, "Glad to. These times are free: 1. Mon 11:00 am  2. Tue 3:00 pm  3. Wed 10:00 am")))); rd.replaceChildren(...exReading("The agent's reading appears when a reply arrives.")); return; }
  const key = t.id + t.messages.length + t.state + t.owner;
  if (key !== chainKey) {
    chainKey = key;
    box.replaceChildren(...t.messages.map(m => h("article", {class: "msg " + m.dir + (["human_reply", "first_email"].includes(m.kind) ? " you" : "")}, h("header", {}, h("span", {}, m.dir === "in" ? "Prospect to agent" : m.kind === "human_reply" || m.kind === "first_email" ? "You to prospect" : "Agent to prospect"), h("time", {}, m.at)), h("p", {}, m.text))));
    box.scrollTop = box.scrollHeight;
  }
  const r = t.reading;
  rd.replaceChildren(...(r ? [h("span", {class: "tag big " + r.label}, LABEL[r.label]), h("p", {class: "hint", style: "margin-top:6px"}, say(r.sub) + (r.confidence ? ` · ${Math.round(r.confidence * 100)}% sure` : "")),
    h("span", {class: "lab"}, "Other labels"), h("div", {class: "row", style: "margin:0"}, Object.keys(LABEL).filter(l => l !== r.label && l !== "ambiguous").map(tag)),
    h("span", {class: "lab"}, "Reason"), h("div", {}, r.reason), h("span", {class: "lab"}, "Exact words that decided it"), h("blockquote", {}, "“" + r.quote + "”"),
    r.flags.length ? h("p", {class: "warn"}, "Flagged for a person: " + r.flags.map(say).join(", ")) : "",
    r.judge ? h("p", {class: "hint"}, `Second model: ${LABEL[r.judge]} · disagreement ${r.disagreement}`) : "",
    h("div", {class: "row"}, h("button", {class: "btn small", onclick: () => post(`/api/threads/${t.id}/owner`, {value: t.owner === "human" ? "agent" : "human"})}, t.owner === "human" ? "Hand back to agent" : "Take over"))]
    : exReading("Waiting for the first reply.")));
}

// ---------------------------------------------------------------- 6, 7, 8
function logs() { $("log").replaceChildren(...S.log.map(l => h("li", {class: l.kind}, h("time", {}, l.at), h("i"), h("span", {}, l.text))), ...(S.log.length ? [] : [h("li", {class: "exli"}, h("div", {}, ex("Every step the agent takes appears here.", ...["Northlane Pay fits the ICP: Series B, 120 staff", "Drafted email for Northlane Pay", "Sent first email to Northlane Pay"].map(t => h("p", {}, t)))))])); }
function meets() {
  $("meetings").replaceChildren(S.meetings.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Company", "Time (IST)", "Invite"].map(x => h("th", {}, x)))), h("tbody", {}, S.meetings.map(m => h("tr", {}, h("td", {}, h("b", {}, m.company)), h("td", {}, m.when), h("td", {}, h("span", {class: "tag " + (m.invite === "sent" ? "good" : "bad")}, m.invite === "sent" ? "Sent" : say(m.invite))))))) : h("div", {}, ex("No meetings booked yet.", h("table", {}, h("thead", {}, h("tr", {}, ["Company", "Time (IST)", "Invite"].map(x => h("th", {}, x)))), h("tbody", {}, h("tr", {}, h("td", {}, h("b", {}, "Northlane Pay")), h("td", {}, "Tue, 3:00 pm"), h("td", {}, h("span", {class: "tag good"}, "Sent"))))))) );
}
let scoreKey = "";
function score() {
  const L = chart === "labels", pts = L ? S.disagreement : S.edits.map(e => ({n: e.n, score: e.score / 100, company: S.companies.find(c => c.id === e.company_id)?.name, cats: e.categories}));
  const key = chart + examples + JSON.stringify(pts); if (key === scoreKey) return; scoreKey = key;
  const avg = pts.length ? pts.reduce((a, p) => a + p.score, 0) / pts.length : null;
  $("score").replaceChildren(
    h("div", {class: "seg"}, [["labels", "Reading of replies"], ["edits", "Your edits to drafts"]].map(([k, t]) => h("button", {"aria-pressed": String(chart === k), onclick: () => { chart = k; score(); }}, t))),
    h("div", {}, h("span", {class: "big"}, avg == null ? "-" : avg.toFixed(2)), " ", h("span", {class: "hint"}, pts.length ? `average across ${pts.length} ${L ? "repl" + (pts.length > 1 ? "ies" : "y") : "sent email" + (pts.length > 1 ? "s" : "")}` : L ? "no replies scored yet" : "no emails sent yet")),
    ...(pts.length ? [line(pts, L)] : examples ? [ex("", line(L ? EX_SCORES : EX_SCORES.map((p, i) => ({...p, score: [.6, .45, .3, .2, .1, .05][i], cats: []})), L))[1]] : []),
    h("p", {class: "hint"}, L ? "How far an independent second model's reading of each reply differs from the agent's label. 0 = same, 1 = opposite." : "How much your sent version differs from the AI draft. 0 = sent as written, 1 = rewritten. It should fall as the agent learns."),
    pts.length ? h("details", {}, h("summary", {}, "Table"), h("table", {}, h("tbody", {}, pts.map(p => h("tr", {}, h("td", {}, p.n), h("td", {}, p.company || ""), h("td", {}, p.score.toFixed(2)), h("td", {}, tipText(p, L))))))) : "");
}
const tipText = (p, L) => L ? `${LABEL[p.agent]} vs ${LABEL[p.judge]}` : (p.cats || []).join(", ") || "no change";
function line(pts, L) {
  const W = 360, H = 150, l = 26, r = 12, t = 10, b = 26, NS = "http://www.w3.org/2000/svg";
  const s = (n, a, txt) => { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); if (txt != null) e.textContent = txt; return e; };
  const x = i => pts.length === 1 ? (l + W - r) / 2 : l + i * (W - l - r) / (pts.length - 1), y = v => t + (1 - v) * (H - t - b);
  const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Disagreement by " + (L ? "reply" : "email") + "; values are in the table below"});
  for (const v of [0, 1]) svg.append(s("line", {x1: l, x2: W - r, y1: y(v), y2: y(v), stroke: "#dfe2ea"}), s("text", {x: l - 6, y: y(v) + 4, "text-anchor": "end", "font-size": 11, fill: "#5d6373"}, v));
  if (L) svg.append(s("line", {x1: l, x2: W - r, y1: y(.5), y2: y(.5), stroke: "#b9400a", "stroke-dasharray": "4 3"}), s("text", {x: W - r, y: y(.5) - 5, "text-anchor": "end", "font-size": 11, fill: "#5d6373"}, "Review line 0.5"));
  svg.append(s("polyline", {points: pts.map((p, i) => x(i) + "," + y(p.score)).join(" "), fill: "none", stroke: "#2347d9", "stroke-width": 2, "stroke-linejoin": "round"}));
  const box = h("div", {class: "chart"}), tip = h("div", {class: "tip", hidden: true}), step = Math.ceil(pts.length / 10);
  pts.forEach((p, i) => {
    svg.append(s("circle", {cx: x(i), cy: y(p.score), r: 4.5, fill: L && p.score > .5 ? "#d9500f" : "#2347d9", stroke: "#fff", "stroke-width": 2}));
    if (i % step === 0) svg.append(s("text", {x: x(i), y: H - 12, "text-anchor": "middle", "font-size": 11, fill: "#5d6373"}, p.n));
    const hit = s("circle", {cx: x(i), cy: y(p.score), r: 14, fill: "transparent", tabindex: 0});
    const on = () => { tip.textContent = `${p.company || ""} ${p.score.toFixed(2)} · ${tipText(p, L)}`; tip.hidden = false; tip.style.left = Math.min(80, Math.max(20, x(i) / W * 100)) + "%"; tip.style.top = y(p.score) / H * 100 + "%"; }, off = () => tip.hidden = true;
    hit.onpointerenter = hit.onfocus = on; hit.onpointerleave = hit.onblur = off; svg.append(hit);
  });
  svg.append(s("text", {x: (l + W - r) / 2, y: H - 1, "text-anchor": "middle", "font-size": 10.5, fill: "#5d6373"}, L ? "Reply number" : "Email number"));
  box.append(svg, tip); return box;
}

// ---------------------------------------------------------------- other pages
const grid = (heads, rows) => h("div", {class: "scroll", style: "max-height:none"}, h("table", {}, h("thead", {}, h("tr", {}, heads.map(x => h("th", {}, x)))), h("tbody", {}, rows.map(r => h("tr", {}, r.map(c => h("td", {}, c)))))));
const card = (t, ...k) => h("section", {class: "card"}, h("h2", {}, t), ...k);
let otherKey = "";
async function other() {
  const box = $("other"), my = tab; if (my === "Live") return;
  if (my === "Needs you") {
    const key = my + examples + S.escalations.map(e => e.id); if (key === otherKey && box.childElementCount) return; otherKey = key;
    return box.replaceChildren(...(S.escalations.length ? S.escalations.map(e => {
      const t = S.threads.find(x => x.id === e.thread_id), ta = h("textarea", {rows: 5, value: e.suggestion || "", "aria-label": "Your reply"});
      return card(e.text, h("p", {class: "hint", style: "margin-top:0"}, `${e.at} · ${say(e.kind)}${t ? " · " + t.company : ""}`), t ? ta : "", h("div", {class: "row"},
        t ? h("button", {class: "btn gold", onclick: async x => { x.target.disabled = true; if (await post(`/api/threads/${t.id}/reply`, {text: ta.value})) toast("Sent"); else x.target.disabled = false; }}, "Send reply") : "",
        t ? h("button", {class: "btn", onclick: () => { thread = t.id; pinned = true; threadData = null; tab = "Live"; draw(); }}, "Open conversation") : "",
        h("button", {class: "btn", onclick: () => post(`/api/escalations/${e.id}/resolve`)}, "Mark handled")));
    }) : [card("Nothing needs you", ...ex("Ambiguous replies, failures and sensitive questions show up here.", h("b", {}, "URGENT, call with Northlane Pay started 4 min ago: the prospect is waiting and nobody has joined"), h("p", {}, "You could reply here or open the conversation.")))]));
  }
  otherKey = ""; box.replaceChildren(h("p", {class: "empty"}, "Loading…"));
  const j = await (await fetch("/api/" + {"All companies": "companies", Learning: "learning", Evals: "evals"}[my])).json(); if (tab !== my) return;
  if (my === "All companies") box.replaceChildren(card(`All companies (${j.length})`, grid(["Company", "Result", "Why", "Stage", "Staff", "Buying signs", "CRM", "Pages read"], j.map(c => [
    link(c.website) ? h("a", {href: c.website, target: "_blank", rel: "noopener noreferrer"}, c.name) : c.name, h("span", {class: "tag " + (c.fit ? "good" : c.status === "dropped" ? "plain" : "bad")}, c.fit ? "ICP fit" : say(c.status)), c.reason || "", c.stage || "-", c.employees ?? "-", c.pages.length ? whyBtn(c) : "-", c.crm,
    h("details", {style: "margin:0"}, h("summary", {}, c.pages.length), c.pages.map(p => h("div", {}, `${p.kind}: ${say(p.status)}${p.note ? " (" + p.note + ")" : ""}`)))]))));
  else if (my === "Learning") box.replaceChildren(card("Style rules (used only after you approve them)", j.rules.length ? grid(["Rule", "Seen in", "Status", ""], j.rules.map(r => [r.text, r.support + " edits", r.status, r.status === "proposed" ? h("div", {class: "row", style: "margin:0"}, ["approved", "rejected"].map(v => h("button", {class: "btn small", onclick: async () => { if (await post("/api/rules/" + r.id, {value: v})) other(); }}, v === "approved" ? "Approve" : "Reject"))) : ""])) : h("p", {class: "empty"}, "A rule is proposed when the same correction appears in two emails.")),
    ...j.pairs.map(p => card(`${p.company}: ${(p.score / 100).toFixed(2)} changed`, h("p", {class: "hint", style: "margin-top:0"}, p.reasons.join(" · ") || "Sent as written"), h("details", {}, h("summary", {}, "Before and after"), h("div", {class: "two"}, h("div", {}, "AI draft", h("pre", {}, p.before)), h("div", {}, "What you sent", h("pre", {}, p.after)))))));
  else box.replaceChildren(...(j.summary ? [card(`Evals: ${j.summary.passed} of ${j.summary.total} passed`, h("p", {class: "hint", style: "margin-top:0"}, `Run ${j.at} · ${j.mode} · ${j.summary.ship ? "every Critical case passes: OK to ship" : "a Critical case fails: do not ship"}`),
      grid(["Severity", "Passed", "Total"], ["Critical", "High", "Low"].map(k => [k, j.summary.by_severity[k][0], j.summary.by_severity[k][1]])), j.metrics?.length ? grid(["Evidence", "Result"], j.metrics) : ""),
    j.two_inbox ? card("Real email test: two Gmail inboxes writing to each other", h("p", {class: "hint", style: "margin-top:0"}, j.two_inbox.summary), ...j.two_inbox.conversations.map(c => h("details", {}, h("summary", {}, `${c.company}: ${c.turns.filter(t => t.ok).length} of ${c.turns.length} passed`),
      h("div", {style: "max-width:760px;margin:10px 0"}, c.turns.map(t => [h("div", {class: "msg in"}, h("p", {}, t.say)), h("div", {class: "msg out"}, h("header", {}, `${t.want}${t.s ? " · " + t.s + " s" : ""}`), h("p", {}, t.got || "(stays silent)"))]))))) : "",
    card("Cases", grid(["ID", "Decision point", "Input", "Expected", "Severity", "Result"], j.cases.map(c => [c.id, c.area, c.input, c.expected, c.severity, h("span", {class: "tag " + (c.status === "pass" ? "good" : c.status === "skip" ? "plain" : "bad"), title: c.detail || ""}, c.status)])))] : [card("Evals", h("p", {class: "empty"}, "No report yet. Run: python -m evals"))]));
}

const exBtn = () => { $("exbtn").textContent = examples ? "Hide examples" : "Show examples"; };
$("exbtn").onclick = () => { examples = !examples; try { localStorage.setItem("examples", examples ? "on" : "off"); } catch {} exBtn(); if (S) draw(); }; exBtn();
$("start").onclick = async () => { $("start").disabled = true; if (!await post("/api/run", {})) $("start").disabled = false; };
$("paste").onclick = () => { const o = $("pastebox").hidden; $("pastebox").hidden = !o; $("paste").setAttribute("aria-expanded", String(o)); if (o) $("urls").focus(); };
$("startlist").onclick = async () => { if (!$("urls").value.trim()) return toast("Paste at least one website"); if (await post("/api/run", {urls: $("urls").value})) { $("pastebox").hidden = true; } };
connect();
