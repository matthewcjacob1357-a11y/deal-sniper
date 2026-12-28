"""Test isolation: no network translation, no background backfill thread, clean translation caches per test."""
import os

os.environ.setdefault("DS_TRANSLATE_BACKFILL", "0")
os.environ.setdefault("DS_TRANSLATE_REMOTE", "0")
os.environ.setdefault("LOCAL_DEV", "1")  # sandbox DNS may resolve public hosts into 198.18.0.0/15

import pytest

CSRF_INJECT = True


def _csrf_token_for(client):
    import secrets
    with client.session_transaction() as sess:
        tok = sess.get("_csrf")
        if not tok:
            tok = secrets.token_urlsafe(32)
            sess["_csrf"] = tok
        return tok


@pytest.fixture(autouse=True)
def _inject_csrf(monkeypatch):
    """Existing tests POST without a token; add one unless a test turns injection off."""
    from flask.testing import FlaskClient
    orig = FlaskClient.open

    def wrapped(self, *args, **kwargs):
        method = (kwargs.get("method") or "GET").upper()
        path = args[0] if args else kwargs.get("path") or ""
        if hasattr(path, "path"):
            path = path.path
        path = str(path or "")
        if CSRF_INJECT and method in ("POST", "PUT", "PATCH", "DELETE") and not path.startswith("/ebay/"):
            tok = _csrf_token_for(self)
            headers = dict(kwargs.get("headers") or {})
            if kwargs.get("json") is not None:
                headers.setdefault("X-CSRF-Token", tok)
                kwargs["headers"] = headers
            else:
                data = kwargs.get("data")
                if isinstance(data, dict):
                    data = dict(data)
                    data.setdefault("csrf_token", tok)
                    kwargs["data"] = data
                elif data is None:
                    kwargs["data"] = {"csrf_token": tok}
                    headers.setdefault("X-CSRF-Token", tok)
                    kwargs["headers"] = headers
                else:
                    headers.setdefault("X-CSRF-Token", tok)
                    kwargs["headers"] = headers
        return orig(self, *args, **kwargs)

    monkeypatch.setattr(FlaskClient, "open", wrapped)
    yield


@pytest.fixture(autouse=True)
def _translate_isolated():
    from dealsniper import translate
    translate.reset()
    prev = translate.REMOTE
    translate.REMOTE = False
    yield
    translate.REMOTE = prev
    translate.reset()
