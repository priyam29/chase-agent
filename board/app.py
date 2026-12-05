import sys
import mimetypes
from contextlib import nullcontext
from datetime import date, datetime
from html import escape
from io import BytesIO
from pathlib import Path

import streamlit as st
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chase import pawa
from chase.ask import draft
from chase.find import day, find, money
from chase.read import CHAT, decode_text
from chase.records import InputError, bank_text, extract, key, load, safe_path
from chase.send import selected_sender
from chase.workflow import (accepted_evidence, approve_send, chase_status, decide, events, nudge, resolve_delivery,
                            review_draft_ai, run, save_draft, settings, summarize)

st.set_page_config(page_title="Chase Desk · Keane & Keith", page_icon="☕", layout="wide")
ROOT, OUT, CACHE = settings()
st.markdown("""
<style>
:root {color-scheme:light}
.stApp {background:#f8f7f3;color:#1e2c29}
[data-testid="stHeader"] {background:#f8f7f3}
[data-testid="stMainBlockContainer"] {max-width:1260px;padding-top:2.1rem;padding-bottom:4.2rem}
[data-testid="stSidebarContent"] {background:#142c25;color:#f7f6ee}
[data-testid="stSidebarContent"] p,[data-testid="stSidebarContent"] h2,[data-testid="stSidebarContent"] h3,
[data-testid="stSidebarContent"] label,[data-testid="stSidebarContent"] small {color:#e8eee7}
[data-testid="stSidebarContent"] button {background:#224237;color:#f7f6ee;border:1px solid #5c7569}
[data-testid="stSidebarContent"] [data-testid="stFileUploaderDropzone"] {color:#20362d;flex-wrap:wrap}
[data-testid="stSidebarContent"] [data-testid="stFileUploaderDropzone"] small,
[data-testid="stSidebarContent"] [data-testid="stFileUploaderDropzone"] span {color:#20362d;white-space:normal}
.kk-brand {font-family:Georgia,serif;font-size:1.64rem;color:#f8f7f3;line-height:1.12}
.kk-side {text-transform:uppercase;letter-spacing:.19em;font-size:.64rem;color:#bccebe;margin:8px 0 28px}
.kk-tag {display:inline-block;color:#496356;border:1px solid #bac9bf;background:#edf2ea;
border-radius:5px;padding:5px 8px;font-size:.67rem;font-weight:700;letter-spacing:.13em;text-transform:uppercase}
.kk-kicker {color:#60756a;font-size:.71rem;font-weight:800;letter-spacing:.16em;text-transform:uppercase}
.kk-heading {font-family:Georgia,serif;font-size:clamp(2.35rem,5vw,3.85rem);letter-spacing:-.055em;
margin:7px 0 3px;line-height:1.02;color:#192f27}
.kk-sub {color:#52655c;margin:9px 0 21px;font-size:1rem}
.kk-hero {border-bottom:1px solid #dce2d9;margin-bottom:20px}
.kk-stat {background:#fff;border:1px solid #dce2d9;border-top:3px solid var(--tone);
border-radius:9px;padding:15px 17px;min-height:106px}
.kk-stat span {font-size:.79rem;color:#52655c;font-weight:650;display:block}
.kk-stat strong {font-family:Georgia,serif;display:block;color:#1b332b;font-size:2.25rem;line-height:1.28}
.kk-stat small {font-size:.69rem;color:#596d61}
.kk-section {font-family:Georgia,serif;font-size:1.7rem;letter-spacing:-.028em;font-weight:600;
margin:28px 0 2px;color:#192f27}
.kk-label {color:#247051;text-transform:uppercase;letter-spacing:.1em;font-size:.66rem;font-weight:800}
.kk-msg {white-space:pre-wrap;overflow-wrap:anywhere;background:#edf3ec;border-radius:2px 12px 12px 12px;
border-left:3px solid #397558;color:#20362d;padding:15px 19px;font-size:.9rem;line-height:1.62}
.kk-quote {border-left:3px solid #c2a66b;padding:6px 13px;margin:7px 0 12px;color:#364942;white-space:pre-wrap}
[data-testid="stVerticalBlockBorderWrapper"] {background:#fff;border-color:#dce2d9;border-radius:10px}
.stButton button[kind="primary"] {background:#225b43;border-color:#225b43;color:#fff}
.stButton button[kind="primary"]:hover {background:#174735;border-color:#174735;color:#fff}
.stMarkdown a {color:#176341}
</style>""", unsafe_allow_html=True)


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}
IMAGE_ERRORS = (OSError, ValueError, SyntaxError, Image.DecompressionBombError)


