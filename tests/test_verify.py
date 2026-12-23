import pytest

from app import llm
from app.icp import decide as icp
from app.research import evidence as E
from app.research import investigate as R
from app.research import verify as V


class NoPage:
    ok, final_url = False, ""


def run(monkeypatch, name, domain, own=(), sprinto=()):
    monkeypatch.setattr(V.F, "fetch", lambda *a, **k: NoPage())
    monkeypatch.setattr(V.S, "search", lambda q, n=6: [dict(zip(("title", "link", "snippet"), r)) for r in (sprinto if "sprinto.com" in q else own)])
    ev = E.new_map("Series A", "raises", "https://news.example")
    E.merge_certification(ev, "not_mentioned", [], "No certification named on the security page", f"https://{domain}")
    ev["b2b"]["value"] = ev["security_hiring"]["value"] = ev["compliance_hiring"]["value"] = True
    assert icp.qualify(ev).shortlisted
    V.verify(ev, name, domain)
    return icp.qualify(ev)


def test_a_sprinto_customer_is_never_a_lead(monkeypatch):
    d = run(monkeypatch, "StepSecurity", "stepsecurity.io", sprinto=[("How StepSecurity Achieved SOC 2 With Limited Resources", "https://sprinto.com/customers/stepsecurity/", "")])
    assert not d.shortlisted and d.reason == "existing customer"


@pytest.mark.parametrize("name,domain,title,link", [
    ("NetBox Labs", "netboxlabs.com", "NetBox Labs Achieves Full SOC 2 Type II Compliance", "https://netboxlabs.com/blog/netbox-labs-achieves-soc-2/"),
    ("Defendify", "defendify.com", "Security. Defendify is SOC 2 compliant", "https://www.defendify.com/security/")])
def test_a_certificate_found_by_search_rejects(monkeypatch, name, domain, title, link):
    d = run(monkeypatch, name, domain, own=[(title, link, "")])
    assert not d.shortlisted and d.reason == "already certified"


@pytest.mark.parametrize("title,link", [
    ("fal.ai Trust Center: SOC 2 Type II certified", "https://trust.fal.ai/"),                                   # another company
    ("How Formal helps your teams with SOC 2 compliance", "https://www.formal.ai/docs/soc-2"),                     # helps its customers
    ("StepSecurity is SOC 2 certified", "https://notformal.ai/x")])
def test_other_peoples_certificates_do_not_count(monkeypatch, title, link):
    assert run(monkeypatch, "Formal", "formal.ai", own=[(title, link, "")], sprinto=[("Formality case", "https://sprinto.com/customers/formality/", "")]).shortlisted


def test_the_model_cannot_invent_a_certificate(monkeypatch):
    llm.set_fake(lambda task, p, m: {"status": "certified", "result": 1, "quote": "We are SOC 2 certified since 2020"} if task == "cert_check" else None)
    assert run(monkeypatch, "Formal", "formal.ai", own=[("Our view on SOC 2", "https://formal.ai/blog", "An article")]).shortlisted


def test_only_a_real_security_page_counts():
    for u, ok in (("https://www.stepsecurity.io/", False), ("https://www.defendify.com/guide/layered-cybersecurity-guide/", False), ("https://netboxlabs.com/newsletter/", False),
                  ("https://netboxlabs.com/security/", True), ("https://trust.acme.com", True), ("https://acme.com/en-gb/trust-center", True)):
        assert bool(R.REAL_SECURITY_PAGE.search(u)) is ok, u


def test_each_job_links_to_itself():
    ev = E.new_map()
    E.apply_jobs(ev, ["Full Stack Engineer", "Enterprise Account Executive"], "https://linkedin.com/1", authoritative=False,
                 links={"Full Stack Engineer": "https://linkedin.com/1", "Enterprise Account Executive": "https://linkedin.com/2"})
    assert ev["enterprise_sales_hiring"]["evidence"][0]["url"] == "https://linkedin.com/2"
