import re
from datetime import date
from decimal import Decimal

from .records import ROOT, InputError, bank, card_pdf, evidence_index, extract, load, matches, similarity, source
from .workbook import cross_check, workbook_rows


def money(value):
    return f"£{value:,.2f}"


def day(value):
    d = date.fromisoformat(value)
    return f"{d.day} {d:%b}"


def subject(item):
    account = f"card ending {item['card']}" if item["card"] else "business current account"
    return f"{money(item['amount'])} on {day(item['date'])} — {item['payee']} ({account})"


def known_bank(root, cache, tx, docs, folders):
    payee, d, amount = tx["counterparty"], tx["date"], abs(tx["amount"])
    for doc in docs:
        number = doc.get("number")
        if not number or not payee.endswith(number) or similarity(payee.removesuffix(number), doc["issuer"]) < .6:
            continue
        if doc["currency"] != "GBP":
            return doc["source"]["file"], "Bank payment references the foreign-currency bill (FX not reconciled)."
        if Decimal(str(amount)) == Decimal(str(doc["total"])):
            return doc["source"]["file"], "Exact supplier bill reference and amount."
    candidates = []
    if payee.startswith("ALDERWAY BUSINESS FIN"):
        candidates = [p for f in folders for p in (f/"loan").glob("*.pdf")]
    elif payee.startswith("HARBOURSIDE INS"):
        candidates = [p for f in folders for p in (f/"insurance").glob("*Renewal*.pdf")]
    elif payee.endswith(" SALARY") or payee == "HMRC PAYE NIC":
        candidates = [p for f in folders for p in (f/"payroll").glob("Payloom_Summary_*.pdf")]
    elif payee == "HMRC VAT":
        path = root / "firm/hmrc-api/vat-payments-larkhall.json"
        data = load(path, {})
        if any(p.get("amount") == amount and any(v == d for v in p.values())
               for p in data.get("payments", [])):
            return source(root, path)["file"], "HMRC VAT payment record matches amount and date."
    if candidates:
        for path in sorted(set(candidates)):
            text = extract(path, cache)
            dates = re.findall(r"\d{2}/\d{2}/\d{4}", text)
            if not any(abs((date.fromisoformat(d) - date(*map(int, (ds[6:], ds[3:5], ds[:2])))).days) <= 3
                       for ds in dates):
                continue
            if payee.endswith(" SALARY"):
                name = payee.removesuffix(" SALARY")
                text = "\n".join(s for s in text.splitlines() if name in s.upper())
            if re.search(rf"(?<!\d){re.escape(f'{amount:,.2f}')}(?!\d)", text):
                return source(root, path)["file"], "Corresponding payroll, loan or insurance record matches amount and timing."
    return None


def item_from(tx, ident, run_at):
    payee = tx["counterparty"]
    if tx["type"] == "cash":
        kind, request = "cash_withdrawal", "What was this used for?"
    elif not tx["card"] or payee.endswith(" DIRECT ONLINE"):
        kind, request = "unexplained_payment", "Do you recognise this payment?"
    else:
        kind, request = "missing_receipt", "Could you send a receipt photo?"
    item = {"id": ident, "transaction_id": tx["id"], "kind": kind, "status": "open", "date": tx["date"],
            "payee": payee, "amount": abs(tx["amount"]), "currency": tx["currency"], "card": tx["card"],
            "source": tx["source"], "source_description": tx["description"], "answers": [], "evidence": [],
            "filled": {}, "flags": [], "proposed": None, "next_action": "Ask Maya for evidence or an explanation.",
            "history": [{"at": run_at, "from": None, "to": "open", "by": "agent",
                         "why": "No matching evidence found for the statement line."}]}
    item["question"] = f"{subject(item)}. {request}"
    return item


