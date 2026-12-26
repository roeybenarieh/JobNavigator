"""Gmail per account (MT-19): the address and app password each account connects, and the
"expired" marker that stops polling once Google refuses the password.

- `gmail_address` and `gmail_app_password` (settings section 'gmail', own_always: a member's
  own row, never inherited or copied; the password is redacted by GET /api/settings and in
  exports). The owner's live in the install row, a member's in its own row.
- `gmail_token_status` (hidden, never served or exported): "expired:<fingerprint>" once Google
  refuses the password. The marker applies only while that password is stored, so a new
  password clears it by itself.
- `gmail_refresh_token` is the OAuth token of the earlier version. Nothing reads it now;
  connecting or disconnecting clears it.
"""
import hashlib
import re
import uuid
from typing import Optional

from backend.accounts.settings import _account_row, get_setting, install_row, member_account, put_setting

ADDRESS_KEY = "gmail_address"
PASSWORD_KEY = "gmail_app_password"
LEGACY_TOKEN_KEY = "gmail_refresh_token"
STATUS_KEY = "gmail_token_status"

_ADDRESS = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class InputError(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def validate(address: str, app_password: str) -> tuple:
    """(address, app password) with the spaces Google shows in an app password removed.
    InputError('invalid_address' | 'missing_app_password') otherwise."""
    address = (address or "").strip()
    if not _ADDRESS.match(address):
        raise InputError("invalid_address")
    password = re.sub(r"\s+", "", app_password or "")
    if not password:
        raise InputError("missing_app_password")
    return address, password


def fingerprint(secret: str) -> str:
    return hashlib.sha256((secret or "").encode()).hexdigest()[:16]


def target(db) -> Optional[uuid.UUID]:
    """Row a write for the current account goes to (None = the install row, the owner)."""
    return member_account(db)


def credentials(db) -> tuple:
    """(address, app password) the current account connected; ('', '') when none."""
    return (get_setting(db, ADDRESS_KEY) or "").strip(), (get_setting(db, PASSWORD_KEY) or "").strip()


def is_expired(db, password: str) -> bool:
    return (get_setting(db, STATUS_KEY) or "") == f"expired:{fingerprint(password)}"


def mark_expired(db, password: str) -> None:
    put_setting(db, STATUS_KEY, f"expired:{fingerprint(password)}", account_id=target(db),
                description="Gmail app password state (auto-managed)")
    db.commit()


def _clear(db, key: str, account_id) -> None:
    row = install_row(db, key) if account_id is None else _account_row(db, account_id, key)
    if row is not None and row.value:
        row.value = ""


def status(db) -> dict:
    """GET /api/gmail/status for the current account."""
    address, password = credentials(db)
    if not (address and password):
        state = "none"
    elif is_expired(db, password):
        state = "expired"
    else:
        state = "connected"
    return {"status": state, "address": address or None}


def store_credentials(db, account_id: Optional[uuid.UUID], address: str, password: str) -> None:
    """Save a connected account's address and app password (None = the owner's install row)."""
    put_setting(db, ADDRESS_KEY, address, account_id=account_id,
                description="Gmail address of the app password (connected in Settings)")
    put_setting(db, PASSWORD_KEY, password, account_id=account_id,
                description="Gmail app password (connected in Settings)")
    _clear(db, LEGACY_TOKEN_KEY, account_id)
    _clear(db, STATUS_KEY, account_id)
    db.commit()


def clear_credentials(db, account_id: Optional[uuid.UUID]) -> None:
    for key in (ADDRESS_KEY, PASSWORD_KEY, LEGACY_TOKEN_KEY, STATUS_KEY):
        _clear(db, key, account_id)
    db.commit()


def connected_member_ids(db) -> set:
    """Members with a stored app password that is not marked expired (system read)."""
    from backend.accounts.context import unscoped
    from backend.models.db import Setting
    with unscoped():
        rows = db.query(Setting.account_id, Setting.key, Setting.value).filter(
            Setting.account_id.isnot(None), Setting.key.in_([PASSWORD_KEY, STATUS_KEY])).all()
    passwords, marks = {}, {}
    for acc, key, value in rows:
        (passwords if key == PASSWORD_KEY else marks)[acc] = (value or "").strip()
    return {acc for acc, password in passwords.items()
            if password and marks.get(acc, "") != f"expired:{fingerprint(password)}"}
