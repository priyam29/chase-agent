import csv
import fcntl
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .ask import draft, facts_valid
from .find import find
from .read import apply_replies, collect, transition
from .records import DEMO, ROOT, dump, load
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
    return (statuses.count("review") + statuses.count("fiona"), statuses.count("cleared"),
            statuses.count("open"), sum(m["status"] == "draft" for m in outbox))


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
            sink.writerow([item["id"], state["chase_sent_at"][:10], item["question"], "WhatsApp draft",
                           "; ".join(a["at"] for a in item["answers"]), item["proposed"] or item["status"]])


def replay(state, trail):
    by = {item_key(item): item for item in state["items"]}
    for event in trail:
        if event["action"] not in {"approve", "ask_again", "move_to_advice", "facts_sent"}:
            continue
        item = by.get(event.get("item_key"))
        if not item:
            continue
        if event["action"] == "facts_sent":
            last = next((a["message_id"] for a in reversed(item["answers"]) if a["type"] == "question"), None)
            if event["message_id"] != last or item["status"] != "waiting_on_us":
                continue
        elif event["from_status"] != item["status"]:
            # Don't let an old approval suppress genuinely new evidence.
            continue
        transition(item, event["to_status"], event["note"], event["at"], event["who"])
        if event["action"] == "move_to_advice":
            item["advice_handoff"] = True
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
                               state["run_at"])
            apply_replies(state, messages, root, cache)
        agent_logged = {(e["item_id"], e["at"], e["from_status"], e["to_status"], e["note"])
                        for e in trail if e["who"] == "agent"}
        for item in state["items"]:
            for change in item["history"]:
                signature = (item["id"], change["at"], change["from"], change["to"], change["why"])
                if signature not in agent_logged:
                    audit_item(out, item, change)
        replay(state, trail)
        sent = {m["id"]: m for m in previous if m["status"] == "sent"}
        outbox = [*sent.values(), *(m for m in draft(state, bool(messages))
                                    if m["id"] not in sent and step != "find")]
        for name, schema, content in (("transactions", "transaction", txs), ("documents", "document", docs),
                                      ("messages", "message", messages)):
            fields = load(ROOT/f"data/demo/schema/{schema}.schema.json", {})["properties"]
            dump(out/f"{name}.json", [{k: v for k, v in record.items() if k in fields} for record in content])
        write_outputs(out, state, outbox)
        return state, outbox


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
        elif action == "ask_again" and status == "review":
            to, note, next_action = "open", "Reviewer requested more evidence.", "Ask again for documentary evidence."
        elif action == "move_to_advice" and status == "fiona" and item["kind"] == "not_chase_item":
            to, note, next_action = "closed", "Moved to the internal advice handoff.", None
            item["advice_handoff"] = True
        else:
            raise ValueError("That decision is no longer available for this item.")
        at = now()
        transition(item, to, note, at, "Tom" if status == "cleared" else "Fiona")
        item["next_action"] = next_action
        append(out, {"at": at, "who": item["history"][-1]["by"], "item_id": ident, "item_key": item_key(item),
                     "action": action, "from_status": status, "to_status": to, "note": note, "next_action": next_action})
        if action == "ask_again":
            outbox = [m for m in outbox if m["status"] == "sent"] + draft(state, True)
        write_outputs(out, state, outbox)


def approve_send(out, ident, text):
    with lock(out):
        state = load(out/"open_items.json", {})
        outbox = load(out/"outbox.json", [])
        msg = next((m for m in outbox if m["id"] == ident and m["status"] == "draft"), None)
        text = text.strip()
        if not msg or not text:
            raise ValueError("Select a current non-empty draft.")
        items = [i for i in state["items"] if i["id"] in msg["item_ids"]]
        if msg["kind"] == "facts_reply" and (len(items) != 1 or not facts_valid(items[0], text)):
            raise ValueError("Facts replies must use the precise source-backed text.")
        if msg["kind"] == "facts_reply" and items[0]["status"] != "waiting_on_us":
            raise ValueError("This question is no longer awaiting a reply.")
        stamp = now()
        approved = {**msg, "text": text, "status": "approved", "approved_by": "Tom", "sent_at": stamp}
        via = selected_sender(out).send(approved)
        msg.update(approved, status="sent", delivered_via=via)
        for item in items:
            previous = item["status"]
            question = next((a["message_id"] for a in reversed(item["answers"]) if a["type"] == "question"), None)
            facts = msg["kind"] == "facts_reply"
            note = f"Tom approved delivery to {via}."
            if facts and previous == "waiting_on_us":
                transition(item, "open", note, stamp, "Tom")
                item["next_action"] = "Waiting for Maya’s receipt or explanation."
            append(out, {"at": stamp, "who": "Tom", "item_id": item["id"], "item_key": item_key(item),
                         "action": "facts_sent" if facts else "send", "from_status": previous,
                         "to_status": item["status"], "note": note, "next_action": item["next_action"],
                         "message_id": question if facts else msg["id"]})
        write_outputs(out, state, outbox)
        return via
