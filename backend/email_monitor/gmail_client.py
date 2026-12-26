"""Gmail poller: reads recruiter responses and updates application statuses.

MT-19: runs per account (scheduler: `gmail_account_ids()`), each with its own address and app
password (`gmail_auth.credentials`) and its own processed-id state (`gmail_processed_ids`, an
own_always setting). The IMAP calls are in gmail_imap.py; this module decides what each
message means."""
import asyncio
import json
import logging
import re
from datetime import datetime, timezone

from backend.models.db import SessionLocal, Application
from backend.accounts.settings import get_setting, set_setting
from backend.email_monitor import gmail_auth, gmail_imap
from backend.email_monitor.response_parser import classify_email

logger = logging.getLogger("jobnavigator.gmail")


def _extract_email_domain(from_header: str) -> str:
    """Extract domain from email From header."""
    if "<" in from_header and ">" in from_header:
        email = from_header.split("<")[1].split(">")[0]
    else:
        email = from_header
    parts = email.split("@")
    return parts[1].lower() if len(parts) > 1 else ""


def _load_processed_ids(db) -> set:
    """Load previously processed Gmail message IDs from settings."""
    raw = get_setting(db, "gmail_processed_ids")
    if raw:
        try:
            return set(json.loads(raw))
        except (json.JSONDecodeError, TypeError):
            pass
    return set()


def _save_processed_ids(db, processed_ids: set):
    """Save processed Gmail message IDs to settings (keep last 500)."""
    id_list = list(processed_ids)[-500:]
    set_setting(db, "gmail_processed_ids", json.dumps(id_list),
                description="Processed Gmail message IDs for dedup (auto-managed)")
    db.commit()


def _build_gmail_query(db) -> str:
    """Build Gmail search query from settings — sender patterns + subject keywords + exclusions."""
    import json as _json

    senders_raw = get_setting(db, "email_gmail_query_senders")
    sender_patterns = []
    if senders_raw:
        try:
            sender_patterns = _json.loads(senders_raw)
        except _json.JSONDecodeError:
            pass
    sender_parts = []
    for s in sender_patterns:
        if s.startswith('@') or '.' in s and '@' not in s:
            sender_parts.append(f'from:{s}' if s.startswith('@') else f'from:@{s}')
        else:
            sender_parts.append(f'from:"{s}"')

    subjects_raw = get_setting(db, "email_gmail_query_subjects")
    subject_terms = []
    if subjects_raw:
        try:
            subject_terms = _json.loads(subjects_raw)
        except _json.JSONDecodeError:
            pass
    subject_parts = [f'subject:"{s}"' for s in subject_terms]

    exclusions_raw = get_setting(db, "email_gmail_query_exclusions")
    exclusion_terms = []
    if exclusions_raw:
        try:
            exclusion_terms = _json.loads(exclusions_raw)
        except _json.JSONDecodeError:
            pass
    exclusion_parts = [f'-subject:"{e}"' for e in exclusion_terms]

    # Combine: newer_than:3d ((from:senders) OR (subject:keywords)) -exclusions
    from_block = " OR ".join(sender_parts)
    subject_block = " OR ".join(subject_parts)

    # `in:anywhere` makes the search cover Trash and Spam, as the Gmail web search does, so a
    # rejection Gmail filed away is still found.
    parts = ["in:anywhere", "newer_than:3d"]
    if from_block and subject_block:
        parts.append(f"(({from_block}) OR ({subject_block}))")
    elif from_block:
        parts.append(f"({from_block})")
    elif subject_block:
        parts.append(f"({subject_block})")

    if exclusion_parts:
        parts.append(" ".join(exclusion_parts))

    return " ".join(parts)


def _get_active_apps_for_llm(db) -> list:
    """Build numbered list of active applications for LLM prompt."""
    active_statuses = ["applied", "interview"]
    apps = db.query(Application).filter(Application.status.in_(active_statuses)).all()
    result = []
    for i, app in enumerate(apps, 1):
        job = app.job
        if not job:
            continue
        applied_at = app.applied_at.strftime("%Y-%m-%d") if app.applied_at else "unknown"
        result.append({
            "index": i,
            "id": app.id,
            "company": job.company or "Unknown",
            "title": job.title or "Unknown",
            "status": app.status,
            "applied_at": applied_at,
        })
    return result


def _apply_email_to_app(db, matched_app, class_type: str, body: str, subject: str):
    """Apply phrase-classified email result to an application (existing logic extracted)."""
    snippet = body[:200] if body else subject[:200]
    matched_app.last_email_received = datetime.now(timezone.utc)
    matched_app.last_email_snippet = snippet

    from backend.models.db import record_transition, utcnow
    if class_type == "positive":
        # Positive recruiter response on an applied row -> interview.
        if matched_app.status == "applied":
            record_transition(matched_app, "interview", "email")
    elif class_type == "rejection":
        record_transition(matched_app, "rejected", "email")

    matched_app.updated_at = utcnow()
    db.commit()

    logger.info(f"Email classified as '{class_type}' for application {matched_app.id}")


