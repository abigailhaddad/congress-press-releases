"""Public-route check for walled sites: does the site's own HTML advertise an RSS/Atom feed we can read normally?

Only the homepage is fetched, through the same polite client as everything else (robots.txt honoured, shared throttle, house.gov
cooldown), with the project's own user agent. If the homepage or the feed is refused (Akamai, Cloudflare, robots.txt) that is
recorded as a denial in feed_status and nothing further is attempted: no header spoofing, proxies or other circumvention.
feed_status values: feed_ok, no_feed_advertised, feed_unreadable, denied:<reason>, homepage_error:<reason>.
"""
import xml.etree.ElementTree as ET
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from . import http, registry as reg, extract as ex

WALLED = {"akamai_denied", "cloudflare_challenge", "robots_txt"}
FEED_TYPES = ("application/rss+xml", "application/atom+xml", "application/xml", "text/xml")


def advertised_feeds(html, base_url):
    out = []
    for l in BeautifulSoup(html, "lxml").select('link[rel~="alternate"][href]'):
        if (l.get("type") or "").lower() in FEED_TYPES:
            u = urljoin(base_url, l["href"])
            if u not in out:
                out.append(u)
    return out


def feed_items(xml_text):
    """[(title, link, date)] from RSS 2.0 or Atom; empty list if it does not parse."""
    try:
        root = ET.fromstring(xml_text.encode() if isinstance(xml_text, str) else xml_text)
    except ET.ParseError:
        return []
    items = []
    for it in root.iter():
        tag = it.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        g = lambda n: next((c for c in it if c.tag.split("}")[-1] == n), None)
        title = (g("title").text or "").strip() if g("title") is not None else ""
        link_el = g("link")
        link = (link_el.text or link_el.get("href") or "").strip() if link_el is not None else ""
        d = next((g(n) for n in ("pubDate", "published", "updated", "date") if g(n) is not None), None)
        items.append((title, link, ex.parse_date(d.text) if d is not None and d.text else None))
    return items


def check_site(row):
    h = http.get(row["homepage"], timeout=25, retries=0, wait_out_wall=False)  # a denial is recorded at once, not waited out
    if h.blocked_by:
        return "", f"denied:{h.blocked_by}"
    if not h.ok:
        return "", f"homepage_error:{h.error or h.status}"
    cands = advertised_feeds(h.text, h.final_url)
    if not cands:
        return "", "no_feed_advertised"
    for u in cands:
        r = http.get(u, timeout=25, retries=0, wait_out_wall=False)
        if r.blocked_by:
            return "", f"denied:{r.blocked_by}"
        if r.ok and len([i for i in feed_items(r.text) if i[1]]) >= 3:
            return u, "feed_ok"
    return "", "feed_unreadable"


def main(only=None, all_failed=False):
    rows = reg.read()
    todo = [r for r in rows if reg.is_active(r) and r["status"] != "ok" and (all_failed or r["failure_reason"] in WALLED)
            and r["homepage"] and (not only or r["site_id"] in only)]
    for r in todo:
        r["feed_url"], r["feed_status"] = check_site(r)
        print(r["site_id"], r["name"], r["failure_reason"], "->", r["feed_status"], r["feed_url"], flush=True)
    reg.write(rows)
    return todo
