"""Reviewed exception drafting adapted from Priyam/Pawa's pawa_step2.py."""

import json
import os
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from .records import bank, card_pdf, safe_path


QUESTION_PATTERNS = {
    "cash purpose": r"(?:What (?:was|did you use) (?:this|the) cash (?:used )?for|(?:Could|Can|Would) you (?:tell us|confirm) what (?:this|the) cash was (?:used )?for)",
    "payment purpose": r"(?:What was this payment for|Do you recognise this payment|(?:Could|Can|Would) you (?:tell us|confirm) what this payment was for)",
    "documentary proof": r"(?:Could|Can|Would) you (?:send|share|forward) (?:us )?(?:a|the) (?:receipt|invoice|receipt or invoice|receipt or other proof)(?: for this payment)?",
    "email follow-up": r"(?:Any luck (?:finding (?:the receipt|it) )?in your emails|(?:Could|Can|Would) you (?:check|look in) your emails for (?:the receipt|an invoice))",
}
CODEX_ENV = {"PATH", "HOME", "CODEX_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "LANG", "LC_ALL"}
TEXT = {"type": "string"}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"], "properties": {
    "items": {"type": "array", "items": {"type": "object", "additionalProperties": False,
              "required": ["finding_ids", "text"], "properties": {
                  "finding_ids": {"type": "array", "items": TEXT}, "text": TEXT}}},
}}


def enabled():
    return os.environ.get("CHASE_AI") == "codex"


def exception_slot(item, question, subject, number):
    if item.get("reask"):
        intent = "documentary proof"
    elif question.endswith("Any luck in your emails?"):
        intent = "email follow-up"
    elif item["kind"] == "cash_withdrawal":
        intent = "cash purpose"
    elif item["kind"] == "unexplained_payment":
        intent = "payment purpose"
    else:
        return None
    prefix = f"{subject}. "
    if question.startswith(prefix):
        return {"id": item["id"], "intent": intent, "number": number, "prefix": prefix, "fallback": question}


def request(slots):
    findings = [{"id": slot["id"], "intent": slot["intent"]} for slot in slots]
    return ("For each finding, write one short British English question matching its intent. Do not include "
            "figures, dates, references, names, links or any other facts; code provides the statement details. "
            "Do not use tools or send anything. Return one item with one finding ID and its question per finding.\n\n"
            + json.dumps(findings, indent=2))


def source_issues(root, cache, state, item_ids):
    @lru_cache(maxsize=None)
    def transactions(file):
        path = safe_path(root, file)
        if not path:
            return []
        if path.suffix.lower() == ".csv":
            return list(bank(root, path))
        if path.suffix.lower() == ".pdf":
            return list(card_pdf(root, path, cache))
        return []

    items = {item["id"]: item for item in state["items"]}
    for ident in item_ids:
        item = items.get(ident)
        if not item or item["status"] != "open":
            yield {"id": ident, "reason": "The item is no longer open; reprocess the inbox."}
            continue
        try:
            loc = item["source"]
            ok = any(tx["id"] == item["transaction_id"] and tx["source"] == loc and tx["amount"] < 0
                     and -tx["amount"] == item["amount"] and tx["date"] == item["date"]
                     and tx["counterparty"] == item["payee"] and tx["card"] == item["card"]
                     and tx["currency"] == item["currency"]
                     for tx in transactions(loc["file"]))
        except (OSError, RuntimeError, KeyError, ValueError, subprocess.SubprocessError):
            ok = False
        if not ok:
            yield {"id": ident, "reason": "The statement row or page did not reproduce this payment."}


def codex_question(prompt):
    executable = shutil.which("codex")
    if not executable:
        raise ValueError("Codex CLI is unavailable; install it and sign in to use AI wording.")
    exe = str(Path(executable).resolve())
    env = {key: os.environ[key] for key in CODEX_ENV if key in os.environ}
    with TemporaryDirectory(prefix="chase-ai-") as folder:
        workspace = Path(folder)
        schema = workspace/"schema.json"
        output = workspace/"response.json"
        schema.write_text(json.dumps(SCHEMA), encoding="utf-8")
        command = [exe, "exec", "--sandbox", "read-only", "--ephemeral", "--ignore-user-config",
                   "--disable", "shell_tool", "--disable", "apps", "--disable", "multi_agent",
                   "--disable", "multi_agent_v2", "--skip-git-repo-check", "--color", "never",
                   "--output-schema", str(schema), "--output-last-message", str(output), "-"]
        try:
            result = subprocess.run(command, input=prompt, text=True, encoding="utf-8", cwd=workspace, env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, check=False)
            if not result.returncode and output.is_file() and output.stat().st_size <= 20_480:
                return json.loads(output.read_text(encoding="utf-8"))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    raise ValueError("Codex did not return usable wording; the rule-based draft remains available.")


def reviewed_wording(root, cache, state, item_ids, slots, prompt):
    issues = list(source_issues(root, cache, state, item_ids))
    if issues:
        return {}, issues, True
    try:
        payload = codex_question(prompt)
    except ValueError as exc:
        return {}, [{"id": slot["id"], "reason": str(exc)} for slot in slots], False
    rows = payload.get("items", []) if isinstance(payload, dict) else []
    rows = rows if isinstance(rows, list) else []
    expected = [[slot["id"]] for slot in slots]
    if any(not isinstance(row, dict) or row.get("finding_ids") not in expected for row in rows):
        return {}, [{"id": slot["id"], "reason": "Codex returned an unexpected finding ID."} for slot in slots], False
    accepted = {}
    for slot in slots:
        ident = slot["id"]
        choices = [row.get("text") for row in rows if row["finding_ids"] == [ident]]
        question = choices[0].strip() if len(choices) == 1 and isinstance(choices[0], str) else ""
        if re.fullmatch(QUESTION_PATTERNS[slot["intent"]] + r"\?", question, re.I):
            accepted[ident] = question
        else:
            issues.append({"id": ident, "reason": "Codex did not return exactly one supported question for this finding."})
    return accepted, issues, False
