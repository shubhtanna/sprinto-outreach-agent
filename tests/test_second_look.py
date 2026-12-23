from app import llm
from app.icp import decide as icp
from app.research import evidence as E
from app.research import secondlook as L

Q = "Danske Bank selects Acme to run invoice approvals across its branches."
DOC = [{"url": "https://news.example/a", "text": Q, "own": False}]


def low(signs=1):
    ev = E.new_map("Series A", "raises", "https://news.example")
    ev["b2b"]["value"], ev["certified"]["status"] = True, "not_mentioned"
    if signs:
        E.set_bool(ev["security_hiring"], True, "Open role: Security Engineer", "https://acme.com/careers")
    return ev


def look(monkeypatch, ev, moments, docs=DOC):
    monkeypatch.setattr(L, "_sources", lambda *a: docs)
    llm.set_fake(lambda task, p, m: {"moments": moments} if task == "second_look" else None)
    return L.look(ev, "Acme", "acme.com", "Invoice software")


def m(**kw):
    return {"kind": "big_customer", "source": 1, "same_company": True, "quote": Q, "named": "Danske Bank", "say": "Banks ask for proof before they sign.", **kw}


def test_a_low_score_becomes_a_fit_when_a_reason_is_proven(monkeypatch):
    ev = low()
    assert icp.qualify(ev).reason == "too few buying signs"
    before = icp.score(ev, icp.qualify(ev))[0]
    assert look(monkeypatch, ev, [m()])
    d = icp.qualify(ev)
    w = icp.explain(ev)
    assert d.shortlisted and "second_look" in d.flags and icp.score(ev, d)[0] == before and w["saved"] and w["checks"][-1]["result"] == "pass"


def test_the_bar_stays_at_two(monkeypatch):
    ev = low(signs=0)
    look(monkeypatch, ev, [m()])
    assert not icp.qualify(ev).shortlisted


def test_what_is_not_proven_is_refused(monkeypatch):
    for bad in (m(quote="Barclays selects Acme for all its invoice approvals."), m(same_company=False), m(source=9), m(source="1"), m(named="Barclays"), m(named="Acme"), m(kind="hunch"), m(kind="new_market"), "text", None):
        ev = low()
        assert look(monkeypatch, ev, [bad]) == [] and not icp.qualify(ev).shortlisted, bad


def test_one_sentence_is_one_reason(monkeypatch):
    ev = low(signs=0)
    look(monkeypatch, ev, [m(), m(kind="asked_for_proof")])
    assert len(icp.moments(ev)) == 1
    ev = low()
    E.set_bool(ev["enterprise_focus"], True, Q, "https://acme.com")
    assert look(monkeypatch, ev, [m()]) == []


def test_a_second_look_never_rescues_a_failed_check(monkeypatch):
    ev = low()
    look(monkeypatch, ev, [m()])
    E.merge_certification(ev, "certified", ["SOC 2"], "Acme is SOC 2 certified", "https://acme.com/security")
    d = icp.qualify(ev)
    assert d.reason == "already certified" and icp.explain(ev)["checks"][3]["quote"] == "Acme is SOC 2 certified"


def test_a_model_failure_is_not_recorded_as_nothing_found(monkeypatch):
    monkeypatch.setattr(L, "_sources", lambda *a: DOC)
    llm.set_fake(lambda *a: None)
    ev = low()
    assert L.look(ev, "Acme", "acme.com") == [] and "second_look" not in ev


def test_old_news_and_other_companies_are_not_read(monkeypatch):
    monkeypatch.setattr(L, "_page", lambda u: None)
    monkeypatch.setattr(L.S, "search", lambda q, n=6: [{"title": "Acme signs a bank", "link": "https://n.example/1", "snippet": "", "date": "Mar 3, 2019"},
                                                       {"title": "Acme Security signs a bank", "link": "https://n.example/2", "snippet": ""}, {"title": "Acme signs a bank", "link": "https://n.example/3", "snippet": ""}])
    assert [d["url"] for d in L._sources("Acme", "acme.com", "")] == ["https://n.example/3"]


def test_only_soc2_or_iso_means_already_certified():
    ev = low()
    E.merge_certification(ev, "certified", ["PCI DSS"], "Payment card data security", "https://acme.com")
    assert icp.qualify(ev).reason != "already certified"
    E.merge_certification(ev, "certified", ["GDPR", "SOC 2"], "SOC 2 certified", "https://acme.com")
    assert icp.qualify(ev).reason == "already certified"


def test_temporary_google_links_are_resolved(monkeypatch):
    import httpx
    from app.research import search as S
    monkeypatch.setattr(S.F, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "https://news.example/a"}) if "good" in str(r.url) else httpx.Response(200, text="<a href='/x'>no</a>")))
    assert S.real_link("https://www.google.com/goto?url=good") == "https://news.example/a"
    assert S.real_link("https://www.google.com/goto?url=bad") == "" and S.real_link("https://acme.com/x") == "https://acme.com/x"
