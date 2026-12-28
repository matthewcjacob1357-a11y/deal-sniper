"""Display & Image Size: Product Gallery / Compact Table + Standard / Large / XL image size.
Public (cookie + localStorage, no admin), shown on /, /watch/<id>, /search and in /settings."""
import os, re, sys
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from test_filters_and_search_sort import client, search_app  # noqa: F401  (fixtures)


def page(c, url, view=None, img=None):
    if view:
        c.set_cookie("ds_view", view)
    if img:
        c.set_cookie("ds_img_size", img)
    r = c.get(url)
    assert r.status_code == 200
    return r.get_data(as_text=True)


def attrs(html):
    return re.search(r'<html lang="en" data-view="(\w+)" data-img="(\w+)">', html).groups()


def test_defaults_and_cookie_render_server_side(client):
    c, _ = client
    assert attrs(page(c, "/")) == ("gallery", "large")                 # image-focused default
    for v in ("gallery", "table"):
        for i in ("standard", "large", "xl"):
            assert attrs(page(c, "/", v, i)) == (v, i)
    c.set_cookie("ds_view", "bogus"); c.set_cookie("ds_img_size", "huge")
    assert attrs(c.get("/").get_data(as_text=True)) == ("gallery", "large")   # junk never reaches the markup


def test_query_override_beats_cookie(client):
    c, _ = client
    c.set_cookie("ds_view", "gallery"); c.set_cookie("ds_img_size", "standard")
    assert attrs(c.get("/?view=table&img=xl").get_data(as_text=True)) == ("table", "xl")


def test_header_toggle_and_no_flash_script_on_every_page(client):
    c, _ = client
    for url in ("/", "/watch/1", "/watch/1?tab=flagged", "/search", "/settings", "/sources"):
        h = page(c, url)
        for needle in ('data-ds="view" data-v="gallery"', 'data-ds="view" data-v="table"', 'data-ds="img" data-v="standard"',
                       'data-ds="img" data-v="large"', 'data-ds="img" data-v="xl"', "localStorage", "ds_img_size"):
            assert needle in h, (url, needle)
        assert h.index("localStorage") < h.index("<style>")      # restored before first paint


def test_feed_gallery_cards_sortbar_and_filters(client):
    c, db = client
    with db.conn() as cx:
        cx.execute("UPDATE listings SET image='https://img.fril.jp/img/1/m/2.jpg?1' WHERE id IN (SELECT id FROM listings LIMIT 3)")
    h = page(c, "/?gender=mens&sort=price&dir=asc", "gallery", "xl")
    assert h.count('<article class="gc"') >= 1
    assert 'src="https://img.fril.jp/img/1/l/2.jpg?1" loading="lazy"' in h        # hi-res variant in the gallery
    assert 'class="th" src="https://img.fril.jp/img/1/m/2.jpg?1"' in h             # table keeps the stored thumbnail
    assert 'class="v-gal"' in h and 'class="card v-table"' in h and 'class="sortbar"' in h
    assert 'loading="lazy"' in h and 'referrerpolicy="no-referrer"' in h and 'class="ph"' in h and 'class="tl"' in h
    # sort bar keeps every filter + toggles direction like the table headers
    bar = h.split('class="sortbar"')[1].split("</div>")[0]
    links = re.findall(r'<a class="sort[^"]*" href="([^"]+)"', bar)
    assert len(links) == 7   # six columns + Ending soon
    assert any("sort=price" in l and "dir=desc" in l and "gender=mens" in l for l in links)
    # same rows in gallery and table
    cards = re.findall(r'<a class="tt" href="[^"]*"(?: target="_blank" rel="noopener")?>([^<]+)</a>', h)   # scored cards open the deal page
    table_titles = re.findall(r'<td><a href="[^"]*" target="_blank" rel="noopener">([^<]+)</a><br>', h) or re.findall(r'<td[^>]*><a href="[^"]*" target="_blank" rel="noopener">([^<]+)</a><br>', h)
    assert cards and set(cards) == set(table_titles)
    assert "Showing <b>" in h and "No listings match" not in h      # result count + chips (see test_cleanup_features)
    assert "No listings match" in page(c, "/?gender=womens&size=XXL")


