import pytest
from streamlit.testing.v1 import AppTest

from chase import pawa
from chase.records import DEMO, ROOT, dump, load
from chase.workflow import approve_send, events, review_draft_ai, run


def test_reviewed_codex_only_changes_supported_wording(tmp_path, monkeypatch):
    monkeypatch.setenv("CHASE_AI", "codex")
    out, cache = tmp_path/"out", tmp_path/"cache"
    calls = []

    def provider(prompt):
        calls.append(prompt)
        return {"items": [{"finding_ids": ["LAR-26A3-01"], "text": "Could you tell us what the cash was used for?"},
                          {"finding_ids": ["LAR-26A3-02"], "text": "Could you confirm that the £840 was courier fees?"}]}

    monkeypatch.setattr(pawa, "codex_question", provider)
    _, (initial,) = run(DEMO, out, cache, step="ask")
    review = initial["ai_review"]["request"]
    assert not calls
    assert "£" not in review and "BRIXTON" not in review
    with pytest.raises(ValueError, match="stale"):
        review_draft_ai(DEMO, out, cache, initial["id"], review + "changed", reviewer="Fiona")
    assert not calls

    monkeypatch.setenv("CHASE_OUT", str(out))
    monkeypatch.setenv("CHASE_CACHE", str(cache))
    app = AppTest.from_file(str(ROOT/"board/app.py"), default_timeout=30).run()
    assert not app.exception and not calls
    next(b for b in app.button if b.label == "Approve request and generate wording").click().run()
    assert not app.exception
    assert any(e.label == "Draft wording exceptions for Fiona" for e in app.expander)
    reviewed, = load(out/"outbox.json", [])
    assert calls == [review]
    assert reviewed["text"] == initial["text"].replace(
        "What was this used for?", "Could you tell us what the cash was used for?")
    assert reviewed["id"] == initial["id"] and reviewed["item_ids"] == initial["item_ids"]
    assert reviewed["status"] == "draft" and reviewed["approved_by"] is None
    assert reviewed["ai_outcome"]["for_fiona"][0]["id"] == "LAR-26A3-02"
    assert events(out)[-1]["action"] == "ai_draft_review"
    assert not (out/"local-delivery.jsonl").exists()
    _, (rerun,) = run(DEMO, out, cache, step="ask")
    assert rerun == reviewed and calls == [review]


def test_changed_statement_location_blocks_codex_and_send(tmp_path, monkeypatch):
    monkeypatch.setenv("CHASE_AI", "codex")
    out, cache = tmp_path/"out", tmp_path/"cache"
    state, (initial,) = run(DEMO, out, cache, step="ask")
    state["items"][2]["source"]["line"] += 1
    dump(out/"open_items.json", state)
    monkeypatch.setattr(pawa, "codex_question", lambda _: pytest.fail("unverified statement sent to Codex"))
    review_draft_ai(DEMO, out, cache, initial["id"], initial["ai_review"]["request"], reviewer="Fiona")
    reviewed, = load(out/"outbox.json", [])
    assert reviewed["text"] == initial["text"]
    assert reviewed["ai_outcome"]["source_failed"]
    with pytest.raises(ValueError, match="Check the statement sources"):
        approve_send(out, reviewed["id"], reviewed["text"], approver="Tom")
