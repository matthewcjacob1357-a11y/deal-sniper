"""Background poller. `python poller.py --once` runs every due watch once (good for
cron / Render cron job / a routine); without --once it loops forever.
Each watch has its own interval; per-host politeness is enforced in fetch.py."""
import argparse, json, sys, time

from dealsniper import db, scan, seeds


def due(w, now):
    return not w.get("last_scan") or now - w["last_scan"] >= 60 * int(w.get("interval_min") or 10)


def run_due(force=False, only=None, send=True):
    now, out = time.time(), []
    for w in db.get_watches(enabled_only=not only):
        if only and w["id"] not in only:
            continue
        if force or only or due(w, now):
            out.append(scan.run_watch(w, send_alerts=send))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--force", action="store_true", help="ignore intervals")
    ap.add_argument("--watch", type=int, action="append", help="watch id(s) to run")
    ap.add_argument("--no-alerts", action="store_true")
    ap.add_argument("--tick", type=int, default=60)
    a = ap.parse_args()
    db.init()
    seeds.seed(db)
    while True:
        for r in run_due(a.force, a.watch, not a.no_alerts):
            print(json.dumps({k: r[k] for k in ("watch", "fetched", "scored", "status", "rejected")}), flush=True)
            for t, p, m, why in r["new_deals"]:
                print(f"  DEAL [{why}] ${p:,.0f} {t[:80]} -> market ${m['market']:,.0f}, net ${m['net_profit']:,.0f}", flush=True)
        if a.once:
            return
        time.sleep(a.tick)


if __name__ == "__main__":
    sys.exit(main())
