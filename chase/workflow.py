import csv
import fcntl
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .ask import draft, facts_valid, reminder
from .find import find, subject
from .read import apply_replies, collect, same_explanation, transition
from .records import DEMO, ROOT, dump, key, load
from .send import selected_sender


def settings():
    return tuple(Path(os.environ.get(key, default)).expanduser().resolve() for key, default in (
        ("PACK_ROOT", DEMO), ("CHASE_OUT", ROOT/"data/out"), ("CHASE_CACHE", ROOT/"data/cache")))


def now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def lock(out):
    out.mkdir(parents=True, exist_ok=True)
    with (out/".lock").open("a") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def events(out):
    path = out / "decisions.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def append(out, event):
    with (out/"decisions.jsonl").open("a", encoding="utf-8") as file:
        file.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")


def audit_item(out, item, change):
    append(out, {"at": change["at"], "who": change["by"], "item_id": item["id"],
                 "action": "transition", "from_status": change["from"], "to_status": change["to"],
                 "note": change["why"]})


def item_key(item):
    return item["transaction_id"] or item["id"]


def summarize(state, outbox):
    statuses = [i["status"] for i in state["items"]]
    waiting = sum(i["status"] == "open" and i.get("queue") != "additional" for i in state["items"])
    return (statuses.count("review") + statuses.count("fiona"), statuses.count("cleared"),
            waiting, sum(m["status"] == "draft" for m in outbox))


def write_outputs(out, state, outbox):
    dump(out/"open_items.json", state)
    dump(out/"outbox.json", outbox)
    dump(out/"advice_handoff.json", [i for i in state["items"] if i.get("advice_handoff")])
    n, c, w, m = summarize(state, outbox)
    (out/"digest.md").write_text(
        f"# Keane & Keith · morning digest\n\nLarkhall: {n} decisions, {m} messages to approve, "
        f"{c} cleared overnight, {w} waiting on Maya.\n\n[Open the board](http://localhost:8501)\n",
        encoding="utf-8")
    with (out/"queries_w5.csv").open("w", newline="", encoding="utf-8") as file:
        sink = csv.writer(file)
        sink.writerow(["#", "Raised", "Item", "Asked How", "Answered", "Resolution / Journal"])
        for item in state["items"]:
            resolution = (item["history"][-1]["why"] if item["status"] == "closed"
                          else item["next_action"] if item.get("reask")
                          else item["proposed"] or item["status"])
            sink.writerow([item["id"], state["chase_sent_at"][:10], item["question"], "WhatsApp draft",
                           "; ".join(a["at"] for a in item["answers"]), resolution])


def apply_reask(item):
    item.update(reask=True, proposed=None, question=f"{subject(item)}. Could you send a receipt or other proof?")


def accepted_evidence(item):
    return item["status"] == "closed" and item["history"][-1]["from"] == "cleared"


def replay(state, trail):
    by = {item_key(item): item for item in state["items"]}
    for event in trail:
        if event["action"] not in {"approve", "ask_again", "move_to_advice", "undo_accept_evidence"}:
            continue
        item = by.get(event.get("item_key"))
        if not item:
            continue
        if event["from_status"] != item["status"]:
            # Don't let an old approval suppress genuinely new evidence.
            continue
        reviewed = event.get("reviewed_explanations")
        if reviewed is not None and any(not any(same_explanation(old, a["quote"]) for old in reviewed)
                                        for a in item["answers"] if a["type"] == "answer"):
            continue
        transition(item, event["to_status"], event["note"], event["at"], event["who"])
        if event["action"] == "move_to_advice":
            item["advice_handoff"] = True
        elif event["action"] == "ask_again":
            apply_reask(item)
        item["next_action"] = event.get("next_action")


