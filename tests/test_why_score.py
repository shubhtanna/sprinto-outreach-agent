import itertools

from app.icp import decide as icp
from app.research.evidence import new_map


def _ev(stage, size, hiring=False, enterprise=False, certified=None):
    ev = new_map(stage, "raises money", "https://news.example/a")
    ev["b2b"]["value"] = True
    ev["size"]["value"] = size
    ev["certified"]["value"] = certified
    ev["security_hiring"]["value"] = enterprise
    ev["compliance_hiring"]["value"] = hiring
    ev["enterprise_focus"].update(value=enterprise, evidence=[{"text": "Contact sales", "url": "https://x.example/pricing"}])
    return ev


def test_points_always_add_up_to_the_score_and_the_checks_agree_with_the_decision():
    for stage, size, h, e, c in itertools.product((None, "Series B"), (None, 40, 120), (True, False), (True, False), (None, True)):
        ev = _ev(stage, size, h, e, c)
        w, d = icp.explain(ev), icp.qualify(ev)
        assert w["total"] == icp.score(ev, d)[0] == max(0, sum(p["got"] for p in w["points"]) - sum(m["points"] for m in w["minus"]))
        assert w["fit"] == d.shortlisted
        assert any(x["result"] == "fail" for x in w["checks"]) == (d.status == "dropped")
    assert w["max"] == 100 == sum(p["max"] for p in w["points"])


def test_an_earned_point_shows_its_source():
    p = next(x for x in icp.explain(_ev("Series B", 120, enterprise=True))["points"] if x["label"] == "Sells to enterprises")
    assert p["got"] == 15 and p["quote"] == "Contact sales" and p["url"].endswith("/pricing")


def test_a_quote_must_prove_its_sign():
    ev = _ev("Series B", 120, enterprise=True)
    for text, ok in (("Pro, offering customizable OTC derivatives for institutions, is next.", False), ("Get a demo", False), ("Enterprise-grade, without enterprise pricing", False),
                     ("Enterprise plan with SSO", True), ("Contact sales", True), ("Trusted by enterprises worldwide", True)):
        ev["enterprise_focus"]["evidence"] = [{"text": text, "url": "https://x.example"}]
        assert ("enterprise_focus" in icp.signs(ev)) is ok, text


def test_the_basics_alone_are_not_a_fit():
    ev = _ev("Series B", 120)
    d = icp.qualify(ev)
    assert not d.shortlisted and d.reason == "too few buying signs"
    ev["security_hiring"]["value"] = ev["compliance_hiring"]["value"] = True
    assert icp.qualify(ev).shortlisted
    ev["size"]["value"] = None                       # a missing fact still never rejects anyone
    assert icp.qualify(ev).shortlisted