def inbound_upload(files):
    allowed = {".eml", ".txt", ".pdf"} | IMAGE_EXTENSIONS
    inbound = ROOT / "this-week/larkhall"
    uploaded, warnings = 0, []
    for upload in files or []:
        name = Path(upload.name).name
        extension = Path(name).suffix.lower()
        if extension not in allowed:
            continue
        data = upload.getvalue()
        if not data or (extension == ".txt" and not data.strip()):
            warnings.append(f"{name}: empty file was not imported.")
            continue
        if extension in IMAGE_EXTENSIONS:
            try:
                with Image.open(BytesIO(data)) as image:
                    image.load()
            except IMAGE_ERRORS:
                warnings.append(f"{name}: unreadable image was not imported.")
                continue
        folder = inbound / "whatsapp" / ".board-uploads"
        if extension == ".txt":
            try:
                lines = decode_text(upload.getvalue()).splitlines()
            except UnicodeError:
                lines = []
            if lines and not any(CHAT.fullmatch(line.replace("\u200e", "").replace("\u202f", " ")) for line in lines):
                folder = inbound / "transcripts" / ".board-uploads"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        if path.exists() and path.read_bytes() != upload.getvalue():
            if "transcripts" in folder.parts:
                raise ValueError(f"A transcript named {name} is already on file.")
            path = folder / (key(upload.getvalue())[:8] + "-" + name)
        path.write_bytes(data)
        uploaded += 1
    return uploaded, warnings


def trigger(files=None):
    if st.session_state.get("before_replies"):
        return
    try:
        if files:
            uploaded, warnings = inbound_upload(files)
            st.session_state.upload_warnings = warnings
            if not uploaded:
                return
        with st.spinner("Checking statements and receipt evidence…"):
            run(ROOT, OUT, CACHE)
        st.session_state.before_replies = False
        st.session_state.notice = "Inbox processed."
        st.rerun()
    except (ValueError, OSError, RuntimeError) as exc:
        st.error(str(exc))


preview = st.session_state.get("before_replies", False)
with st.sidebar:
    st.markdown('<div class="kk-brand">Keane &amp; Keith<span style="color:#b6caa0">.</span></div>'
                '<div class="kk-side">Practice workspace</div>', unsafe_allow_html=True)
    st.markdown("### Chase Desk")
    st.caption("CLIENT 01  /  LARKHALL")
    st.divider()
    if preview:
        st.caption("Return to the live board to upload or process replies.")
    if st.button("Process this-week replies", width="stretch", type="primary", disabled=preview):
        trigger()
    if st.button("Return to live board" if preview else "View before replies", width="stretch"):
        st.session_state.before_replies = not preview
        st.rerun()
    with st.expander("Upload new replies"):
        uploads = st.file_uploader("Choose reply files",
                                   type=["txt", "eml", "pdf", "jpg", "jpeg", "png", "webp", "tif", "tiff"],
                                   accept_multiple_files=True, disabled=preview)
        if st.button("Import and process", disabled=preview or not uploads, width="stretch"):
            trigger(uploads)
    st.divider()
    st.caption("SYNTHETIC DATA · TEST WORKSPACE")
    st.caption("No automatic sending. A reviewer must approve every message.")

if preview:
    try:
        state, _, _ = find(ROOT, CACHE)
    except InputError as exc:
        st.error(str(exc))
        st.stop()
    outbox = draft(state, False)
else:
    if not (OUT/"open_items.json").exists():
        trigger()
        st.stop()
    state = load(OUT/"open_items.json", {})
    outbox = load(OUT/"outbox.json", [])


