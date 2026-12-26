"""Gmail per account over IMAP with an app password (MT-19). Rules and storage:
backend/email_monitor/gmail_auth.py; the IMAP calls: backend/email_monitor/gmail_imap.py.

- GET  /gmail/status      {status: connected | none | expired, address}
- POST /gmail/connect     body {address, app_password}. Signs in to Google once; nothing is
                          stored until Google accepts. 400 invalid_address | missing_app_password,
                          400 login_rejected (Google's words in `message`), 502 imap_unreachable.
- POST /gmail/disconnect  clears the caller's address and app password.
"""
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.accounts.settings import member_account
from backend.email_monitor import gmail_auth, gmail_imap
from backend.models.db import get_db

router = APIRouter(prefix="/gmail", tags=["gmail"])


class ConnectBody(BaseModel):
    address: str = ""
    app_password: str = ""


def _error(status: int, code: str, message: str = "") -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": code, "message": message})


@router.get("/status", summary="Gmail connection of the current account")
def gmail_status(db: Session = Depends(get_db)):
    return gmail_auth.status(db)


@router.post("/connect", summary="Connect the current account's Gmail with an app password")
def gmail_connect(body: ConnectBody, db: Session = Depends(get_db)):
    try:
        address, password = gmail_auth.validate(body.address, body.app_password)
    except gmail_auth.InputError as e:
        return _error(400, e.reason)
    try:
        gmail_imap.check_login(address, password)
    except gmail_imap.LoginRejected as e:
        # A 401 tells the dashboard to prompt for the install password.
        return _error(400, "login_rejected", str(e))
    except gmail_imap.Unreachable as e:
        return _error(502, "imap_unreachable", str(e))
    gmail_auth.store_credentials(db, member_account(db), address, password)
    return gmail_auth.status(db)


@router.post("/disconnect", summary="Forget the current account's Gmail credentials")
def gmail_disconnect(db: Session = Depends(get_db)):
    gmail_auth.clear_credentials(db, member_account(db))
    return gmail_auth.status(db)