def run(root, out, cache, step="run", period="26A3", include_replies=True):
    with lock(out):
        state, txs, docs = find(root, cache, period)
        trail = events(out)
        previous = load(out/"outbox.json", [])
        messages = []
        if step in {"run", "read"} and include_replies:
            config = load(ROOT/"config/larkhall.json", {})
            messages = collect(root, cache, datetime.fromisoformat(state["chase_sent_at"]), config["contact_name"],
                               state["run_at"], config["contact_email"], state.setdefault("ingestion_warnings", []))
            sent_facts = {(e["item_key"], e["message_id"]): e for e in trail if e["action"] == "facts_sent"}
            apply_replies(state, messages, root, cache, sent_facts)
        agent_logged = {(e["item_id"], e["at"], e["from_status"], e["to_status"], e["note"])
                        for e in trail if e["who"] == "agent"}
        for item in state["items"]:
            for change in item["history"]:
                signature = (item["id"], change["at"], change["from"], change["to"], change["why"])
                if change["by"] == "agent" and signature not in agent_logged:
                    audit_item(out, item, change)
        replay(state, trail)
        outbox = refresh_drafts(state, previous, bool(messages), propose=step != "find")
        for name, schema, content in (("transactions", "transaction", txs), ("documents", "document", docs),
                                      ("messages", "message", messages)):
            fields = load(ROOT/f"data/demo/schema/{schema}.schema.json", {})["properties"]
            dump(out/f"{name}.json", [{k: v for k, v in record.items() if k in fields} for record in content])
        write_outputs(out, state, outbox)
        return state, outbox


def refresh_drafts(state, outbox, follow_up, propose=True, *, retry_reminder=None):
    inactive = {"draft", "suspended"}
    history = {m["id"]: m for m in outbox if m["status"] not in inactive}
    pending = draft(state, follow_up) if propose else []
    facts_first = any(m["kind"] == "facts_reply" and m["status"] in {"draft", "delivery_uncertain"}
                      for m in [*history.values(), *pending])
    suspended = [{**m, "status": "suspended"} for m in outbox
                 if m["status"] in inactive and m["kind"] != "facts_reply"
                 and (m.get("edited_at") or m["kind"] == "reminder")] if facts_first else []
    queued = retry_reminder or next((m for m in outbox if m["status"] in inactive and m["kind"] == "reminder"), None)
    if propose and queued:
        eligible = {"open", "waiting_on_us"} if facts_first else {"open"}
        items = [i for i in state["items"] if message_covers(i, queued) and i["status"] in eligible]
        if items:
            replacement = reminder(state, items, queued["resolved_at"] if retry_reminder else queued["drafted_at"])
            if facts_first and retry_reminder:
                suspended.append({**replacement, "status": "suspended"})
            elif not facts_first:
                pending = [replacement]
        elif retry_reminder and not facts_first:
            pending = []
    if any(m["status"] == "delivery_uncertain" for m in history.values()):
        pending = []
    if len(pending) == 1 and pending[0]["kind"] == "follow_up":
        saved = next((m for m in outbox if m["status"] in inactive and m["kind"] == "chase"
                      and m.get("edited_at") and m["transaction_ids"] == pending[0]["transaction_ids"]), None)
        if saved and not any(a["type"] != "question" for i in state["items"] if message_covers(i, saved)
                             for a in i["answers"]):
            pending = draft(state, False)
    for m in pending:
        while (prior := history.get(m["id"])) and prior["status"] == "failed":
            m["id"] = "out-" + key(m["id"] + prior["resolved_at"])
        previous = next((p for p in outbox if p["id"] == m["id"] and p["status"] in inactive
                         and p["transaction_ids"] == m["transaction_ids"]), None)
        if previous and previous.get("edited_at"):
            m.update({k: previous[k] for k in ("text", "original_text", "edited_at", "edited_by")})
    return [*history.values(), *suspended, *(m for m in pending if m["id"] not in history)]


def nudge(out, item_ids, *, reviewer):
    with lock(out):
        state = load(out/"open_items.json", {})
        outbox = load(out/"outbox.json", [])
        waiting = {i["id"]: i for i in state["items"] if i["status"] == "open" and i.get("queue") != "additional"}
        if not item_ids or not set(item_ids) <= waiting.keys():
            raise ValueError("Choose a current item waiting on Maya.")
        if any(m["status"] == "delivery_uncertain" for m in outbox):
            raise ValueError("Check the uncertain delivery before drafting a reminder.")
        pending = next((m for m in outbox if m["status"] == "draft"), None)
        if pending and pending["kind"] == "facts_reply":
            raise ValueError("Send the pending statement details before drafting a reminder.")
        previous = set(pending["item_ids"]) & waiting.keys() if pending and pending["kind"] == "reminder" else set()
        combined = previous | set(item_ids)
        if pending and pending["kind"] == "reminder" and combined == previous:
            return pending
        at = now()
        msg = reminder(state, [i for ident, i in waiting.items() if ident in combined], at)
        outbox = [m for m in outbox if m["status"] != "draft"] + [msg]
        for ident in sorted(set(item_ids)):
            append(out, {"at": at, "who": reviewer, "action": "nudge", "item_id": ident, "item_key": item_key(waiting[ident]),
                         "from_status": "open", "to_status": "open", "message_id": msg["id"],
                         "note": "Queued a reminder for approval."})
        write_outputs(out, state, outbox)
        return msg


