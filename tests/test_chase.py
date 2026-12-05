import csv
import json
import shutil
from datetime import datetime

import pytest
from streamlit.testing.v1 import AppTest
from streamlit.testing.v1.errors import AppTestError

from chase.ask import facts_text, facts_valid
from chase.find import find
from chase.read import chat_rows, collect
from chase.records import DEMO, ROOT, card_pdf, matches
from chase.workflow import approve_send, decide, run, summarize, write_outputs


EXPECTED = [
    ("01", "2026-11-14", "CASH WITHDRAWAL ATM BRIXTON", 300, None, "review"),
    ("02", "2026-10-03", "LONDON DIRECT ONLINE", 84, "1234", "open"),
    ("03a", "2026-09-09", "VAUXHALL PACKAGING CO", 68.40, "5678", "cleared"),
    ("03b", "2026-10-07", "LONDON BARISTA SUPPLY", 126, "5678", "cleared"),
    ("03c", "2026-10-16", "PETROL STATION BRIXTON", 82.80, "5678", "open"),
    ("03d", "2026-11-11", "WANDSWORTH BANNER PRINT", 144, "5678", "open"),
    ("03e", "2026-11-18", "SOUTH LONDON PRINT HUB", 92.40, "5678", "open"),
]


@pytest.fixture(scope="session")
def cache(tmp_path_factory):
    return tmp_path_factory.mktemp("ocr-cache")


@pytest.mark.parametrize("board_url", [None, "https://preview.example.com/chase/"])
def test_digest_board_link(tmp_path, monkeypatch, board_url):
    if board_url is None:
        monkeypatch.delenv("CHASE_BOARD_URL", raising=False)
    else:
        monkeypatch.setenv("CHASE_BOARD_URL", board_url)
    write_outputs(tmp_path, {"items": []}, [])
    expected = board_url or "http://localhost:8501"
    assert (tmp_path/"digest.md").read_text(encoding="utf-8").endswith(f"[Open the board]({expected})\n")


def test_golden_workflow(tmp_path, cache):
    out = tmp_path / "out"
    base, initial = run(DEMO, out, cache, include_replies=False)
    assert summarize(base, initial) == (0, 0, 7, 1)
    assert initial[0]["kind"] == "chase"
    assert len([s for s in initial[0]["text"].splitlines() if s[:1].isdigit()]) == 7
    assert base["statement_gap"] and base["card_through"] == "2026-11-20"
    items = [i for i in base["items"] if i.get("queue") != "additional"]
    assert [(i["id"], i["date"], i["payee"], i["amount"], i["card"]) for i in items] == [
        (f"LAR-26A3-{suffix}", d, payee, amount, card) for suffix, d, payee, amount, card, _ in EXPECTED
    ]
    assert items[0]["source"] == {"file": "clients/larkhall/bank/2026-11.csv", "row": 31}
    assert items[1]["source"] == {"file": "clients/larkhall/bank/2026-10.csv", "row": 7}
    assert all(i["source"]["page"] == 1 and i["source"]["line"] > 1 for i in items[2:])
    assert items[0]["workbook_rows"] == []
    assert [i["workbook_rows"][0]["ref"] for i in items[1:]] == [
        "CD-0118", "CD-0055", "CD-0075", "CD-0084", "CD-0101", "CD-0108",
    ]
    assert all(i["workbook_rows"][0]["reference_status"] == "no PDF reference match" for i in items[1:])
    state, messages = run(DEMO, out, cache)
    assert summarize(state, messages) == (2, 2, 4, 1)
    cash, london, first, second, *rest = state["items"]
    assert [i["status"] for i in state["items"][:7]] == [r[5] for r in EXPECTED]
    assert "float for the stall" in cash["answers"][0]["quote"]
    assert cash["answers"][0]["channel"] == "voice_note"
    assert "emails" in london["next_action"]
    assert first["filled"] == {"net": 57, "vat": 11.40, "vat_rate": "20%",
                               "description": "Thermal shipping labels and poly mailers"}
    assert second["filled"] == {"net": 105, "vat": 21, "vat_rate": "20%",
                                "description": "Grinder hoppers and cleaning brushes"}
    for item in [first, second]:
        assert "VAT number not visible" in item["flags"][0]
        assert (DEMO / item["evidence"][0]).is_file()
    steamline = rest[-1]
    assert steamline["status"] == "fiona" and steamline["kind"] == "not_chase_item"
    assert "11 December" in steamline["next_action"]
    assert len(steamline["answers"]) == 2
    follow_up, = messages
    assert follow_up["status"] == "draft" and follow_up["kind"] == "follow_up"
    assert follow_up["item_ids"] == [f"LAR-26A3-{i}" for i in ("02", "03c", "03d", "03e")]
    assert "We matched 2 receipts." in follow_up["text"]
    assert follow_up["sources"] == [{"item_id": i["id"], **i["source"]} for i in state["items"]
                                    if i["id"] in follow_up["item_ids"]]
    examples = (ROOT/"docs/example-message-for-william.md").read_text(encoding="utf-8").split("```text\n")
    assert [example.split("\n```")[0] for example in examples[1:]] == [initial[0]["text"], follow_up["text"]]
    with (out/"queries_w5.csv").open() as file:
        w5 = {row["#"]: row for row in csv.DictReader(file)}
    assert (w5[steamline["id"]]["Raised"], w5[steamline["id"]]["Asked How"]) == ("2026-12-01", "Inbound email")
    assert all(w5[i["id"]]["Asked How"] == "Internal review (not chased)"
               for i in state["items"] if i.get("queue") == "additional")
    assert not (out/"local-delivery.jsonl").exists()
    paths = [out / name for name in ("open_items.json", "outbox.json", "decisions.jsonl", "digest.md", "queries_w5.csv")]
    snapshot = [path.read_bytes() for path in paths]
    run(DEMO, out, cache, step="read")
    assert [path.read_bytes() for path in paths] == snapshot


