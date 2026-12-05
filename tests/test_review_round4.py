import json
import shutil

import pytest

from chase.records import DEMO, ROOT, bank, document
from chase.send import selected_sender
from chase.workflow import approve_send, chase_status, nudge, resolve_delivery, run, save_draft


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    pack = tmp_path / "pack"
    shutil.copytree(DEMO, pack)
    monkeypatch.setenv("CHASE_SENDER", "local")
    return pack, tmp_path / "out", tmp_path / "cache"


@pytest.mark.parametrize("heading", ["INVOICE ESTIMATE", "VAUXHALL PACKAGING CO  INVOICE ESTIMATE"])
def test_invoice_estimate_is_not_proof(tmp_path, monkeypatch, heading):
    path = tmp_path / "estimate.pdf"
    path.touch()
    monkeypatch.setattr("chase.records.extract", lambda *_: f"{heading}\nDate: 09/09/2026\nTOTAL £68.40")
    assert document(tmp_path, path, tmp_path / "cache") is None


@pytest.mark.parametrize("label", ["Invoice Quote Reference:", "Invoice  Quote Reference:"])
def test_invoice_quote_reference_label_is_not_a_quote_heading(tmp_path, monkeypatch, label):
    path = tmp_path / "invoice.pdf"
    path.touch()
    monkeypatch.setattr("chase.records.extract", lambda *_: (
        f"VAUXHALL PACKAGING CO  INVOICE\nDate: 09/09/2026\n{label} Q-101\nTOTAL £68.40"))
    parsed = document(tmp_path, path, tmp_path / "cache")
    assert parsed and parsed["is_receipt"] and parsed["total"] == 68.40


@pytest.mark.parametrize("with_prior_replies", [True, False])
def test_saved_chase_edit_survives_facts_reply(workspace, with_prior_replies):
    pack, out, cache = workspace
    if not with_prior_replies:
        shutil.rmtree(pack / "this-week")
        (pack / "this-week/larkhall/whatsapp").mkdir(parents=True)
    _, (chase,) = run(pack, out, cache)
    edited = chase["text"].replace("Hi Maya", "Hello Maya")
    save_draft(out, chase["id"], edited, editor="Tom")
    shutil.copy(ROOT / "fixtures/larkhall/wa_question.txt", pack / "this-week/larkhall/whatsapp")
    for _ in range(2):
        state, messages = run(pack, out, cache)
        facts, = [m for m in messages if m["status"] == "draft"]
        assert facts["kind"] == "facts_reply"
        other = next(i for i in state["items"] if i["id"] in chase["item_ids"] and i["status"] == "open")
        assert chase_status(other, messages)[2] is None
    approve_send(out, facts["id"], facts["text"], approver="Tom")
    for messages in (json.loads((out / "outbox.json").read_text()), run(pack, out, cache)[1]):
        restored, = [m for m in messages if m["status"] == "draft"]
        assert (restored["id"], restored["text"], restored["edited_by"]) == (chase["id"], edited, "Tom")


@pytest.mark.parametrize("body", [
    "The £144 was for our market banner. What date was that?",
    "What date was the £144 payment? It was for our market banner.",
])
def test_facts_reply_does_not_displace_explanation_review(workspace, body):
    pack, out, cache = workspace
    chat = pack / "this-week/larkhall/whatsapp/mixed.txt"
    chat.write_text(f"[03/12/2026, 12:30:00] Maya Fernandes: {body}\n")
    state, (facts,) = run(pack, out, cache)
    banner = next(i for i in state["items"] if i["amount"] == 144)
    assert banner["status"] == "review"
    assert facts["kind"] == "facts_reply"
    assert facts["item_ids"] == [banner["id"]]
    approve_send(out, facts["id"], facts["text"], approver="Tom")
    state, messages = run(pack, out, cache)
    assert next(i for i in state["items"] if i["id"] == banner["id"])["status"] == "review"
    assert not any(m["kind"] == "facts_reply" and m["status"] == "draft" for m in messages)


def test_separated_balance_free_rows_can_be_distinct_payments(tmp_path):
    path = tmp_path / "2026-11.csv"
    header = "Transaction Date,Transaction Description,Transaction Type,Credit Amount,Debit Amount\n"
    debit = "01/11/2026,Café,DEB,,20.00\n"
    refund = "01/11/2026,Café refund,BGC,20.00,\n"
    path.write_text(header + debit + refund + debit)
    assert [(t["amount"], t["source"]["row"]) for t in bank(tmp_path, path)] == [
        (-20.0, 2), (20.0, 3), (-20.0, 4)]


@pytest.mark.parametrize("incoming", [None, "receipt", "question"])
def test_not_delivered_redrafts_only_selected_open_reminders(workspace, monkeypatch, incoming):
    pack, out, cache = workspace
    state, _ = run(pack, out, cache)
    petrol = next(i["id"] for i in state["items"] if i["amount"] == 82.80)
    reminder = nudge(out, [petrol], reviewer="Tom")

    class TimeoutSender:
        destination = "QA outbox"

        def send(self, message):
            raise TimeoutError()

    monkeypatch.setattr("chase.workflow.selected_sender", lambda _: TimeoutSender())
    with pytest.raises(ValueError, match="could not be confirmed"):
        approve_send(out, reminder["id"], reminder["text"], approver="Tom")
    if incoming:
        folder = pack / "this-week/larkhall/whatsapp"
        if incoming == "receipt":
            shutil.copy(ROOT / "fixtures/larkhall/demo-proof-petrol.jpg", folder)
        else:
            (folder / "petrol-question.txt").write_text(
                "[03/12/2026, 12:30:00] Maya Fernandes: What date was the £82.80 payment?\n")
        state, _ = run(pack, out, cache)
        assert next(i for i in state["items"] if i["id"] == petrol)["status"] == (
            "cleared" if incoming == "receipt" else "waiting_on_us")
    resolve_delivery(out, reminder["id"], delivered=False, reviewer="Tom")
    messages = json.loads((out / "outbox.json").read_text())
    assert any(m["id"] == reminder["id"] and m["status"] == "failed" for m in messages)
    pending = [m for m in messages if m["status"] == "draft"]
    if incoming == "receipt":
        assert not pending
    else:
        if incoming == "question":
            facts, = pending
            assert facts["kind"] == "facts_reply"
            monkeypatch.setattr("chase.workflow.selected_sender", selected_sender)
            approve_send(out, facts["id"], facts["text"], approver="Tom")
            messages = json.loads((out / "outbox.json").read_text())
            pending = [m for m in messages if m["status"] == "draft"]
        redraft, = pending
        assert redraft["kind"] == "reminder"
        assert redraft["id"] != reminder["id"]
        assert redraft["item_ids"] == [petrol]
        _, messages = run(pack, out, cache)
        assert [m["id"] for m in messages if m["status"] == "draft"] == [redraft["id"]]
