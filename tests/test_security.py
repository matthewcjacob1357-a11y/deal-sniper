"""First-batch security: login next, rate limit, client IP, CSRF, headers, SSRF, listing URL schemes, eBay signatures."""
import base64, json, os, sys
from urllib.parse import urlparse

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from test_filters_and_search_sort import client  # noqa: F401

import conftest
from dealsniper import alerts, fetch
from dealsniper.ebay_notify import BadSignature, verify
from dealsniper.fetch import Blocked


def test_safe_next_and_httpurl():
    import app as A
    with A.app.test_request_context("/"):
        assert A.safe_next("/watch/1") == "/watch/1"
        assert A.safe_next("https://evil.example/") == "/"
        assert A.safe_next("//evil.example") == "/"
        assert A.safe_next("/\\evil") == "/"
        assert A.safe_http_url("https://grailed.com/x") == "https://grailed.com/x"
        assert A.safe_http_url("javascript:alert(1)") == ""
        assert A.safe_http_url("data:text/html,x") == ""


def test_login_rejects_open_redirect_and_sets_cookie_flags(client, monkeypatch):
    c, _ = client
    import app as A
    monkeypatch.setattr(A, "ADMIN_PW", "s3cret-admin")
    c.get("/login")
    r = c.post("/login?next=https://evil.example/phish", data={"pw": "s3cret-admin"})
    assert r.status_code == 302
    loc = r.headers["Location"]
    assert urlparse(loc).path in ("/", "")
    assert "evil.example" not in loc
    cookie = r.headers.get("Set-Cookie", "")
    # session cookie is issued on login
    joined = " ".join(r.headers.getlist("Set-Cookie"))
    assert "HttpOnly" in joined and "SameSite=Lax" in joined


def test_login_is_rate_limited(client, monkeypatch):
    c, _ = client
    import app as A
    monkeypatch.setattr(A, "ADMIN_PW", "s3cret-admin")
    monkeypatch.setitem(A.LIMITS, "login", (3, 3600))
    c.get("/login")
    for _ in range(3):
        r = c.post("/login", data={"pw": "wrong"})
        assert r.status_code == 200 and b"Wrong password" in r.data
    last = c.post("/login", data={"pw": "s3cret-admin"})
    assert last.status_code == 200
    assert b"Too many login attempts" in last.data


def test_client_ip_ignores_x_forwarded_for(client):
    c, _ = client
    import app as A
    with A.app.test_request_context("/", headers={"X-Forwarded-For": "1.2.3.4", "CF-Connecting-IP": "9.9.9.9"},
                                    environ_base={"REMOTE_ADDR": "8.8.8.8"}):
        assert A.client_ip() == "9.9.9.9"
    with A.app.test_request_context("/", headers={"X-Forwarded-For": "1.2.3.4"},
                                    environ_base={"REMOTE_ADDR": "8.8.8.8"}):
        assert A.client_ip() == "8.8.8.8"


def test_csrf_required_on_post(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(conftest, "CSRF_INJECT", False)
    r = c.post("/shipping", data={"country": "GB"})
    assert r.status_code == 400
    html = c.get("/shipping").get_data(as_text=True)
    assert 'name="csrf_token"' in html
    tok = html.split('name="csrf_token" value="', 1)[1].split('"', 1)[0]
    ok = c.post("/shipping", data={"country": "GB", "csrf_token": tok})
    assert ok.status_code == 302


def test_logout_is_post(client):
    c, _ = client
    assert c.get("/logout").status_code == 405


def test_security_headers_on_html(client):
    c, _ = client
    r = c.get("/")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert "Content-Security-Policy" in r.headers
    assert "unsafe-inline" in r.headers["Content-Security-Policy"]
    https = c.get("/", headers={"X-Forwarded-Proto": "https"})
    assert "max-age=" in https.headers.get("Strict-Transport-Security", "")


def test_listing_pages_drop_javascript_urls(client):
    c, db = client
    with db.conn() as cx:
        cx.execute("UPDATE listings SET url=?, image=? WHERE id=?",
                   ("javascript:alert(1)", "javascript:alert(1)", "Poshmark-1"))
    html = c.get("/").get_data(as_text=True)
    assert "javascript:alert(1)" not in html
    assert 'href=""' not in html
    html_w = c.get("/watch/1").get_data(as_text=True)
    assert "javascript:alert(1)" not in html_w
    assert 'href=""' not in html_w
    feed = c.get("/feed.json").get_json()
    bad = [d for d in feed["deals"] if d.get("url") == "javascript:alert(1)" or d.get("image") == "javascript:alert(1)"]
    assert bad == []


def test_fetch_blocks_loopback(monkeypatch):
    monkeypatch.delenv("LOCAL_DEV", raising=False)
    with pytest.raises(Blocked):
        fetch.get("http://127.0.0.1/", check_robots=False, gap=0, ttl=0)


def test_webhook_post_blocks_loopback(monkeypatch):
    monkeypatch.delenv("LOCAL_DEV", raising=False)
    with pytest.raises(Exception):
        alerts._post("http://127.0.0.1/hook", {"ok": True})


def test_ebay_signature_roundtrip():
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    priv = ec.generate_private_key(ec.SECP256R1())
    pem = priv.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    body = b'{"notification":{"data":{"username":"gone"}}}'
    sig = priv.sign(body, ec.ECDSA(hashes.SHA1()))
    header = base64.b64encode(json.dumps({
        "alg": "ecdsa", "kid": "test-kid", "digest": "SHA1",
        "signature": base64.b64encode(sig).decode(),
    }).encode()).decode()
    assert verify(body, header, get_key=lambda kid: pem.decode())
    with pytest.raises(BadSignature):
        verify(body + b"x", header, get_key=lambda kid: pem.decode())
    with pytest.raises(BadSignature):
        verify(body, "", get_key=lambda kid: pem.decode())


def test_boot_requires_secrets_when_database_url_set():
    import subprocess, textwrap
    env = os.environ.copy()
    env["DATABASE_URL"] = "postgres://example.invalid/db"
    env.pop("DS_SECRET_KEY", None)
    env.pop("DS_IP_SALT", None)
    env["DS_TRANSLATE_BACKFILL"] = "0"
    env["DS_TRANSLATE_REMOTE"] = "0"
    code = "import app"
    r = subprocess.run([sys.executable, "-c", code], cwd=os.path.dirname(os.path.dirname(__file__)),
                       env=env, capture_output=True, text=True)
    assert r.returncode != 0
    assert "DS_SECRET_KEY" in (r.stderr + r.stdout)