def test_card_statement_and_worked_quarter(cache):
    path = next((DEMO/"clients/larkhall/card").glob("*10-20.pdf"))
    lines = {t["description"]: t for t in card_pdf(DEMO, path, cache)}
    petrol = lines["PETROL STATION BRIXTON"]
    assert (petrol["date"], petrol["amount"], petrol["card"]) == ("2026-10-16", -82.80, "5678")
    assert lines["DIRECT DEBIT PAYMENT - THANK YOU"]["amount"] > 0
    state, _, _ = find(DEMO, cache, "26A2")
    assert any(i["payee"] == "M FERNANDES" and i["amount"] == 250 and i["date"] == "2026-08-14"
               for i in state["items"])


def test_parse_dedup_and_cutoff(tmp_path):
    folder = tmp_path/"this-week/larkhall/whatsapp"
    folder.mkdir(parents=True)
    chat = ("[27/11/2026, 14:15:00] Maya Fernandes: cutoff\n"
            "[02/12/2026, 07:42:10] Maya Fernandes: \u200e<attached: proof.jpg>\n"
            "[02/12/2026, 07:42:10] Maya Fernandes: found this one (£68.40)\n"
            "[02/12/2026, 07:44:00] Fiona Keane: thanks\n")
    (folder/"proof.jpg").write_bytes(b"illustrative bytes")
    (folder/"first.txt").write_text(chat, encoding="utf-8")
    (folder/"repeated.txt").write_text(chat, encoding="utf-8")
    assert len(chat_rows(folder/"first.txt")) == 3
    cutoff = datetime.fromisoformat("2026-11-27T14:15:00+00:00")
    msg, = collect(tmp_path, tmp_path/"cache", cutoff, "Maya Fernandes", cutoff.isoformat())
    assert msg["body"] == "found this one (£68.40)"
    assert msg["attachments"] == ["this-week/larkhall/whatsapp/proof.jpg"]
    assert msg["source"]["line"] == 2


@pytest.mark.parametrize(("amount", "d", "card", "issuer", "accepted"), [
    (68.40, "2026-09-12", None, "Vauxhall Packaging Co Ltd", True),
    (68.40, "2026-09-06", "5678", "Unknown shop", True),
    (64.80, "2026-09-09", "5678", "Vauxhall Packaging", False),
    (68.40, "2026-09-13", "5678", "Vauxhall Packaging", False),
    (68.40, "2026-09-09", "1234", "Unrelated cafe", False),
])
def test_receipt_matching(amount, d, card, issuer, accepted):
    item = {"amount": 68.40, "date": "2026-09-09", "card": "5678", "currency": "GBP",
            "payee": "VAUXHALL PACKAGING CO"}
    doc = {"total": amount, "date": d, "card": card, "currency": "GBP", "issuer": issuer}
    assert matches(item, doc) is accepted


