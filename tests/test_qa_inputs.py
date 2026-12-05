import json
import shutil
from datetime import datetime

import pytest

from chase.find import find
from chase.read import apply_replies, collect
from chase.records import DEMO, InputError, bank
from chase.workflow import approve_send, chase_status, events, nudge, run


def test_bad_reply_does_not_discard_other_replies(tmp_path):
    inbound = tmp_path/"this-week/larkhall/whatsapp"
    inbound.mkdir(parents=True)
    (inbound/"chat.txt").write_text(
        "32/12/2026, 12:30 - Maya Fernandes: bad date\n"
        "07/12/2026, 12:30 - Maya Fernandes: What date was the £82.80 payment?\n", encoding="utf-16")
    email = inbound/"stranger.eml"
    email.write_text(
        "From: Maya Fernandes <stranger@example.test>\n"
        "Date: Mon, 07 Dec 2026 12:31:00 +0000\n"
        "Content-Type: text/html; charset=utf-8\n\n<p>The &pound;144.00 was a loan.</p>", encoding="utf-8")
    warnings = []
    messages = collect(tmp_path, tmp_path/"cache", datetime.fromisoformat("2026-12-01T00:00:00+00:00"),
                       "Maya Fernandes", "2026-12-07T13:00:00+00:00", "maya@larkhallcoffee.test", warnings)
    assert len(messages) == 2 and "line 1" in warnings[0]
    assert messages[0]["body"] == "What date was the £82.80 payment?"
    assert messages[1]["untrusted_sender"] and messages[1]["body"] == "The £144.00 was a loan."
    state = {"items": [], "run_at": "2026-12-07T13:00:00+00:00"}
    apply_replies(state, messages[1:], tmp_path, tmp_path/"cache")
    assert not state["items"] and len(state["flagged_replies"]) == 1


def test_duplicate_and_malformed_bank_rows(tmp_path):
    path = tmp_path/"2026-11.csv"
    header = "Transaction Date,Transaction Description,Transaction Type,Credit Amount,Debit Amount\n"
    row = "01/11/2026,Café,DEB,,23.45\n"
    path.write_text(header + row * 2, encoding="utf-16")
    entry, = bank(tmp_path, path)
    assert entry["counterparty"] == "Café" and entry["source"]["row"] == 2
    path.write_text(header + row + row.replace("23.45", "not money"), encoding="utf-8")
    with pytest.raises(InputError, match="2026-11.csv, row 3"):
        list(bank(tmp_path, path))


def test_missing_card_and_empty_bank_flag_incomplete_coverage(tmp_path):
    pack = tmp_path/"pack"
    shutil.copytree(DEMO, pack)
    (pack/"clients/larkhall/bank/2026-11.csv").write_text("")
    (pack/"clients/larkhall/card/Thameside_Card_2026-11-20.pdf").unlink()
    state, _, _ = find(pack, tmp_path/"cache")
    assert any("2026-11.csv: empty bank export" in w for w in state["coverage_warnings"])
    assert any("2026-11: no card transactions" in w for w in state["coverage_warnings"])


def test_smtp_unknown_result_cannot_be_approved_twice(tmp_path, monkeypatch):
    out, cache = tmp_path/"out", tmp_path/"cache"
    _, (draft,) = run(DEMO, out, cache)
    for key, value in {"CHASE_SENDER": "email", "SMTP_FROM": "team@example.com",
                       "SMTP_HOST": "smtp.example.com", "TEST_RECIPIENT": "tester@gmail.com"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("TEST_RECIPIENT_ALLOWLIST", raising=False)
    monkeypatch.delenv("SMTP_USER", raising=False)

    def approve(**kwargs):
        return approve_send(out, draft["id"], draft["text"], **kwargs)

    with pytest.raises(ValueError, match="explicit human approver"):
        approve()
    with pytest.raises(ValueError, match="allowlisted"):
        approve(approver="Tom")
    monkeypatch.setenv("TEST_RECIPIENT_ALLOWLIST", "tester@gmail.com")
    delivered = []

    class SMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def send_message(self, mail):
            attempted, = json.loads((out/"outbox.json").read_text())
            assert attempted["status"] == "delivery_uncertain"
            delivered.append(mail)
            raise TimeoutError()

    monkeypatch.setattr("chase.send.smtplib.SMTP_SSL", SMTP)
    with pytest.raises(ValueError, match="could not be confirmed"):
        approve(approver="Tom")
    _, (attempt,) = run(DEMO, out, cache)
    assert attempt["status"] == "delivery_uncertain"
    with pytest.raises(ValueError, match="current non-empty draft"):
        approve(approver="Tom")
    assert len(delivered) == 1


def test_nudge_merges_waiting_items_and_tracks_delivery_and_reply(tmp_path, monkeypatch):
    monkeypatch.setenv("CHASE_SENDER", "local")
    out, cache = tmp_path/"out", tmp_path/"cache"
    state, (draft,) = run(DEMO, out, cache)
    london, petrol = [next(i for i in state["items"] if i["id"] == ident) for ident in draft["item_ids"][:2]]
    assert chase_status(london, [draft])[0] is None
    approve_send(out, draft["id"], draft["text"], approver="Tom")
    first = nudge(out, [london["id"]], reviewer="Tom")
    merged = nudge(out, [petrol["id"]], reviewer="Tom")
    assert first["kind"] == "reminder" and merged["item_ids"] == [london["id"], petrol["id"]]
    assert nudge(out, [london["id"]], reviewer="Tom")["id"] == merged["id"]
    _, messages = run(DEMO, out, cache)
    assert [m["id"] for m in messages if m["status"] == "draft"] == [merged["id"]]
    initial, last, latest, reply = chase_status(london, messages)
    assert initial == last and initial["id"] == draft["id"]
    assert latest["id"] == merged["id"] and latest["status"] == "draft" and reply["type"] == "promise"
    assert len([e for e in events(out) if e["action"] == "nudge"]) == 2
    assert len((out/"local-delivery.jsonl").read_text().splitlines()) == 1


def test_two_client_questions_produce_one_facts_reply_and_agreeing_claims_stay_in_review(tmp_path):
    pack = tmp_path/"pack"
    shutil.copytree(DEMO, pack)
    (pack/"this-week/larkhall/whatsapp/new.txt").write_text(
        "[07/12/2026, 12:30:00] Maya Fernandes: What date was the £82.80 payment?\n"
        "[07/12/2026, 12:31:00] Maya Fernandes: What date was the £92.40 payment?\n"
        "[07/12/2026, 12:32:00] Maya Fernandes: The £144.00 payment was for our market banner.\n"
        "[07/12/2026, 12:33:00] Maya Fernandes: The £144.00 was for the same market stall banner.\n",
        encoding="utf-8",
    )
    state, (msg,) = run(pack, tmp_path/"out", tmp_path/"cache")
    assert msg["kind"] == "facts_reply" and len(msg["item_ids"]) == 2
    assert "£82.80" in msg["text"] and "£92.40" in msg["text"]
    assert next(i for i in state["items"] if i["amount"] == 144)["status"] == "review"
