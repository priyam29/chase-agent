from openpyxl import Workbook

from chase.workbook import cross_check, workbook_rows


def test_reference_cross_check_preserves_sheet_row_and_pdf_page(tmp_path, monkeypatch):
    books = tmp_path/"spreadsheet"
    receipts = tmp_path/"receipts"
    books.mkdir()
    receipts.mkdir()
    book = Workbook()
    sheet = book.active
    sheet.title = "Costs"
    sheet.append(["Larkhall accounts"])
    sheet.append([""])
    sheet.append([""])
    sheet.append(["Date", "Supplier", "Ref / Inv", "Amount (GBP)"])
    sheet.append(["03-Oct-26", "London Direct Online", "cd-0118 ", 84])
    sheet.append(["2026-10-04", "Another supplier", "CD-0119", 90])
    book.save(books/"costs.xlsx")
    (receipts/"receipt.pdf").touch()
    monkeypatch.setattr("chase.workbook.extract",
                        lambda *_: "\f\nReceipt Ref: CD-0118\nReceipt Ref: CD-0120\f")

    report = cross_check(tmp_path, tmp_path, tmp_path/"cache")
    found, missing = report["rows"]
    assert found["source"] == {"file": "spreadsheet/costs.xlsx", "sheet": "Costs", "row": 5}
    assert found["reference_status"] == "PDF reference candidate"
    assert found["receipts"] == [{"file": "receipts/receipt.pdf", "page": 2}]
    assert missing["reference_status"] == "no PDF reference match"
    assert report["unlisted_receipts"] == [{"ref": "CD-0120", "receipts": found["receipts"]}]
    item = {"date": "2026-10-03", "payee": "LONDON DIRECT ONLINE", "amount": 84, "status": "open"}
    assert workbook_rows(item, report) == [found]
    assert item["status"] == "open"
