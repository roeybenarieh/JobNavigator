"""Gmail over IMAP with an app password (MT-19): sign in, search, read and label mail.

Talks to imap.gmail.com:993 over implicit TLS. The search is Gmail's own `X-GM-RAW`, so the
query is the same string the Gmail web search takes. Messages are read with BODY.PEEK, so
reading never marks them as read. Labels are IMAP mailboxes, applied with `X-GM-LABELS`.
`X-GM-MSGID` is the decimal form of the hex id the Gmail API used, so the processed-message
ids the earlier OAuth poller stored still match.
"""
import email
import imaplib
import logging
import re
import ssl
from dataclasses import dataclass
from email import policy

logger = logging.getLogger("jobnavigator.gmail")

IMAP_HOST = "imap.gmail.com"
IMAP_PORT = 993
TIMEOUT = 30
ALL_MAIL = "[Gmail]/All Mail"  # used when LIST does not flag a mailbox \All
BATCH = 20  # newest matches read per run, as the API poller did

_LIST_LINE = re.compile(r'^\((?P<flags>[^)]*)\)\s+(?:"[^"]*"|NIL)\s+(?P<name>"(?:[^"\\]|\\.)*"|\S+)\s*$')


class LoginRejected(Exception):
    """Google refused the address or the app password."""


class Unreachable(Exception):
    """No usable IMAP session: DNS, the network, TLS or the server failed."""


class MailboxError(Exception):
    """Gmail answered NO or BAD to a command after sign-in."""


@dataclass
class NewMail:
    msgid: str  # hex, the id the Gmail API uses for the same message
    from_header: str
    subject: str
    body: str


@dataclass
class Listing:
    found: int  # matches read this run (at most BATCH)
    mails: list  # NewMail, newest first, without the ones already processed


def _open_ssl():
    return imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, ssl_context=ssl.create_default_context(), timeout=TIMEOUT)


def _logout(M) -> None:
    try:
        M.logout()
    except Exception:
        pass


def _text(err: Exception) -> str:
    if isinstance(err, OSError):
        return str(err)[:200]
    raw = err.args[0] if err.args else ""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    return str(raw)[:200]


def connect(address: str, app_password: str):
    """A signed-in session. LoginRejected when Google refuses it, Unreachable otherwise."""
    try:
        M = _open_ssl()
    except (OSError, imaplib.IMAP4.error) as e:
        raise Unreachable(_text(e)) from e
    try:
        M.login(address, app_password)
    except imaplib.IMAP4.abort as e:
        _logout(M)
        raise Unreachable(_text(e)) from e
    except imaplib.IMAP4.error as e:
        _logout(M)
        raise LoginRejected(_text(e)) from e
    except OSError as e:
        _logout(M)
        raise Unreachable(str(e)) from e
    return M


def check_login(address: str, app_password: str) -> None:
    _logout(connect(address, app_password))


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _list_rows(M) -> list:
    """(mailbox name, flags) for each LIST answer."""
    _typ, rows = M.list()
    out = []
    for row in rows or []:
        if not row:
            continue
        line = row.decode("utf-8", "replace") if isinstance(row, bytes) else str(row)
        m = _LIST_LINE.match(line)
        if m:
            name = m.group("name")
            if name.startswith('"'):
                name = re.sub(r"\\(.)", r"\1", name[1:-1])
            out.append((name, set(m.group("flags").split())))
    return out


def _all_mail(M) -> str:
    """The All Mail mailbox by its \\All flag, so a localized Gmail still finds it."""
    for name, flags in _list_rows(M):
        if "\\All" in flags:
            return name
    return ALL_MAIL


def _select_all_mail(M, readonly: bool) -> None:
    typ, _ = M.select(_quote(_all_mail(M)), readonly=readonly)
    if typ != "OK":
        raise MailboxError("could not open All Mail")


def _search(M, query: str) -> list:
    """UIDs of the messages the Gmail search matches, oldest first."""
    if query.isascii():
        typ, data = M.uid("SEARCH", "X-GM-RAW", _quote(query))
    else:
        M.literal = query.encode("utf-8")
        typ, data = M.uid("SEARCH", "CHARSET", "UTF-8", "X-GM-RAW")
    if typ != "OK":
        raise MailboxError("search failed")
    return [u.decode() for u in ((data[0] if data else None) or b"").split()]