@st.fragment(run_every=2)
def refresh_after_pipeline():
    path = OUT/"outbox.json"
    stamp = path.stat().st_mtime_ns if path.is_file() else None
    key = f"outbox-mtime:{OUT}"
    if key in st.session_state and st.session_state[key] != stamp:
        st.session_state[key] = stamp
        st.rerun()
    st.session_state[key] = stamp


if not preview:
    refresh_after_pipeline()
p = state["period"]
run_date = datetime.fromisoformat(state["run_at"])
remaining = (date.fromisoformat(p["due"]) - run_date.date()).days
vat_due = date.fromisoformat(p["due"])
st.markdown(f"""
<div class="kk-hero">
  <span class="kk-tag">Chase workspace &nbsp; / &nbsp; {escape(p['vat_period'])}</span>
  <h1 class="kk-heading">Chase review desk</h1>
  <p class="kk-sub">{escape(state['client_name'])} · {day(p['start'])}–{day(p['end'])} {p['end'][:4]}
  &nbsp; | &nbsp; Agent run {run_date:%H:%M} · VAT due {vat_due:%d %b %Y} ({remaining} days on demo date)</p>
</div>""", unsafe_allow_html=True)
if notice := st.session_state.pop("notice", None):
    st.toast(notice)
for warning in st.session_state.get("upload_warnings", []):
    st.warning(warning)
if preview:
    st.info("Before replies · Read-only preview. Existing decisions, advice handoffs and sent messages are unchanged.")
for warning in state.get("ingestion_warnings", []):
    st.warning(warning)
for warning in state.get("coverage_warnings", []):
    st.warning(f"Incomplete coverage: {warning}")

for col, count, label, detail, tone in zip(st.columns(4), summarize(state, outbox),
    ("Needs you", "Cleared overnight", "Waiting on Maya", "Messages to approve"),
    ("Human judgement", "Matched receipt evidence", "In the current chase batch", "Nothing sends automatically"),
    ("#b98a3f", "#367751", "#83968b", "#4c6a93")):
    col.markdown(f'<div class="kk-stat" style="--tone:{tone}"><span>{label}</span><strong>{count}</strong>'
                 f'<small>{detail}</small></div>', unsafe_allow_html=True)


def heading(title, caption):
    st.markdown(f'<h2 class="kk-section">{title}</h2>', unsafe_allow_html=True)
    st.caption(caption)


def source_detail(loc, prefix):
    name = loc["file"]
    loc_details = " · ".join(f"{k} {loc[k]}" for k in ("sheet", "row", "page", "line") if loc.get(k))
    st.caption(f"{name}" + (f" · {loc_details}" if loc_details else ""))
    if path := safe_path(ROOT, name):
        st.download_button("Download source file", path.read_bytes(), path.name,
                           mime=mimetypes.guess_type(path.name)[0], key=f"{prefix}-source", on_click="ignore")
        if path.suffix.lower() == ".csv" and loc.get("row"):
            raw = bank_text(path).splitlines()
            if loc["row"] <= len(raw):
                st.code(raw[loc["row"]-1], language=None, wrap_lines=True)
        if path.suffix.lower() == ".pdf" and loc.get("line"):
            blocks = extract(path, CACHE).split("\f")
            if len(blocks) >= loc.get("page", 1):
                lines = blocks[loc.get("page", 1)-1].splitlines()
                if len(lines) >= loc["line"]:
                    st.code(lines[loc["line"]-1].strip(), language=None, wrap_lines=True)
        if st.toggle("View source file", key=f"{prefix}-view"):
            suffix = path.suffix.lower()
            if suffix in IMAGE_EXTENSIONS:
                render_image(path, path.name)
            elif suffix == ".pdf":
                pages = extract(path, CACHE).rstrip("\f").split("\f")
                page = min(loc.get("page", 1), len(pages))
                st.caption(f"Page {page} · extracted PDF text")
                st.code(pages[page - 1], language=None, wrap_lines=True)
            elif suffix == ".csv":
                st.code(bank_text(path), language=None)
            elif suffix in {".txt", ".eml", ".json", ".xml"}:
                st.code(decode_text(path.read_bytes()), language=None, wrap_lines=True)
            else:
                st.caption("Download this source to open it in its original format.")
    else:
        st.warning("Source file is no longer available in the configured pack.")


