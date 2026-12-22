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
  fits(); review(); counters(); convs(); logs(); meets(); score(); loadThread();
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
  const b = $("fits").tBodies[0];
  b.replaceChildren(...(S.companies.length ? S.companies.map(c => h("tr", {class: c.id === company ? "sel" : null, onclick: () => pick(c)},
    h("td", {}, h("button", {}, c.name), c.thread_id ? h("span", {class: "st ok"}, "✓ Email sent") : h("span", {class: "st"}, c.draft ? "Draft ready" : "Writing draft…")),
    h("td", {title: c.reasoning}, c.one_liner || "", h("div", {class: "chips"}, c.chips.map(x => h("span", {class: "chip"}, x))), h("span", {class: "src"}, c.sources.length ? "Sources: " : "", c.sources.filter(s => link(s.url)).flatMap((s, i) => [i ? ", " : "", h("a", {href: s.url, target: "_blank", rel: "noopener noreferrer", onclick: e => e.stopPropagation()}, s.label)]))),
    h("td", {}, c.contact?.name || "-"), h("td", {}, c.contact?.title || "-"),
    h("td", {}, c.contact?.email ? [c.contact.email, h("br"), h("span", {class: "tag demo"}, "Demo only")] : "-")))
    : [h("tr", {}, h("td", {colspan: 5, class: "empty"}, S.running ? "Researching companies. Fits appear here as they are found." : "No companies yet. Click Start process."))]));
}
function pick(c) { company = c.id; if (c.thread_id) { thread = c.thread_id; pinned = true; } draw(); }

let shown = null;
function review() {
  const c = S.companies.find(x => x.id === company), box = $("review");
  const key = c ? [c.id, c.draft?.id, c.thread_id, busy[c.id], S.paused].join() : "none";
  if (key === shown) return;             // never redraw under someone who is typing
  shown = key;
  if (!c) return box.replaceChildren(h("p", {class: "empty"}, "Drafts appear here once a company fits."));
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
  $("counters").replaceChildren(...items.map(([k, l]) => h("div", {class: prev[k] !== undefined && prev[k] !== c[k] ? "up" : null}, h("strong", {}, k === "avg_reply_s" ? (c[k] == null ? "-" : Math.round(c[k]) + " s") : c[k]), h("span", {}, l))));
  prev = {...c};
}

