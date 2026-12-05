import sys
from contextlib import nullcontext
from datetime import date, datetime
from html import escape
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chase.ask import draft
from chase.find import day, find, money
from chase.records import extract, key, load, safe_path
from chase.workflow import approve_send, decide, events, run, settings, summarize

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


def inbound_upload(files):
    allowed = {".eml", ".txt", ".pdf", ".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}
    inbound = ROOT / "this-week/larkhall"
    for upload in files or []:
        name = Path(upload.name).name
        extension = Path(name).suffix.lower()
        if extension not in allowed:
            continue
        folder = inbound / "whatsapp" / ".board-uploads"
        if extension == ".txt" and not upload.getvalue().lstrip(b"\xef\xbb\xbf").startswith(b"["):
            folder = inbound / "transcripts" / ".board-uploads"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        if path.exists() and path.read_bytes() != upload.getvalue():
            if "transcripts" in folder.parts:
                raise ValueError(f"A transcript named {name} is already on file.")
            path = folder / (key(upload.getvalue())[:8] + "-" + name)
        path.write_bytes(upload.getvalue())


def trigger(files=None):
    try:
        inbound_upload(files)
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
    if st.button("Process this-week replies", width="stretch", type="primary"):
        trigger()
    if st.button("Return to live board" if preview else "View before replies", width="stretch"):
        st.session_state.before_replies = not preview
        st.rerun()
    with st.expander("Upload new replies"):
        uploads = st.file_uploader("WhatsApp exports, email, transcript or proof",
                                   type=["txt", "eml", "pdf", "jpg", "jpeg", "png", "webp", "tif", "tiff"],
                                   accept_multiple_files=True)
        if st.button("Import and process", disabled=not uploads, width="stretch"):
            trigger(uploads)
    st.divider()
    st.caption("SYNTHETIC DATA · TEST WORKSPACE")
    st.caption("No automatic sending. A reviewer must approve every message.")

if preview:
    state, _, _ = find(ROOT, CACHE)
    outbox = draft(state, False)
else:
    if not (OUT/"open_items.json").exists():
        trigger()
        st.stop()
    state = load(OUT/"open_items.json", {})
    outbox = load(OUT/"outbox.json", [])
p = state["period"]
run_date = datetime.fromisoformat(state["run_at"])
remaining = (date.fromisoformat(p["due"]) - run_date.date()).days
vat_due = date.fromisoformat(p["due"])
st.markdown(f"""
<div class="kk-hero">
  <span class="kk-tag">Chase workspace &nbsp; / &nbsp; {escape(p['vat_period'])}</span>
  <h1 class="kk-heading">Good morning, Fiona.</h1>
  <p class="kk-sub">{escape(state['client_name'])} · {day(p['start'])}–{day(p['end'])} {p['end'][:4]}
  &nbsp; | &nbsp; Agent run {run_date:%H:%M} · VAT due {vat_due:%d %b %Y} ({remaining} days on demo date)</p>
</div>""", unsafe_allow_html=True)
if notice := st.session_state.pop("notice", None):
    st.toast(notice)
if preview:
    st.info("Before replies · Read-only preview. Existing decisions, advice handoffs and sent messages are unchanged.")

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
    loc_details = " · ".join(f"{k} {loc[k]}" for k in ("row", "page", "line") if loc.get(k))
    st.caption(f"{name}" + (f" · {loc_details}" if loc_details else ""))
    if path := safe_path(ROOT, name):
        st.download_button("Open source file", path.read_bytes(), path.name, key=f"{prefix}-source")
        if path.suffix.lower() == ".csv" and loc.get("row"):
            raw = path.read_text(encoding="cp1252").splitlines()
            if loc["row"] <= len(raw):
                st.code(raw[loc["row"]-1], language=None, wrap_lines=True)
        if path.suffix.lower() == ".pdf" and loc.get("line"):
            blocks = extract(path, CACHE).split("\f")
            if len(blocks) >= loc.get("page", 1):
                lines = blocks[loc.get("page", 1)-1].splitlines()
                if len(lines) >= loc["line"]:
                    st.code(lines[loc["line"]-1].strip(), language=None, wrap_lines=True)


def evidence_detail(item):
    for idx, evidence in enumerate(dict.fromkeys(item["evidence"])):
        path = safe_path(ROOT, evidence)
        if path:
            suffix = path.suffix.lower()
            if suffix in {".jpg", ".jpeg", ".png", ".webp"}:
                st.image(str(path), caption=path.name, width=420)
            else:
                st.download_button("Open evidence file", path.read_bytes(), path.name, key=f"{item['id']}-proof-{idx}")
    for idx, a in enumerate(item["answers"]):
        if a.get("email_asset") and (path := safe_path(CACHE/"email_assets", a["email_asset"])):
            if path.suffix != ".pdf":
                st.image(str(path), caption="Email attachment", width=420)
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


def item_detail(item, expanded=False):
    ident = item["id"]
    with st.expander(f"{item_title(item)}  ·  {day(item['date'])}", expanded=expanded):
        st.markdown("**Question raised**")
        st.write(item["question"])
        source_detail(item["source"], ident)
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
drafts = [m for m in outbox if m["status"] == "draft"]
for m in drafts:
    with st.container(border=True):
        kind = {"facts_reply": "Facts-only reply", "chase": "Initial chase", "follow_up": "Follow-up"}[m["kind"]]
        st.markdown(f'<span class="kk-label">WhatsApp &nbsp; / &nbsp; {kind} &nbsp; / &nbsp; Draft</span>',
                    unsafe_allow_html=True)
        st.markdown(f"**To: {m['to']}**")
        st.markdown(f'<div class="kk-msg">{escape(m["text"])}</div>', unsafe_allow_html=True)
        with st.expander("Statement sources for this draft"):
            for i in state["items"]:
                if i["id"] in m["item_ids"]:
                    st.write(item_title(i))
                    source_detail(i["source"], f"{m['id']}-{i['id']}")
        text = m["text"]
        if preview:
            continue
        if m["kind"] != "facts_reply":
            with st.expander("Edit draft"):
                text = st.text_area("Message", text, height=185, key=f"{m['id']}-edit")
        else:
            question = next((a for i in state["items"] if i["id"] in m["item_ids"]
                             for a in reversed(i["answers"]) if a["type"] == "question"), None)
            if question:
                asked_at = datetime.fromisoformat(question["at"])
                interval = max(run_date - asked_at, run_date - run_date)
                st.caption(f"Maya asked on {asked_at:%d %b at %H:%M} · waiting {interval.days}d "
                           f"{interval.seconds // 3600}h at the demo run.")
        if st.button("Approve and send", key=f"{m['id']}-send", type="primary"):
            try:
                via = approve_send(OUT, m["id"], text)
                st.session_state.notice = f"Approved and sent to {via}."
                st.rerun()
            except Exception as exc:
                if isinstance(exc, ValueError):
                    st.error(str(exc))
                else:
                    st.error("Delivery failed. Check the sender configuration; no successful send was recorded.")
if not drafts:
    st.caption("No drafts waiting for approval.")

heading("Needs your decision", "FIONA  /  These items need judgement, not another automated match.")
needs = [i for i in state["items"] if i["status"] in {"review", "fiona"}]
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
for item in state["items"]:
    if item["status"] in {"open", "waiting_on_us"} and item.get("queue") != "additional":
        item_detail(item)

heading("Cleared overnight", "Receipts matched by amount, date and merchant or card. VAT flags remain for Tom.")
for item in state["items"]:
    if item["status"] == "cleared":
        item_detail(item)

additional = {i["id"]: i for i in state["items"] if i.get("queue") == "additional" and i["status"] in {"open", "waiting_on_us"}}
if additional:
    heading(f"Additional open items · {len(additional)}",
            "Unmatched and still open; not included in the current seven-question chase batch.")
    picker = st.selectbox("Inspect an additional open item", list(additional),
                          format_func=lambda ident: f"{day(additional[ident]['date'])} · {item_title(additional[ident])}")
    source_detail(additional[picker]["source"], f"additional-{picker}")
    st.dataframe([{"Date": i["date"], "Payee": i["payee"], "Amount": money(i["amount"]),
                   "Status": i["status"], "Source": i["source"]["file"] + " · " +
                   " / ".join(f"{k} {v}" for k, v in i["source"].items() if k != "file")}
                  for i in additional.values()], hide_index=True)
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
