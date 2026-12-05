import pytest

from chase.read import apply_replies


@pytest.mark.parametrize(("heading", "total", "date", "status", "reason"), [
    ("ESTIMATE", "£68.40", "09/09/2026", "open", "not readable proof"),
    ("QUOTE", "£68.40", "09/09/2026", "open", "not readable proof"),
    ("PRO FORMA INVOICE", "£68.40", "09/09/2026", "open", "not readable proof"),
    ("NOT AN INVOICE OR RECEIPT", "£68.40", "09/09/2026", "open", "not readable proof"),
    ("THIS IS NOT A RECEIPT", "£68.40", "09/09/2026", "open", "not readable proof"),
    ("RECEIPT", "$68.40", "09/09/2026", "open", "currency USD"),
    ("RECEIPT", "£68.40", "15/09/2026", "open", "2026-09-15"),
    ("RECEIPT", "£68.40", "9 Sep 2026", "cleared", None),
])
def test_attachment_requires_positive_matching_payment_evidence(tmp_path, monkeypatch, heading, total, date, status, reason):
    path = tmp_path / "quote.jpg"
    path.touch()
    monkeypatch.setattr("chase.records.extract", lambda *_: (
        f"VAUXHALL PACKAGING CO\n{heading}\nDate: {date}\n"
        f"Card ending 5678\nShipping labels £57.00\nVAT (20%) £11.40\nTOTAL PAID {total}"
    ))
    item = {"id": "test-item", "date": "2026-09-09", "payee": "VAUXHALL PACKAGING CO",
            "amount": 68.40, "card": "5678", "currency": "GBP", "kind": "missing_receipt",
            "status": "open", "answers": [], "evidence": [], "history": [], "filled": {}}
    msg = {"id": "test-photo", "timestamp": "2026-12-02T07:42:10+00:00", "sender": "Maya Fernandes",
           "channel": "whatsapp", "source": {"file": "chat.txt", "line": 1},
           "transcript": None, "transcript_file": None, "subject": None,
           "body": "Here's the £68.40", "attachments": ["quote.jpg"], "asset_files": []}
    apply_replies({"items": [item], "run_at": "2026-12-07T02:14:00+00:00"}, [msg], tmp_path, tmp_path/"cache")

    assert item["status"] == status
    assert item["evidence"] == (["quote.jpg"] if status == "cleared" else [])
    if reason:
        assert reason in item["next_action"]
