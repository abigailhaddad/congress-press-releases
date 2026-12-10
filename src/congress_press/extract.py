"""Template-tolerant extraction: listing pages -> items, article pages -> fields.

Rather than one scraper per site, listing pages are read by locating the repeated blocks that each hold one link to
an article, and pagination by following the site's own "page 2" link. The template label (`detect_template`) is
recorded in the registry for reporting; it does not change how a page is parsed.
"""
import html, json, re, unicodedata
from datetime import date, datetime
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode
from bs4 import BeautifulSoup

MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_MON = r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
DATE_PATTERNS = [
    (re.compile(_MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", re.I), "mdy_text"),
    (re.compile(r"\b(\d{1,2})\s+" + _MON + r",?\s+(\d{4})", re.I), "dmy_text"),
    (re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)"), "iso"),
    (re.compile(r"\b(\d{1,2})[./](\d{1,2})[./](\d{4}|\d{2})\b"), "num"),
]


def clean_text(s: str) -> str:
    s = html.unescape(s or "")
    s = unicodedata.normalize("NFC", s).replace("\xa0", " ").replace("​", "")
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def parse_date(s: str):
    """First date found in s -> ISO string or None. Two-digit years 00-69 -> 2000s, 70-99 -> 1900s."""
    if not s:
        return None
    s = s.strip()
    for rx, kind in DATE_PATTERNS:
        m = rx.search(s)
        if not m:
            continue
        try:
            if kind == "mdy_text":
                mo, d, y = m.group(1), int(m.group(2)), int(m.group(3))
            elif kind == "dmy_text":
                d, mo, y = int(m.group(1)), m.group(2), int(m.group(3))
            elif kind == "iso":
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                return date(y, mo, d).isoformat()
            else:
                mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
                if y < 100:
                    y += 2000 if y < 70 else 1900
                return date(y, mo, d).isoformat()
            mo = MONTHS.index(mo[:3].lower()) + 1
            return date(y, mo, d).isoformat()
        except (ValueError, IndexError):
            continue
    return None


def soup(h):
    return BeautifulSoup(h, "lxml")


def detect_template(h: str) -> str:
    l = h[:300000].lower()
    if "evo-views-row" in l or "evo-press-release" in l or "evo-media" in l:
        return "house_evo_drupal"
    if "documentquery.aspx" in l:
        return "house_documentquery_aspx"
    if "articleblock" in l:
        return "senate_articleblock"
    if "index.cfm" in l:
        return "senate_cfm"
    if "elementor" in l or "wp-content" in l:
        return "wordpress"
    if "drupal" in l:
        return "other_drupal"
    return "other"


def canonical_url(u: str) -> str:
    """Lower-case host, drop fragment, tracking params and a trailing slash."""
    p = urlsplit(u.strip())
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not k.lower().startswith(("utm_", "fbclid", "gclid"))]
    host = p.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    path = re.sub(r"/{2,}", "/", p.path)
    if len(path) > 1:
        path = path.rstrip("/")
    return urlunsplit(("https", host, path, urlencode(q), ""))


_CHROME_TOKENS = {"nav", "navbar", "menu", "main-menu", "footer", "site-footer", "breadcrumb", "breadcrumbs", "sidebar", "pager",
                  "pagination", "skip-link", "site-header", "masthead", "mobile-menu"}


def _in_chrome(a):
    """True if the anchor sits in navigation/footer furniture. Whole class tokens only: substring matches caught
    page-builder classes like 'et_pb_module_header' that wrap real article lists."""
    for p in a.parents:
        if p.name in ("body", "html", "[document]"):
            break
        if p.name in ("nav", "footer"):
            return True
        if _CHROME_TOKENS & set(p.get("class", [])) or (p.get("id") or "") in _CHROME_TOKENS:
            return True
    return False


def _block_for(a):
    """Smallest ancestor that has a date and holds no other article-looking link (the item's own block)."""
    cur = a
    for _ in range(6):
        cur = cur.parent
        if cur is None or cur.name in ("body", "html"):
            return None
        if parse_date(cur.get_text(" ", strip=True)[:400]):
            return cur
    return None


def listing_items(h: str, base_url: str, listing_path_hint: str | None = None):
    """Return [{url,title,date}] from a listing page. An item = an anchor with a headline-length text, outside page
    chrome, whose href is on the same site and deeper than the listing path."""
    s = soup(h)
    base_host = urlsplit(base_url).netloc.lower().removeprefix("www.")
    base_path = urlsplit(base_url).path.rstrip("/")
    seen, items = {}, []
    for a in s.select("a[href]"):
        href = a["href"].strip()
        if href.startswith(("#", "mailto:", "javascript:", "tel:")):
            continue
        url = urljoin(base_url, href)
        u = urlsplit(url)
        if u.netloc.lower().removeprefix("www.") != base_host:
            continue
        title = clean_text(a.get_text(" ", strip=True))
        if len(title) < 15 or len(title.split()) < 3:
            continue
        if _in_chrome(a):
            continue
        if re.fullmatch(r"(read more|continue reading|view all|load more|next|previous|see more|learn more).*", title, re.I):
            # title lives on a sibling heading; resolve via the block below
            blk = _block_for(a)
            h_ = blk.find(["h1", "h2", "h3", "h4"]) if blk else None
            title = clean_text(h_.get_text(" ", strip=True)) if h_ else ""
            if len(title) < 15:
                continue
        # must be deeper than the listing, or share its path stem (slug pages), and not be another listing/pager link
        if u.path.rstrip("/") == base_path or u.path in ("", "/"):
            continue
        if re.search(r"(documentquery\.aspx$|/page/\d+$)", u.path, re.I) and not re.search(r"documentdisplay", u.path, re.I):
            continue
        if re.search(r"documentquery\.aspx", u.path, re.I):
            continue
        key = canonical_url(url)
        blk = _block_for(a)
        dt = None
        m_ = re.search(r"/(20\d{2}|19\d{2})/(\d{1,2})/(\d{1,2})/", u.path)  # /YYYY/MM/DD/ in the path
        if m_:
            dt = parse_date(f"{m_.group(1)}-{int(m_.group(2)):02d}-{int(m_.group(3)):02d}")
        if blk is not None:
            for t in blk.select("time[datetime]"):
                dt = parse_date(t["datetime"]) or dt
            dt = dt or parse_date(blk.get_text(" ", strip=True)[:400])
        if dt is None and not re.search(r"-[^/-]+-[^/-]+-[^/-]+/?$|documentdisplay", u.path + "?" + u.query, re.I):
            continue  # dateless link that doesn't look like an article slug: page furniture
        if key in seen:
            if dt and not seen[key]["date"]:
                seen[key]["date"] = dt
            if len(title) > len(seen[key]["title"]):
                seen[key]["title"] = title
            continue
        seen[key] = {"url": url, "title": title, "date": dt}
        items.append(seen[key])
    return items


def next_page_url(h: str, cur_url: str, tried_next: int):
    """Find the site's own link to the page after the current one. Returns URL or None.
    Looks for rel=next, 'Next' anchors, or a numbered pager link; works for ?page=, ?pg=, /page/N/, &Page=, ?pagenum_rs=."""
    s = soup(h)
    a = s.select_one('a[rel~="next"], link[rel="next"]')
    if a and a.get("href"):
        return urljoin(cur_url, a["href"])
    for a in s.select("a[href]"):
        t = (a.get_text(" ", strip=True) or a.get("aria-label") or a.get("title") or "").strip().lower()
        if re.fullmatch(r"(next|next page|next ›|next »|›|»|>|older|older posts|next →)", t) or t.startswith("next"):
            if a["href"].startswith(("#", "javascript")):
                continue
            return urljoin(cur_url, a["href"])
    return numbered_next(h, cur_url)


_PG = re.compile(r"(?:[?&](?:page|pg|pagenum_rs|Page|paged|pagenum)=|/page/)(\d+)")


def _pg(u):
    m = _PG.search(u)
    return int(m.group(1)) if m else None


def numbered_next(h: str, cur_url: str):
    """No 'Next' link: pick the pager link whose page number is the current page + 1 (page 1 when the URL has none)."""
    cur = _pg(cur_url) or 1
    for a in soup(h).select("a[href]"):
        u = urljoin(cur_url, a["href"])
        if _pg(u) == cur + 1 and urlsplit(u).path.split("/page/")[0].rstrip("/") == urlsplit(cur_url).path.split("/page/")[0].rstrip("/"):
            return u
    return None


def numbered_page_pattern(h: str, cur_url: str):
    """Fallback: infer a page-number URL generator from pager links (e.g. ?page=1 -> ?page=N)."""
    s = soup(h)
    for a in s.select("a[href]"):
        href = urljoin(cur_url, a["href"])
        m = re.search(r"([?&](?:page|pg|pagenum_rs|Page|paged)=)(\d+)", href)
        if m:
            return ("q", m.group(1).lstrip("?&"), int(m.group(2)))
        m = re.search(r"/page/(\d+)", href)
        if m:
            return ("path", None, int(m.group(1)))
    return None


def page_url(base: str, pat, n: int) -> str:
    kind, key, _ = pat
    p = urlsplit(base)
    if kind == "path":
        path = re.sub(r"/page/\d+/?$", "", p.path).rstrip("/") + f"/page/{n}"
        return urlunsplit((p.scheme, p.netloc, path, p.query, ""))
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k != key]
    q.append((key, str(n)))
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))


