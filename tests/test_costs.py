from app import costs, db
from app.config import settings


def test_costs_add_up_and_unknown_models_are_not_guessed():
    db.reset_db()
    costs.record("gpt-6.3-astra", "draft", 1_000_000, 500_000, 100_000)      # 4.00 + 0.20 + 4.00
    costs.record("gpt-5.4-mini", "page", 1_000_000, 0, 0)                    # 0.75
    costs.record("serper", "serper")
    costs.record("hunter", "hunter")
    costs.record("mystery-model", "page", 1_000_000, 0, 0)
    s = costs.summary()
    assert abs(s["total"] - (8.20 + 0.75 + 0.001 + 0.0245) * settings.usd_inr) < 0.05
    assert s["unpriced"] == ["mystery-model"] and s["per_fit"] is None
    assert s["steps"][0]["step"] == "Write emails"
    assert costs.summary(costs.last_id())["total"] == 0


def test_a_broken_ledger_never_stops_the_work(monkeypatch):
    def boom():
        raise RuntimeError("database down")
    monkeypatch.setattr(costs, "session", boom)
    costs.record("serper", "serper")
