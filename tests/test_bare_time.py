import pytest

from app import llm
from app.agent import classifier as C


def model(sub, label):
    return {"sub_intent": sub, "label": label, "reason": "x", "quote": "", "confidence": 0.86, "other_labels": [], "requested_time": None, "slot_number": None, "referral": None, "return_date": "2026-12-28"}


@pytest.mark.parametrize("text", ["Monday 5:30pm", "Monday 28 Dec 3pm", "tomorrow 11am?", "Thu 24 Dec, 10:00 am please", "kal 4 baje", "How about Monday at 3pm?"])
@pytest.mark.parametrize("sub,label", [("out_of_office", "ambiguous"), ("unclear", "ambiguous"), ("decline", "not_interested")])
def test_a_bare_time_is_always_a_proposed_time(text, sub, label):
    llm.set_fake(lambda t, p, m: model(sub, label) if t == "classify" else None)
    r = C.read(text, company="Acme")
    assert (r.label, r.sub) == ("interested", "propose_time")


def test_silence_needs_away_words():
    llm.set_fake(lambda t, p, m: model("out_of_office", "ambiguous") if t == "classify" else None)
    assert C.read("The board sits then, hmm", company="Acme").sub == "unclear"
    assert C.read("Travelling with patchy internet till 5 Jan", company="Acme").sub == "out_of_office"


def test_more_than_a_time_is_left_to_the_model():
    llm.set_fake(lambda t, p, m: model("decline", "not_interested") if t == "classify" else None)
    assert C.read("Not Monday 3pm, not ever", company="Acme").sub == "decline"