def _apply_llm_result_to_app(db, matched_app, llm_result: dict, body: str, subject: str):
    """Apply LLM classification result to an application."""
    snippet = body[:200] if body else subject[:200]
    matched_app.last_email_received = datetime.now(timezone.utc)
    matched_app.last_email_snippet = snippet

    from backend.models.db import record_transition, utcnow
    new_status = llm_result["status"]

    # Only transition forward, never backward
    status_order = {"applied": 0, "interview": 1, "offer": 2, "rejected": 99}
    current_rank = status_order.get(matched_app.status, -1)
    new_rank = status_order.get(new_status, -1)

    if new_rank > current_rank:
        record_transition(matched_app, new_status, "email")

    matched_app.updated_at = utcnow()
    db.commit()

    logger.info(
        f"Email LLM: '{new_status}' (confidence {llm_result['confidence']}) "
        f"for application {matched_app.id}"
    )


LABEL_BY_STATUS = {"interview": "JobNavigator/Interview", "rejected": "JobNavigator/Rejected"}
LABEL_NO_CHANGE = "JobNavigator/NoChange"
LABEL_UNMATCHED = "JobNavigator/Unmatched"
CLASS_TO_STATUS = {"positive": "interview", "rejection": "rejected"}


async def check_emails():
    """Poll Gmail for recruiter responses and update application statuses. Each account reads its
    own mailbox with its own app password; no password, or one Google has refused, means no
    sign-in."""
    db = SessionLocal()
    try:
        address, password = gmail_auth.credentials(db)
        if not address or not password:
            logger.warning("No Gmail connected for this account, skipping email check")
            return
        if gmail_auth.is_expired(db, password):
            logger.info("Gmail app password for this account was refused, reconnect in Settings")
            return
        processed_ids = _load_processed_ids(db)
        query = _build_gmail_query(db)

        try:
            listing = await asyncio.to_thread(
                gmail_imap.fetch_new_mail, address, password, query, processed_ids)
        except gmail_imap.LoginRejected as e:
            logger.error(f"Gmail refused the app password: {e}")
            gmail_auth.mark_expired(db, password)
            return
        except gmail_imap.MailboxError as e:
            logger.error(f"Gmail list messages failed: {e}")
            return
        logger.info(f"Gmail: found {listing.found} messages from known domains")

        llm_calls_this_run = 0
        labels = []
        for mail in listing.mails:
            msg_id = mail.msgid
            from_header = mail.from_header
            subject = mail.subject
            body = mail.body

            sender_domain = _extract_email_domain(from_header)

            classification = classify_email(subject, body)
            class_type = classification["classification"]

            if class_type == "auto_reply":
                labels.append((msg_id, LABEL_NO_CHANGE))
                processed_ids.add(msg_id)
                continue

            if classification["confidence"] >= 0.8 and class_type in ("positive", "rejection"):
                matched_app = _match_email_to_application(db, from_header, subject, body, sender_domain)
                if matched_app:
                    _apply_email_to_app(db, matched_app, class_type, body, subject)
                    label = LABEL_BY_STATUS[CLASS_TO_STATUS[class_type]]
                else:
                    label = LABEL_UNMATCHED
                labels.append((msg_id, label))
                processed_ids.add(msg_id)
                continue

            # Low confidence or ambiguous — try LLM pass 2 (max 5 per run)
            from backend.email_monitor.response_parser import classify_email_llm
            if llm_calls_this_run >= 5:
                logger.info("LLM call limit reached (5), deferring remaining ambiguous emails to next run")
                continue
            active_apps = _get_active_apps_for_llm(db)
            llm_result = await classify_email_llm(from_header, subject, body, active_apps)
            llm_calls_this_run += 1
            await asyncio.sleep(2)  # Rate limit between LLM calls

            if llm_result:
                threshold = int(get_setting(db, "email_llm_confidence_threshold") or 70)

                if llm_result["confidence"] >= threshold and llm_result["status"] != "no_change":
                    match_idx = llm_result.get("match_index")
                    matched_app = None
                    matched_company = ""
                    if match_idx and 1 <= match_idx <= len(active_apps):
                        app_info = active_apps[match_idx - 1]
                        matched_company = app_info.get("company", "")
                        # A filtered query, not Query.get(): an identity-map hit skips
                        # the account criteria (MT-6).
                        matched_app = db.query(Application).filter(
                            Application.id == app_info["id"]).first()

                    # Guards against the LLM force-matching an email onto the wrong company's
                    # application (e.g. an Amazon email onto a Kpler application).
                    if matched_app and not _email_matches_company(
                        matched_company, from_header, subject, body, sender_domain
                    ):
                        logger.warning(
                            f"Email LLM matched app {matched_app.id} ({matched_company!r}) but "
                            f"sender {sender_domain!r} doesn't correspond — skipping status change"
                        )
                        matched_app = None

                    if matched_app:
                        _apply_llm_result_to_app(db, matched_app, llm_result, body, subject)
                        label = LABEL_BY_STATUS.get(llm_result["status"], LABEL_NO_CHANGE)
                    else:
                        label = LABEL_UNMATCHED
                    labels.append((msg_id, label))

                    # Status + confidence only — a summary paraphrasing the recruiter's email
                    # body is not something we want persisted in activity_log.
                    from backend.activity import log_activity
                    log_activity(
                        "email",
                        f"LLM classified email → {llm_result.get('status', '?')} "
                        f"(confidence: {llm_result['confidence']})",
                        db=db,
                    )
                else:
                    labels.append((msg_id, LABEL_NO_CHANGE))
                    from backend.activity import log_activity
                    log_activity(
                        "email",
                        f"LLM low confidence ({llm_result['confidence']}): status={llm_result.get('status', '?')}",
                        db=db,
                    )

            processed_ids.add(msg_id)

        if labels:
            try:
                await asyncio.to_thread(gmail_imap.apply_labels, address, password, labels)
            except Exception as e:
                logger.warning(f"Could not label Gmail messages: {e}")

        _save_processed_ids(db, processed_ids)

        from backend.activity import log_activity
        log_activity("email", f"Email check: {listing.found} messages found from known domains", db=db)
        db.commit()

    except Exception as e:
        logger.error(f"Email check failed: {e}")
        from backend.activity import log_activity
        log_activity("email", f"Email check failed: {e}")
        raise  # Let tracked_run / caller mark the JobRun as failed
    finally:
        db.close()