def find(root, cache, period="26A3"):
    cfg = load(ROOT/"config/larkhall.json", {})
    obligations_path = root/"firm/hmrc-api/vat-obligations-larkhall.json"
    try:
        obligations = load(obligations_path, {})["obligations"]
        p = next(entry for entry in obligations if entry["periodKey"] == period)
        for field in ("start", "end", "due"):
            date.fromisoformat(p[field])
    except (OSError, KeyError, TypeError, StopIteration, ValueError) as exc:
        raise InputError(f"{obligations_path}: expected VAT obligations JSON with start, end and due dates for {period}") from exc
    period_line = next((n for n, line in enumerate(obligations_path.read_text().splitlines(), 1)
                        if re.search(rf'"periodKey"\s*:\s*"{period}"', line)), 1)
    prior = root / "worked-examples/larkhall"
    current = prior if period == "26A2" else root / "clients/larkhall"
    folders = [current, prior] if current != prior else [current, root/"clients/larkhall"]
    docs = evidence_index(root, cache, current, prior if current != prior else None)
    # Matching may use the latest available prior statement, but spend is in-period only.
    txs, coverage, card_months, card_ends = [], [], set(), []
    for path in sorted((current/"card").glob("*.pdf")):
        rows = list(card_pdf(root, path, cache))
        if rows:
            card_ends.append(path.stem[-10:])
            card_months.add(path.stem[-10:-3])
            txs.extend(rows)
        else:
            coverage.append(f"{source(root, path)['file']}: empty card statement")
    bank_paths = sorted((current/"bank").glob("*.csv"))
    bank_months = set()
    for path in bank_paths:
        rows = list(bank(root, path))
        if rows:
            bank_months.add(path.stem)
            txs.extend(rows)
        else:
            coverage.append(f"{source(root, path)['file']}: empty bank export")
    month = date.fromisoformat(p["start"]).replace(day=1)
    while month <= date.fromisoformat(p["end"]):
        name = month.strftime("%Y-%m")
        if name not in bank_months:
            coverage.append(f"{name}: no bank transactions imported from {source(root, current/'bank')['file']}")
        if name not in card_months:
            coverage.append(f"{name}: no card transactions imported from {source(root, current/'card')['file']}")
        month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
    txs = sorted((t for t in txs if p["start"] <= t["date"] <= p["end"]),
                 key=lambda t: (t["date"], t["id"]))
    outflows = [t for t in txs if t["amount"] < 0]
    gaps = []
    for tx in outflows:
        if tx["type"] in {"transfer", "fee"}:
            continue
        test = {"payee": tx["counterparty"], "date": tx["date"], "amount": -tx["amount"], "card": tx["card"], "currency": "GBP"}
        explained = known_bank(root, cache, tx, docs, folders) if not tx["card"] else None
        match = next((doc for doc in docs if matches(test, doc)), None) if not explained else None
        if match or explained:
            tx["documents"] = [match["source"]["file"] if match else explained[0]]
            continue
        gaps.append(tx)
    cash = [t for t in gaps if t["type"] == "cash"]
    unknown_debits = [t for t in gaps if t["card"] == "1234" and t["counterparty"].endswith(" DIRECT ONLINE")]
    card_candidates = {}
    for tx in sorted((t for t in gaps if t["card"]), key=lambda t: t["amount"]):
        card_candidates.setdefault(tx["counterparty"], tx)
    first = {t["id"] for t in [*cash, *unknown_debits]}
    ranked = [*cash, *unknown_debits, *(t for t in card_candidates.values() if t["id"] not in first)]
    ranked_ids = {t["id"] for t in ranked}
    ranked += [t for t in gaps if t["id"] not in ranked_ids]
    chase_ids = {t["id"] for t in ranked[:7]}
    cash = [t for t in cash if t["id"] in chase_ids]
    bank_gaps = [t for t in gaps if t["id"] in chase_ids and t["type"] != "cash" and t["card"] != "5678"]
    credit = [t for t in gaps if t["id"] in chase_ids and t["card"] == "5678"]
    items = [item_from(t, f"LAR-{period}-{i:02}", cfg["demo_run_at"])
             for i, t in enumerate(cash + bank_gaps, 1)]
    items += [item_from(t, f"LAR-{period}-{len(items)+1:02}{chr(97+i)}", cfg["demo_run_at"])
              for i, t in enumerate(credit)]
    for tx in gaps:
        if tx["id"] not in chase_ids:
            item = item_from(tx, f"LAR-{period}-extra-{tx['id'].removeprefix('lar-')}", cfg["demo_run_at"])
            item.update(queue="additional", next_action="No matching evidence. Review separately from this chase batch.")
            items.append(item)
    statement_end = max(card_ends, default=None)
    workbook = cross_check(root, current, cache)
    for item in items:
        item["workbook_rows"] = workbook_rows(item, workbook)
    return {"client": "larkhall", "client_name": cfg["client_name"], "contact": cfg["contact"],
            "period": {"start": p["start"], "end": p["end"], "vat_period": period, "due": p["due"]},
            "chase_sent_at": cfg["chase_sent_at"], "run_at": cfg["demo_run_at"],
            "items": items, "period_source": source(root, obligations_path, line=period_line),
            "coverage_warnings": coverage, "workbook_check": workbook,
            "card_through": statement_end,
            "statement_gap": statement_end is None or statement_end < p["end"]}, txs, docs
