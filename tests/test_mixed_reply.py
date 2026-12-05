import pytest

from chase.read import apply_replies


def reply_results(tmp_path, body):
    cash = {"id": "cash", "payee": "CASH WITHDRAWAL ATM BRIXTON", "amount": 300,
            "kind": "cash_withdrawal", "status": "open", "answers": [], "history": []}
    card = {"id": "card", "payee": "LONDON DIRECT ONLINE", "amount": 84, "kind": "unexplained_payment",
            "status": "open", "answers": [], "history": []}
    msg = {"id": "multi", "timestamp": "2026-12-02T07:42:10+00:00", "sender": "Maya Fernandes",
           "channel": "whatsapp", "source": {"file": "chat.txt", "line": 1},
           "transcript": None, "transcript_file": None, "subject": None, "attachments": [], "asset_files": [],
           "body": body}
    apply_replies({"items": [cash, card], "run_at": "2026-12-07T02:14:00+00:00"}, [msg], tmp_path, tmp_path/"cache")
    return cash, card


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


def test_accounting_aside_is_not_a_cash_withdrawal_answer(tmp_path):
    cash, card = reply_results(tmp_path, "My cash book is reconciled. What was the £84 at London Direct Online?")
    assert cash["status"] == "open" and not cash["answers"]
    assert card["status"] == "waiting_on_us"


def test_explanation_and_its_elaboration_are_one_claim(tmp_path):
    cash, card = reply_results(
        tmp_path, "The £300 was a float. The £300 was for making change on Saturdays. The £84 was postage.")
    assert cash["status"] == "review"
    assert len(cash["answers"]) == 1
    assert "making change on Saturdays" in cash["answers"][0]["quote"]
    assert card["status"] == "review"


def test_standalone_retraction_is_linked_to_previous_payment(tmp_path):
    cash, card = reply_results(
        tmp_path, "The £300 was a float. The £84 was postage. Actually, I don't know what it was.")
    assert cash["status"] == "review"
    assert card["status"] == "open"
    assert card["answers"][-1]["type"] == "unknown"
    assert "I don't know what it was" in card["answers"][-1]["quote"]
