"""'Search there too' links: the visitor's search, opened on marketplaces Deal Sniper can't scan (see sources.STATUS).

Only links are built here. Nothing is fetched from these sites, so their listings are not scored. Each address was opened
in a normal browser on 2026-12-28 and showed results for the words in it."""
import re
from urllib.parse import quote

from . import query, search
from .sources import ebay_enabled

# key, name, where, language of the search words, address
SITES = (
    ("ebay", "eBay", "US", "en", "https://www.ebay.com/sch/i.html?_nkw={}"),      # only until it is scanned (API keys set)
    ("depop", "Depop", "US", "en", "https://www.depop.com/search/?q={}"),
    ("vinted", "Vinted", "US", "en", "https://www.vinted.com/catalog?search_text={}"),
    ("vestiaire", "Vestiaire", "EU", "en", "https://www.vestiairecollective.com/search/?q={}"),
    ("therealreal", "The RealReal", "US", "en", "https://www.therealreal.com/products?keywords={}"),
    ("mercari", "Mercari US", "US", "en", "https://www.mercari.com/search/?keyword={}"),
    ("facebook", "Facebook Marketplace", "US", "en", "https://www.facebook.com/marketplace/search/?query={}"),
    ("mercari_jp", "Mercari Japan", "JP", "ja", "https://jp.mercari.com/search?keyword={}&status=on_sale"),
    ("yahoo_fleamarket", "Yahoo! Flea Market", "JP", "ja", "https://paypayfleamarket.yahoo.co.jp/search/{}"),
)


def _links(en, ja):
    return [{"key": k, "name": name, "region": region, "query": words, "url": url.format(quote(words, safe=""))}
            for k, name, region, lang, url in SITES
            for words in [(ja or en) if lang == "ja" else en]
            if words and not (k == "ebay" and ebay_enabled())]


def links(text):
    """Links for typed words: brand names written out, -words left out, Japanese words for the Japanese sites."""
    return for_plan(search.plan_live({}, text or ""))


def for_plan(plan):
    """Links for an item search.plan_live already worked out (a photo or product link search)."""
    return _links(plan.get("q_en") or "", plan.get("q_jp") or "")


def watch_text(w, q=""):
    """What to search for from a watch page: the watch's item, plus any words typed in its filter that it lacks."""
    posh = (w.get("sources") or {}).get("poshmark") or {}
    text = " ".join(x for x in ((posh.get("brand") or "").replace("_", " "), posh.get("query") or "") if x) \
        or re.sub(r"\([^)]*\)", " ", w.get("name") or "")
    have = set(query.norm(text).split())
    extra = [x for x in query.plain(q or "").split() if query.norm(x) not in have]
    return " ".join(text.split() + extra)


def for_watch(w, q=""):
    """Links for a watch page. With nothing new typed, the Japanese sites get the watch's own Yahoo! JAPAN words."""
    text = watch_text(w, q)
    plan = search.plan_live({}, text)
    own = ((w.get("sources") or {}).get("yahoojp") or {}).get("query")
    return _links(plan["q_en"], own if own and text == watch_text(w) else plan["q_jp"])