def test_new_files_facts_and_human_actions(tmp_path, cache, monkeypatch):
    monkeypatch.setenv("CHASE_SENDER", "local")
    pack = tmp_path/"pack"
    shutil.copytree(DEMO, pack)
    out = tmp_path/"out"
    chat = pack/"this-week/larkhall/whatsapp"
    shutil.copy(ROOT/"fixtures/larkhall/wa_question.txt", chat)
    state, outbox = run(pack, out, cache)
    london = state["items"][1]
    assert london["status"] == "waiting_on_us"
    facts = next(d for d in outbox if d["kind"] == "facts_reply")
    assert facts["text"] == facts_text(london)
    assert not facts_valid(london, facts["text"].replace("£84.00", "£85.00"))
    with pytest.raises(ValueError, match="source-backed"):
        approve_send(out, facts["id"], facts["text"].replace("3 Oct", "4 Oct"), approver="Tom")
    assert not (out/"local-delivery.jsonl").exists()
    edited = facts["text"].replace("Hi Maya,", "Hello Maya,")
    assert approve_send(out, facts["id"], edited, approver="Tom") == "Local test outbox"
    delivery = json.loads((out/"local-delivery.jsonl").read_text())
    assert delivery["approved_by"] == "Tom"
    assert delivery["text"] == edited
    sent = json.loads((out/"outbox.json").read_text())
    assert sent[0]["edited_by"] == "Tom"
    assert any(m["kind"] == "follow_up" and "LONDON DIRECT ONLINE" in m["text"] for m in sent)
    with pytest.raises(ValueError):
        approve_send(out, facts["id"], facts["text"], approver="Tom")
    decide(out, state["items"][0]["id"], "ask_again")
    decide(out, state["items"][-1]["id"], "move_to_advice")
    state, _ = run(pack, out, cache)
    assert state["items"][0]["status"] == "open"
    assert state["items"][1]["status"] == "open"
    assert state["items"][-1]["status"] == "closed"
    assert state["items"][-1]["advice_handoff"]


def test_demo_receipts_discovered_from_new_files(tmp_path, cache):
    pack = tmp_path/"pack"
    shutil.copytree(DEMO, pack)
    folder = pack/"this-week/larkhall/whatsapp"
    for pattern in ("wa_receipts.txt", "demo-proof-*.jpg"):
        for path in (ROOT/"fixtures/larkhall").glob(pattern):
            shutil.copy(path, folder)
    state, outbox = run(pack, tmp_path/"out", cache)
    by_id = {i["id"]: i for i in state["items"]}
    assert by_id["LAR-26A3-03c"]["status"] == "cleared"
    assert by_id["LAR-26A3-03d"]["status"] == "cleared"
    assert summarize(state, outbox) == (2, 4, 2, 1)


def test_board_golden_and_review_button(tmp_path, cache, monkeypatch):
    monkeypatch.setenv("CHASE_OUT", str(tmp_path/"board-out"))
    monkeypatch.setenv("CHASE_CACHE", str(cache))
    app = AppTest.from_file(str(ROOT/"board/app.py"), default_timeout=30).run()
    assert not app.exception
    assert any("Chase review desk" in block.value for block in app.markdown)
    assert any("candidate, not proof" in expander.label for expander in app.expander)
    assert any("sheet Costs · row" in caption.value for caption in app.caption)
    for text in ("Needs you</span><strong>2", "Cleared overnight</span><strong>2",
                 "Waiting on Maya</span><strong>4", "Messages to approve</span><strong>1"):
        assert any(text in block.value for block in app.markdown)
    next(button for button in app.button if button.label == "Approve").click().run()
    assert not app.exception
    assert any("Needs you</span><strong>1" in block.value for block in app.markdown)


