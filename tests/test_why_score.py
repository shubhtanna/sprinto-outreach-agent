import itertools

from app.icp import decide as icp
from app.research.evidence import new_map


def _ev(stage, size, hiring=False, enterprise=False, certified=None):
    ev = new_map(stage, "raises money", "https://news.example/a")
    ev["b2b"]["value"] = True
    ev["size"]["value"] = size
    ev["certified"]["value"] = certified
    ev["compliance_hiring"]["value"] = hiring
    ev["enterprise_focus"].update(value=enterprise, evidence=[{"text": "Contact sales", "url": "https://x.example/pricing"}])
    return ev


def test_points_always_add_up_to_the_score_and_the_checks_agree_with_the_decision():
    for stage, size, h, e, c in itertools.product((None, "Series B"), (None, 40, 120), (True, False), (True, False), (None, True)):
        ev = _ev(stage, size, h, e, c)
        w, d = icp.explain(ev), icp.decide(icp.facts_from_evidence(ev))
        assert w["total"] == icp.score(ev, d)[0] == max(0, sum(p["got"] for p in w["points"]) - sum(m["points"] for m in w["minus"]))
        assert w["fit"] == d.shortlisted
        assert any(x["result"] == "fail" for x in w["checks"]) == (d.status == "dropped")
    assert w["max"] == 100 == sum(p["max"] for p in w["points"])


def test_an_earned_point_shows_its_source():
    p = next(x for x in icp.explain(_ev("Series B", 120, enterprise=True))["points"] if x["label"] == "Sells to enterprises")
    assert p["got"] == 15 and p["quote"] == "Contact sales" and p["url"].endswith("/pricing")
