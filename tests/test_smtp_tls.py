import ssl
from unittest.mock import MagicMock

from chase.send import EmailSender


def test_smtp_verifies_certificate_and_hostname(monkeypatch):
    monkeypatch.setenv("TEST_RECIPIENT", "team@example.com")
    monkeypatch.setenv("TEST_RECIPIENT_ALLOWLIST", "team@example.com")
    monkeypatch.setenv("SMTP_FROM", "chase@example.com")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.delenv("SMTP_USER", raising=False)
    smtp = MagicMock()
    monkeypatch.setattr("chase.send.smtplib.SMTP_SSL", smtp)

    EmailSender().send({"text": "Test chase"})

    context = smtp.call_args.kwargs.get("context")
    assert context is not None
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname
