"""Regression: gmail_client top-level errors propagate so tracked_run marks JobRun failed."""
import pytest


@pytest.mark.asyncio
async def test_check_emails_propagates_service_error(monkeypatch):
    """When something inside check_emails raises, it should re-raise (not swallow) so tracked_run marks the JobRun failed instead of completed."""
    from backend.email_monitor import gmail_auth, gmail_client

    # Get past the "no password" and "refused" early-outs without a database.
    monkeypatch.setattr(gmail_auth, "credentials", lambda db: ("me@gmail.com", "pw"))
    monkeypatch.setattr(gmail_auth, "is_expired", lambda db, password: False)

    # Force failure INSIDE the try block: the processed-id loader runs inside the top-level try.
    def broken_loader(*a, **kw):
        raise RuntimeError("simulated gmail service failure")

    monkeypatch.setattr(gmail_client, "_load_processed_ids", broken_loader)

    # Stub activity log to avoid DB writes — it's imported locally inside the except block.
    import backend.activity as _activity
    monkeypatch.setattr(_activity, "log_activity", lambda *a, **kw: None, raising=False)

    with pytest.raises(RuntimeError, match="simulated gmail"):
        await gmail_client.check_emails()
