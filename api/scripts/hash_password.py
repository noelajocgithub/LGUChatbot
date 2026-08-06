#!/usr/bin/env python3
"""Generate the argon2 hash for ``ADMIN_PASSWORD_HASH`` (§2.7, §14.3).

    python api/scripts/hash_password.py                # prompt, no echo
    python api/scripts/hash_password.py --write-env    # prompt and update .env
    ... | python api/scripts/hash_password.py --stdin  # non-interactive

**There is deliberately no ``--password`` flag.** A password passed as a command
argument is visible to every user on the machine via ``ps`` and is written to
the shell history file — the two places a credential should never land. The
prompt uses ``getpass``, so nothing is echoed to the terminal either.

The plaintext is never printed, logged, or written to disk. Only the hash is.
"""

from __future__ import annotations

import argparse
import getpass
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "api"))

from app.auth import hash_password, password_warnings, verify_password  # noqa: E402

ENV_PATH = REPO_ROOT / ".env"
KEY = "ADMIN_PASSWORD_HASH"


def read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    first = getpass.getpass("Admin password: ")
    second = getpass.getpass("Confirm password: ")
    if first != second:
        print("passwords do not match", file=sys.stderr)
        raise SystemExit(1)
    return first


def upsert_env(path: Path, key: str, value: str) -> str:
    """Set ``key`` in a .env file, preserving every other line.

    Returns "created", "updated" or "unchanged". Rewriting the whole file from a
    template would silently discard operator edits, so the existing content is
    kept and only the one line is replaced.
    """
    line = f"{key}={value}"
    if not path.exists():
        path.write_text(line + "\n", encoding="utf-8")
        path.chmod(0o600)
        return "created"

    original = path.read_text(encoding="utf-8")
    pattern = re.compile(rf"^{re.escape(key)}=.*$", re.M)
    if pattern.search(original):
        updated = pattern.sub(line, original)
        if updated == original:
            return "unchanged"
    else:
        updated = original.rstrip("\n") + "\n" + line + "\n"
    path.write_text(updated, encoding="utf-8")
    path.chmod(0o600)
    return "updated"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stdin", action="store_true", help="read the password from stdin")
    parser.add_argument(
        "--write-env", action="store_true", help=f"write {KEY} into {ENV_PATH.name}"
    )
    parser.add_argument("--quiet", "-q", action="store_true", help="print only the hash")
    args = parser.parse_args()

    password = read_password(args.stdin)
    if not password:
        print("password must not be empty", file=sys.stderr)
        return 1

    digest = hash_password(password)

    # Prove the hash round-trips before the operator relies on it.
    if not verify_password(password, digest):
        print("internal error: generated hash failed verification", file=sys.stderr)
        return 1

    if args.quiet:
        print(digest)
    else:
        for warning in password_warnings(password):
            print(f"warning: password {warning}", file=sys.stderr)
        print(f"\n{KEY}={digest}\n")

    if args.write_env:
        action = upsert_env(ENV_PATH, KEY, digest)
        if not args.quiet:
            print(f"{action} {ENV_PATH} (mode 600)")
            print("Reminder: .env is gitignored and must never be committed.")

    # Drop the reference promptly. Python strings are immutable so this is not a
    # secure wipe, only good hygiene against an accidental later reference.
    del password
    return 0


if __name__ == "__main__":
    sys.exit(main())
