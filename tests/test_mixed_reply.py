import pytest

from chase.read import apply_replies


@pytest.mark.parametrize("separator", [". ", "; ", ", and ", " and "])
def test_answer_and_question_in_one_reply_are_routed_separately(tmp_path, separator):
    cash = {"id": "cash", "payee": "CASH WITHDRAWAL ATM BRIXTON", "amount": 300,
            "kind": "cash_withdrawal", "status": "open", "answers": [], "history": []}
    card = {"id": "card", "payee": "LONDON DIRECT ONLINE", "amount": 84, "kind": "unexplained_payment",
            "status": "open", "answers": [], "history": []}
    explanation = "The £300 was the float for the stall"
    question = "what was the £84 at London Direct Online?"
    msg = {"id": "mixed", "timestamp": "2026-12-02T07:42:10+00:00", "sender": "Maya Fernandes",
           "channel": "whatsapp", "source": {"file": "chat.txt", "line": 1},
           "transcript": None, "transcript_file": None, "subject": None, "attachments": [], "asset_files": [],
           "body": explanation + separator + question}
    apply_replies({"items": [cash, card], "run_at": "2026-12-07T02:14:00+00:00"}, [msg], tmp_path, tmp_path/"cache")

    assert cash["status"] == "review"
    assert cash["answers"][0]["type"] == "answer"
    assert question not in cash["answers"][0]["quote"]
    assert card["status"] == "waiting_on_us"
    assert card["answers"][0]["quote"] == question