def render_image(path, caption, width="content"):
    try:
        with Image.open(path) as image:
            image.load()
            st.image(image, caption=caption, width=width)
    except IMAGE_ERRORS:
        st.warning(f"{path.name}: evidence image could not be opened.")


def evidence_detail(item):
    for idx, evidence in enumerate(dict.fromkeys(item["evidence"])):
        path = safe_path(ROOT, evidence)
        if path:
            suffix = path.suffix.lower()
            if suffix in IMAGE_EXTENSIONS:
                render_image(path, path.name, width=420)
            else:
                st.download_button("Open evidence file", path.read_bytes(), path.name, key=f"{item['id']}-proof-{idx}")
    for idx, a in enumerate(item["answers"]):
        if a.get("email_asset") and (path := safe_path(CACHE/"email_assets", a["email_asset"])):
            if path.suffix != ".pdf":
                render_image(path, "Email attachment", width=420)
            else:
                st.download_button("Open email attachment", path.read_bytes(), path.name, key=f"{item['id']}-asset-{idx}")


def replies(item, detailed=False):
    for idx, a in enumerate(item["answers"]):
        label = {"voice_note": "Voice note", "whatsapp": "WhatsApp", "email": "Email"}[a["channel"]]
        at = datetime.fromisoformat(a["at"]).strftime("%d %b · %H:%M")
        st.markdown(f'<span class="kk-label">{label} · {at}</span><div class="kk-quote">{escape(a["quote"])}</div>',
                    unsafe_allow_html=True)
        if detailed and a.get("source"):
            source_detail(a["source"], f"{item['id']}-answer-{idx}")


def item_title(item):
    return f"{money(item['amount'])} · {item['payee']}" if item["amount"] is not None else item["payee"]


def workbook_entry(row, prefix):
    st.caption(f"{row['ref'] or 'No reference'} · {row['reference_status']} · candidate, not proof")
    source_detail(row["source"], prefix)
    for idx, loc in enumerate(row["receipts"]):
        source_detail(loc, f"{prefix}-candidate-{idx}")


def workbook_item(item, prefix):
    if item["amount"] is None:
        return
    rows = item.get("workbook_rows", [])
    if not rows:
        st.caption("Costs workbook: no matching row found.")
    if len(rows) > 1:
        st.caption("Several workbook rows could match this payment; review the sources.")
    for idx, row in enumerate(rows):
        workbook_entry(row, f"{prefix}-workbook-{idx}")


def item_detail(item, expanded=False):
    ident = item["id"]
    with st.expander(f"{item_title(item)}  ·  {day(item['date'])}", expanded=expanded):
        st.markdown("**Question raised**")
        st.write(item["question"])
        source_detail(item["source"], ident)
        workbook_item(item, ident)
        if item["answers"]:
            replies(item, detailed=True)
        if item["filled"]:
            f = item["filled"]
            st.write(f["description"] or "Description not legible.")
            st.write(" · ".join(f"{label} {money(f[k])}" for k, label in (("net", "Net"), ("vat", "VAT"))
                                if f.get(k) is not None))
        for flag in item["flags"]:
            st.warning(flag)
        if item["evidence"]:
            evidence_detail(item)
        if item["next_action"]:
            st.caption(item["next_action"])
        st.markdown("**History**")
        for h in item["history"]:
            st.caption(f"{h['at']} · {h['by']} · {h['from'] or 'new'} → {h['to']} · {h['why']}")
        if item["status"] == "cleared":
            action_button(item, "Accept evidence", "approve", False)
        elif accepted_evidence(item):
            st.caption("Evidence accepted by Tom. This is not a VAT decision.")
            action_button(item, "Undo evidence acceptance", "undo_accept_evidence", False)


def action_button(item, label, action, primary=True):
    if not preview and st.button(label, key=f"{item['id']}-{action}", type="primary" if primary else "secondary"):
        try:
            decide(OUT, item["id"], action)
            st.session_state.notice = f"Recorded: {label}."
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))


if preview:
    heading("Initial chase preview", "This example draft cannot be edited or sent.")
