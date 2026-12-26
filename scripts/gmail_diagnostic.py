#!/usr/bin/env python3
"""Check the Gmail App Password before discovery spends a run on it.

The most common failure in this repository is not the scraper: it is a revoked or
mis-copied Gmail App Password, which surfaces as
`[AUTHENTICATIONFAILED] Invalid credentials (Failure)`. Google invalidates every App
Password when the account password changes or 2-Step Verification is turned off, and
the value must be the 16-character password with no spaces.

This script opens the inbox read-only, counts recent Naukri alerts, and prints the exact
fix when the mailbox refuses the credentials. It never marks mail read and never sends.

    python scripts/gmail_diagnostic.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.modules.email_parser import EmailAuthError, EmailParser  # noqa: E402


def main() -> int:
    parser = EmailParser()
    if not parser.enabled:
        print("::error title=Gmail configuration missing::"
              "GMAIL_ADDRESS and GMAIL_APP_PASSWORD must both be set")
        print("Add both as repository secrets: Settings → Secrets and variables → Actions.")
        return 1
    account = parser.gmail_user
    masked = account[:3] + "***" + account[account.find("@"):] if "@" in account else "***"
    password = parser.gmail_app_password
    if " " in password:
        print("::warning title=App Password contains spaces::"
              "Google shows the password in groups of four; remove the spaces before saving it")
    if len(password) != 16:
        print(f"::warning title=App Password length is {len(password)}::"
              "a Gmail App Password is exactly 16 characters — this looks like the account "
              "password rather than an App Password")
    try:
        if not parser.connect():
            print(f"::error title=Gmail connection failed::{parser.errors[-1]}")
            return 1
        emails = parser.search_naukri_emails(days_back=1, max_emails=30)
        print(f"✅ Read-only login OK for {masked}")
        print(f"✅ Inbox opened read-only; {len(emails)} Naukri alert email(s) in the last 24 h")
        if not emails:
            print("ℹ️ No Naukri alerts in the last 24 h — the mailbox is fine, there was nothing to read")
        return 0
    except EmailAuthError as error:
        print(f"::error title=Gmail rejected the App Password::{error}")
        print(EmailAuthError.FIX)
        return 1
    except Exception as error:  # noqa: BLE001 - report, never traceback into the log
        print(f"::error title=Gmail check failed::{type(error).__name__}: {error}")
        return 1
    finally:
        parser.disconnect()


if __name__ == "__main__":
    raise SystemExit(main())
