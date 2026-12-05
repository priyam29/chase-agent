import json
import os
import re
import smtplib
import ssl
import urllib.parse
import urllib.request
from email.message import EmailMessage
from typing import Protocol


class Sender(Protocol):
    def send(self, message: dict) -> str: ...


class LocalSender:
    destination = "Local test outbox"
    def __init__(self, out):
        self.path = out / "local-delivery.jsonl"

    def send(self, message):
        if self.path.exists():
            with self.path.open(encoding="utf-8") as file:
                if any(json.loads(line)["id"] == message["id"] for line in file):
                    return "Local test outbox"
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps({k: message[k] for k in ("id", "text", "approved_by", "sent_at")},
                                  ensure_ascii=False) + "\n")
        return "Local test outbox"


def recipient():
    target = os.environ.get("TEST_RECIPIENT", "").strip().removeprefix("whatsapp:")
    allowlist = {v.strip().removeprefix("whatsapp:") for v in os.environ.get("TEST_RECIPIENT_ALLOWLIST", "").split(",")}
    if not target or target.casefold().endswith(".test") or target not in allowlist:
        raise ValueError("Set TEST_RECIPIENT to an explicitly allowlisted test inbox or phone; .test addresses are not delivered.")
    return target


class EmailSender:
    @property
    def destination(self):
        target = recipient()
        if not re.fullmatch(r"[^@,;<>\s]+@[^@,;<>\s]+\.[^@,;<>\s]+", target):
            raise ValueError("TEST_RECIPIENT must be one test inbox.")
        return target

    def send(self, message):
        target = self.destination
        mail = EmailMessage()
        mail["Subject"] = "[Chase Agent test] Approved WhatsApp draft"
        mail["From"] = os.environ["SMTP_FROM"]
        mail["To"] = target
        mail.set_content(message["text"])
        with smtplib.SMTP_SSL(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", 465)),
                              timeout=15, context=ssl.create_default_context()) as smtp:
            if os.environ.get("SMTP_USER"):
                smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
            smtp.send_message(mail)
        return target


class WhatsAppSender:
    @property
    def destination(self):
        target = recipient()
        if not re.fullmatch(r"\+[1-9]\d{7,14}", target):
            raise ValueError("TEST_RECIPIENT must be one E.164 test phone.")
        return target

    def send(self, message):
        import base64
        target = self.destination
        sid, token = os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"]
        if not re.fullmatch(r"AC[0-9a-fA-F]{32}", sid):
            raise ValueError("TWILIO_ACCOUNT_SID is invalid.")
        data = urllib.parse.urlencode({"From": os.environ["TWILIO_WHATSAPP_FROM"],
                                       "To": f"whatsapp:{target}", "Body": message["text"]}).encode()
        auth = base64.b64encode(f"{sid}:{token}".encode()).decode()
        request = urllib.request.Request(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
                                         data=data, headers={"Authorization": f"Basic {auth}"})
        with urllib.request.urlopen(request, timeout=15) as response:
            response.read()
        return target


def selected_sender(out):
    mode = os.environ.get("CHASE_SENDER", "local").lower()
    if mode == "local":
        return LocalSender(out)
    if mode == "email":
        return EmailSender()
    if mode == "whatsapp":
        return WhatsAppSender()
    raise ValueError("CHASE_SENDER must be local, email or whatsapp.")
