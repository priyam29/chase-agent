from io import BytesIO
from zipfile import ZipFile

from openpyxl import Workbook

from chase.workbook import cross_check, workbook_rows


def test_malformed_costs_sheet_warns_instead_of_raising(tmp_path):
    books = tmp_path/"spreadsheet"
    books.mkdir()
    book = Workbook()
    book.active.title = "Costs"
    original = BytesIO()
    book.save(original)
    with ZipFile(original) as source, ZipFile(books/"costs.xlsx", "w") as malformed:
        for name in source.namelist():
            data = b"<worksheet><sheetData></worksheet>" if name == "xl/worksheets/sheet1.xml" else source.read(name)
            malformed.writestr(name, data)

    report = cross_check(tmp_path, tmp_path, tmp_path/"cache")

    assert report["rows"] == []
    assert len(report["warnings"]) == 1
    assert "spreadsheet/costs.xlsx" in report["warnings"][0]
    assert "unavailable" in report["warnings"][0].lower()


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

    (books/"unreadable.xlsx").write_bytes(b"not a workbook")
    partial = cross_check(tmp_path, tmp_path, tmp_path/"cache")
    assert partial["rows"] == report["rows"]
    assert partial["unlisted_receipts"] == []
    assert partial["unverified_receipts"] == report["unlisted_receipts"]


def test_reference_cross_check_finds_nested_receipt(tmp_path, monkeypatch):
    books = tmp_path/"spreadsheet"
    books.mkdir()
    book = Workbook()
    sheet = book.active
    sheet.title = "Costs"
    for _ in range(3):
        sheet.append([""])
    sheet.append(["Date", "Supplier", "Ref / Inv", "Amount (GBP)"])
    sheet.append(["2026-10-03", "London Direct Online", "CD-0118", 84])
    book.save(books/"costs.xlsx")
    receipts = tmp_path/"receipts"/"october"
    receipts.mkdir(parents=True)
    (receipts/"receipt.pdf").touch()
    monkeypatch.setattr("chase.workbook.extract", lambda *_: "Receipt Ref: CD-0118")

    report = cross_check(tmp_path, tmp_path, tmp_path/"cache")

    row, = report["rows"]
    assert row["reference_status"] == "PDF reference candidate"
    assert row["receipts"] == [{"file": "receipts/october/receipt.pdf", "page": 1}]


def test_text_costs_amounts_match_statement_items(tmp_path):
    books = tmp_path/"spreadsheet"
    books.mkdir()
    book = Workbook()
    sheet = book.active
    sheet.title = "Costs"
    for _ in range(3):
        sheet.append([""])
    sheet.append(["Date", "Supplier", "Ref / Inv", "Amount (GBP)"])
    sheet.append(["2026-10-03", "London Direct Online", "CD-0118", "£84.00"])
    sheet.append(["2026-10-03", "London Direct Online", "CD-0119", "1,092.00"])
    book.save(books/"costs.xlsx")

    report = cross_check(tmp_path, tmp_path, tmp_path/"cache")

    for row, amount in zip(report["rows"], (84, 1092), strict=True):
        item = {"date": "2026-10-03", "payee": "London Direct Online", "amount": amount}
        assert workbook_rows(item, report) == [row]


def test_costs_decimal_comma_is_not_a_thousands_separator(tmp_path):
    books = tmp_path/"spreadsheet"
    books.mkdir()
    book = Workbook()
    sheet = book.active
    sheet.title = "Costs"
    for _ in range(3):
        sheet.append([""])
    sheet.append(["Date", "Supplier", "Ref / Inv", "Amount (GBP)"])
    for value in ("£84,00", "1,092", "1,092.00", "1,092,000"):
        sheet.append(["2026-10-03", "London Direct Online", "CD-0118", value])
    book.save(books/"costs.xlsx")

    report = cross_check(tmp_path, tmp_path, tmp_path/"cache")

    assert [row["amount"] for row in report["rows"]] == [84, 1092, 1092, 1092000]
