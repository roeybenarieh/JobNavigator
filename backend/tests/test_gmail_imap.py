"""gmail_imap: the IMAP calls the poller makes, against the Gmail fake (gmail_support.py)."""
import email
import imaplib
from email import policy

import pytest

from backend.email_monitor import gmail_imap
from backend.tests.gmail_support import gmail, message  # noqa: F401 (fixture)

ADDRESS = "me@gmail.com"
PASSWORD = "abcdabcdabcdabcd"
QUERY = 'in:anywhere newer_than:3d ((from:"corp.com") OR (subject:"interview")) -subject:"newsletter"'


@pytest.fixture
def mailbox(gmail):
    gmail.add_account(ADDRESS, PASSWORD, [
        message("18c0000000000001", subject="Old"),
        message("18c0000000000002", subject="Interview invite", body="Let's talk on Monday."),
        message("18c0000000000003", subject="Rejection"),
    ])
    return gmail


def test_a_refused_password_is_a_login_rejection(mailbox):
    with pytest.raises(gmail_imap.LoginRejected) as e:
        gmail_imap.connect(ADDRESS, "wrong-password")
    assert "AUTHENTICATIONFAILED" in str(e.value)


def test_an_unreachable_server_is_reported_as_unreachable(mailbox):
    mailbox.unreachable = True
    with pytest.raises(gmail_imap.Unreachable, match="gmail unreachable"):
        gmail_imap.connect(ADDRESS, PASSWORD)


def test_a_server_that_drops_the_connection_on_greeting_is_unreachable(monkeypatch):
    def dropped():
        raise imaplib.IMAP4.abort("socket error: EOF")
    monkeypatch.setattr(gmail_imap, "_open_ssl", dropped)
    with pytest.raises(gmail_imap.Unreachable):
        gmail_imap.connect(ADDRESS, PASSWORD)


def test_check_login_signs_in_and_out_again(mailbox):
    gmail_imap.check_login(ADDRESS, PASSWORD)
    assert ("LOGIN", ADDRESS) in mailbox.log and mailbox.log[-1] == ("LOGOUT",)


def test_the_search_is_sent_as_gmail_raw_with_the_query_unchanged(mailbox):
    gmail_imap.fetch_new_mail(ADDRESS, PASSWORD, QUERY, set())
    assert ("SEARCH X-GM-RAW", QUERY) in mailbox.log


def test_a_non_ascii_query_is_sent_as_a_literal(mailbox):
    query = 'in:anywhere subject:"ראיון"'
    gmail_imap.fetch_new_mail(ADDRESS, PASSWORD, query, set())
    assert ("SEARCH X-GM-RAW", query) in mailbox.log


def test_all_mail_is_found_by_its_special_use_flag_even_when_localized(mailbox):
    mailbox.all_mail = "[Gmail]/Alle Nachrichten"
    gmail_imap.fetch_new_mail(ADDRESS, PASSWORD, QUERY, set())
    assert ("SELECT", "[Gmail]/Alle Nachrichten", True) in mailbox.log


def test_messages_are_read_with_body_peek(mailbox):
    gmail_imap.fetch_new_mail(ADDRESS, PASSWORD, QUERY, set())
    assert ("FETCH BODY.PEEK", "3") in mailbox.log and ("FETCH BODY.PEEK", "2") in mailbox.log


def test_the_message_id_is_the_hex_id_the_gmail_api_used(mailbox):
    listing = gmail_imap.fetch_new_mail(ADDRESS, PASSWORD, QUERY, set())
    assert {m.msgid for m in listing.mails} == {"18c0000000000001", "18c0000000000002", "18c0000000000003"}


def test_sender_subject_and_body_come_from_the_message(mailbox):
    listing = gmail_imap.fetch_new_mail(ADDRESS, PASSWORD, QUERY, set())
    mail = next(m for m in listing.mails if m.msgid == "18c0000000000002")
    assert mail.subject == "Interview invite"
    assert mail.from_header == "Recruiter <recruiter@corp.com>"
    assert "Let's talk on Monday." in mail.body


def test_processed_messages_are_skipped_without_being_read(mailbox):
    listing = gmail_imap.fetch_new_mail(ADDRESS, PASSWORD, QUERY, {"18c0000000000002"})
    assert "18c0000000000002" not in {m.msgid for m in listing.mails}
    assert ("FETCH BODY.PEEK", "2") not in mailbox.log


def test_only_the_newest_twenty_matches_are_read_newest_first(mailbox):
    mailbox.add_account(ADDRESS, PASSWORD, [message(f"18c{i:013x}") for i in range(25)])
    listing = gmail_imap.fetch_new_mail(ADDRESS, PASSWORD, QUERY, set())
    assert listing.found == 20 and len(listing.mails) == 20
    assert listing.mails[0].msgid == f"18c{24:013x}"


def test_a_refused_search_is_a_mailbox_error(mailbox):
    mailbox.search_answer = "NO"
    with pytest.raises(gmail_imap.MailboxError):
        gmail_imap.fetch_new_mail(ADDRESS, PASSWORD, QUERY, set())


def test_a_label_is_created_once_and_put_on_its_messages(mailbox):
    gmail_imap.apply_labels(ADDRESS, PASSWORD, [
        ("18c0000000000002", "JobNavigator/Interview"),
        ("18c0000000000003", "JobNavigator/Interview"),
    ])
    assert [e for e in mailbox.log if e[0] == "CREATE"] == [("CREATE", "JobNavigator/Interview")]
    labels = {m["msgid"]: m["labels"] for m in mailbox.accounts[ADDRESS]["messages"]}
    assert labels[int("18c0000000000002", 16)] == {"JobNavigator/Interview"}
    assert labels[int("18c0000000000003", 16)] == {"JobNavigator/Interview"}
    assert labels[int("18c0000000000001", 16)] == set()


def test_a_refused_label_does_not_raise(mailbox):
    mailbox.store_answer = "NO"
    gmail_imap.apply_labels(ADDRESS, PASSWORD, [("18c0000000000002", "JobNavigator/Rejected")])
    assert ("STORE", 2, "JobNavigator/Rejected") in mailbox.log


def test_message_text_prefers_plain_text_and_strips_html_when_there_is_none():
    alternative = email.message_from_bytes(
        b"Content-Type: multipart/alternative; boundary=b\r\n\r\n--b\r\n"
        b"Content-Type: text/html\r\n\r\n<p>Hi <b>there</b></p>\r\n--b\r\n"
        b"Content-Type: text/plain\r\n\r\nHi plain\r\n--b--\r\n", policy=policy.default)
    assert gmail_imap.message_text(alternative).strip() == "Hi plain"
    html_only = email.message_from_bytes(
        b"Content-Type: text/html\r\n\r\n<p>Hi <b>there</b></p>\r\n", policy=policy.default)
    text = gmail_imap.message_text(html_only)
    assert "Hi" in text and "<p>" not in text


def test_imap_login_verifies_the_server_certificate_and_hostname(monkeypatch):
    import ssl

    def connect(host, port, *, ssl_context, timeout):
        assert ssl_context.check_hostname
        assert ssl_context.verify_mode == ssl.CERT_REQUIRED

    monkeypatch.setattr(gmail_imap.imaplib, "IMAP4_SSL", connect)
    gmail_imap._open_ssl()