def test_board_marks_unmatched_receipts_unverified_after_workbook_failure(tmp_path, cache, monkeypatch):
    pack, out = tmp_path/"pack", tmp_path/"board-out"
    shutil.copytree(DEMO, pack)
    books = pack/"clients/larkhall/spreadsheet"
    for book in books.glob("*.xlsx"):
        book.write_bytes(b"not a workbook")
    monkeypatch.setenv("PACK_ROOT", str(pack))
    monkeypatch.setenv("CHASE_OUT", str(out))
    monkeypatch.setenv("CHASE_CACHE", str(cache))
    run(pack, out, cache)

    app = AppTest.from_file(str(ROOT/"board/app.py"), default_timeout=30).run()

    assert not app.exception
    assert any("Costs cross-check unavailable" in warning.value for warning in app.warning)
    options = next(box.options for box in app.selectbox if box.label == "Inspect a discrepancy")
    assert options and all("could not verify in Costs" in option for option in options)


def test_board_preview_cannot_reset_live_decisions_or_send_drafts(tmp_path, cache, monkeypatch):
    pack, out = tmp_path/"pack", tmp_path/"board-out"
    shutil.copytree(DEMO, pack)
    monkeypatch.setenv("PACK_ROOT", str(pack))
    monkeypatch.setenv("CHASE_OUT", str(out))
    monkeypatch.setenv("CHASE_CACHE", str(cache))
    monkeypatch.setenv("CHASE_SENDER", "local")
    app = AppTest.from_file(str(ROOT/"board/app.py"), default_timeout=30).run()

    def click(label):
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception

    click("Move to advice")
    click("Approve and send")
    snapshot = {file.name: file.read_bytes() for file in out.iterdir() if file.is_file()}
    assert json.loads(snapshot["advice_handoff.json"])
    assert len(snapshot["local-delivery.jsonl"].splitlines()) == 1

    uploader = app.sidebar.get("file_uploader")[0]
    uploader.set_value(("preview.txt", b"[07/12/2026, 09:20:00] Maya Fernandes: What date was the payment?\n",
                        "text/plain")).run()
    assert not next(button for button in app.sidebar.button if button.label == "Import and process").disabled
    click("View before replies")
    assert any("Waiting on Maya</span><strong>7" in block.value for block in app.markdown)
    assert all(button.label != "Approve and send" for button in app.button)
    for label in ("Process this-week replies", "Import and process"):
        assert next(button for button in app.sidebar.button if button.label == label).disabled
    assert app.sidebar.get("file_uploader")[0].proto.disabled
    assert any("Return to the live board" in caption.value for caption in app.sidebar.caption)
    for label in ("Process this-week replies", "Import and process"):
        with pytest.raises(AppTestError, match="Cannot update a disabled button"):
            click(label)
    assert any(button.label == "Return to live board" for button in app.sidebar.button)
    assert not list((pack/"this-week").rglob("preview.txt"))
    assert {file.name: file.read_bytes() for file in out.iterdir() if file.is_file()} == snapshot

    click("Return to live board")
    assert any("Waiting on Maya</span><strong>4" in block.value for block in app.markdown)
    assert any("Cleared overnight</span><strong>2" in block.value for block in app.markdown)
    assert all(button.label != "Approve and send" for button in app.button)
    assert not next(button for button in app.sidebar.button if button.label == "Process this-week replies").disabled
    assert not app.sidebar.get("file_uploader")[0].proto.disabled
    assert {file.name: file.read_bytes() for file in out.iterdir() if file.is_file()} == snapshot


def test_board_rejects_bad_uploads_and_renders_legacy_corrupt_evidence(tmp_path, cache, monkeypatch):
    pack, out = tmp_path/"pack", tmp_path/"out"
    shutil.copytree(DEMO, pack)
    monkeypatch.setenv("PACK_ROOT", str(pack))
    monkeypatch.setenv("CHASE_OUT", str(out))
    monkeypatch.setenv("CHASE_CACHE", str(cache))
    state, _ = run(pack, out, cache)
    (pack / state["items"][2]["evidence"][0]).write_bytes(b"not a photo")
    app = AppTest.from_file(str(ROOT/"board/app.py"), default_timeout=30).run()
    assert not app.exception
    assert any("evidence image could not be opened" in w.value for w in app.warning)
    assert any(e.label == "Audit log and working papers" for e in app.expander)
    app.get("file_uploader")[0].set_value([
        ("qa-bad.jpg", b"no photo", "image/jpeg"), ("empty.txt", b"", "text/plain")]).run()
    next(b for b in app.button if b.label == "Import and process").click().run()
    assert not app.exception
    assert any("qa-bad.jpg: unreadable image" in w.value for w in app.warning)
    assert any("empty.txt: empty file" in w.value for w in app.warning)
    assert not list((pack/"this-week").rglob("qa-bad.jpg"))
    assert not list((pack/"this-week").rglob("empty.txt"))


