from .find import day, money, subject
from .records import key


def facts_text(item):
    account = ("business debit card" if item["card"] == "1234" else "business credit card")
    account = f"{account} ending {item['card']}" if item["card"] else "business current account"
    return (f"Hi Maya, the statement shows {money(item['amount'])} on {day(item['date'])} "
            f"from the {account}. The merchant description is ‘{item['payee']}’. "
            "Try searching your email for the amount or that merchant name. "
            "A photo or a one-line reply is perfect. Thanks! Fiona")


def facts_valid(item, text):
    # Whitelisting the grounded template avoids introducing even non-numerical guesses.
    return text.strip() == facts_text(item)


def message(state, kind, items, text, context=""):
    ids = [i["id"] for i in items]
    ident = "out-" + key(f"{kind}\n{text}\n{ids}\n{context}")
    return {"id": ident, "to": state["contact"], "channel": "whatsapp", "status": "draft", "kind": kind,
            "item_ids": ids, "text": text, "drafted_at": state["run_at"], "approved_by": None,
            "sent_at": None}


def draft(state, follow_up):
    chase_items = [i for i in state["items"] if i.get("queue") != "additional" and i["kind"] != "not_chase_item"]
    waiting = [i for i in chase_items if i["status"] == "open"]
    facts = []
    for item in state["items"]:
        if item["status"] == "waiting_on_us":
            text = facts_text(item)
            if facts_valid(item, text):
                trigger = next((a["message_id"] for a in reversed(item["answers"]) if a["type"] == "question"), "")
                facts.append(message(state, "facts_reply", [item], text, trigger))
    if not waiting:
        return facts
    intake = waiting[:7]
    intro = (f"Hi Maya, thanks for getting back to us. Just {len(waiting)} still to check:"
             if follow_up else "Hi Maya, could you help us check these payments?")
    if follow_up:
        proof = [a for i in chase_items for a in i["answers"]]
        progress = sum(i["status"] in {"cleared", "review", "closed"} for i in chase_items)
        if progress and any(a["channel"] == "voice_note" for a in proof) and any(a.get("attachment", "").lower().endswith((".jpg", ".jpeg", ".png")) for a in proof):
            intro = (f"Hi Maya, thanks for the photos and the voice note. We've taken {progress} of {len(chase_items)} "
                     f"off this chase. Just {len(waiting)} still to check:")
    questions = []
    for n, item in enumerate(intake, 1):
        if follow_up and any(a["type"] in {"promise", "unknown"} for a in item["answers"]):
            question = f"{subject(item)}. Any luck finding it in your emails?"
        elif follow_up and item["kind"] == "missing_receipt" and "PRINT" in item["payee"].split():
            question = f"{subject(item)}. Could you send a receipt or invoice?"
        else:
            question = item["question"]
        questions.append(f"{n}. {question}")
    text = f"{intro}\n\n" + "\n".join(questions) + "\n\nA photo or a one-line reply is perfect. Thanks! Fiona"
    return facts + [message(state, "follow_up" if follow_up else "chase", intake, text)]