else:
    heading("Messages to approve", "TOM  /  Read the draft and approve it before anything leaves the firm.")
drafts = [m for m in outbox if m["status"] in {"draft", "delivery_uncertain"}]
try:
    destination = selected_sender(OUT).destination
    destination_error = None
except ValueError as exc:
    destination, destination_error = None, str(exc)
for m in drafts:
    with st.container(border=True):
        kind = {"facts_reply": "Facts-only reply", "chase": "Initial chase", "follow_up": "Follow-up",
                "reminder": "Reminder"}[m["kind"]]
        label = "Delivery uncertain" if m["status"] == "delivery_uncertain" else "Draft"
        st.markdown(f'<span class="kk-label">WhatsApp &nbsp; / &nbsp; {kind} &nbsp; / &nbsp; {label}</span>',
                    unsafe_allow_html=True)
        st.write(f"Client: {m['to']} · Delivery: {m.get('attempt_destination') or destination or 'Not configured'}")
        message_preview = st.empty()
        with st.expander("Statement sources for this draft"):
            for i in state["items"]:
                if i["id"] in m["item_ids"]:
                    st.write(item_title(i))
                    source_detail(i["source"], f"{m['id']}-{i['id']}")
        text = m["text"]
        if preview:
            message_preview.markdown(f'<div class="kk-msg">{escape(text)}</div>', unsafe_allow_html=True)
            continue
        if m["status"] == "delivery_uncertain":
            message_preview.markdown(f'<div class="kk-msg">{escape(text)}</div>', unsafe_allow_html=True)
            st.warning("Check the recipient or provider, then record what happened. Neither action sends a message.")
            for col, (caption, delivered) in zip(st.columns(2), (("Mark delivered", True), ("Mark not delivered", False))):
                if col.button(caption, key=f"{m['id']}-resolve-{delivered}"):
                    try:
                        resolve_delivery(OUT, m["id"], delivered=delivered, reviewer="Tom")
                        st.session_state.notice = "Delivery outcome recorded."
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
            continue
        text = st.text_area("Edit message to Maya", text, height=185, key=f"{m['id']}-edit").strip()
        message_preview.markdown(f'<div class="kk-msg">{escape(text)}</div>', unsafe_allow_html=True)
        if text != m["text"]:
            st.caption("Unsaved edits. Save to keep them after reloading.")
        if (review := m.get("ai_review")) and pawa.enabled() and not m.get("edited_at"):
            with st.expander("Review optional Codex wording request"):
                st.caption("Only question wording is sent for drafting. Nothing is sent to Maya.")
                st.code(review["request"], language=None, wrap_lines=True)
                if st.button("Approve request and generate wording", key=f"{m['id']}-ai", disabled=text != m["text"]):
                    try:
                        review_draft_ai(ROOT, OUT, CACHE, m["id"], review["request"], reviewer="Fiona")
                        del st.session_state[f"{m['id']}-edit"]
                        st.session_state.notice = "AI wording reviewed. Nothing was sent to Maya."
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
        if st.button("Save draft", key=f"{m['id']}-save", disabled=not text or text == m["text"]):
            try:
                save_draft(OUT, m["id"], text, editor="Tom")
                st.session_state.notice = "Draft saved. Nothing was sent."
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
        if m["kind"] == "facts_reply":
            st.caption("A facts-only reply answers Maya using the statement, without guessing what the payment was for.")
            st.caption("You can edit the greeting and sign-off; keep the statement details unchanged.")
            question = next((a for i in state["items"] if i["id"] in m["item_ids"]
                             for a in reversed(i["answers"]) if a["type"] == "question"), None)
            if question:
                asked_at = datetime.fromisoformat(question["at"])
                st.caption(f"Waiting since Maya’s message on {asked_at:%d %b %Y at %H:%M %Z}.")
        if destination_error:
            st.error(destination_error)
        source_failed = m.get("ai_outcome", {}).get("source_failed", False)
        if source_failed:
            st.warning("Check the statement sources and process replies again before sending.")
        if st.button("Approve and send", key=f"{m['id']}-send", type="primary", disabled=not destination or source_failed):
            try:
                via = approve_send(OUT, m["id"], text, approver="Tom")
                st.session_state.notice = f"Approved and sent to {via}."
                st.rerun()
            except ValueError as exc:
                if "Delivery could not be confirmed" in str(exc):
                    st.session_state.notice = str(exc)
                    st.rerun()
                else:
                    st.error(str(exc))