BODY_SELECTORS = [
    ".evo-press-release__body", ".field--name-body", "[itemprop=articleBody]", ".entry-content", ".post-content",
    ".ArticleBlock__content", "#article-body", ".article-body", ".press-release-body", "#news-content", ".bodycopy",
    ".elementor-widget-theme-post-content", "article", "main", "#main", "#content", "body",
]
_STRIP = "script,style,nav,footer,header,form,noscript,aside,iframe,.share,.social,.addthis,.breadcrumb,.pager"


def _text_of(el):
    for t in el.select(_STRIP):
        t.decompose()
    for br in el.find_all("br"):
        br.replace_with("\n")
    for p in el.find_all(["p", "div", "li", "h1", "h2", "h3", "h4", "tr"]):
        p.append("\n")
    return clean_text(el.get_text(""))


def parse_article(h: str, url: str, listing_title=None, listing_date=None):
    s = soup(h)
    meta = lambda *names: next((m["content"].strip() for n in names for m in s.find_all("meta", attrs={"property": n}) + s.find_all("meta", attrs={"name": n}) if m.get("content")), None)
    title = meta("og:title", "twitter:title")
    h1 = s.find("h1")
    if h1 and len(h1.get_text(strip=True)) > 10:
        title = h1.get_text(" ", strip=True)
    title = clean_text(title or (s.title.string if s.title else "") or listing_title or "")
    if listing_title and len(clean_text(listing_title)) >= 15 and (not title or title.lower().startswith(("press release", "news"))):
        title = clean_text(listing_title)
    d, d_src = None, None
    for n in ("article:published_time", "og:article:published_time", "datePublished", "date", "DC.date", "pubdate"):
        v = meta(n)
        if v and parse_date(v):
            d, d_src = parse_date(v), "meta"; break
    if not d:
        for sc in s.find_all("script", type="application/ld+json"):
            m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', sc.string or "")
            if m and parse_date(m.group(1)):
                d, d_src = parse_date(m.group(1)), "jsonld"; break
    if not d:
        t = s.select_one("time[datetime]")
        if t and parse_date(t["datetime"]):
            d, d_src = parse_date(t["datetime"]), "time_tag"
    body, body_sel = "", None
    for sel in BODY_SELECTORS:
        el = s.select_one(sel)
        if el is None:
            continue
        txt = _text_of(soup(str(el)))
        if len(txt) >= 200 or sel == "body":
            body, body_sel = txt, sel
            break
    if body and title and len(title) >= 15:
        # page chrome (menus, "Published:" lines) often precedes the headline inside <main>: start the body after it
        i = body[:2500].find(title)
        if i >= 0 and len(body) - (i + len(title)) >= 100:
            body = body[i + len(title):].strip()
    if not d:
        head_txt = body[:600]
        if parse_date(head_txt):
            d, d_src = parse_date(head_txt), "body_head"
    if not d and listing_date:
        d, d_src = listing_date, "listing"
    return {"title": title, "date": d, "date_source": d_src, "body": body, "body_selector": body_sel}
