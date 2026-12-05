import shutil

from chase.records import DEMO, ROOT
from chase.workflow import approve_send, run


def test_explanation_after_sent_facts_goes_to_review(tmp_path, monkeypatch):
    monkeypatch.setenv("CHASE_SENDER", "local")
    monkeypatch.setattr("chase.workflow.now", lambda: "2026-12-07T09:21:00+00:00")
    pack, out, cache = (tmp_path / folder for folder in ("pack", "out", "cache"))
    shutil.copytree(DEMO, pack)
    chat = pack/"this-week/larkhall/whatsapp"
    shutil.copy(ROOT/"fixtures/larkhall/wa_question.txt", chat)
    _, outbox = run(pack, out, cache)
    facts = next(d for d in outbox if d["kind"] == "facts_reply")
    approve_send(out, facts["id"], facts["text"], approver="Tom")
    (chat/"explanation.txt").write_text(
        "[07/12/2026, 09:22:00] Maya Fernandes: The £84 was postage for wholesale samples.\n", encoding="utf-8")

    state, outbox = run(pack, out, cache)

    item = next(i for i in state["items"] if i["id"] == "LAR-26A3-02")
    assert item["status"] == "review"
    assert item["answers"][-1]["type"] == "answer"
    assert [(h["by"], h["to"]) for h in item["history"]][-2:] == [("Tom", "open"), ("agent", "review")]
    assert not any(d["status"] == "draft" and item["id"] in d["item_ids"] for d in outbox)
    snapshot = [(out/name).read_bytes() for name in ("open_items.json", "outbox.json", "decisions.jsonl")]
    run(pack, out, cache)
    assert [(out/name).read_bytes() for name in ("open_items.json", "outbox.json", "decisions.jsonl")] == snapshot