def _message_ids(M, uids: list) -> dict:
    """{uid: hex message id} for the given UIDs."""
    if not uids:
        return {}
    typ, data = M.uid("FETCH", ",".join(uids), "(X-GM-MSGID)")
    if typ != "OK":
        raise MailboxError("could not read message ids")
    ids = {}
    for item in data or []:
        if not isinstance(item, bytes):
            continue
        uid = re.search(rb"UID (\d+)", item)
        mid = re.search(rb"X-GM-MSGID (\d+)", item)
        if uid and mid:
            ids[uid.group(1).decode()] = format(int(mid.group(1)), "x")
    return ids


def _body_bytes(M, uid: str) -> bytes:
    typ, data = M.uid("FETCH", uid, "(BODY.PEEK[])")
    if typ != "OK":
        raise MailboxError("could not read a message")
    for item in data or []:
        if isinstance(item, tuple) and item[1] is not None:
            return item[1]
    raise MailboxError("a message came back without its body")


def fetch_new_mail(address: str, app_password: str, query: str, processed_ids: set) -> Listing:
    """The newest matches of `query` that are not in `processed_ids`, read without marking them
    as read. Raises LoginRejected, Unreachable or MailboxError."""
    M = connect(address, app_password)
    try:
        _select_all_mail(M, readonly=True)
        newest = list(reversed(_search(M, query)[-BATCH:]))
        ids = _message_ids(M, newest)
        mails = []
        for uid in newest:
            msgid = ids.get(uid)
            if msgid is None or msgid in processed_ids:
                continue
            try:
                msg = email.message_from_bytes(_body_bytes(M, uid), policy=policy.default)
            except MailboxError as e:
                logger.warning(f"Could not read Gmail message {msgid}: {e}")
                continue
            mails.append(NewMail(msgid=msgid, from_header=str(msg.get("From", "")),
                                 subject=str(msg.get("Subject", "")), body=message_text(msg)))
        return Listing(found=len(newest), mails=mails)
    finally:
        _logout(M)


def _uid_for(M, msgid: str):
    typ, data = M.uid("SEARCH", "X-GM-MSGID", str(int(msgid, 16)))
    if typ != "OK":
        return None
    found = ((data[0] if data else None) or b"").split()
    return found[0].decode() if found else None


def apply_labels(address: str, app_password: str, assignments: list) -> None:
    """Put each (message id, label) on its message, creating a label the first time it is used.
    A refused label is logged and the rest still apply."""
    M = connect(address, app_password)
    try:
        _select_all_mail(M, readonly=False)
        known = {name for name, _flags in _list_rows(M)}
        for msgid, label in assignments:
            try:
                if label not in known:
                    typ, _ = M.create(_quote(label))
                    if typ != "OK":
                        raise MailboxError(f"could not create label {label}")
                    known.add(label)
                uid = _uid_for(M, msgid)
                if uid is None:
                    continue
                typ, _ = M.uid("STORE", uid, "+X-GM-LABELS", "(" + _quote(label) + ")")
                if typ != "OK":
                    raise MailboxError(f"could not label {label}")
            except MailboxError as e:
                logger.warning(f"Could not label Gmail message {msgid}: {e}")
    finally:
        _logout(M)


def message_text(msg) -> str:
    """The plain text of a parsed message, or its HTML with the tags stripped when it has none."""
    plain = _part_text(msg, "plain")
    if plain:
        return plain
    html = _part_text(msg, "html")
    if not html:
        return ""
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "head"]):
            tag.decompose()
        return soup.get_text(separator="\n", strip=True)
    except Exception:
        return re.sub(r"<[^>]+>", "", html).strip()


def _part_text(msg, subtype: str) -> str:
    for part in msg.walk():
        if part.is_multipart() or part.get_content_type() != f"text/{subtype}":
            continue
        if part.get_content_disposition() == "attachment":
            continue
        try:
            return part.get_content()
        except Exception:
            payload = part.get_payload(decode=True) or b""
            return payload.decode("utf-8", "replace")
    return ""