def message_covers(item, msg):
    if "transaction_ids" in msg and item["transaction_id"]:
        return item["transaction_id"] in msg["transaction_ids"]
    return item["id"] in msg["item_ids"]


def chase_status(item, outbox):
    messages = [m for m in outbox if m["status"] != "suspended" and message_covers(item, m)]
    sent = sorted((m for m in messages if m["status"] == "sent" and m["kind"] != "facts_reply"),
                  key=lambda m: m["sent_at"])
    latest = max(messages, key=lambda m: m.get("sent_at") or m.get("attempted_at") or m["drafted_at"], default=None)
    reply = max(item["answers"], key=lambda a: a["at"], default=None)
    return (sent[0] if sent else None, sent[-1] if sent else None, latest, reply)


def decide(out, ident, action):
    with lock(out):
        state = load(out/"open_items.json", {})
        outbox = load(out/"outbox.json", [])
        item = next((i for i in state["items"] if i["id"] == ident), None)
        if not item:
            raise ValueError("Item is no longer available.")
        status = item["status"]
        if action == "approve" and status in {"review", "cleared", "fiona"}:
            to, note, next_action = "closed", "Approved by a human reviewer.", None
            if status == "cleared":
                note = "Evidence accepted by Tom."
        elif action == "undo_accept_evidence" and accepted_evidence(item):
            to, note, next_action = "cleared", "Tom undid evidence acceptance; the receipt match remains.", None
        elif action == "ask_again" and status == "review":
            to, note, next_action = "open", "Reviewer requested more evidence.", "Ask again for documentary evidence."
            apply_reask(item)
        elif action == "move_to_advice" and status == "fiona" and item["kind"] == "not_chase_item":
            to, note, next_action = "closed", "Moved to the internal advice handoff.", None
            item["advice_handoff"] = True
        else:
            raise ValueError("That decision is no longer available for this item.")
        at = now()
        transition(item, to, note, at, "Tom" if status == "cleared" or action == "undo_accept_evidence" else "Fiona")
        item["next_action"] = next_action
        event = {"at": at, "who": item["history"][-1]["by"], "item_id": ident, "item_key": item_key(item),
                 "action": action, "from_status": status, "to_status": to, "note": note, "next_action": next_action}
        if action == "approve" and status in {"review", "fiona"}:
            event["reviewed_explanations"] = [a["quote"] for a in item["answers"] if a["type"] == "answer"]
        append(out, event)
        if action == "ask_again":
            outbox = refresh_drafts(state, outbox, True)
        write_outputs(out, state, outbox)


def save_draft(out, ident, text, *, editor):
    with lock(out):
        state = load(out/"open_items.json", {})
        outbox = load(out/"outbox.json", [])
        msg = next((m for m in outbox if m["id"] == ident and m["status"] == "draft"), None)
        text = text.strip()
        if not msg or not text:
            raise ValueError("Select a current non-empty draft.")
        if msg["kind"] == "facts_reply":
            items = [i for i in state["items"] if i["id"] in msg["item_ids"] and message_covers(i, msg)]
            if not items or len(items) != len(msg["item_ids"]) or not facts_valid(items, text):
                raise ValueError("Facts replies must use the precise source-backed text.")
        if text != msg["text"]:
            original = msg.get("original_text", msg["text"])
            msg.update(text=text, original_text=original, edited_at=now(), edited_by=editor if original != text else None)
            write_outputs(out, state, outbox)