if not drafts:
    st.caption("No drafts waiting for approval.")

heading("Needs your decision", "FIONA  /  These items need judgement, not another automated match.")
needs = [i for i in state["items"] if i["status"] in {"review", "fiona"}]
for m in drafts:
    if issues := m.get("ai_outcome", {}).get("for_fiona"):
        with st.expander("Draft wording exceptions for Fiona"):
            st.caption("Rule-based wording was kept for the affected questions.")
            for issue in issues:
                st.warning(f"{issue['id']}: {issue['reason']}")
                if item := next((i for i in state["items"] if i["id"] == issue["id"]), None):
                    source_detail(item["source"], f"{m['id']}-ai-issue-{item['id']}")
if flagged := state.get("flagged_replies"):
    with st.expander(f"Unverified senders · {len(flagged)} flagged for Fiona"):
        for idx, reply in enumerate(flagged):
            st.write(reply["sender"], reply["text"])
            source_detail(reply["source"], f"flagged-{idx}")
for col, item in zip(st.columns(2) if len(needs) <= 2 else [nullcontext()] * len(needs), needs):
    with col:
        with st.container(border=True):
            st.markdown(f'<span class="kk-label">{"Review · no proof" if item["status"] == "review" else "Advice · human check"}</span>',
                        unsafe_allow_html=True)
            st.markdown(f"**{item_title(item)}**")
            for a in item["answers"]:
                if a["channel"] == "email":
                    st.caption(f"Email · {datetime.fromisoformat(a['at']):%d %b, %H:%M} · {item['next_action']}")
                else:
                    st.markdown(f'<div class="kk-quote">{escape(a["quote"])}</div>', unsafe_allow_html=True)
            st.caption(item["proposed"])
            if item["kind"] == "not_chase_item":
                action_button(item, "Move to advice", "move_to_advice")
            else:
                approve, again = st.columns(2)
                with approve:
                    action_button(item, "Approve", "approve")
                if item["status"] == "review":
                    with again:
                        action_button(item, "Ask again", "ask_again", False)
            item_detail(item)
if not needs:
    st.caption("No decisions waiting.")

heading("Waiting on Maya", "Each outstanding question is traceable to its bank or card statement line.")
if state["statement_gap"]:
    through = day(state["card_through"]) if state["card_through"] else "not available"
    st.info(f"Statement gap: credit card coverage through {through}. The statement to 20 Dec is not yet available; "
            "no items were inferred for the unobserved dates.")
waiting = [i for i in state["items"] if i["status"] == "open" and i.get("queue") != "additional"]


def nudge_button(label, item_ids, widget_key):
    if not preview and st.button(label, key=widget_key):
        try:
            nudge(OUT, item_ids, reviewer="Tom")
            st.session_state.notice = "Reminder ready in Messages to approve. Nothing was sent."
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))


if waiting:
    nudge_button("Nudge all waiting", [i["id"] for i in waiting], "nudge-all")
for item in waiting:
    st.write(item_title(item))
    first, last, latest, reply = chase_status(item, outbox)
    if first:
        first_at = datetime.fromisoformat(first["sent_at"])
        elapsed = max(0, (datetime.now(first_at.tzinfo) - first_at).days)
        last_at = datetime.fromisoformat(last["sent_at"])
        st.caption(f"First asked {first_at:%d %b %Y} · {first['id']} · Last chased {last_at:%d %b %Y, %H:%M} · {elapsed} days waiting")
    else:
        st.caption("No chase sent from this board yet.")
    if latest:
        delivery = {"sent": "Approved and sent", "draft": "Drafted · not sent",
                    "delivery_uncertain": "Delivery uncertain", "failed": "Failed"}[latest["status"]]
        st.caption(f"{delivery} · {latest['id']}")
    outgoing = [m for m in (latest, last) if m and m["status"] in {"sent", "delivery_uncertain", "failed"}]
    if outgoing:
        with st.expander("View outgoing message"):
            for m in {m["id"]: m for m in outgoing}.values():
                st.caption(f"{m.get('sent_at') or m.get('attempted_at')} · {m['id']}")
                st.text(m["text"])
    if reply:
        st.caption(f"Last reply from Maya · {datetime.fromisoformat(reply['at']):%d %b %Y, %H:%M} · {reply['type']}")
        st.text(reply["quote"])
    else:
        st.caption("No reply linked to this payment.")
    nudge_button("Nudge Maya", [item["id"]], f"nudge-{item['id']}")
    item_detail(item)

