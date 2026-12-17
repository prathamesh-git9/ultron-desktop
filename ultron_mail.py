"""Give Ultron access to your Gmail accounts (read, search, draft, send-with-approval).

    python ultron_mail.py setup          add accounts (asks for a Gmail app password, hidden)
    python ultron_mail.py list           show connected accounts
    python ultron_mail.py remove <email> disconnect one
    python ultron_mail.py get <email>    print a password (used by himalaya, not by you)

Passwords live in Windows Credential Manager (encrypted to your Windows login), never in a
file. Ultron reads mail through the himalaya CLI, whose config this script writes.
"""
from __future__ import annotations

import getpass
import imaplib
import json
import os
import re
import sys
from pathlib import Path

import keyring

SERVICE = "ultron-mail"
HERE = Path(__file__).resolve().parent
PY = HERE / ".venv" / "Scripts" / "python.exe"
ACCOUNTS = Path(os.environ["LOCALAPPDATA"]) / "hermes-control" / "mail_accounts.json"
HIMALAYA_CFG = Path(os.environ["APPDATA"]) / "himalaya" / "config.toml"
# himalaya runs password commands through cmd.exe and mangles quoted paths with spaces,
# so it calls this launcher, which lives at a space-free path.
LAUNCHER = ACCOUNTS.parent / "mailpw.cmd"


def load() -> list[dict]:
    try:
        return json.loads(ACCOUNTS.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


def save(accts: list[dict]) -> None:
    ACCOUNTS.parent.mkdir(parents=True, exist_ok=True)
    ACCOUNTS.write_text(json.dumps(accts, indent=2), encoding="utf-8")
    write_himalaya(accts)


def toml_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_himalaya(accts: list[dict]) -> None:
    lines = ["# Written by hermes-control/ultron_mail.py. Passwords come from Windows",
             "# Credential Manager through the password command; none are stored here.", ""]
    LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
    LAUNCHER.write_text(f'@"{PY}" "{HERE / "ultron_mail.py"}" get %1\r\n', encoding="ascii")
    for i, a in enumerate(accts):
        cmd = f"{LAUNCHER} {a['email']}"
        lines += [
            f"[accounts.{a['name']}]",
            f"default = {'true' if i == 0 else 'false'}",
            f"email = {toml_str(a['email'])}",
            f"display-name = {toml_str(a.get('display', a['email'].split('@')[0]))}",
            'imap.server = "imap.gmail.com"',
            f"imap.sasl.plain.username = {toml_str(a['email'])}",
            f"imap.sasl.plain.password.command = {toml_str(cmd)}",
            'smtp.server = "smtp.gmail.com"',
            f"smtp.sasl.plain.username = {toml_str(a['email'])}",
            f"smtp.sasl.plain.password.command = {toml_str(cmd)}",
            'mailbox.alias.inbox = "INBOX"',
            'mailbox.alias.sent = "[Gmail]/Sent Mail"',
            'mailbox.alias.drafts = "[Gmail]/Drafts"',
            'mailbox.alias.trash = "[Gmail]/Trash"',
            "",
        ]
    HIMALAYA_CFG.parent.mkdir(parents=True, exist_ok=True)
    HIMALAYA_CFG.write_text("\n".join(lines), encoding="utf-8")


def check_login(email: str, password: str) -> str | None:
    try:
        m = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=20)
        m.login(email, password)
        m.select("INBOX", readonly=True)
        n = len((m.search(None, "UNSEEN")[1][0] or b"").split())
        m.logout()
        return f"ok, {n} unread in the inbox"
    except imaplib.IMAP4.error as e:
        print(f"  Gmail refused the login: {e}")
    except OSError as e:
        print(f"  Could not reach Gmail: {e}")
    return None


def setup() -> None:
    print(__doc__.split("\n\n")[0])
    print("\nYou need a Gmail *app password* for each account (not your normal password):")
    print("  1. Turn on 2-Step Verification: https://myaccount.google.com/signinoptions/twosv")
    print("  2. Create an app password:      https://myaccount.google.com/apppasswords")
    print("     (name it 'Ultron'; Google shows 16 letters once)\n")
    accts = load()
    while True:
        try:
            email = input("Gmail address (Enter to finish): ").strip().lstrip("﻿").lower()
        except EOFError:
            break
        if not email:
            break
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email):
            print("  That doesn't look like an email address.")
            continue
        pw = getpass.getpass("  App password (hidden as you type): ").replace(" ", "")
        print("  Checking with Gmail...")
        result = check_login(email, pw)
        if not result:
            print("  Not saved. Check the app password and try again.\n")
            continue
        keyring.set_password(SERVICE, email, pw)
        name = re.sub(r"[^a-z0-9]+", "_", email.split("@")[0]).strip("_") or "mail"
        accts = [a for a in accts if a["email"] != email]
        if any(a["name"] == name for a in accts):
            name += f"_{len(accts)}"
        accts.append({"name": name, "email": email})
        save(accts)
        print(f"  Connected {email} as '{name}' ({result}).\n")
    print("\nConnected accounts:", ", ".join(a["email"] for a in load()) or "none")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "setup"
    if cmd == "get":
        pw = keyring.get_password(SERVICE, sys.argv[2].lower())
        if pw is None:
            sys.exit(f"no password stored for {sys.argv[2]}")
        print(pw)
    elif cmd == "list":
        for a in load():
            print(f"{a['name']:20} {a['email']}")
    elif cmd == "remove":
        email = sys.argv[2].lower()
        try:
            keyring.delete_password(SERVICE, email)
        except keyring.errors.PasswordDeleteError:
            pass
        save([a for a in load() if a["email"] != email])
        print(f"removed {email}")
    else:
        setup()


if __name__ == "__main__":
    main()
