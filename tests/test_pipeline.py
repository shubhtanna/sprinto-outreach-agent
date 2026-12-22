from sqlalchemy import select

from app import pipeline
from app.db import Company, Contact, Draft, Escalation, Event, ToolCall, session
from app.research import fetch as F
from app.research.investigate import investigate
from evals import fakeweb as W

HUNTER = {"emails": [{"first_name": "Priya", "last_name": "Nair", "position": "Head of Compliance", "value": "priya@x.example",
                      "confidence": 90, "verification": {"status": "valid"}},
                     {"first_name": "Sam", "last_name": "Lee", "position": "CEO", "value": "sam@x.example", "confidence": 99}]}


def good(name, **kw):
    return W.site(W.saas(name, **kw), security=W.SECURITY_PLAIN, careers=W.CAREERS_GRC, pricing=W.PRICING_ENT)


def rows(m):
    with session() as s:
        return s.scalars(select(m)).all()


def test_pasted_list_end_to_end():
    sites = {"alphaflow.com": good("Alphaflow"), "betaledger.com": good("Betaledger"), "gammapay.com": good("Gammapay"),
             "certo.com": W.site(W.saas("Certo", footer="Certo is SOC 2 Type II certified")),
             "snacky.com": W.site(W.page("Snacky", "<p>Snack boxes for you and your family. Add to cart. Shop now. Free shipping on every order, order now.</p>" * 3))}
    with W.FakeWeb(sites, hunter={"alphaflow.com": HUNTER}):
        r = pipeline.run_sync("manual_list", ["alphaflow.com", "https://www.alphaflow.com/", "betaledger.com", "gammapay.com",
                                              "certo.com", "snacky.com", "not a url", "gone.example"])
    by = {c.name: c for c in rows(Company)}
    assert r["fits"] == 3, {n: (c.status, c.reason, c.reasoning) for n, c in by.items()}
    assert by["Certo"].reason == "already certified"
    assert by["Snacky"].reason == "not B2B SaaS"
    assert by["Gone"].status == "error"
    assert "GRC Analyst" in by["Alphaflow"].why_fit
    assert [c for c in rows(Contact) if c.name == "Priya Nair"][0].title == "Head of Compliance"
    ds = rows(Draft)
    assert len(ds) == 3
    for d in ds:
        assert d.status == "draft", d.problems
    kinds = [e.kind for e in rows(Event)]
    assert kinds.count("shortlisted") == 6 and kinds.count("icp_fit") == 3 and "input_skipped" in kinds


def test_discovery_and_automatic_second_pass():
    titles = [f"{n} raises $20M Series A for SaaS platform" for n in ("Zeta", "Orbita", "Kestrel", "Lumenis", "Northwind")]
    titles += ["Tinyco raises $2M seed for SaaS", "Bigco raises $300M Series D for its platform", "Vanta raises $100M Series C for its platform"]
    sites = {f"{n}.com": good(n.title()) for n in ("orbita", "kestrel", "lumenis", "northwind")}
    sites["zeta.com"] = W.site(W.saas("Zeta", employees=600))
    from app.config import settings
    old = settings.shortlist_size
    settings.shortlist_size = 2
    try:
        with W.FakeWeb(sites, feeds={"techcrunch.com": W.rss(*titles), "news.google.com": W.rss()}):
            r = pipeline.run_sync("manual_button")
    finally:
        settings.shortlist_size = old
    assert r["passes"] == 2 and r["fits"] >= 3
    assert "requalify" in [e.kind for e in rows(Event)]
    names = {c.name for c in rows(Company)}
    assert not names & {"Tinyco", "Bigco", "Vanta"}


def test_too_few_fits_escalates_and_never_pads():
    with W.FakeWeb({"zeta.com": W.site(W.saas("Zeta", employees=600))}, feeds={"techcrunch.com": W.rss(), "news.google.com": W.rss()}):
        r = pipeline.run_sync("manual_list", ["zeta.com"])
    assert r["fits"] == 0
    assert [e.kind for e in rows(Escalation)] == ["icp_threshold"]


def test_hunter_stops_after_429():
    sites = {f"co{i}.com": good(f"Co{i}") for i in range(3)}
    with W.FakeWeb(sites, hunter={f"co{i}.com": 429 for i in range(3)}) as w:
        pipeline.WORKERS = 1
        pipeline.run_sync("manual_list", list(sites))
        pipeline.WORKERS = 10
        n = sum("hunter" in u for u in w.requests)
    assert n == 1, "no Hunter call after a 429"


