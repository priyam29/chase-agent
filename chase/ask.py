from . import pawa
from .find import day, money, subject
from .records import key


def facts_text(item):
    return "Hi Maya,\n" + facts_line(item) + "\nFiona"


def facts_line(item):
    account = ("business debit card" if item["card"] == "1234" else "business credit card")
    account = f"{account} ending {item['card']}" if item["card"] else "business current account"
    return f"{money(item['amount'])} on {day(item['date'])} — {item['payee']} ({account})."


def facts_valid(item, text):
    items = item if isinstance(item, list) else [item]
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and lines[0] in {"Hi Maya,", "Hello Maya,", "Hi Maya, here are the statement details:"}:
        lines.pop(0)
    if lines and lines[-1] in {"Fiona", "Thanks, Fiona", "Thanks! Fiona"}:
        lines.pop()
    numbered = [line.removeprefix(f"{n}. ") for n, line in enumerate(lines, 1)]
    return sorted(numbered) == sorted(facts_line(i) for i in items)


def combined_facts(items):
    if len(items) == 1:
        return facts_text(items[0])
    lines = "\n".join(f"{n}. {facts_line(i)}" for n, i in enumerate(items, 1))
    return f"Hi Maya, here are the statement details:\n{lines}\nFiona"


def pending_question(item):
    if item.get("pending_facts"):
        return item["pending_facts"]
    if item["status"] == "waiting_on_us":
        return next((a["message_id"] for a in reversed(item["answers"]) if a["type"] == "question"), None)


def message(state, kind, items, text, context=""):
    ids = [i["id"] for i in items]
    ident = "out-" + key(f"{kind}\n{text}\n{ids}\n{context}")
    return {"id": ident, "to": state["contact"], "channel": "whatsapp", "status": "draft", "kind": kind,
            "item_ids": ids, "transaction_ids": [i["transaction_id"] for i in items],
            "sources": [{"item_id": i["id"], **i["source"]} for i in items],
            "text": text, "drafted_at": state["run_at"], "approved_by": None,
            "sent_at": None}


def reminder(state, items, at):
    lines = "\n".join(f"{n}. {i['question']}" for n, i in enumerate(items, 1))
    text = f"Hi Maya, could you check {'these payments' if len(items) > 1 else 'this payment'}?\n{lines}\nThanks, Fiona"
    return {**message(state, "reminder", items, text, at), "drafted_at": at}


def draft(state, follow_up):
    chase_items = [i for i in state["items"] if i.get("queue") != "additional" and i["kind"] != "not_chase_item"]
    waiting = [i for i in chase_items if i["status"] == "open"]
    facts = [i for i in state["items"] if pending_question(i)]
    if facts:
        triggers = [pending_question(i) for i in facts]
        return [message(state, "facts_reply", facts, combined_facts(facts), "|".join(triggers))]
    if not waiting:
        return []
    intake = waiting[:7]
    intro = (f"Hi Maya, just {len(waiting)} left to check:"
             if follow_up else "Hi Maya, could you help us check these payments?")
    if follow_up:
        proof = [a for i in chase_items for a in i["answers"]]
        matched = sum(i["status"] == "cleared" or (i["status"] == "closed" and i["history"][-1]["from"] == "cleared")
                      for i in chase_items)
        if matched and any(a["channel"] == "voice_note" for a in proof) and any(a.get("attachment", "").lower().endswith((".jpg", ".jpeg", ".png")) for a in proof):
            intro = (f"Hi Maya, thanks for the photos and the voice note. We matched {matched} "
                     f"{'receipt' if matched == 1 else 'receipts'}. No reply needed for "
                     f"{len(chase_items) - len(waiting)} of {len(chase_items)} right now. Could you check these {len(waiting)}?")
    questions, slots = [], []
    for n, item in enumerate(intake, 1):
        if item.get("reask"):
            question = item["question"]
        elif follow_up and any(a["type"] in {"promise", "unknown"} for a in item["answers"]):
            question = f"{subject(item)}. Any luck in your emails?"
        elif follow_up and item["kind"] == "missing_receipt" and "PRINT" in item["payee"].split():
            question = f"{subject(item)}. Receipt or invoice?"
        elif follow_up and item["kind"] == "missing_receipt":
            question = f"{subject(item)}. Receipt photo?"
        else:
            question = item["question"]
        questions.append(f"{n}. {question}")
        if pawa.enabled() and (slot := pawa.exception_slot(item, question, subject(item), n)):
            slots.append(slot)
    text = f"{intro}\n\n" + "\n".join(questions) + "\n\nA photo or a one-line reply is perfect. Thanks! Fiona"
    msg = message(state, "follow_up" if follow_up else "chase", intake, text)
    if slots:
        msg["ai_review"] = {"slots": slots, "request": pawa.request(slots)}
    return [msg]
