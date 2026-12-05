import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from pathlib import Path
from threading import get_native_id
from xml.etree import ElementTree as XML

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "data/demo"
MONEY = r"[\d,]+\.\d{2}"
DMY = r"\d{2}/\d{2}/\d{4}"

class InputError(ValueError):
    pass


def bank_text(path):
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252")
    if "\0" in text:
        raise ValueError("unexpected NUL; expected UTF-8, Windows-1252, or UTF-16 with BOM")
    return text


def key(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()[:20]


def iso(value):
    return datetime.strptime(value, "%d/%m/%Y").date().isoformat()


def gbp(value):
    return float(Decimal(str(value).replace(",", "")))


def merchant(value):
    words = re.findall(r"[a-z0-9]+", value.lower())
    return " ".join(w for w in words if w not in {"ltd", "limited", "co", "the"})


def similarity(a, b):
    a, b = merchant(a), merchant(b)
    return SequenceMatcher(None, a, b).ratio() if a and b else 0


def source(root, path, **position):
    return {"file": path.relative_to(root).as_posix(), **position}


def safe_path(root, name):
    root = root.resolve()
    path = (root / name).resolve()
    return path if path.is_relative_to(root) and path.is_file() else None


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{get_native_id()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def load(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def extract(path, cache):
    ext = path.suffix.lower()
    if ext not in {".pdf", ".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}:
        return ""
    cache_path = cache / f"{key(path.read_bytes())}-{ext[1:]}-v1.json"
    if cache_path.is_file():
        return load(cache_path, "")
    if ext == ".pdf":
        tool, args = "pdftotext", ["-layout", str(path), "-"]
    else:
        tool, args = "tesseract", [str(path), "stdout", "--psm", "6"]
    if not shutil.which(tool):
        raise RuntimeError(f"{tool} is required. See README for installation.")
    env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    result = subprocess.run([tool, *args], capture_output=True, env=env, timeout=45)
    if result.returncode:
        return ""
    result = result.stdout.decode("utf-8", "replace")
    dump(cache_path, result)
    return result


def transaction(ident, d, desc, amount, loc, kind, card=None):
    return {"id": ident, "client": "larkhall", "date": d, "description": desc,
            "counterparty": re.sub(r"^CARD \d{4} ", "", desc), "amount": amount,
            "currency": "GBP", "amount_gbp": amount, "type": kind, "status": "Booked",
            "documents": [], "source": loc, "card": card}


def bank(root, path):
    kinds = {"DD": "purchase", "SO": "rent", "FPO": "purchase", "PAY": "purchase",
             "DEB": "card_payment", "CPT": "cash", "CHG": "fee", "TFR": "transfer"}
    fields = {"Transaction Date", "Transaction Description", "Transaction Type", "Credit Amount", "Debit Amount"}
    row = 1
    try:
        entries = csv.DictReader(bank_text(path).splitlines(keepends=True), strict=True)
        if entries.fieldnames is None:
            return
        if missing := fields.difference(entries.fieldnames):
            raise ValueError(f"missing CSV fields: {', '.join(sorted(missing))}")
        seen = set()
        last_by_account = {}
        while True:
            row = entries.line_num + 1
            entry = next(entries, None)
            if entry is None:
                break
            if None in entry or any(v is None for v in entry.values()):
                raise ValueError("wrong number of CSV fields")
            d = iso(entry["Transaction Date"])
            desc = entry["Transaction Description"].strip()
            code = entry["Transaction Type"]
            card = re.match(r"CARD (\d{4}) ", desc)
            credit = Decimal((entry["Credit Amount"] or "0").replace(",", ""))
            debit = Decimal((entry["Debit Amount"] or "0").replace(",", ""))
            delta = credit - debit
            if not delta.is_finite():
                raise ValueError("Credit Amount and Debit Amount must be finite")
            signature = tuple(entry.items())
            account = (entry.get("Sort Code"), entry.get("Account Number"))
            last_signature, last_balance = last_by_account.get(account, (None, None))
            balance = Decimal(entry["Balance"].replace(",", "")) if entry.get("Balance") else None
            if signature in seen:
                if balance is not None and last_balance is not None:
                    if last_balance + delta != balance:
                        continue
                elif signature == last_signature:
                    continue
            seen.add(signature)
            last_by_account[account] = (signature, balance)
            amount = float(delta)
            kind = kinds.get(code, "other")
            if desc == "THAMESIDE CARD SERVICES":
                kind = "transfer"
            yield transaction(f"lar-bank-{d[:7].replace('-', '')}-{row:04}", d, desc, amount,
                              source(root, path, row=row), kind, card[1] if card else None)
    except (OSError, ValueError, csv.Error, InvalidOperation) as exc:
        raise InputError(f"{path}, row {row}: expected a bank CSV with valid transaction dates and amounts ({exc})") from exc


def card_pdf(root, path, cache):
    content = extract(path, cache)
    if not path.stat().st_size:
        return
    suffix = re.search(r"Card Ending\s+(\d{4})", content)
    if not suffix:
        raise InputError(f"{path}: expected a readable card statement PDF with a Card Ending field")
    for page, block in enumerate(content.split("\f"), 1):
        for line, raw in enumerate(block.splitlines(), 1):
            match = re.fullmatch(rf"\s*({DMY})\s{{2,}}(.+?)\s{{2,}}(-?)£({MONEY})\s*", raw)
            if match:
                d, desc, credit, money = match.groups()
                ident = f"lar-card-{path.stem[-10:]}-{page}-{line}"
                try:
                    parsed_date, amount = iso(d), gbp(money) * (1 if credit else -1)
                except (ValueError, InvalidOperation) as exc:
                    raise InputError(f"{path}, page {page}, line {line}: invalid card date or amount") from exc
                yield transaction(ident, parsed_date, desc, amount,
                                  source(root, path, page=page, line=line),
                                  "transfer" if credit else "card_payment", suffix[1])


def field_money(lines, label, with_currency=False):
    for line in reversed(lines):
        m = re.search(rf"(?:^|\s{{2,}})(?:{label})\s*(?:[:=]\s*)?([£$€])\s*({MONEY})\s*$", line, re.I)
        if m:
            return (gbp(m[2]), {"£": "GBP", "$": "USD", "€": "EUR"}[m[1]]) if with_currency else gbp(m[2])
    return None


def document(root, path, cache):
    loc = source(root, path, pages=1)
    ident = "doc-" + key(loc["file"])
    if path.suffix.lower() == ".xml":
        try:
            tree = XML.parse(path)
            total = tree.findtext(".//{*}PayableAmount")
            return {"id": ident, "client": "larkhall", "source": loc, "doc_type": "e_invoice",
                    "issuer": tree.findtext(".//{*}AccountingSupplierParty//{*}RegistrationName") or "",
                    "number": tree.findtext("./{*}ID"), "date": tree.findtext("./{*}IssueDate"),
                    "currency": tree.findtext("./{*}DocumentCurrencyCode"), "total": gbp(total)}
        except (XML.ParseError, TypeError, ValueError):
            return None
    content = extract(path, cache)
    lines = [s.strip() for s in content.splitlines() if s.strip()]
    if not lines:
        return None
    if (any(re.search(r"(?:^|\s{2,})(?:(?:invoice\s+)?(?:estimate|quote|quotation)(?=\s*(?:$|[:#]|\d|(?:no\.?|number|reference)\b))|pro[\s-]?forma\b)", line, re.I)
            for line in lines if not re.match(r"^invoice\s+quot(?:e|ation)\s+reference\s*:", line, re.I))
            or re.search(r"\bnot\s+(?:an?\s+)?(?:invoice|receipt)\b|\bno\s+payment\s+(?:received|taken)\b", content, re.I)):
        return None
    is_image = path.suffix.lower() != ".pdf"
    issuer = re.split(r"\s{2,}", lines[0])[0]
    d = re.search(rf"\b(?:[dp]ate)\s*:?\s*({DMY}|\d{{1,2}}\s+[A-Za-z]+\s+\d{{4}}|"
                  r"\d{4}-\d{2}-\d{2})", content, re.I)
    charge = re.search(r"\bcard\s+ending\s+(\d{4})", content, re.I)
    total = field_money(lines, r"total\s+(?:paid|payable|due|incl\.?(?:uding)?\s+VAT)|paid|total|amount\s+(?:paid|due)", True)
    if not d or total is None or not issuer:
        return None
    desc = next((re.sub(rf"\s*£\s*{MONEY}.*$", "", row).strip() for row in lines
                 if re.search(rf"£\s*{MONEY}", row)
                 and not re.match(r"^(total|net|vat|subtotal|paid|amount)\b", row, re.I)), "")
    if is_image:
        desc = re.sub(r"\s+&\s+", " and ", desc).capitalize()
    vat_rate = re.search(r"\bVAT\s*\(\s*(\d+(?:\.\d+)?%)\s*\)", content, re.I)
    vat_reg = re.search(r"\b(?:VAT\s*(?:no\.?|number|reg(?:istration)?)\s*[:#]?\s*)(GB\s*\d[\d ]{8,14})", content, re.I)
    invoice = re.search(r"\bNumber\s{2,}([A-Z0-9-]+)", content)
    receipt = is_image and bool(re.search(r"\b(?:TOTAL|AMOUNT)\s+PAID\b|\bVAT\s+RECEIPT\b", content, re.I))
    receipt = receipt or bool(re.search(r"\bRECEIPT\b|(?:^|\s{2,})INVOICE\b", lines[0], re.I))
    doc_date = next((parsed for fmt in ("%d/%m/%Y", "%d %b %Y", "%d %B %Y", "%Y-%m-%d")
                     if (parsed := date_in_format(" ".join(d[1].split()), fmt))), None)
    if not doc_date:
        return None
    return {"id": ident, "client": "larkhall", "source": loc,
            "doc_type": "receipt" if receipt else "purchase_bill",
            "issuer": issuer, "number": invoice[1] if invoice else None,
            "date": doc_date, "currency": total[1], "total": total[0],
            "card": charge[1] if charge else None, "net": field_money(lines, r"net|subtotal(?: \(ex VAT\))?"),
            "vat": field_money(lines, r"VAT(?:\s*\([^)]*\))?"), "vat_rate": vat_rate[1] if vat_rate else None,
            "description": desc or None, "supplier_vat_number": vat_reg[1].strip() if vat_reg else None,
            "is_receipt": receipt}


def date_in_format(text, fmt):
    try:
        return datetime.strptime(text, fmt).date().isoformat()
    except ValueError:
        return None


def mismatch(item, doc):
    if not doc or not doc["is_receipt"]:
        return "Attachment is not readable proof of payment. Ask for a receipt or invoice."
    if item["currency"] != doc["currency"]:
        return f"Receipt currency {doc['currency']} does not match statement currency {item['currency']}."
    if Decimal(str(item["amount"])) != Decimal(str(doc["total"])):
        return f"Receipt amount {doc['total']:,.2f} does not match statement amount {item['amount']:,.2f}."
    if abs((date.fromisoformat(item["date"]) - date.fromisoformat(doc["date"])).days) > 3:
        return f"Receipt date {doc['date']} is outside the three-day window for statement date {item['date']}."
    return "No unambiguous receipt match on merchant or card."


def matches(item, doc):
    gap = abs((date.fromisoformat(item["date"]) - date.fromisoformat(doc["date"])).days)
    return (gap <= 3 and Decimal(str(item["amount"])) == Decimal(str(doc["total"]))
            and item["currency"] == doc["currency"]
            and ((item.get("card") and item["card"] == doc.get("card"))
                 or similarity(item["payee"], doc["issuer"]) >= .6))


def evidence_index(root, cache, base, previous=None):
    paths = []
    for folder in (base, previous):
        if folder:
            for sub in ("receipts", "bills"):
                paths.extend(sorted(p for p in (folder/sub).rglob("*") if p.is_file()))
    with ThreadPoolExecutor(max_workers=6) as pool:
        return [d for d in pool.map(lambda p: document(root, p, cache), paths) if d]
