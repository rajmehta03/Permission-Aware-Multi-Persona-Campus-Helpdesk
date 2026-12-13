"""Shared test fixtures."""
import pytest


@pytest.fixture(autouse=True)
def _isolate_rate_limit_windows():
    """Each test starts with empty rate-limit windows (isolation between tests; limits stay on)."""
    from backend.security import rate_limit
    rate_limit.login_failures.clear()
    rate_limit.requests.clear()
    yield


@pytest.fixture(scope="session", autouse=True)
def _remove_test_conversations():
    """Chat API tests store real conversation rows. Remove the ones created during this test
    session so demo accounts' history stays clean. (Conversations created by hand in a running
    app during a test run would be removed too.)"""
    from datetime import datetime, timedelta, timezone
    start = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=2)
    yield
    try:
        from backend.database.connection import SessionLocal
        from backend.database.models import Conversation, ConversationMessage
        with SessionLocal() as db:
            ids = [c[0] for c in db.query(Conversation.conversation_id).filter(Conversation.created_at >= start)]
            if ids:
                db.query(ConversationMessage).filter(ConversationMessage.conversation_id.in_(ids)).delete(
                    synchronize_session=False)
                db.query(Conversation).filter(Conversation.conversation_id.in_(ids)).delete(synchronize_session=False)
                db.commit()
    except Exception:
        pass