# Common legal/entity suffixes and filler words dropped when deriving a company's
# identifying tokens, so "Kpler Technologies Inc." matches on "kpler".
_COMPANY_SUFFIXES = {
    "inc", "llc", "ltd", "limited", "gmbh", "ag", "sa", "plc", "co", "corp",
    "corporation", "company", "technologies", "technology", "labs", "group",
    "holdings", "international", "the",
}


def _company_tokens(company: str) -> list:
    """Identifying tokens for a company name (drop entity suffixes + very short tokens)."""
    toks = [
        t for t in re.findall(r"[a-z0-9]+", (company or "").lower())
        if t not in _COMPANY_SUFFIXES and len(t) >= 3
    ]
    if not toks:  # name was all suffixes / short tokens — fall back to whatever we have
        toks = [t for t in re.findall(r"[a-z0-9]+", (company or "").lower()) if t]
    return toks


def _email_matches_company(company: str, from_header: str, subject: str,
                           body: str, sender_domain: str) -> bool:
    """True iff an email plausibly belongs to `company`, matching on From/domain/subject (authoritative)
    or the full company name in the body (weak fallback); job title is deliberately never used."""
    if not company or not company.strip():
        return False
    sender_text = f"{from_header or ''} {subject or ''}".lower()
    domain_slug = re.sub(r"[^a-z0-9]", "", (sender_domain or "").lower())
    for t in _company_tokens(company):
        # Word-boundary match in the human-readable sender/subject (so "Box" does not
        # match inside "inbox"), or a substring match in the collapsed sender domain.
        if re.search(rf"\b{re.escape(t)}\b", sender_text):
            return True
        if len(t) >= 4 and t in domain_slug:
            return True
    full = company.lower().strip()
    return full in (body or "").lower()


def _match_email_to_application(db, from_header: str, subject: str, body: str, sender_domain: str):
    """Match an email to an active application anchored on the sender; a body-only company
    match is used only as a fallback after every app is checked for a stronger sender match."""
    active_statuses = ["applied", "interview"]
    apps = db.query(Application).filter(Application.status.in_(active_statuses)).all()

    body_lower = (body or "").lower()
    body_fallback = None
    for app in apps:
        job = app.job
        if not job:
            continue
        company = job.company or ""
        # Strong: the company is named in the sender / subject.
        if _email_matches_company(company, from_header, subject, "", sender_domain):
            return app
        # Weak: the full company name appears only in the body — remember it, but keep
        # scanning in case a later app is a stronger (sender-based) match.
        if body_fallback is None and company.strip() and company.lower().strip() in body_lower:
            body_fallback = app
    return body_fallback
