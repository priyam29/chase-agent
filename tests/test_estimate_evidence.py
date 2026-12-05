import pytest

from chase.read import apply_replies


@pytest.mark.parametrize("heading", ["ESTIMATE", "QUOTE", "PRO FORMA INVOICE"])
def test_matching_estimate_photo_cannot_clear_payment(tmp_path, monkeypatch, heading):
    path = tmp_path / "quote.jpg"
    path.touch()
    monkeypatch.setattr("chase.records.extract", lambda *_: (
        f"VAUXHALL PACKAGING CO\n{heading}\nDate: 09/09/2026\n"
        "Card ending 5678\nShipping labels £57.00\nVAT (20%) £11.40\nTOTAL £68.40"
    ))
    item = {"id": "test-item", "date": "2026-09-09", "payee": "VAUXHALL PACKAGING CO",
            "amount": 68.40, "card": "5678", "currency": "GBP", "kind": "missing_receipt",
            "status": "open", "answers": [], "evidence": [], "history": [], "filled": {}}
    msg = {"id": "test-photo", "timestamp": "2026-12-02T07:42:10+00:00", "sender": "Maya Fernandes",
           "channel": "whatsapp", "source": {"file": "chat.txt", "line": 1},
           "transcript": None, "transcript_file": None, "subject": None,
           "body": "Here's the £68.40", "attachments": ["quote.jpg"], "asset_files": []}
    apply_replies({"items": [item], "run_at": "2026-12-07T02:14:00+00:00"}, [msg], tmp_path, tmp_path/"cache")

    assert item["status"] == "open"
    assert item["evidence"] == []
