"""A stand-in for imap.gmail.com for the Gmail tests.

One mailbox per account, with Gmail's special folder flags and the extensions the poller
uses: X-GM-RAW search (the query is recorded so tests can assert on it), X-GM-MSGID, BODY.PEEK
fetches and X-GM-LABELS. Anything else is an AssertionError, so the tests fail loudly when
the poller asks Gmail for something it should not. `log` records each command; passwords
are checked at LOGIN and never recorded.
"""
import imaplib
import re

import pytest

from backend.email_monitor import gmail_imap


def unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return re.sub(r"\\(.)", r"\1", value[1:-1])
    return value


def message(msgid_hex: str, *, sender="Recruiter <recruiter@corp.com>", subject="Update",
            body="Thanks for applying."):
    raw = (f"From: {sender}\r\nSubject: {subject}\r\n"
           f"Content-Type: text/plain; charset=utf-8\r\n\r\n{body}\r\n").encode("utf-8")
    return {"msgid": int(msgid_hex, 16), "raw": raw, "labels": set()}


class FakeGmail:
    def __init__(self):
        self.accounts = {}          # address -> {"password", "messages", "labels"}
        self.all_mail = "[Gmail]/All Mail"
        self.search_answer = "OK"   # "NO" makes every SEARCH fail
        self.store_answer = "OK"    # "NO" makes every STORE fail
        self.unreachable = False    # True: opening the connection fails
        self.literal = None
        self.user = None
        self.log = []

    def add_account(self, address, password, messages=()):
        msgs = list(messages)
        for uid, msg in enumerate(msgs, 1):
            msg["uid"] = uid
        self.accounts[address] = {"password": password, "messages": msgs, "labels": set()}
        return self

    @property
    def account(self):
        return self.accounts[self.user]

    # ── session ──────────────────────────────────────────────────────────────

    def login(self, user, password):
        self.log.append(("LOGIN", user))
        account = self.accounts.get(user)
        if account is None or account["password"] != password:
            raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials (Failure)")
        self.user = user
        return "OK", [b"LOGIN completed"]

    def logout(self):
        self.log.append(("LOGOUT",))
        self.user = None
        return "BYE", [b"LOGOUT"]

    def shutdown(self):
        pass

    # ── mailboxes ────────────────────────────────────────────────────────────

    def list(self, directory="", pattern="*"):
        rows = [b'(\\HasNoChildren) "/" "INBOX"',
                f'(\\HasNoChildren \\All) "/" "{self.all_mail}"'.encode()]
        rows += [f'(\\HasNoChildren) "/" "{name}"'.encode() for name in sorted(self.account["labels"])]
        return "OK", rows

    def select(self, mailbox, readonly=False):
        self.log.append(("SELECT", unquote(mailbox), readonly))
        return "OK", [b"1"]

    def create(self, mailbox):
        self.account["labels"].add(unquote(mailbox))
        self.log.append(("CREATE", unquote(mailbox)))
        return "OK", [b"CREATE completed"]

    # ── messages ─────────────────────────────────────────────────────────────

    def uid(self, command, *args):
        if command == "SEARCH":
            return self._search(args)
        if command == "FETCH":
            return self._fetch(*args)
        if command == "STORE":
            return self._store(*args)
        raise AssertionError(f"unexpected UID {command}")

    def _search(self, args):
        if args[0] == "X-GM-MSGID":
            self.log.append(("SEARCH X-GM-MSGID", int(args[1])))
            hits = [m for m in self.account["messages"] if m["msgid"] == int(args[1])]
        else:
            if args[0] == "CHARSET":
                query = self.literal.decode("utf-8")
                self.literal = None
            else:
                query = unquote(args[1])
            self.log.append(("SEARCH X-GM-RAW", query))
            if self.search_answer != "OK":
                return self.search_answer, [b"search refused"]
            hits = self.account["messages"]
        return "OK", [" ".join(str(m["uid"]) for m in hits).encode()]

    def _fetch(self, uids, what):
        wanted = [int(u) for u in uids.split(",")]
        by_uid = {m["uid"]: m for m in self.account["messages"]}
        if what == "(X-GM-MSGID)":
            self.log.append(("FETCH X-GM-MSGID", uids))
            return "OK", [f"{u} (UID {u} X-GM-MSGID {by_uid[u]['msgid']})".encode()
                          for u in wanted if u in by_uid]
        if what == "(BODY.PEEK[])":
            self.log.append(("FETCH BODY.PEEK", uids))
            m = by_uid[int(uids)]
            return "OK", [(f"{m['uid']} (UID {m['uid']} BODY[] {{{len(m['raw'])}}}".encode(), m["raw"]),
                           b")"]
        raise AssertionError(f"unexpected FETCH {what}")

    def _store(self, uid, flag, labels):
        if flag != "+X-GM-LABELS":
            raise AssertionError(f"unexpected STORE {flag}")
        name = unquote(labels.strip("()"))
        self.log.append(("STORE", int(uid), name))
        if self.store_answer != "OK":
            return self.store_answer, [b"store refused"]
        m = next(m for m in self.account["messages"] if m["uid"] == int(uid))
        m["labels"].add(name)
        return "OK", [b"STORE completed"]


@pytest.fixture
def gmail(monkeypatch):
    fake = FakeGmail()

    def open_ssl():
        if fake.unreachable:
            raise OSError("gmail unreachable")
        return fake

    monkeypatch.setattr(gmail_imap, "_open_ssl", open_ssl)
    return fake
