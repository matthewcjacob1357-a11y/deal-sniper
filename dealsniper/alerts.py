"""Alert delivery: Discord webhook, generic JSON webhook, and an always-on JSON
feed (/feed.json) that a phone shortcut, ntfy, or a routine can poll. Webhook
URLs are secrets: they live in the settings table / env and are never shown in
full in the UI or logs."""
import json, os, time, urllib.request

from . import db


def _post(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "DealSniper/0.1"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status


def mask(url):
    return (url[:28] + "…" + url[-4:]) if url and len(url) > 40 else ("set" if url else "")


def _price_line(l):
    a = l.get("auction") if isinstance(l.get("auction"), dict) else None
    if a and a.get("ends_at"):
        left = max(0, int(a["ends_at"] - time.time()))
        return (f"**~${l['price']:,.0f}** est. final (bid ${a.get('bid') or 0:,.0f}, {a.get('bids') or 0} bids, "
                f"ends in {left // 3600}h {left % 3600 // 60}m)")
    return f"**${l['price']:,.0f}**"


def discord_payload(watch, l, m, v=None):
    return {"username": "Deal Sniper", "embeds": [{
        "title": f"{l['title'][:200]}",
        "url": l["url"],
        "description": (_price_line(l) + f" on {l['platform']} vs market **${m['market']:,.0f}** "
                        f"({m['discount']*100:.0f}% under)\n"
                        f"Net flip on {m['sell_on']}: **${m['net_profit']:,.0f}** ({m['roi']*100:.0f}% ROI) · "
                        f"confidence {m['confidence']*100:.0f}% · score {m['score']}"),
        "footer": {"text": f"Watch: {watch['name']} · {l.get('condition') or ''} · "
                           f"{(v or {}).get('verdict', '')} (authenticity {(v or {}).get('score', '?')}/100)"},
        **({"thumbnail": {"url": l["image"]}} if l.get("image") else {}),
    }]}


def send(watch, listing, math, verdict=None):
    sent = []
    discord = db.get_setting("discord_webhook") or os.environ.get("DISCORD_WEBHOOK_URL", "")
    hook = db.get_setting("generic_webhook") or os.environ.get("ALERT_WEBHOOK_URL", "")
    with db.conn() as c:
        for ch, url, payload in (("discord", discord, discord_payload(watch, listing, math, verdict)),
                                 ("webhook", hook, {"watch": watch["name"], "listing": {k: v for k, v in listing.items() if k != "feat"},
                                  "math": math, "authenticity": verdict})):
            if not url:
                continue
            try:
                status = f"ok {_post(url, payload)}"
            except Exception as e:  # never let one bad hook kill the scan
                status = f"error {type(e).__name__}"
            c.execute("INSERT INTO alerts(ts,watch_id,listing_id,channel,status) VALUES(?,?,?,?,?)",
                      (time.time(), watch["id"], listing["id"], ch, status))
            sent.append((ch, status))
    return sent
