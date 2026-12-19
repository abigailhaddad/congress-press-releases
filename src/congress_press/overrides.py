"""Per-site listing readers for the few sites the generic reader (extract.listing_items) cannot parse.

config/listing_overrides.csv gives, per site_id: the listing URL, a CSS selector for one item's block (`container`), one for
its title and optionally its link (blank: the block itself is the link, or the first link in it), one for its date, and how
to reach page N (`pager`: "?key={n}" sets a query parameter, "page/{n}/" is appended to the listing URL). An override
replaces the generic reader for that site only, in crawling, discovery and the monthly re-probe. A block with no title or
no link is an error, never skipped; a date that can't be read is None (the article page supplies it, as for any dateless list).
"""
import csv
import re
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from . import extract as ex

PATH = Path(__file__).resolve().parents[2] / "config" / "listing_overrides.csv"


def load(path=None) -> dict:
    return {r["site_id"]: r for r in csv.DictReader(open(path or PATH, newline=""))}


def items(spec: dict, html: str, base_url: str) -> list[dict]:
    out, seen = [], set()
    for c in BeautifulSoup(html, "lxml").select(spec["container"]):
        t = c.select_one(spec["title"])
        a = c if c.name == "a" else (c.select_one(spec["link"]) if spec["link"] else (t.find("a") or t.find_parent("a") or c.find("a")))
        if t is None or a is None or not a.get("href"):
            raise ValueError(f"{spec['site_id']}: a block ({spec['container']}) has no title or no link; the layout changed")
        url = urljoin(base_url, a["href"])
        if url in seen:
            continue
        seen.add(url)
        d = c.select_one(spec["date"]) if spec["date"] else None
        out.append({"url": url, "title": ex.clean_text(t.get_text(" ", strip=True)), "date": ex.parse_date(d.get_text(" ", strip=True)) if d else None})
    return out


def next_url(spec: dict, cur_url: str):
    """The listing URL for the page after cur_url (page 1 is the listing URL itself)."""
    pager, base = spec["pager"], spec["listing_url"]
    if not pager:
        return None
    if pager.startswith("?"):
        key = pager[1:].split("=")[0]
        q = dict(parse_qsl(urlsplit(cur_url).query))
        n = int(q.get(key, 1)) + 1
        q[key] = str(n)
        s = urlsplit(base)
        return urlunsplit((s.scheme, s.netloc, s.path, urlencode(q), ""))
    m = re.search(r"/page/(\d+)/?$", urlsplit(cur_url).path)
    n = int(m.group(1)) + 1 if m else 2
    return base.rstrip("/") + "/" + pager.format(n=n)
