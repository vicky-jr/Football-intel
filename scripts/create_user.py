"""Provision a Football Intel account locally without putting passwords in shell history.

Run: python scripts/create_user.py
The script uses the configured FOOTBALL_INTEL_DB_PATH (or the local default).
It creates a standard user account; role and MFA provisioning are not implemented.
"""
from __future__ import annotations

import getpass
import os

from app.services.auth_store import AuthStore


def main() -> int:
    email = input("Account email: ").strip()
    display_name = input("Display name: ").strip()
    password = getpass.getpass("Password (12+ characters): ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        print("Passwords do not match.")
        return 2

    store = AuthStore(
        os.getenv("FOOTBALL_INTEL_DB_PATH", "data/football_intel.sqlite3")
    )
    try:
        user = store.register_user(email, password, display_name)
    except ValueError as exc:
        print(f"Account was not created: {exc}")
        return 2

    print("Account created.")
    print(f"User ID: {user['user_id']}")
    print(f"Email: {user['email']}")
    print("The password was not written to the terminal or a command-line argument.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
