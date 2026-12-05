from decimal import Decimal

from streamlit.testing.v1 import AppTest

from chase.find import find
from chase.records import DEMO, ROOT
from chase.workflow import run


def test_bank_invoice_reference_takes_precedence_over_fuzzy_match(tmp_path):
    _, txs, _ = find(DEMO, tmp_path/"cache")
    docs = {tx["description"]: tx["documents"] for tx in txs}
    assert docs["PRESSMARK PACKAGING LT PM-2026-0810"] == [
        "worked-examples/larkhall/bills/pressmark_packaging_PM-2026-0810.pdf"]
    assert docs["PRESSMARK PACKAGING LT PM-2026-0912"] == [
        "clients/larkhall/bills/pressmark_packaging_PM-2026-0912.pdf"]


def test_additional_gaps_are_open_and_do_not_expand_the_seven_question_draft(tmp_path):
    state, outbox = run(DEMO, tmp_path/"out", tmp_path/"cache", include_replies=False)
    extras = [item for item in state["items"] if item.get("queue") == "additional"]
    assert len(extras) == 27
    assert sum(Decimal(str(item["amount"])) for item in extras) == Decimal("1543.57")
    assert all(item["status"] == "open" and item["source"]["file"] for item in extras)
    assert len(outbox[0]["item_ids"]) == 7
    assert not {item["id"] for item in extras}.intersection(outbox[0]["item_ids"])


def test_follow_up_acknowledges_received_proof_and_accepts_invoices(tmp_path):
    _, outbox = run(DEMO, tmp_path/"out", tmp_path/"cache")
    text = next(d["text"] for d in outbox if d["kind"] == "follow_up")
    assert "photos and the voice note" in text
    assert "3 of 7" in text
    for payee in ("WANDSWORTH BANNER PRINT", "SOUTH LONDON PRINT HUB"):
        ask = next(line for line in text.splitlines() if payee in line)
        assert "receipt or invoice" in ask.lower()


def test_board_shows_sources_for_drafts_additional_items_and_vat(tmp_path, monkeypatch):
    monkeypatch.setenv("CHASE_OUT", str(tmp_path/"out"))
    monkeypatch.setenv("CHASE_CACHE", str(tmp_path/"cache"))
    app = AppTest.from_file(str(ROOT/"board/app.py"), default_timeout=30).run()
    assert not app.exception

    labels = [expander.label for expander in app.expander]
    assert "Statement sources for this draft" in labels
    assert "VAT deadline source" in labels
    assert any("Additional open items · 27" in block.value for block in app.markdown)
    assert any("vat-obligations-larkhall.json · line" in cap.value for cap in app.caption)
    for expander_label in ("Statement sources for this draft", "VAT deadline source"):
        expander = next(e for e in app.expander if e.label == expander_label)
        assert expander.get("download_button")
    picker = next(s for s in app.selectbox if s.label == "Inspect an additional open item")
    picker.select(next(option for option in picker.options if "D OKONJO" in option)).run()
    assert not app.exception
    assert any("D OKONJO REF THANKS" in block.value for block in app.code)