def approve_send(out, ident, text, *, approver=None, retry=False):
    if not isinstance(approver, str) or not approver.strip():
        raise ValueError("An explicit human approver is required.")
    approver = approver.strip()
    with lock(out):
        state = load(out/"open_items.json", {})
        outbox = load(out/"outbox.json", [])
        eligible = "delivery_uncertain" if retry else "draft"
        msg = next((m for m in outbox if m["id"] == ident and m["status"] == eligible), None)
        text = text.strip()
        if not msg or not text:
            raise ValueError("Select a current non-empty draft.")
        items = [i for i in state["items"] if i["id"] in msg["item_ids"]]
        if any(not message_covers(i, msg) for i in items):
            raise ValueError("The statement items changed. Process the inbox for a new draft.")
        if msg["kind"] == "facts_reply" and (not items or len(items) != len(msg["item_ids"]) or not facts_valid(items, text)):
            raise ValueError("Facts replies must use the precise source-backed text.")
        if msg["kind"] == "facts_reply" and any(i["status"] != "waiting_on_us" for i in items):
            raise ValueError("This question is no longer awaiting a reply.")
        if msg["kind"] != "facts_reply" and (len(items) != len(msg["item_ids"]) or any(i["status"] != "open" for i in items)):
            raise ValueError("This chase no longer matches the open items.")
        sender = selected_sender(out)
        destination = sender.destination
        if retry and msg["attempt_destination"] != destination:
            raise ValueError("Retry requires the original delivery destination.")
        stamp = now()
        original = msg.get("original_text", msg["text"])
        editor = msg.get("edited_by") if msg.get("edited_at") and text == msg["text"] else approver
        msg.update(text=text, status="delivery_uncertain", approved_by=approver,
                   original_text=original, edited_by=editor if text != original else None,
                   attempted_at=stamp, attempt_destination=destination)
        if msg["kind"] == "facts_reply":
            msg["answered_questions"] = {item_key(i): latest_question(i) for i in items}
        dump(out/"outbox.json", outbox)
        try:
            via = sender.send({**msg, "sent_at": stamp})
        except Exception as exc:
            raise ValueError("Delivery could not be confirmed. Check the destination and record the outcome.") from exc
        record_delivery(out, msg, items, via, stamp, approver)
        if msg["kind"] == "facts_reply":
            outbox = refresh_drafts(state, outbox, True)
        write_outputs(out, state, outbox)
        return via


def latest_question(item):
    return next((a["message_id"] for a in reversed(item["answers"]) if a["type"] == "question"), None)


def record_delivery(out, msg, items, via, stamp, reviewer):
    msg.update(status="sent", sent_at=stamp, delivered_via=via)
    facts = msg["kind"] == "facts_reply"
    note = f"{reviewer} confirmed delivery to {via}."
    for item in items:
        previous = item["status"]
        question = msg.get("answered_questions", {}).get(item_key(item))
        if facts and not question:
            continue
        next_action = "Waiting for Maya’s receipt or explanation."
        if facts and previous == "waiting_on_us" and question == latest_question(item):
            transition(item, "open", note, stamp, reviewer)
            item["next_action"] = next_action
        append(out, {"at": stamp, "who": reviewer, "item_id": item["id"], "item_key": item_key(item),
                     "action": "facts_sent" if facts else "send", "from_status": "waiting_on_us" if facts else previous,
                     "to_status": "open" if facts else item["status"], "note": note,
                     "next_action": next_action if facts else item["next_action"],
                     "edited_by": msg.get("edited_by"), "message_id": question if facts else msg["id"]})


def resolve_delivery(out, ident, *, delivered, reviewer):
    with lock(out):
        state = load(out/"open_items.json", {})
        outbox = load(out/"outbox.json", [])
        msg = next((m for m in outbox if m["id"] == ident and m["status"] == "delivery_uncertain"), None)
        if not msg:
            raise ValueError("That delivery is no longer awaiting confirmation.")
        at = now()
        if delivered:
            items = [i for i in state["items"] if message_covers(i, msg)]
            record_delivery(out, msg, items, msg["attempt_destination"], msg["attempted_at"], reviewer)
        else:
            msg["status"] = "failed"
        msg.update(resolved_at=at, resolved_by=reviewer)
        append(out, {"at": at, "who": reviewer, "action": "resolve_delivery", "item_id": None,
                     "message_id": ident, "from_status": "delivery_uncertain", "to_status": msg["status"],
                     "note": "Reviewer confirmed delivery." if delivered else "Reviewer confirmed non-delivery."})
        retry_reminder = msg if not delivered and msg["kind"] == "reminder" else None
        write_outputs(out, state, refresh_drafts(state, outbox, msg["kind"] != "chase", retry_reminder=retry_reminder))
