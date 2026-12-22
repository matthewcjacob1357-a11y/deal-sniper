"""Verify eBay Marketplace Account Deletion POSTs (X-EBAY-SIGNATURE).

eBay signs each notification. The header is Base64 JSON with kid + signature.
The public key comes from the Notification API and is cached for about an hour.
Invalid or missing signatures must not blank seller names.
"""
import base64, json, os, threading, time, urllib.error, urllib.parse, urllib.request

from .fetch import Blocked

API = "https://api.ebay.com/commerce/notification/v1/public_key/"
_keys = {}
_lock = threading.Lock()
KEY_TTL = 3600


class BadSignature(Exception):
    """Notification is missing a valid eBay signature."""


def _decode_header(raw):
    raw = (raw or "").strip()
    if not raw:
        raise BadSignature("missing signature")
    try:
        data = json.loads(base64.b64decode(raw))
    except (ValueError, json.JSONDecodeError) as e:
        raise BadSignature("malformed signature") from e
    if not isinstance(data, dict) or not data.get("kid") or not data.get("signature"):
        raise BadSignature("malformed signature")
    return data


def fetch_public_key(kid, timeout=15):
    """PEM public key for this kid, cached. Uses the app OAuth token."""
    kid = str(kid).strip()
    now = time.time()
    with _lock:
        hit = _keys.get(kid)
        if hit and now - hit[0] < KEY_TTL:
            return hit[1]
    from .sources import _ebay_token, ebay_enabled
    if not ebay_enabled():
        raise BadSignature("eBay keys are not configured")
    url = API + urllib.parse.quote(kid, safe="")
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + _ebay_token(timeout),
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = json.load(r)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, Blocked) as e:
        raise BadSignature("could not load eBay public key") from e
    pem = (payload.get("key") or "").strip()
    if "BEGIN PUBLIC KEY" not in pem:
        raise BadSignature("eBay public key was unusable")
    with _lock:
        _keys[kid] = (time.time(), pem)
        if len(_keys) > 32:
            oldest = min(_keys, key=lambda k: _keys[k][0])
            _keys.pop(oldest, None)
    return pem


def verify(raw_body, signature_header, get_key=None):
    """Raise BadSignature unless the header signs raw_body. get_key is injectable in tests."""
    meta = _decode_header(signature_header)
    pem = (get_key or fetch_public_key)(meta["kid"])
    try:
        sig = base64.b64decode(meta["signature"])
    except (ValueError, TypeError) as e:
        raise BadSignature("malformed signature") from e
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        key = serialization.load_pem_public_key(pem.encode() if isinstance(pem, str) else pem)
        digest = (meta.get("digest") or "SHA1").upper().replace("-", "")
        hash_alg = hashes.SHA1() if digest in ("SHA1", "SHA") else hashes.SHA256()
        key.verify(sig, raw_body if isinstance(raw_body, (bytes, bytearray)) else bytes(raw_body or b""),
                   ec.ECDSA(hash_alg))
    except BadSignature:
        raise
    except Exception as e:
        raise BadSignature("signature mismatch") from e
    return True


def clear_key_cache():
    with _lock:
        _keys.clear()