waiting_on_tom = [i for i in state["items"] if i["status"] == "waiting_on_us"]
if waiting_on_tom:
    heading("Waiting on Tom", "Maya asked a question; review the facts-only reply above before sending.")
    for item in waiting_on_tom:
        item_detail(item)

heading("Cleared overnight", "Receipts matched by amount, date and merchant or card. VAT flags remain for Tom.")
for item in state["items"]:
    if item["status"] == "cleared" or accepted_evidence(item):
        item_detail(item, expanded=accepted_evidence(item) and bool(item["flags"]))

additional = {i["id"]: i for i in state["items"] if i.get("queue") == "additional" and i["status"] in {"open", "waiting_on_us"}}
if additional:
    heading(f"Additional open items · {len(additional)}",
            "Internal reconciliation: check these unmatched payments against firm records. They aren’t in the current chase batch.")
    picker = st.selectbox("Inspect an additional open item", list(additional),
                          format_func=lambda ident: f"{day(additional[ident]['date'])} · {item_title(additional[ident])}")
    source_detail(additional[picker]["source"], f"additional-{picker}")
    workbook_item(additional[picker], f"additional-{picker}")
    st.dataframe([{"Date": i["date"], "Payee": i["payee"], "Amount": money(i["amount"]),
                   "Status": i["status"], "Source": i["source"]["file"] + " · " +
                   " / ".join(f"{k} {v}" for k, v in i["source"].items() if k != "file")}
                  for i in additional.values()], hide_index=True)
if cross_check := state.get("workbook_check"):
    with st.expander("Workbook vs receipt discrepancies · candidate, not proof"):
        st.caption("A missing PDF reference is not a finding of missing evidence. This check never clears a payment.")
        for warning in cross_check["warnings"]:
            st.warning(warning)
        discrepancies = [row for row in cross_check["rows"] if len(row["receipts"]) != 1]
        options = [(f"{row['supplier']} · {row['ref'] or 'no reference'} · row {row['source']['row']}", row)
                   for row in discrepancies]
        options += [(f"{row['ref']} · receipt reference not in Costs", row) for row in cross_check["unlisted_receipts"]]
        options += [(f"{row['ref']} · could not verify in Costs", row)
                    for row in cross_check.get("unverified_receipts", [])]
        if options:
            idx = st.selectbox("Inspect a discrepancy", range(len(options)), format_func=lambda n: options[n][0])
            row = options[idx][1]
            if "source" in row:
                workbook_entry(row, f"cross-check-{idx}")
            else:
                for page, loc in enumerate(row["receipts"]):
                    source_detail(loc, f"cross-check-{idx}-{page}")
        else:
            st.caption("No workbook–receipt reference discrepancies found.")
if state.get("period_source"):
    with st.expander("VAT deadline source"):
        source_detail(state["period_source"], "period-deadline")
if preview:
    st.stop()
with st.expander("Audit log and working papers"):
    if trail := events(OUT):
        st.dataframe(trail, hide_index=True)
    st.download_button("Download W5 queries CSV", (OUT/"queries_w5.csv").read_bytes(), "queries_w5.csv")
    st.download_button("Download morning digest", (OUT/"digest.md").read_bytes(), "digest.md")
    for m in outbox:
        if m["status"] == "sent":
            st.caption(f"{m['sent_at']} · {m['kind']} · {m.get('delivered_via', 'Recorded')} · approved by {m['approved_by']}")