def test_board_updates_preview_saves_draft_and_keeps_vat_flag_visible(tmp_path, cache, monkeypatch):
    out = tmp_path/"out"
    monkeypatch.setenv("CHASE_OUT", str(out))
    monkeypatch.setenv("CHASE_CACHE", str(cache))
    monkeypatch.setenv("CHASE_SENDER", "local")
    path = str(ROOT/"board/app.py")
    app = AppTest.from_file(path, default_timeout=30).run()
    edited = "Hi Maya, please check the listed payments. Thanks, Fiona"
    app.text_area[0].set_value(edited).run()
    assert any(f'kk-msg">{edited}' in m.value for m in app.markdown)
    next(b for b in app.button if b.label == "Save draft").click().run()
    run(DEMO, out, cache)
    app = AppTest.from_file(path, default_timeout=30).run()
    assert app.text_area[0].value == edited
    next(b for b in app.button if b.label == "Approve and send").click().run()
    assert json.loads((out/"local-delivery.jsonl").read_text())["text"] == edited
    receipt = next(e for e in app.expander if "VAUXHALL PACKAGING" in e.label)
    receipt.button[0].click().run()
    receipt = next(e for e in app.expander if "VAUXHALL PACKAGING" in e.label)
    assert any("Supplier VAT number not visible" in w.value for w in receipt.warning)
    assert any(b.label == "Undo evidence acceptance" for b in receipt.button)
    next(b for b in receipt.button if b.label == "Undo evidence acceptance").click().run()
    assert any(b.label == "Accept evidence" for b in app.button)
    assert not app.exception


def test_w5_reflects_approval_and_reask_requests_proof(tmp_path, cache):
    out = tmp_path/"out"
    state, _ = run(DEMO, out, cache)
    cash = state["items"][0]["id"]
    decide(out, cash, "approve")
    with (out/"queries_w5.csv").open() as f:
        row = next(r for r in csv.DictReader(f) if r["#"] == cash)
    assert row["Resolution / Journal"] == "Approved by a human reviewer."
    other = tmp_path/"reask-out"
    run(DEMO, other, cache)
    decide(other, cash, "ask_again")
    state, (follow_up,) = run(DEMO, other, cache)
    assert "Could you send a receipt or other proof?" in state["items"][0]["question"]
    assert "Could you send a receipt or other proof?" in follow_up["text"]
    assert "What was this used for?" not in follow_up["text"]


def test_facts_uses_asked_at_and_lists_item_under_tom(tmp_path, cache, monkeypatch):
    pack, out = tmp_path/"pack", tmp_path/"out"
    shutil.copytree(DEMO, pack)
    for fixture in ("wa_question.txt", "wa_advice.txt"):
        shutil.copy(ROOT/"fixtures/larkhall"/fixture, pack/"this-week/larkhall/whatsapp")
    monkeypatch.setenv("PACK_ROOT", str(pack))
    monkeypatch.setenv("CHASE_OUT", str(out))
    monkeypatch.setenv("CHASE_CACHE", str(cache))
    app = AppTest.from_file(str(ROOT/"board/app.py"), default_timeout=30).run()
    assert any("Waiting on Tom" in m.value for m in app.markdown)
    assert any("Waiting on Maya</span><strong>3" in m.value for m in app.markdown)
    assert any("07 Dec 2026 at 09:20" in c.value for c in app.caption)
    assert app.text_area[0].label == "Edit message to Maya"
    assert any("Can I claim the petrol?" in e.label for e in app.expander)
    assert not app.exception
