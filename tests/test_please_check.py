import pytest

from app import db, llm, pipeline
from app.icp import decide as icp
from app.research import evidence as E
from app.research import verify as V


def ev_of(yes=(), size=None, rng=None, stage="Series A"):
    ev = E.new_map(stage, "raises", "https://news.example")
    ev["b2b"]["value"], ev["certified"]["status"], ev["certified"]["value"] = True, "not_mentioned", False
    text = {"enterprise_focus": "Enterprise plan with SSO", "regulated_data": "Built for banks"}
    for d in yes:
        E.set_bool(ev[d], True, text.get(d, "Open role: X"), "https://acme.com")
    ev["size"].update(value=size, **({"range": rng} if rng else {}))
    return ev


@pytest.mark.parametrize("text,size", [("Book a villa for 7 people today", None), ("Join 5,000 people using Acme", None), ("Plans for 10 people", None), ("We are a team of 85 people in Berlin", 85),
                                       ("120 employees across Europe", 120), ("We're now 60 people", 60), ("40 people work at Acme", 40)])
def test_only_words_about_the_team_are_a_team_size(text, size):
    ev = E.new_map()
    E.extract_rules(ev, text, "https://acme.com", "home", "Acme")
    assert ev["size"]["value"] == size


def test_linkedin_beats_a_number_on_the_website():
    ev = E.new_map()
    E.set_size(ev, 7, "team of 7", "https://acme.com")
    E.set_size_range(ev, 51, 200, "51-200 employees", "https://linkedin.com/company/acme", official=True)
    assert ev["size"]["range"] == [51, 200] and "linkedin" in str(ev["size"]["evidence"]) and len(ev["size"]["evidence"]) == 1


def test_sales_signs_alone_say_please_check():
    weak, good = ev_of(["enterprise_focus", "enterprise_sales_hiring"]), ev_of(["enterprise_focus", "security_hiring"])
    assert icp.qualify(weak).shortlisted and "please_check" in icp.qualify(weak).flags
    assert icp.qualify(good).shortlisted and "please_check" not in icp.qualify(good).flags


def test_only_the_size_or_stage_is_wrong_but_the_reasons_are_strong():
    for ev in (ev_of(["compliance_hiring", "regulated_data"], size=600), ev_of(["compliance_hiring", "regulated_data"], stage="Series D+")):
        d = icp.qualify(ev)
        assert not d.shortlisted and d.status == "manual_review" and d.reason
        assert icp.qualify({**ev, "accepted": True}).shortlisted
    assert icp.qualify(ev_of(["compliance_hiring", "regulated_data"], size=600, stage="Seed")).status == "dropped"        # two misses
    assert icp.qualify(ev_of(["enterprise_focus", "enterprise_sales_hiring"], size=600)).status == "dropped"               # weak reasons


def test_nobody_can_accept_a_certified_company():
    ev = ev_of(["compliance_hiring", "regulated_data"], size=600)
    E.merge_certification(ev, "certified", ["SOC 2"], "SOC 2 certified", "https://acme.com")
    assert icp.qualify({**ev, "accepted": True}).reason == "already certified"


def test_a_salary_page_is_not_an_open_role():
    ev = ev_of(["enterprise_focus", "compliance_hiring"])
    ev["compliance_hiring"]["roles"] = ["Compliance Officer Salaries"]
    assert icp.signs(ev) == ["enterprise_focus"]


def test_two_models_must_agree_before_the_product_check_rejects():
    page = "Acme designs new medicines with AI and runs its own clinical pipeline."
    for second, b2b in (("own_product", False), ("software", True), ("unclear", None)):
        n = []
        llm.set_fake(lambda t, p, m: (n.append(1), {"pays_for": "own_product" if len(n) == 1 else second, "quote": "designs new medicines with AI"})[1] if t == "product_check" else None)
        ev = ev_of(["security_hiring", "regulated_data"])
        V.check_product(ev, "Acme", "acme.com", page)
        assert ev["b2b"]["value"] is b2b


def test_the_buttons(monkeypatch):
    from fastapi.testclient import TestClient

    from app import api
    started = []
    monkeypatch.setattr(pipeline, "_contact_and_draft", lambda *a: started.append(a[1]))
    with db.session() as s:
        for n in ("Yes Co", "No Co"):
            s.add(db.Company(name=n, norm_name=n, domain=n[:2].lower() + ".com", website="https://x.com", shortlisted=True, status="manual_review", reason="size far outside band", evidence=ev_of(["compliance_hiring", "regulated_data"], size=600), stage="Series A"))
    c = TestClient(api.app, headers={"x-app": "live"})
    m = {x["name"]: x["id"] for x in api.snapshot()["maybe"]}
    assert set(m) == {"Yes Co", "No Co"}
    pipeline.accept(m["Yes Co"])
    assert c.post(f"/api/companies/{m['No Co']}/decide", json={"fit": False}).status_code == 200
    assert c.post(f"/api/companies/{m['No Co']}/decide", json={"fit": True}).status_code == 409
    snap = api.snapshot()
    assert started == ["Yes Co"] and snap["maybe"] == [] and [(x["name"], x["label"]) for x in snap["companies"]] == [("Yes Co", "Accepted by you")]