def test_page_limit_and_quotes():
    with W.FakeWeb({"acme.com": good("Acme")}):
        inv = investigate("Acme", "https://acme.com")
    assert len([p for p in inv.pages if p["kind"] != "home"]) <= 4
    text = F.html_to_text(W.CAREERS_GRC)[1]
    for r in inv.ev["compliance_hiring"]["roles"]:
        assert r in text


def test_headline_names():
    from app.discovery.stage1 import company_from_headline as n
    assert n("Egypt’s Bokra raises $5M") == "Bokra" and n("Quantum firm (ORCA Computing) raises $9M Series B") == "ORCA Computing"
    assert n("It raises $5M Series A") is None and n("Ramp hits $78B valuation, raises $1B") is None
    assert n("AI startup Acme Labs raises $20M Series A") == "Acme Labs"


def test_customers_quoted_on_the_site_are_not_staff():
    from app.contacts.finder import works_here
    assert not works_here("Compliance Manager - Michael J. Gallagher", "Converge") and not works_here("CTO at OtherCo", "Converge")
    assert works_here("Head of Security - EMEA", "Converge") and works_here("CEO, Converge", "Converge") and works_here("CEO & Co-founder", "Converge")


def test_namesake_website_is_rejected():
    from app import llm
    from app.discovery import website
    llm.set_fake(lambda task, prompt, meta: {"same": "sensors" not in prompt} if task == "same_company" else None)
    right = W.page("Converge Insurance", "<p>Converge is the cyber insurance platform for brokers and businesses of every size in the market.</p>" * 2)
    wrong = W.page("Converge", "<p>Converge makes concrete sensors for building sites and helps contractors pour concrete insurance claims.</p>" * 2)
    with W.FakeWeb({"converge.com": W.site(wrong), "converge.ai": W.site(right)}):
        assert website.resolve("Converge", context="Cyber insurance startup Converge raises Series B")[0] == "https://converge.ai"


def test_size_ranges_and_namesake_pages():
    from app.discovery.website import _owns
    from app.icp.decide import Facts, decide
    from app.research import evidence as E
    from app.research.investigate import Investigation
    d = lambda r: decide(Facts(stage="Series A", b2b=True, certified=False, employees=sum(r) // 2, size_range=r))
    assert d((51, 200)).shortlisted and "near-band" not in d((51, 200)).reasoning
    assert d((11, 50)).shortlisted and "near-band" in d((11, 50)).reasoning and d((201, 500)).shortlisted
    assert not d((2, 10)).shortlisted and d((501, 1000)).reason == "size far outside band"
    i = Investigation("Crux", "https://crux.com", E.new_map())
    assert i.own_linkedin("https://www.linkedin.com/company/crux") and i.own_linkedin("https://in.linkedin.com/company/crux-hq?trk=x")
    assert not i.own_linkedin("https://www.linkedin.com/company/cruxinformatics") and not i.own_linkedin("https://www.google.com/goto?url=x")
    assert _owns("NetBox Labs", "https://netboxlabs.com") and _owns("Acme", "https://getacme.co.uk") and not _owns("Metafin", "https://bfsi.eletsonline.com")
    from app.research.investigate import same_name_only as same
    assert same("Crux", "Security Engineer - Crux | LinkedIn") and same("Crux", "Crux is hiring a GRC Analyst") and same("NetBox Labs", "Security Architect at NetBox Labs")
    assert not same("Crux", "Security Engineer at Crux Security") and not same("Crux", "Analyst, Crux Informatics")
    assert not same("Crux", "Principal Security Engineer at Crux AI", "crux.com") and same("Brico", "Analyst at Brico AI", "brico.ai")
    assert E.clean_title("Security Architect at NetBox Labs — United States") == "Security Architect" and E.clean_title("GRC Analyst") == "GRC Analyst"


def test_hardware_companies_are_not_saas_whatever_the_word_count_says():
    from app import llm
    from app.icp.decide import decide, facts_from_evidence
    for quote, want in (("workflow platform for finance teams", "not B2B SaaS"), ("a quote that is not on the page", None)):
        llm.set_fake(lambda task, prompt, meta: {"b2b": {"value": False, "quote": quote}} if task == "page" else None)
        with W.FakeWeb({"acme.com": good("Acme")}):
            d = decide(facts_from_evidence(investigate("Acme", "https://acme.com", stage="Series A").ev))
        assert not d.shortlisted and d.reason == want and d.status == ("dropped" if want else "manual_review")