// ---------------------------------------------------------------- 4 and 5
function convs() {
  $("convs").replaceChildren(...(S.threads.length ? S.threads.map(t => h("button", {class: "conv" + (t.id === thread ? " sel" : ""), onclick: () => { thread = t.id; pinned = true; threadData = null; draw(); }},
    h("span", {}, h("b", {}, t.company), h("small", {}, `${t.contact || "Team"} · ${t.emails} email${t.emails === 1 ? "" : "s"}` + (t.state === "needs_human" ? " · needs you" : t.state === "booked" ? " · booked" : ""))), tag(t.label)))
    : [h("p", {class: "empty"}, "Conversations start after you send.")]));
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
function chain() {
  const t = threadData, box = $("chain"), rd = $("reading");
  $("chain-title").textContent = "Full email chain" + (t ? " - " + t.company : "");
  if (!t) { chainKey = ""; box.replaceChildren(h("p", {class: "empty"}, "Select a conversation.")); rd.replaceChildren(h("p", {class: "empty"}, "The agent's reading appears when a reply arrives.")); return; }
  const key = t.id + t.messages.length + t.state + t.owner;
  if (key !== chainKey) {
    chainKey = key;
    box.replaceChildren(...t.messages.map(m => h("article", {class: "msg " + m.dir}, h("header", {}, h("span", {}, m.dir === "in" ? "Prospect to agent" : m.kind === "human_reply" || m.kind === "first_email" ? "You to prospect" : "Agent to prospect"), h("time", {}, m.at)), h("p", {}, m.text))));
    box.scrollTop = box.scrollHeight;
  }
  const r = t.reading;
  rd.replaceChildren(...(r ? [h("span", {class: "tag big " + r.label}, LABEL[r.label]), h("p", {class: "hint", style: "margin-top:6px"}, say(r.sub) + (r.confidence ? ` · ${Math.round(r.confidence * 100)}% sure` : "")),
    h("span", {class: "lab"}, "Other labels"), h("div", {class: "row", style: "margin:0"}, Object.keys(LABEL).filter(l => l !== r.label && l !== "ambiguous").map(tag)),
    h("span", {class: "lab"}, "Reason"), h("div", {}, r.reason), h("span", {class: "lab"}, "Exact words that decided it"), h("blockquote", {}, "“" + r.quote + "”"),
    r.flags.length ? h("p", {class: "warn"}, "Flagged for a person: " + r.flags.map(say).join(", ")) : "",
    r.judge ? h("p", {class: "hint"}, `Second model: ${LABEL[r.judge]} · disagreement ${r.disagreement}`) : "",
    h("div", {class: "row"}, h("button", {class: "btn small", onclick: () => post(`/api/threads/${t.id}/owner`, {value: t.owner === "human" ? "agent" : "human"})}, t.owner === "human" ? "Hand back to agent" : "Take over"))]
    : [h("p", {class: "empty"}, "Waiting for the first reply.")]));
}

// ---------------------------------------------------------------- 6, 7, 8
function logs() { $("log").replaceChildren(...S.log.map(l => h("li", {class: l.kind}, h("time", {}, l.at), h("i"), h("span", {}, l.text)))); }
function meets() {
  $("meetings").replaceChildren(S.meetings.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Company", "Time (IST)", "Invite"].map(x => h("th", {}, x)))), h("tbody", {}, S.meetings.map(m => h("tr", {}, h("td", {}, h("b", {}, m.company)), h("td", {}, m.when), h("td", {}, h("span", {class: "tag " + (m.invite === "sent" ? "good" : "bad")}, m.invite === "sent" ? "Sent" : say(m.invite))))))) : h("p", {class: "empty"}, "No meetings booked yet."));
}
let scoreKey = "";
function score() {
  const L = chart === "labels", pts = L ? S.disagreement : S.edits.map(e => ({n: e.n, score: e.score / 100, company: S.companies.find(c => c.id === e.company_id)?.name, cats: e.categories}));
  const key = chart + JSON.stringify(pts); if (key === scoreKey) return; scoreKey = key;
  const avg = pts.length ? pts.reduce((a, p) => a + p.score, 0) / pts.length : null;
  $("score").replaceChildren(
    h("div", {class: "seg"}, [["labels", "Reading of replies"], ["edits", "Your edits to drafts"]].map(([k, t]) => h("button", {"aria-pressed": String(chart === k), onclick: () => { chart = k; score(); }}, t))),
    h("div", {}, h("span", {class: "big"}, avg == null ? "-" : avg.toFixed(2)), " ", h("span", {class: "hint"}, pts.length ? `average across ${pts.length} ${L ? "repl" + (pts.length > 1 ? "ies" : "y") : "sent email" + (pts.length > 1 ? "s" : "")}` : L ? "no replies scored yet" : "no emails sent yet")),
    pts.length ? line(pts, L) : "",
    h("p", {class: "hint"}, L ? "How far an independent second model's reading of each reply differs from the agent's label. 0 = same, 1 = opposite." : "How much your sent version differs from the AI draft. 0 = sent as written, 1 = rewritten. It should fall as the agent learns."),
    pts.length ? h("details", {}, h("summary", {}, "Table"), h("table", {}, h("tbody", {}, pts.map(p => h("tr", {}, h("td", {}, p.n), h("td", {}, p.company || ""), h("td", {}, p.score.toFixed(2)), h("td", {}, tipText(p, L))))))) : "");
}
const tipText = (p, L) => L ? `${LABEL[p.agent]} vs ${LABEL[p.judge]}` : (p.cats || []).join(", ") || "no change";
function line(pts, L) {
  const W = 360, H = 150, l = 26, r = 12, t = 10, b = 26, NS = "http://www.w3.org/2000/svg";
  const s = (n, a, txt) => { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); if (txt != null) e.textContent = txt; return e; };
  const x = i => pts.length === 1 ? (l + W - r) / 2 : l + i * (W - l - r) / (pts.length - 1), y = v => t + (1 - v) * (H - t - b);
  const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Disagreement by " + (L ? "reply" : "email") + "; values are in the table below"});
  for (const v of [0, 1]) svg.append(s("line", {x1: l, x2: W - r, y1: y(v), y2: y(v), stroke: "#e5e0d6"}), s("text", {x: l - 6, y: y(v) + 4, "text-anchor": "end", "font-size": 11, fill: "#716b60"}, v));
  if (L) svg.append(s("line", {x1: l, x2: W - r, y1: y(.5), y2: y(.5), stroke: "#8a611a", "stroke-dasharray": "4 3"}), s("text", {x: W - r, y: y(.5) - 5, "text-anchor": "end", "font-size": 11, fill: "#716b60"}, "Review line 0.5"));
  svg.append(s("polyline", {points: pts.map((p, i) => x(i) + "," + y(p.score)).join(" "), fill: "none", stroke: "#191714", "stroke-width": 2, "stroke-linejoin": "round"}));
  const box = h("div", {class: "chart"}), tip = h("div", {class: "tip", hidden: true}), step = Math.ceil(pts.length / 10);
  pts.forEach((p, i) => {
    svg.append(s("circle", {cx: x(i), cy: y(p.score), r: 4.5, fill: L && p.score > .5 ? "#b27d1f" : "#191714", stroke: "#fff", "stroke-width": 2}));
    if (i % step === 0) svg.append(s("text", {x: x(i), y: H - 12, "text-anchor": "middle", "font-size": 11, fill: "#716b60"}, p.n));
    const hit = s("circle", {cx: x(i), cy: y(p.score), r: 14, fill: "transparent", tabindex: 0});
    const on = () => { tip.textContent = `${p.company || ""} ${p.score.toFixed(2)} · ${tipText(p, L)}`; tip.hidden = false; tip.style.left = Math.min(80, Math.max(20, x(i) / W * 100)) + "%"; tip.style.top = y(p.score) / H * 100 + "%"; }, off = () => tip.hidden = true;
    hit.onpointerenter = hit.onfocus = on; hit.onpointerleave = hit.onblur = off; svg.append(hit);
  });
  svg.append(s("text", {x: (l + W - r) / 2, y: H - 1, "text-anchor": "middle", "font-size": 10.5, fill: "#716b60"}, L ? "Reply number" : "Email number"));
  box.append(svg, tip); return box;
}

// ---------------------------------------------------------------- other pages
const grid = (heads, rows) => h("div", {class: "scroll", style: "max-height:none"}, h("table", {}, h("thead", {}, h("tr", {}, heads.map(x => h("th", {}, x)))), h("tbody", {}, rows.map(r => h("tr", {}, r.map(c => h("td", {}, c)))))));
const card = (t, ...k) => h("section", {class: "card"}, h("h2", {}, t), ...k);
let otherKey = "";
async function other() {
  const box = $("other"), my = tab; if (my === "Live") return;
  if (my === "Needs you") {
    const key = my + S.escalations.map(e => e.id); if (key === otherKey && box.childElementCount) return; otherKey = key;
    return box.replaceChildren(...(S.escalations.length ? S.escalations.map(e => {
      const t = S.threads.find(x => x.id === e.thread_id), ta = h("textarea", {rows: 5, value: e.suggestion || "", "aria-label": "Your reply"});
      return card(e.text, h("p", {class: "hint", style: "margin-top:0"}, `${e.at} · ${say(e.kind)}${t ? " · " + t.company : ""}`), t ? ta : "", h("div", {class: "row"},
        t ? h("button", {class: "btn gold", onclick: async x => { x.target.disabled = true; if (await post(`/api/threads/${t.id}/reply`, {text: ta.value})) toast("Sent"); else x.target.disabled = false; }}, "Send reply") : "",
        t ? h("button", {class: "btn", onclick: () => { thread = t.id; pinned = true; threadData = null; tab = "Live"; draw(); }}, "Open conversation") : "",
        h("button", {class: "btn", onclick: () => post(`/api/escalations/${e.id}/resolve`)}, "Mark handled")));
    }) : [card("Nothing needs you", h("p", {class: "empty"}, "Ambiguous replies, failures and sensitive questions show up here."))]));
  }
  otherKey = ""; box.replaceChildren(h("p", {class: "empty"}, "Loading…"));
  const j = await (await fetch("/api/" + {"All companies": "companies", Learning: "learning", Evals: "evals"}[my])).json(); if (tab !== my) return;
  if (my === "All companies") box.replaceChildren(card(`All companies (${j.length})`, grid(["Company", "Result", "Why", "Stage", "Staff", "Score", "CRM", "Pages read"], j.map(c => [
    link(c.website) ? h("a", {href: c.website, target: "_blank", rel: "noopener noreferrer"}, c.name) : c.name, h("span", {class: "tag " + (c.fit ? "good" : c.status === "dropped" ? "plain" : "bad")}, c.fit ? "ICP fit" : say(c.status)), c.reason || "", c.stage || "-", c.employees ?? "-", Math.round(c.score), c.crm,
    h("details", {style: "margin:0"}, h("summary", {}, c.pages.length), c.pages.map(p => h("div", {}, `${p.kind}: ${say(p.status)}${p.note ? " (" + p.note + ")" : ""}`)))]))));
  else if (my === "Learning") box.replaceChildren(card("Style rules (used only after you approve them)", j.rules.length ? grid(["Rule", "Seen in", "Status", ""], j.rules.map(r => [r.text, r.support + " edits", r.status, r.status === "proposed" ? h("div", {class: "row", style: "margin:0"}, ["approved", "rejected"].map(v => h("button", {class: "btn small", onclick: async () => { if (await post("/api/rules/" + r.id, {value: v})) other(); }}, v === "approved" ? "Approve" : "Reject"))) : ""])) : h("p", {class: "empty"}, "A rule is proposed when the same correction appears in two emails.")),
    ...j.pairs.map(p => card(`${p.company}: ${(p.score / 100).toFixed(2)} changed`, h("p", {class: "hint", style: "margin-top:0"}, p.reasons.join(" · ") || "Sent as written"), h("details", {}, h("summary", {}, "Before and after"), h("div", {class: "two"}, h("div", {}, "AI draft", h("pre", {}, p.before)), h("div", {}, "What you sent", h("pre", {}, p.after)))))));
  else box.replaceChildren(...(j.summary ? [card(`Evals: ${j.summary.passed} of ${j.summary.total} passed`, h("p", {class: "hint", style: "margin-top:0"}, `Run ${j.at} · ${j.mode} · ${j.summary.ship ? "every Critical case passes: OK to ship" : "a Critical case fails: do not ship"}`),
      grid(["Severity", "Passed", "Total"], ["Critical", "High", "Low"].map(k => [k, j.summary.by_severity[k][0], j.summary.by_severity[k][1]])), j.metrics?.length ? grid(["Evidence", "Result"], j.metrics) : ""),
    j.two_inbox ? card("Real email test: two Gmail inboxes writing to each other", h("p", {class: "hint", style: "margin-top:0"}, j.two_inbox.summary), ...j.two_inbox.conversations.map(c => h("details", {}, h("summary", {}, `${c.company}: ${c.turns.filter(t => t.ok).length} of ${c.turns.length} passed`),
      h("div", {style: "max-width:760px;margin:10px 0"}, c.turns.map(t => [h("div", {class: "msg in"}, h("p", {}, t.say)), h("div", {class: "msg out"}, h("header", {}, `${t.want}${t.s ? " · " + t.s + " s" : ""}`), h("p", {}, t.got || "(stays silent)"))]))))) : "",
    card("Cases", grid(["ID", "Decision point", "Input", "Expected", "Severity", "Result"], j.cases.map(c => [c.id, c.area, c.input, c.expected, c.severity, h("span", {class: "tag " + (c.status === "pass" ? "good" : c.status === "skip" ? "plain" : "bad"), title: c.detail || ""}, c.status)])))] : [card("Evals", h("p", {class: "empty"}, "No report yet. Run: python -m evals"))]));
}

$("start").onclick = async () => { $("start").disabled = true; if (!await post("/api/run", {})) $("start").disabled = false; };
$("paste").onclick = () => { const o = $("pastebox").hidden; $("pastebox").hidden = !o; $("paste").setAttribute("aria-expanded", String(o)); if (o) $("urls").focus(); };
$("startlist").onclick = async () => { if (!$("urls").value.trim()) return toast("Paste at least one website"); if (await post("/api/run", {urls: $("urls").value})) { $("pastebox").hidden = true; } };
connect();
