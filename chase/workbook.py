"""Receipt-reference cross-check adapted from Priyam/Pawa's Step 1 notebook."""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .records import extract, similarity, source


RECEIPT_REF = re.compile(r"^[ \t]*Receipt Ref:[ \t]*(\S+)", re.I | re.M)
COLUMNS = ("Date", "Supplier", "Ref / Inv", "Amount (GBP)")


def workbook_date(value):
    if isinstance(value, date):
        return value.isoformat()[:10]
    for fmt in ("%d/%m/%Y", "%d-%b-%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def read_rows(root, path):
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        entries = book["Costs"].values
        for _ in range(3):
            next(entries, ())
        header = next(entries, ())
        columns = [header.index(label) for label in COLUMNS]
        for row, cells in enumerate(entries, 5):
            d, supplier, ref, raw_amount = (cells[num] for num in columns)
            if not (d or supplier or ref):
                continue
            try:
                value = str(raw_amount).strip().removeprefix("£").strip()
                separator = "." if re.fullmatch(r"[+-]?\d+,\d{2}", value) else ""
                amount = Decimal(value.replace(",", separator))
                amount = float(amount) if amount.is_finite() else None
            except InvalidOperation:
                amount = None
            yield {"date": workbook_date(d), "supplier": str(supplier or "").strip(),
                   "ref": str(ref or "").strip().upper(), "amount": amount,
                   "source": source(root, path, sheet="Costs", row=row)}
    finally:
        book.close()


def cross_check(root, folder, cache):
    report = {"rows": [], "unlisted_receipts": [], "unverified_receipts": [], "warnings": []}
    books = sorted((folder/"spreadsheet").glob("*.xlsx"))
    if not books:
        report["warnings"].append(f"No Costs workbook in {source(root, folder/'spreadsheet')['file']}.")
        return report
    costs_complete = True
    for path in books:
        try:
            report["rows"].extend(list(read_rows(root, path)))
        except (OSError, ValueError, KeyError, BadZipFile, InvalidFileException, ParseError) as exc:
            costs_complete = False
            report["warnings"].append(f"{source(root, path)['file']}: Costs cross-check unavailable ({exc}).")
    receipts = {}
    for path in sorted(p for p in (folder/"receipts").rglob("*") if p.is_file() and p.suffix.lower() == ".pdf"):
        try:
            pages = extract(path, cache).split("\f")
        except OSError:
            pages = [""]
        if not any(p.strip() for p in pages):
            report["warnings"].append(f"{source(root, path)['file']}: no readable receipt text.")
        for page, body in enumerate(pages, 1):
            for ref in dict.fromkeys(m[1].upper() for m in RECEIPT_REF.finditer(body)):
                receipts.setdefault(ref, []).append(source(root, path, page=page))
    for row in report["rows"]:
        candidates = receipts.get(row["ref"], [])
        status = ("multiple PDF candidates" if len(candidates) > 1 else "PDF reference candidate"
                  if candidates else "no PDF reference match" if row["ref"] else "no workbook reference")
        row.update(reference_status=status, receipts=candidates)
    seen = {row["ref"] for row in report["rows"]}
    bucket = "unlisted_receipts" if costs_complete else "unverified_receipts"
    report[bucket] = [{"ref": ref, "receipts": locators} for ref, locators in receipts.items() if ref not in seen]
    return report


def workbook_rows(item, report):
    return [row for row in report["rows"]
            if row["date"] == item["date"] and row["amount"] == item["amount"]
            and similarity(row["supplier"], item["payee"]) >= .72]
