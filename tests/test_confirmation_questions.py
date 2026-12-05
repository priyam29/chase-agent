from chase.find import item_from
from chase.read import apply_replies


def test_confirmation_after_statement_question_is_not_an_explanation(tmp_path):
    stamp = "2026-12-07T02:14:00+00:00"
    item = item_from({"counterparty": "WANDSWORTH BANNER PRINT", "type": "card_payment", "amount": -144,
                      "date": "2026-11-11", "card": "5678", "currency": "GBP", "source": {"file": "card.pdf"},
                      "description": "WANDSWORTH BANNER PRINT", "id": "tx"}, "banner", stamp)
    question = "What date was the £144 payment?"
    confirmation = "It was for our market banner, right?"
    msg = {"id": "reply", "timestamp": "2026-12-02T07:42:10+00:00", "sender": "Maya Fernandes",
           "channel": "whatsapp", "source": {"file": "chat.txt", "line": 1}, "transcript": None,
           "transcript_file": None, "subject": None, "attachments": [], "asset_files": [],
           "body": f"{question} {confirmation}"}
    apply_replies({"items": [item], "run_at": stamp}, [msg], tmp_path, tmp_path / "cache")
    assert item["status"] == "waiting_on_us"
    assert [(a["type"], a["quote"]) for a in item["answers"]] == [
        ("question", f"{question} {confirmation}")]
