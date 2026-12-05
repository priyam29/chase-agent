# Keane & Keith · Chase Desk

An offline, human-reviewed chase workflow for Larkhall Coffee Roasters. It finds payments without supporting evidence, drafts a numbered WhatsApp message, reads new replies and matches the actual receipt before clearing anything. Tom approves every outgoing message; Fiona handles unsupported claims, conflicts and advice requests. The client never needs a portal.

## Try it

Requires Python 3.10+, Poppler (`pdftotext`) and Tesseract with English data. On Debian/Ubuntu:

```sh
sudo apt-get install poppler-utils tesseract-ocr
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m chase run --client larkhall
streamlit run board/app.py
```

Open **http://localhost:8501**. No API key or internet access is needed after installation. The first run OCRs the supplied receipts; subsequent runs reuse the local content-hash cache.

1. **View before replies** shows seven numbered client-chase items. Expand any item to open its exact bank data row or card page and line.
2. **Process this-week replies** produces **2 needing a decision, 2 cleared, 4 waiting on Maya, 1 follow-up draft**. Expand Vauxhall Packaging or London Barista Supply to see the photo and extracted VAT. Missing supplier VAT numbers remain flagged for Tom.
3. **Approve** the cash-float explanation, or **Ask again** to return it to the chase. **Move to advice** sends the Steamline offer to the internal handoff file, not to the client.
4. Under **Waiting on Maya**, check what was sent and her last linked reply. Use **Nudge Maya** or **Nudge all waiting** to prepare one reminder in **Messages to approve**. Edit the message before **Approve and send**. By default delivery appears only in `data/out/local-delivery.jsonl`; no network request is made.

## Priyam’s Steps 1–4

1. **Find missing information** — `chase/find.py` reconciles statements; `chase/workbook.py` cross-checks Costs rows against receipt PDF references. The board labels these matches **candidate, not proof**. Use `python -m chase workbook --client larkhall` for the sourced cross-check as JSON.
2. **Draft the message** — `chase/ask.py` writes the numbered WhatsApp draft. To enable `chase/pawa.py` for optional wording on exceptional questions, start the board with `CHASE_AI=codex` and process replies (or run the CLI with the same variable). An installed, signed-in Codex CLI is required for AI wording. Fiona must review the exact request before generation; the draft still requires separate send approval. Without Codex, use the rule-based draft.
3. **Read replies and fill gaps** — `chase/read.py` imports Maya’s replies, matches documentary proof and fills supported fields. Unsupported explanations still go to Fiona.
4. **Check outputs and demo** — `chase/workflow.py` writes the outbox, W5, advice handoff and audit; `chase/send.py` handles approved test delivery. For the demo, open **View before replies**, then process the supplied replies and review the golden result. See [William’s exact example messages](docs/example-message-for-william.md).

## Use a fresh inbox

On the board, use **Upload new replies → Import and process**, or copy files into `${PACK_ROOT}/this-week/larkhall/`: WhatsApp exports and their photos into the same folder below `whatsapp/`, voice-note transcripts named after the audio file stem into `transcripts/`, and RFC 5322 files into `email/`. Supported new JPG, PNG or text-PDF proof can also be dropped in separately. CLI:

```sh
python -m chase find --client larkhall     # statement gaps only
python -m chase ask --client larkhall      # initial numbered draft
python -m chase read --client larkhall     # discover and process new replies
python -m chase run --client larkhall      # full pipeline
python -m pytest -q
```

For a facts-only draft, upload `fixtures/larkhall/wa_question.txt`. For another advice request, upload `fixtures/larkhall/wa_advice.txt`. Upload `wa_receipts.txt` and its two JPGs from the same directory to see two further proof matches. These are demo-only, not pack records. Enable **Audit log and working papers** to download the W5 query CSV and digest. The digest is generated on each run; it is not emailed or scheduled automatically.

Environment variables: `PACK_ROOT` (default `data/demo`), `CHASE_OUT` (default `data/out`) and `CHASE_CACHE` (default `data/cache`). Use a fresh `CHASE_OUT` for a clean demo or for a different period. Do not expose the local board directly to the public Internet: Fiona and Tom are workflow roles in this single-workspace demo, not authenticated accounts.

Set `CHASE_BOARD_URL` to the board URL recipients can open. It controls the generated digest’s **Open the board** link and defaults to `http://localhost:8501`.

To try the full attachment before replies, unpack the ZIP and set `PACK_ROOT` to the folder containing `clients/`, `firm/`, and `this-week/`:

```sh
export PACK_ROOT=/absolute/path/to/unpacked/pack
export CHASE_OUT="$HOME/chase-full-pack-out"
python -m chase run --client larkhall --baseline
streamlit run board/app.py
```

Choose **Process this-week replies** to load the replies. Bank CSV and reply text imports support UTF-8, Windows-1252 and UTF-16 with a BOM.

### Optional test delivery

Copy `.env.example` to `.env`, set values for a phone or inbox **you control**, and export them before launching Streamlit (`set -a; source .env; set +a`). Use `CHASE_SENDER=email` for SMTP-over-TLS or `CHASE_SENDER=whatsapp` for a joined Twilio WhatsApp sandbox. The board shows `TEST_RECIPIENT`; it must match an entry in the comma-separated `TEST_RECIPIENT_ALLOWLIST`. Pack addresses ending in `.test` are refused. If delivery is uncertain, check the test inbox or phone, then choose **Mark delivered** or **Mark not delivered**. Neither action sends anything; any replacement draft needs approval. The supplied demo uses local delivery; external delivery has not been verified.

### Boundaries

- Every unexplained payment stays in the open-items list. The first chase batch starts with cash withdrawals and unidentified online debit payments, then prioritizes larger card payments across distinct merchants. The seven-question limit applies to this batch, not to which payments are listed. All other unmatched payments are in **Additional open items** with their original sources. The finder does not read Tom’s query-list answer key.
- Card spend from 21–30 November is not inferred: the statement to 20 December is missing. VAT treatment, accounting entries, formal advice, and filing always remain with the firm.
- Rule-based classification and local OCR intentionally favor conservative matching. Unreadable or ambiguous files do not clear transactions. No speech-to-text or generative model is required. The demo calendar is fixed at the sample run time (7 Dec 2026).

Data: selected, unmodified files from **Keane & Keith synthetic data, Alfrd**, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). See `data/demo/LICENSE` and `SPEC.md`.
