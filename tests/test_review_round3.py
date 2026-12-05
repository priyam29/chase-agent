import json
import shutil
from datetime import datetime

import pytest

from chase.find import item_from
from chase.read import apply_replies, collect
from chase.records import DEMO, ROOT, bank, document
from chase.workflow import approve_send, decide, events, nudge, run


def inbox(tmp_path):
    pack = tmp_path / "pack"
    shutil.copytree(DEMO, pack)
    return pack, tmp_path / "out", tmp_path / "cache"


@pytest.mark.parametrize("delivered", [True, False])
def test_resolve_uncertain_chase_after_new_proof(tmp_path, monkeypatch, delivered):
    pack, out, cache = inbox(tmp_path)
    _, (draft,) = run(pack, out, cache)

    class TimeoutSender:
        destination = "QA outbox"

        def send(self, message):
            raise TimeoutError()

    monkeypatch.setattr("chase.workflow.selected_sender", lambda _: TimeoutSender())
    with pytest.raises(ValueError, match="could not be confirmed"):
        approve_send(out, draft["id"], draft["text"], approver="Tom")
    folder = pack / "this-week/larkhall/whatsapp"
    for path in (ROOT / "fixtures/larkhall").glob("demo-proof-*.jpg"):
        shutil.copy(path, folder)
    shutil.copy(ROOT / "fixtures/larkhall/wa_receipts.txt", folder)
    state, (attempt,) = run(pack, out, cache)
    assert any(i["amount"] == 82.80 and i["status"] == "cleared" for i in state["items"])
    with pytest.raises(ValueError, match="no longer matches"):
        approve_send(out, attempt["id"], attempt["text"], approver="Tom", retry=True)

    from chase.workflow import resolve_delivery
    resolve_delivery(out, attempt["id"], delivered=delivered, reviewer="Tom")
    _, messages = run(pack, out, cache)
    assert {m["status"] for m in messages} == {"sent" if delivered else "failed", "draft"}
    assert "£82.80" not in next(m for m in messages if m["status"] == "draft")["text"]
    assert any(e["action"] == "resolve_delivery" and e["message_id"] == attempt["id"] for e in events(out))


def test_identical_debit_after_refund_is_not_an_import_duplicate(tmp_path):
    path = tmp_path / "2026-11.csv"
    header = "Transaction Date,Transaction Description,Transaction Type,Credit Amount,Debit Amount,Balance\n"
    debit = "01/11/2026,Café,DEB,,20.00,80.00\n"
    refund = "01/11/2026,Café refund,BGC,20.00,,100.00\n"
    path.write_text(header + debit + debit + refund + debit)
    assert [(t["amount"], t["source"]["row"]) for t in bank(tmp_path, path)] == [
        (-20.0, 2), (20.0, 4), (-20.0, 5)]


def test_changed_order_number_requires_fresh_review(tmp_path):
    pack, out, cache = inbox(tmp_path)
    chat = pack / "this-week/larkhall/whatsapp/orders.txt"
    first = "[03/12/2026, 12:30:00] Maya Fernandes: The £144.00 was for market banner order 1234.\n"
    chat.write_text(first)
    state, _ = run(pack, out, cache)
    banner = next(i for i in state["items"] if i["amount"] == 144)
    assert banner["status"] == "review"
    decide(out, banner["id"], "approve")
    chat.write_text(first + "[03/12/2026, 12:31:00] Maya Fernandes: The £144.00 was for market banner order 9876.\n")
    state, _ = run(pack, out, cache)
    assert next(i for i in state["items"] if i["id"] == banner["id"])["status"] == "fiona"


def collect_replies(tmp_path, warnings=None):
    return collect(tmp_path, tmp_path / "cache", datetime.fromisoformat("2026-11-27T14:15:00+00:00"),
                   "Maya Fernandes", "2026-12-07T02:14:00+00:00", warnings=warnings)


def test_android_photo_and_question_same_minute_are_separate(tmp_path):
    folder = tmp_path / "this-week/larkhall/whatsapp"
    folder.mkdir(parents=True)
    (folder / "proof.jpg").write_bytes(b"test image")
    (folder / "chat.txt").write_text(
        "07/12/2026, 12:30 - Maya Fernandes: <attached: proof.jpg>\n"
        "07/12/2026, 12:30 - Maya Fernandes: What date was the £84 payment?\n")
    attachment, question = collect_replies(tmp_path)
    assert attachment["attachments"] and not attachment["body"]
    assert not question["attachments"] and question["body"] == "What date was the £84 payment?"


def test_empty_board_upload_does_not_hide_standalone_proof(tmp_path):
    folder = tmp_path / "this-week/larkhall/whatsapp/.board-uploads"
    folder.mkdir(parents=True)
    (folder / "chat.txt").touch()
    (folder / "proof.jpg").write_bytes(b"test image")
    warnings = []
    proof, = collect_replies(tmp_path, warnings)
    assert proof["attachments"] == ["this-week/larkhall/whatsapp/.board-uploads/proof.jpg"]
    assert "no readable WhatsApp messages" in warnings[0]


@pytest.mark.parametrize("question", ["What date was the £144 payment?", "What date was that?"])
def test_same_item_explanation_and_question_are_both_recorded(tmp_path, question):
    item = item_from({"counterparty": "WANDSWORTH BANNER PRINT", "type": "card_payment", "amount": -144,
                      "date": "2026-11-11", "card": "5678", "currency": "GBP", "source": {"file": "card.pdf"},
                      "description": "WANDSWORTH BANNER PRINT", "id": "tx"}, "banner", "2026-12-07T02:14:00+00:00")
    msg = {"id": "reply", "timestamp": "2026-12-02T07:42:10+00:00", "sender": "Maya Fernandes",
           "channel": "whatsapp", "source": {"file": "chat.txt", "line": 1}, "transcript": None,
           "transcript_file": None, "subject": None, "attachments": [], "asset_files": [],
           "body": f"The £144 was for our market banner. {question}"}
    apply_replies({"items": [item], "run_at": "2026-12-07T02:14:00+00:00"}, [msg], tmp_path, tmp_path / "cache")
    assert item["status"] == "review"
    assert [(a["type"], a["quote"]) for a in item["answers"]] == [
        ("answer", "The £144 was for our market banner."), ("question", question)]


def test_single_nudge_replaces_automatic_follow_up_without_adding_other_items(tmp_path):
    pack, out, cache = inbox(tmp_path)
    _, (automatic,) = run(pack, out, cache)
    assert len(automatic["item_ids"]) > 1
    selected = automatic["item_ids"][0]
    msg = nudge(out, [selected], reviewer="Tom")
    assert msg["item_ids"] == [selected]
    outbox = json.loads((out / "outbox.json").read_text())
    assert [m["id"] for m in outbox if m["status"] == "draft"] == [msg["id"]]


def test_invoice_with_please_quote_footer_is_still_documentary_evidence(tmp_path, monkeypatch):
    path = tmp_path / "invoice.pdf"
    path.touch()
    monkeypatch.setattr("chase.records.extract", lambda *_: (
        "VAUXHALL PACKAGING CO  INVOICE\nDate: 09/09/2026\nTOTAL £68.40\n"
        "Please quote the invoice number with your payment."
    ))
    parsed = document(tmp_path, path, tmp_path / "cache")
    assert parsed and parsed["is_receipt"] and parsed["total"] == 68.40