def test_watch_both_tabs_have_gallery_and_sortbar(client):
    c, _ = client
    for tab in ("deals", "flagged"):
        h = page(c, f"/watch/1?tab={tab}&sort=net&dir=desc", "gallery", "standard")
        assert 'class="sortbar"' in h and 'class="v-gal card"' in h and 'class="gal"' in h
        assert '<article class="gc"' in h
        assert 'tab=' in h
    flagged = page(c, "/watch/1?tab=flagged")
    assert "Rick Owens fake tee" in flagged and "Quarantined" in flagged


def test_search_gallery_cards_share_data_attributes_and_js(search_app):
    c = search_app
    h = c.post_search().get_data(as_text=True)
    cards = re.findall(r'<article class="gc" data-sim="[\d.]+" data-price="[\d.]*" data-auth="[\d.]*" data-platform="[^"]*" '
                       r'data-endsat="\d*" data-auc="[01]" data-gender="[^"]*" data-size="[^"]*" data-i="(\d+)"[^>]*>', h)
    assert cards == [str(i) for i in range(6)]
    assert 'id="gal"' in h and 'id="gnone"' in h and 'id="rtable" class="v-table"' in h
    assert "cards[+r.dataset.i]" in h and "gal.appendChild(c)" in h and "gnone.style.display" in h
    assert "% match" in h
    for k in ("sim", "price", "auth_score", "platform"):
        assert f'data-sort="{k}"' in h
    assert "Showing 6 of 6 results" in h


def test_settings_display_section_public_and_saves_cookies(client, monkeypatch):
    c, _ = client
    import app as A
    monkeypatch.setattr(A, "ADMIN_PW", "s3cret")
    r = c.get("/settings")                                                   # no login needed
    h = r.get_data(as_text=True)
    assert r.status_code == 200 and "Display &amp; Image Size" in h
    assert 'name="view" value="gallery"' in h and 'name="view" value="table"' in h
    for i in ("standard", "large", "xl"):
        assert f'name="img_size" value="{i}"' in h
    assert "Discord webhook" not in h                                        # alert settings stay admin-only
    r = c.post("/settings", data={"display": "1", "view": "table", "img_size": "xl"})
    assert r.status_code == 302
    cookies = " ".join(r.headers.getlist("Set-Cookie"))
    assert "ds_view=table" in cookies and "ds_img_size=xl" in cookies and "Max-Age=31536000" in cookies
    h = c.get("/").get_data(as_text=True)                                    # persisted for every page
    assert attrs(h) == ("table", "xl")
    assert attrs(c.get("/watch/1").get_data(as_text=True)) == ("table", "xl")
    assert 'value="table" data-dsr="view" checked' in c.get("/settings").get_data(as_text=True)
    # junk values fall back to defaults
    r = c.post("/settings", data={"display": "1", "view": "x", "img_size": "y"})
    assert "ds_view=gallery" in " ".join(r.headers.getlist("Set-Cookie"))


def test_alert_settings_still_require_admin(client, monkeypatch):
    c, _ = client
    import app as A
    monkeypatch.setattr(A, "ADMIN_PW", "s3cret")
    r = c.post("/settings", data={"discord_webhook": "https://discord.com/api/webhooks/1/x"})
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert A.db.get_setting("discord_webhook") in (None, "")
    monkeypatch.setattr(A, "ADMIN_PW", "")
    assert c.post("/settings", data={"discord_webhook": "https://x"}).status_code == 403
    monkeypatch.setattr(A, "ADMIN_PW", "s3cret")
    with c.session_transaction() as s:
        s["admin"] = True
    assert "Discord webhook" in c.get("/settings").get_data(as_text=True)
    assert c.post("/settings", data={"discord_webhook": "https://discord.com/api/webhooks/1/x"}).status_code == 302
    assert A.db.get_setting("discord_webhook")


def test_hires_filter_only_rewrites_verified_cdns():
    import app as A
    assert A.hires("https://img.fril.jp/img/766601062/m/2592721015.jpg?1748070150") == "https://img.fril.jp/img/766601062/l/2592721015.jpg?1748070150"
    assert "_w840." in A.hires("https://media.bunjang.co.kr/product/1_1_2_w360.jpg?crop=0")
    assert A.hires("https://ec.2ndstreetusa.com/cdn/shop/files/a.jpg?v=1&width=400").endswith("width=800")
    assert "w=800&h=800" in A.hires("https://auc-pctr.c.yimg.jp/i/x.jpg?pri=l&w=300&h=300&up=0")
    for u in ("https://media-assets.grailed.com/prd/listing/temp/abc", "https://di2ponv0v5otw.cloudfront.net/posts/a/m_b.jpg", "", None):
        assert A.hires(u) == u
