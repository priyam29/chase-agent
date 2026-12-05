import re
from datetime import datetime
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime, parseaddr
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

from .find import item_from
from .records import document, key, matches, mismatch, safe_path, source

LONDON = ZoneInfo("Europe/London")
CHAT = re.compile(r"^(?:\[(?P<ios>\d{1,2}/\d{1,2}/\d{4}, \d{1,2}:\d{2}(?::\d{2})?)\] |(?P<android>\d{1,2}/\d{1,2}/\d{4}, \d{1,2}:\d{2}(?::\d{2})?) - )(?P<sender>[^:]+): (?P<body>.*)$")
ATTACHED = re.compile(r"<attached:\s*([^>]+)>", re.I)
IMAGE_FORMATS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".pdf"}
AMOUNT = re.compile(r"£\s*([\d,]+(?:\.\d{1,2})?)")
CORRECTION = re.compile(r"^(?:actually\b|correction\b|sorry[,!]|wait[,!]|scratch that\b|i take that back\b)", re.I)


def decode_text(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252")


class EmailHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = None

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "head"}:
            self.hidden = tag
        elif tag in {"p", "div", "br", "li"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = None
        elif tag in {"p", "div", "li"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def chat_rows(path, warn=lambda *_: None):
    rows = []
    active = None
    for n, line in enumerate(decode_text(path.read_bytes()).splitlines(), 1):
        line = line.replace("\u200e", "").replace("\u202f", " ")
        m = CHAT.fullmatch(line)
        if m:
            raw_stamp = m["ios"] or m["android"]
            fmt = "%d/%m/%Y, %H:%M:%S" if raw_stamp.count(":") == 2 else "%d/%m/%Y, %H:%M"
            try:
                stamp = datetime.strptime(raw_stamp, fmt).replace(tzinfo=LONDON).isoformat()
            except ValueError:
                warn(path, f"line {n}: invalid WhatsApp timestamp {raw_stamp}")
                active = None
                continue
            if m["ios"] and active and active[:2] == [stamp, m["sender"]] and ATTACHED.search(active[2]):
                active[2] += "\n" + m["body"]
            else:
                active = [stamp, m["sender"], m["body"], n]
                rows.append(active)
        elif active:
            active[2] += "\n" + line
    return rows


def wa_message(root, path, row, transcripts, warn):
    stamp, sender, raw, n = row
    attachments, transcript = [], None
    for name in ATTACHED.findall(raw):
        asset = safe_path(path.parent, name)
        if asset:
            attachments.append(source(root, asset)["file"])
        stem = Path(name).stem
        if Path(name).suffix.lower() in {".opus", ".ogg", ".m4a"}:
            transcript = transcripts.get(stem)
            if not transcript:
                warn(path, f"line {n}: missing transcript for {name}")
        elif not asset:
            warn(path, f"line {n}: missing attachment {name}")
    body = ATTACHED.sub("", raw).strip()
    channel = "voice_note" if transcript else "whatsapp"
    ident = "wa-" + key(f"{stamp}\n{sender}\n{raw.strip()}")
    return {"id": ident, "client": "larkhall", "channel": channel,
            "source": source(root, path, line=n), "timestamp": stamp, "sender": sender,
            "recipients": [], "body": body, "subject": None, "attachments": attachments,
            "transcript_file": source(root, transcript)["file"] if transcript else None,
            "transcript": decode_text(transcript.read_bytes()).strip() if transcript else None,
            "asset_files": []}


def email_message(root, path, cache):
    mail = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    try:
        stamp = parsedate_to_datetime(str(mail["Date"]))
    except (ValueError, TypeError):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=LONDON)
    body_part = mail.get_body(preferencelist=("plain", "html"))
    body = body_part.get_content().strip() if body_part else ""
    if body_part and body_part.get_content_subtype() == "html":
        html = EmailHTML()
        html.feed(body)
        body = "".join(html.parts).strip()
    mid = str(mail["Message-ID"] or key(path.read_bytes()))
    assets = []
    for part in mail.iter_attachments():
        ext = Path(part.get_filename() or "").suffix.lower()
        content = part.get_payload(decode=True)
        if ext in IMAGE_FORMATS and content:
            folder = cache / "email_assets"
            folder.mkdir(parents=True, exist_ok=True)
            asset = folder / (key(content) + ext)
            if not asset.exists():
                asset.write_bytes(content)
            assets.append(asset.name)
    return {"id": "em-" + key(mid), "client": "larkhall", "channel": "email",
            "source": source(root, path, message_id=mid), "timestamp": stamp.isoformat(),
            "sender": str(mail["From"] or ""), "recipients": [str(mail["To"] or "")],
            "subject": str(mail["Subject"] or ""), "body": body, "attachments": [],
            "transcript_file": None, "transcript": None, "asset_files": assets}


def collect(root, cache, cutoff, contact, as_of, contact_email=None, warnings=None):
    inbound = root / "this-week/larkhall"
    def warn(path, detail):
        if warnings is not None:
            warnings.append(f"{path.relative_to(root)}: {detail}")

    transcripts = {p.stem: p for p in sorted((inbound/"transcripts").rglob("*.txt"))}
    seen, referenced, incomplete_folders = {}, set(), set()
    for path in sorted((inbound/"whatsapp").rglob("*.txt")):
        try:
            rows = chat_rows(path, warn)
        except (OSError, UnicodeError) as exc:
            warn(path, f"cannot read WhatsApp export ({exc})")
            rows = []
        if not rows:
            warn(path, "no readable WhatsApp messages")
            if path.parent != inbound/"whatsapp"/".board-uploads":
                incomplete_folders.add(path.parent)
        for row in rows:
            for name in ATTACHED.findall(row[2]):
                referenced.add((path.parent, name))
            if datetime.fromisoformat(row[0]) > cutoff and row[1].casefold() != "fiona keane":
                try:
                    msg = wa_message(root, path, row, transcripts, warn)
                except (OSError, UnicodeError) as exc:
                    warn(path, f"line {row[3]}: cannot read reply or transcript ({exc})")
                    continue
                msg["untrusted_sender"] = row[1].casefold() != contact.casefold()
                prior = seen.get(msg["id"])
                if not prior or (msg["attachments"] and not prior["attachments"]):
                    seen[msg["id"]] = msg
    for path in sorted(inbound.rglob("*.eml")):
        try:
            msg = email_message(root, path, cache)
        except (OSError, ValueError, LookupError) as exc:
            warn(path, f"cannot read email ({exc})")
            continue
        if not msg or not msg["sender"]:
            warn(path, "email needs a valid Date and From header")
        elif datetime.fromisoformat(msg["timestamp"]) > cutoff:
            msg["untrusted_sender"] = bool(contact_email and parseaddr(msg["sender"])[1].casefold() != contact_email.casefold())
            seen[msg["id"]] = msg
    for path in sorted(inbound.rglob("*")):
        if (path.is_file() and path.suffix.lower() in IMAGE_FORMATS and path.parent not in incomplete_folders
                and (path.parent, path.name) not in referenced):
            path_ref = source(root, path)
            ident = "upload-" + key(path.read_bytes())
            seen[ident] = {"id": ident, "client": "larkhall", "channel": "whatsapp", "source": path_ref,
                           "timestamp": as_of, "sender": "Unattributed upload", "recipients": [],
                           "subject": None, "body": "", "attachments": [path_ref["file"]],
                           "transcript": None, "transcript_file": None, "asset_files": []}
    return sorted(seen.values(), key=lambda m: (datetime.fromisoformat(m["timestamp"]), m["source"]["file"],
                                                m["source"].get("line", 0), m["id"]))


def transition(item, status, why, at, by="agent"):
    prior = item["status"]
    if prior != status:
        item["status"] = status
        item["history"].append({"at": at, "from": prior, "to": status, "by": by, "why": why})


def answer(msg, kind, quote):
    loc = {"file": msg["transcript_file"], "line": 1} if msg["transcript_file"] else msg["source"]
    return {"message_id": msg["id"], "channel": msg["channel"], "from": msg["sender"],
            "at": msg["timestamp"], "quote": quote, "type": kind, "source": loc}


def mentions(items, text):
    low = text.casefold()
    amounts = {float(m.replace(",", "")) for m in AMOUNT.findall(text)}
    direct = [i for i in items if i["amount"] in amounts or i["payee"].casefold() in low]
    if not direct and re.search(r"\bcash withdrawal\b|\bthree hundred(?: quid| pounds)? in cash\b", low):
        cash = [i for i in items if i["kind"] == "cash_withdrawal"]
        if len(cash) == 1:
            return cash
    if not direct:
        for item in items:
            words = set(item["payee"].casefold().split()) - {"card", "station", "london", "co", "atm", "cash"}
            text_words = set(re.findall(r"[a-z]+", low))
            if len(words & text_words) >= 2:
                direct.append(item)
        if not direct and ("petrol" in low or "fuel" in low):
            petrol = [item for item in items if "PETROL" in item["payee"]]
            if len(petrol) == 1:
                return petrol
    return direct


QUESTION_START = r"(?:what|which|when|where|who|how|can you)\b"
CONFIRMATION_END = r"\b(?:right|correct|(?:isn|wasn)['’]t it)"


def split_confirmation(items, clause, shared_mark=False):
    parts = []
    for join in reversed(list(re.finditer(r",?\s+(?:and|but)\s+", clause, re.I))):
        left, right = clause[:join.start()], clause[join.end():]
        question = is_question(right, shared_mark)
        if not re.match(QUESTION_START, right, re.I):
            if not question:
                continue
            first, second = mentions(items, left), mentions(items, right)
            if len(first) != 1 or len(second) != 1 or first[0]["id"] == second[0]["id"]:
                continue
        parts.append((right, question))
        clause, shared_mark = left, question
    parts.append((clause, is_question(clause, shared_mark)))
    return reversed(parts)


def item_claims(items, text, mentioned):
    clauses = [part for clause in re.split(r"(?<=[.!?])\s+|;\s*", text)
               for part in split_confirmation(items, clause)]
    claims, previous, corrected = {}, [], False
    for part, question in clauses:
        clause = part.strip()
        if not clause:
            continue
        targets = mentions(items, clause)
        correction = CORRECTION.match(clause)
        follow_on = re.match(r"^(?:it|that) was for\b", clause, re.I)
        if (correction or question or follow_on) and not targets and len(previous) == 1:
            targets = previous
        for item in targets:
            _, parts = claims.setdefault(item["id"], (item, []))
            if correction and parts:
                parts.clear()
                corrected = True
            parts.append((clause, question))
        previous = targets
    if len(claims) > 1 or corrected or any(len({question for _, question in parts}) > 1
                                          for _, parts in claims.values()):
        statements = []
        for item, parts in claims.values():
            questions = [part for part, question in parts if question]
            explanations = [part for part, question in parts if not question]
            if explanations:
                statements.append((item, " ".join(explanations), False))
            statements.extend((item, question, True) for question in questions)
        return statements
    return [(item, text, is_question(text)) for item in mentioned]


def is_question(text, shared_mark=False):
    if re.match(r"\s*can confirm\b", text, re.I):
        return text.rstrip().endswith("?")
    if shared_mark and re.search(
            rf"^\s*(?:{QUESTION_START}|(?:is|are|was|were|did|does|do|can|could|would|will|should)\b)"
            rf"|,\s*{CONFIRMATION_END}\s*$", text, re.I):
        return True
    return bool(re.search(rf"\b{QUESTION_START}.*\?|{CONFIRMATION_END}\s*\?\s*$", text, re.I))


def advice_item(msg, quote, run_at, type_="advice"):
    ident = "LAR-ADVICE-" + key(msg["id"])[:8]
    title = re.sub(r"^(?:fwd|re):\s*", "", msg["subject"] or "", flags=re.I)
    supplier = re.search(r"(?im)^From: .*?<[^@]+@([a-z]+)coffee\.", quote)
    if supplier and title:
        title = f"{supplier[1].title()} supply offer" if "supply" in title.lower() else f"{supplier[1].title()} — {title}"
    if not title and type_ == "advice" and quote.strip():
        title = " ".join(quote.split())
        if len(title) > 75:
            title = title[:72].rsplit(" ", 1)[0] + "…"
        title = title[0].upper() + title[1:]
    item = item_from({"counterparty": title or ("Maya’s advice request" if type_ == "advice" else "Unmatched reply"),
                      "type": "other", "amount": 0, "date": msg["timestamp"][:10], "card": None,
                      "currency": "GBP", "source": msg["source"], "description": "", "id": None}, ident, run_at)
    deadline = re.search(r"\bby (\d{1,2}\s+[A-Z][a-z]+)\b", quote)
    item.update(kind="not_chase_item", amount=None, currency=None, question="Is this for a separate advice review?",
                proposed="Move to advice; no client reply or decision is made by the agent.",
                next_action=f"Source asks for a response by {deadline[1]}." if deadline else "Review the original message.",
                answers=[answer(msg, type_, quote)], evidence=[msg["source"]["file"]])
    item["history"] = []
    transition(item, "fiona", "Not a chase item; human judgement needed.", run_at)
    return item


def same_explanation(first, second):
    def purpose(text):
        parts = re.split(r"\bwas for\b", text.casefold(), maxsplit=1)
        return set(re.findall(r"\b[\w-]+\b", parts[1])) - {"a", "an", "the", "our", "same", "it"} if len(parts) == 2 else set()
    earlier, later = purpose(first), purpose(second)
    return first.casefold() == second.casefold() or (
        bool(earlier and later) and {"not", "no", "never"} & earlier == {"not", "no", "never"} & later
        and {token for token in earlier if any(c.isdigit() for c in token)}
        == {token for token in later if any(c.isdigit() for c in token)}
        and (earlier <= later or later <= earlier))


def apply_replies(state, messages, root, cache, sent_facts=None):
    run_at = state["run_at"]
    items = state["items"]
    sent_facts = sent_facts or {}
    extras = []
    seen_media = set()
    for msg in messages:
        text = msg["transcript"] or msg["body"]
        if msg.get("untrusted_sender"):
            state.setdefault("flagged_replies", []).append({
                "sender": msg["sender"], "source": msg["source"], "text": text,
            })
            continue
        low = text.casefold()
        mentioned = mentions(items, text)
        paths = [(root, path, name) for name in msg["attachments"]
                 if (path := safe_path(root, name)) and path.suffix.lower() in IMAGE_FORMATS]
        paths += [(cache/"email_assets", path, msg["source"]["file"]) for name in msg["asset_files"]
                  if (path := safe_path(cache/"email_assets", name))]
        if paths:
            for base, path, proof in paths:
                digest = key(path.read_bytes())
                if digest in seen_media:
                    continue
                seen_media.add(digest)
                doc = document(base, path, cache)
                if not doc:
                    state.setdefault("ingestion_warnings", []).append(f"{proof}: attachment is unreadable or not documentary proof.")
                linked = [i for i in items if i["status"] in {"open", "review", "waiting_on_us"} and doc
                          and doc["is_receipt"] and matches(i, doc)]
                if len(linked) == 1:
                    item = linked[0]
                    a = answer(msg, "document", text or "Document attachment (no caption)")
                    a["attachment"] = proof
                    if base != root:
                        a["email_asset"] = path.name
                    item["answers"].append(a)
                    item["evidence"].append(proof)
                    item["filled"] = {k: doc[k] for k in ("net", "vat", "vat_rate", "description")}
                    item["flags"] = [] if doc["supplier_vat_number"] else ["Supplier VAT number not visible on receipt."]
                    item["next_action"] = None
                    item["proposed"] = None
                    item.pop("pending_facts", None)
                    transition(item, "cleared", "Receipt total, date and card or merchant match the statement.", run_at)
                else:
                    candidates = mentioned
                    if not candidates and doc and doc["is_receipt"]:
                        exact_amount_card = [i for i in items if i["status"] == "open" and i["amount"] == doc["total"]
                                             and i["card"] and i["card"] == doc.get("card")]
                        if len(exact_amount_card) == 1:
                            candidates = exact_amount_card
                    if not candidates:
                        extras.append(advice_item(msg, text or "Document attachment did not match an open item.", run_at, "unrelated"))
                    for item in candidates:
                        if item["status"] != "open":
                            continue
                        item["answers"].append(answer(msg, "document", text))
                        item["next_action"] = mismatch(item, doc)
            continue
        if re.search(r"\b(can|could|should|may)\s+i\s+(?:take|claim|accept|deduct|sign)\b|forwarded message", low):
            email_ref = re.search(r"\bemail\b", low) and msg["channel"] != "email"
            related = next((i for i in reversed(extras) if i["answers"][0]["channel"] == "email"
                            and (datetime.fromisoformat(msg["timestamp"]) -
                                 datetime.fromisoformat(i["answers"][0]["at"])).total_seconds() <= 3600), None)
            if email_ref and related:
                related["answers"].append(answer(msg, "advice", text))
            else:
                extras.append(advice_item(msg, text, run_at))
            continue
        claims = item_claims(items, text, mentioned)
        if not claims:
            if text and (msg["channel"] == "email" or re.search(r"\b(refund|tax|deadline|invoice|vat)\b", low)):
                extras.append(advice_item(msg, text, run_at, "unrelated"))
            continue
        for item, text, question in claims:
            low = text.casefold()
            status = item["status"]
            if status == "cleared":
                continue
            if re.search(r"\b(no idea|not sure|don.t know|scratch that|i take that back|will (?:dig|look|check)|i.ll (?:dig|look|check))\b", low) and not msg["transcript"]:
                kind = "promise" if re.search(r"\b(will|i.ll)\b", low) else "unknown"
                item["next_action"] = "Maya is checking her emails. Follow up." if "email" in low else "Follow up for proof."
            elif question and not msg["transcript"]:
                kind = "question"
                if status == "open":
                    item["next_action"] = "Tom to approve a facts-only reply."
                    transition(item, "waiting_on_us", "Maya asked about the statement line.", msg["timestamp"])
            else:
                kind = "answer"
                quote = text
                if msg["transcript"]:
                    quote = next((s.strip() for s in re.split(r"(?<=[.!?])\s+", text)
                                  if "float" in s.casefold()), text)
                prior = [a for a in item["answers"] if a["type"] == "answer"]
                if prior and not same_explanation(prior[-1]["quote"], quote):
                    item["proposed"] = "Multiple explanations received. Compare the exact quotes and verify with Maya."
                    item["next_action"] = "Fiona to review potentially conflicting explanations."
                    transition(item, "fiona", "More than one differing explanation was received.", run_at)
                elif status in {"open", "waiting_on_us"}:
                    item["proposed"] = ("Maya describes a cash float for the market stall, not an expense. Confirm the purpose."
                                        if item["kind"] == "cash_withdrawal" and "float" in low
                                        else "Maya provided an explanation without documentary evidence. Review her exact words.")
                    item["next_action"] = "Confirm or ask again; the claim is not proof."
                    transition(item, "review", "Explanation received without documentary evidence.", run_at)
                item["answers"].append(answer(msg, kind, quote))
                continue
            item["answers"].append(answer(msg, kind, text))
            if kind == "question" and item["status"] in {"waiting_on_us", "review", "fiona"}:
                event = sent_facts.get((item.get("transaction_id") or item["id"], msg["id"]))
                if event:
                    item.pop("pending_facts", None)
                    if item["status"] == "waiting_on_us":
                        transition(item, "open", event["note"], event["at"], event["who"])
                        item["next_action"] = "Waiting for Maya’s receipt or explanation."
                else:
                    item["pending_facts"] = msg["id"]
    items.extend({item["id"]: item for item in extras}.values())
