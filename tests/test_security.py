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


def _admin(client, monkeypatch):
    import app as A
    monkeypatch.setattr(A, "ADMIN_PW", "s3cret-admin")
    with client.session_transaction() as s:
        s["admin"] = True
    return A


def test_public_healthz_is_only_ok(client, monkeypatch):
    c, _ = client
    assert c.get("/healthz").get_json() == {"ok": True}
    _admin(c, monkeypatch)
    detail = c.get("/healthz").get_json()
    assert detail["ok"] is True and "rss_mb" in detail and "peak_rss_mb" in detail


def test_watch_mutations_require_owner_or_admin(client, monkeypatch):
    c, db = client
    import app as A
    starter = c.get("/watch/1").get_data(as_text=True)
    assert "Scan now" not in starter and "Add reference" not in starter
    assert c.post("/watch/1/scan").status_code == 403
    assert c.post("/watch/1/refs", data={"image_url": "https://example.com/a.jpg"}).status_code == 403
    with A.app.test_request_context("/", environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        owner = A.ip_hash()
    wid = db.save_watch({"name": "Mine", "sources": {"grailed": {"paths": ["maison-margiela"]}},
                         "resell_platform": "grailed", "created_by": owner})
    page = c.get(f"/watch/{wid}").get_data(as_text=True)
    assert "Scan now" in page and "Add reference" in page
    monkeypatch.setattr(A, "start_scan", lambda w: True)
    assert c.post(f"/watch/{wid}/scan").status_code == 302
    assert c.post(f"/watch/{wid}/refs", data={"image_url": "http://127.0.0.1/x.jpg"}).status_code == 302
    other = c.post(f"/watch/{wid}/scan", environ_base={"REMOTE_ADDR": "8.8.8.8"})
    assert other.status_code == 403
    _admin(c, monkeypatch)
    assert "Scan now" in c.get("/watch/1").get_data(as_text=True)
    assert c.post("/watch/1/scan").status_code == 302


def test_global_anonymous_scan_and_live_search_caps(client, monkeypatch):
    c, db = client
    import app as A
    monkeypatch.setitem(A.GLOBAL_LIMITS, "scan", (1, 3600))
    monkeypatch.setitem(A.GLOBAL_LIMITS, "live_search", (1, 3600))
    monkeypatch.setattr(A, "start_scan", lambda w: True)
    with A.app.test_request_context("/", environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        owner = A.ip_hash()
    wid = db.save_watch({"name": "Mine", "sources": {}, "resell_platform": "grailed", "created_by": owner})
    assert c.post(f"/watch/{wid}/scan").status_code == 302
    again = c.post(f"/watch/{wid}/scan")
    assert again.status_code == 302
    assert b"scan limit for this hour" in c.get(f"/watch/{wid}").data
    monkeypatch.setattr(A.search, "text_live", lambda plan: ([], {"status": {}, "embedded": 0, "t_total": 0}))   # no network
    first = c.post("/search", data={"mode": "live", "hint": "margiela"})
    assert first.status_code == 200
    second = c.post("/search", data={"mode": "live", "hint": "margiela"})
    assert b"busy on the free server" in second.data
    indexed = c.post("/search", data={"mode": "indexed", "hint": "margiela"})
    assert b"busy on the free server" not in indexed.data


def test_webhook_urls_require_https_and_discord_host():
    with pytest.raises(Exception):
        alerts.check_webhook("http://example.com/hook")
    with pytest.raises(Exception):
        alerts.check_webhook("https://example.com/hook", discord=True)
    alerts.check_webhook("https://discord.com/api/webhooks/1/abc", discord=True)
    alerts.check_webhook("https://ntfy.sh/deal-sniper-test")


def test_production_ebay_challenge_needs_fixed_endpoint():
    import subprocess
    env = os.environ.copy()
    env["RENDER"] = "1"
    env["DS_SECRET_KEY"] = "test-secret-key"
    env["DS_IP_SALT"] = "test-ip-salt"
    env["EBAY_VERIFICATION_TOKEN"] = "dealsniper_verification_token_0123456789"
    env.pop("EBAY_DELETION_ENDPOINT", None)
    env.pop("DATABASE_URL", None)
    env["DS_TRANSLATE_BACKFILL"] = "0"
    env["DS_TRANSLATE_REMOTE"] = "0"
    code = (
        "import app\n"
        "c = app.app.test_client()\n"
        "r = c.get('/ebay/account-deletion?challenge_code=abc')\n"
        "assert r.status_code == 404, r.status_code\n"
    )
    r = subprocess.run([sys.executable, "-c", code], cwd=os.path.dirname(os.path.dirname(__file__)),
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout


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
