"""Build registry/sites.csv: every current member and committee site, its press-release listing URL and template.

Sources: unitedstates/congress-legislators (legislators-current.json, committees-current.json), public data.
A site is 'ok' only if a candidate listing page yields >=3 dated article links AND the first article parses
with a body and a date. Everything else is recorded with the reason (no_listing_found, blocked, fetch_error, robots).
"""
import csv, json, re, sys, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit
import requests
from . import http, extract as ex, registry as reg, overrides as ov

OVERRIDES = ov.load()

LEG = "https://unitedstates.github.io/congress-legislators/legislators-current.json"
COM = "https://unitedstates.github.io/congress-legislators/committees-current.json"
FIELDS = reg.FIELDS

PATHS = ["/media/press-releases", "/news/press-releases", "/press-releases", "/media-center/press-releases",
         "/newsroom/press-releases", "/public/index.cfm/press-releases", "/news/releases", "/news/news-releases",
         "/media/news-releases", "/media-center/news-releases", "/news-releases", "/newsroom/news-releases", "/press",
         "/news", "/newsroom", "/media", "/media-center", "/public/index.cfm/news-releases", "/public/index.cfm/pressreleases"]
LINK_RX = re.compile(r"(press[- ]?releases?|news[- ]?releases?|^releases$|^news$|newsroom)", re.I)


def roster():
    leg = requests.get(LEG, timeout=60).json()
    com = requests.get(COM, timeout=60).json()
    rows = []
    for m in leg:
        t = m["terms"][-1]
        if not t.get("url"):
            rows.append(dict(site_id=m["id"]["bioguide"], kind="member", name=m["name"]["official_full"], chamber="Senate" if t["type"] == "sen" else "House",
                             party=t["party"], state=t["state"], district=t.get("district", ""), side="", homepage=""))
            continue
        rows.append(dict(site_id=m["id"]["bioguide"], kind="member", name=m["name"]["official_full"], chamber="Senate" if t["type"] == "sen" else "House",
                         party=t["party"], state=t["state"], district=t.get("district", ""), side="", homepage=t["url"].rstrip("/")))
    for c in com:
        ch = {"house": "House", "senate": "Senate", "joint": "Joint"}[c["type"]]
        cid = c["thomas_id"]
        if c.get("url"):
            rows.append(dict(site_id=f"{cid}", kind="committee", name=c["name"], chamber=ch, party="", state="", district="", side="majority", homepage=c["url"].rstrip("/")))
        if c.get("minority_url"):
            rows.append(dict(site_id=f"{cid}-min", kind="committee", name=c["name"] + " (minority)", chamber=ch, party="", state="", district="", side="minority", homepage=c["minority_url"].rstrip("/")))
    return rows


def _looks_like_article(url):
    p = urlsplit(url).path
    return bool(re.search(r"/(19|20)\d{2}/\d{1,2}/\d{1,2}/", p)) or p.rstrip("/").rsplit("/", 1)[-1].count("-") >= 4


def _try(url):
    if _looks_like_article(url):
        return None, http.Result(url)
    r = http.get(url, timeout=25, retries=1)
    if not r.ok:
        return None, r
    items = ex.listing_items(r.text, r.final_url)
    dated = [i for i in items if i["date"]]
    if len(dated) >= 3:
        return dated, r  # undated links on a dated list are page furniture
    if len(items) >= 5:
        return items, r  # dateless listing (e.g. dates written without a year): the article page must supply the date
    return None, r


def _score(url):
    p = urlsplit(url).path.lower()
    return (0 if re.search(r"press[-_]?release", p) else 1 if re.search(r"news[-_]?release|/releases", p) else 2)


def discover_one(row):
    out = dict(row, listing_url="", template="", scope="", status="failed", failure_reason="", first_page_items=0,
               probed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    base = row["homepage"]
    if not base:
        out["failure_reason"] = "no_website_in_roster"; return out
    spec = OVERRIDES.get(row["site_id"])
    if spec:  # a site the generic reader can't parse: its listing is configured, not searched for
        r = http.get(spec["listing_url"], timeout=25, retries=1)
        items = ov.items(spec, r.text, r.final_url) if r.ok else []
        if len(items) >= 5 or len([i for i in items if i["date"]]) >= 3:
            a0 = http.get(items[0]["url"], timeout=25, retries=1)
            art = ex.parse_article(a0.text, items[0]["url"], items[0]["title"], items[0]["date"]) if a0.ok else {"body": "", "date": None}
            if len(art["body"]) >= 100 and art["date"]:
                out.update(listing_url=r.final_url, template="override", status="ok", first_page_items=len(items), failure_reason="",
                           scope="press_release_listing")
                return out
        out["failure_reason"] = "override_listing_unreadable"
        return out
    home = http.get(base, timeout=25, retries=1)
    reasons = []
    if not home.ok:
        out["failure_reason"] = home.blocked_by or home.error or f"http_{home.status}"
        return out
    cands = []
    from bs4 import BeautifulSoup
    s = BeautifulSoup(home.text, "lxml")
    for a in s.select("a[href]"):
        t = a.get_text(" ", strip=True)
        u = urljoin(home.final_url, a["href"])
        if urlsplit(u).netloc.lower().removeprefix("www.") != urlsplit(home.final_url).netloc.lower().removeprefix("www."):
            continue
        if LINK_RX.search(t) or re.search(r"press-?releases?|news-?releases?", urlsplit(u).path, re.I):
            if urlsplit(u).path.count("/") <= 4 and not re.search(r"documentdisplay", u, re.I):
                cands.append(u)
    root = f"{urlsplit(home.final_url).scheme}://{urlsplit(home.final_url).netloc}"
    pre = urlsplit(home.final_url).path.rstrip("/")  # e.g. /public for boozman
    for p in PATHS:
        cands.append(root + pre + p)
        if pre:
            cands.append(root + p)
    # documentquery sites: find the "Press Release" filter
    for a in s.select('a[href*="documentquery.aspx"]'):
        if re.search(r"press release", a.get_text(" ", strip=True), re.I):
            cands.insert(0, urljoin(home.final_url, a["href"]))
    dq_first = "documentquery.aspx" in home.text.lower()
    if dq_first:
        cands.insert(0, root + pre + "/news/documentquery.aspx")  # opens the filter list; its "Press Release" filter is the listing
    seen, ordered = set(), []
    for u in sorted(cands, key=lambda u: (-1 if (dq_first and u.endswith("/news/documentquery.aspx")) else _score(u),)):
        k = ex.canonical_url(u)
        if k not in seen:
            seen.add(k); ordered.append(u)
    tried = 0
    cap = 7 if urlsplit(home.final_url).netloc.lower().endswith("house.gov") else 24  # blind path probing of house.gov draws bot-wall blocks
    for u in ordered[:cap]:
        tried += 1
        items, r = _try(u)
        if r.blocked_by:
            reasons.append(r.blocked_by)
        if r.ok and "documentquery.aspx" in u and "DocumentTypeID" not in u:
            ds = BeautifulSoup(r.text, "lxml")  # unfiltered news list: use its "Press Release" filter when it has one
            for a in ds.select('a[href*="DocumentTypeID"]'):
                if re.search(r"^press releases?$", a.get_text(" ", strip=True), re.I):
                    u2 = urljoin(r.final_url, a["href"]); i2, r2 = _try(u2)
                    if i2:
                        items, r, u = i2, r2, u2
                    break
        if not items:
            continue
        a0 = http.get(items[0]["url"], timeout=25, retries=1)
        if not a0.ok:
            reasons.append(f"article_fetch_{a0.blocked_by or a0.error or a0.status}"); continue
        art = ex.parse_article(a0.text, items[0]["url"], items[0]["title"], items[0]["date"])
        if len(art["body"]) < 100 or not art["date"]:
            reasons.append("article_unparseable"); continue
        out.update(listing_url=r.final_url, template=ex.detect_template(r.text), status="ok", first_page_items=len(items), failure_reason="",
                   scope="press_release_listing" if re.search(r"press|release|DocumentTypeID", r.final_url, re.I) else "general_news_listing")
        return out
    out["failure_reason"] = (sorted(set(reasons))[0] if reasons else "no_listing_found")
    out["template"] = ex.detect_template(home.text)
    return out


def main(out_path=None, workers=8, limit=None, only=None, resume=True):
    out_path = out_path or str(Path(__file__).resolve().parents[2] / "registry" / "sites.csv")
    rows = roster()
    if only:
        rows = [r for r in rows if r["site_id"] in only]
    if limit:
        rows = rows[:limit]
    prev = {}
    if resume and Path(out_path).exists():
        prev = {r["site_id"]: r for r in csv.DictReader(open(out_path))}
    done = {sid: r for sid, r in prev.items() if r["status"] == "ok" and r.get("scope")
            and not (r["template"] == "house_documentquery_aspx" and r["scope"] == "general_news_listing")}
    todo = [r for r in rows if r["site_id"] not in done]
    results = dict(done)
    import threading
    lock = threading.Lock()

    def one(r):
        o = discover_one(r)
        with lock:
            results[o["site_id"]] = o
            with open(out_path + ".partial", "w", newline="") as f:
                w = csv.DictWriter(f, FIELDS, extrasaction="ignore"); w.writeheader(); w.writerows(results.values())
            print(o["site_id"], o["status"], o["failure_reason"], flush=True)

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(one, todo))
    order = {r["site_id"]: i for i, r in enumerate(rows)}
    res = sorted((r for r in results.values() if r["site_id"] in order), key=lambda r: order[r["site_id"]])
    if only or limit:  # partial run: update those rows, leave every other row as it was
        res = [results.get(sid, r) if sid in order else r for sid, r in prev.items()] + [r for r in res if r["site_id"] not in prev]
    else:  # full rebuild: rows no longer in the roster are kept, marked departed, never dropped
        today = datetime.now(timezone.utc).date().isoformat()
        res += [dict(r, active="false", departed_date=r.get("departed_date") or today) for r in prev.values() if r["site_id"] not in order]
    reg.write(res, out_path)
    Path(out_path + ".partial").unlink(missing_ok=True)
    ok = sum(r["status"] == "ok" for r in res)
    print(f"{ok} ok of {len(res)}")
    return res


SILENT_RUNS = 14  # consecutive crawl runs (daily) with a readable listing and no new item


def silent_sites(ok_rows, state, live_newest, n_runs=SILENT_RUNS):
    """Active working sites whose crawl has collected nothing for n_runs runs while the listing page still loads.
    'drift' = the live listing shows an item dated after the newest we hold (extraction or template likely broke);
    'quiet' = nothing newer visible, possibly a genuinely quiet office. Sites with no run counter yet are skipped, not guessed."""
    drift, quiet = [], []
    for r in ok_rows:
        st = state.get(r["site_id"]) or {}
        runs = st.get("runs_since_new")
        if runs is None or runs < n_runs or r["site_id"] not in live_newest:
            continue
        live = live_newest[r["site_id"]]
        (drift if live and (not st.get("newest") or live > st["newest"]) else quiet).append((r, runs, st.get("newest"), live))
    return drift, quiet


def reprobe(workers=6):
    """Monthly: re-probe failed sites, re-check every ok site's stored listing (still >=3 items, same template), re-discover those
    that broke, and write registry/changes/<date>.md. The registry stays one CSV."""
    root = Path(__file__).resolve().parents[2]
    path = root / "registry" / "sites.csv"
    old = {r["site_id"]: r for r in reg.read(path)}
    roster_now = {r["site_id"]: r for r in roster()}
    live_newest = {}
    state_p = root / "state" / "sites.json"
    state = json.loads(state_p.read_text()) if state_p.exists() else {}
    today = datetime.now(timezone.utc).date().isoformat()

    def check_ok(r):
        res = http.get(r["listing_url"], timeout=25, retries=1)
        sp = OVERRIDES.get(r["site_id"])
        items = (ov.items(sp, res.text, res.final_url) if sp else ex.listing_items(res.text, res.final_url)) if res.ok else []
        live_newest[r["site_id"]] = max([i["date"] for i in items if i["date"]], default=None) if res.ok else None
        if not res.ok:
            live_newest.pop(r["site_id"], None)  # unreadable listing is not "live": excluded from silent-site detection
        return r["site_id"], (len([i for i in items if i["date"]]) >= 3 or len(items) >= 5) and (sp is not None or ex.detect_template(res.text) == r["template"]), (res.blocked_by or res.error or res.status)

    ok_rows = [r for r in old.values() if r["status"] == "ok" and r["site_id"] in roster_now and reg.is_active(r)]
    with ThreadPoolExecutor(workers) as pool:
        verdicts = list(pool.map(check_ok, ok_rows))
    broken = {sid for sid, good, _ in verdicts if not good}
    todo = [roster_now[s] for s in roster_now if s in broken or s not in old or old[s]["status"] != "ok"]
    with ThreadPoolExecutor(workers) as pool:
        redone = {o["site_id"]: o for o in pool.map(discover_one, todo)}
    new = {}
    for sid, r in roster_now.items():
        new[sid] = dict(redone.get(sid) or old.get(sid), active="true")
        if sid in redone and sid in old:  # keep columns the probe does not produce
            new[sid].update(feed_url=old[sid].get("feed_url", ""), feed_status=old[sid].get("feed_status", ""))
    departed = {}
    for sid, r in old.items():  # never delete: a site that left the roster keeps its row and history, marked inactive
        if sid not in roster_now:
            departed[sid] = dict(r, active="false", departed_date=r.get("departed_date") or today)
    reg.write(list(new.values()) + list(departed.values()), path)
    drift, quiet = silent_sites(ok_rows, state, live_newest)
    lines = [f"# Registry changes {datetime.now(timezone.utc).date()}", "",
             f"Sites re-probed: {len(todo)} (previously failed: {sum(1 for r in old.values() if r['status'] != 'ok')}; stored listing broke or template changed: {len(broken)}; not in registry before: {len([s for s in roster_now if s not in old])}).", ""]
    def sect(title, rows):
        lines.extend([f"## {title} ({len(rows)})", ""] + [f"- {x}" for x in rows] + [""])
    sect("Newly working", [f"{s} {new[s]['name']}: {new[s]['listing_url']}" for s in new if s in old and old[s]["status"] != "ok" and new[s]["status"] == "ok"])
    sect("Newly failed", [f"{s} {new[s]['name']}: {new[s]['failure_reason']} (was {old[s]['listing_url']})" for s in new if s in old and old[s]["status"] == "ok" and new[s]["status"] != "ok"])
    sect("Listing URL changed", [f"{s} {new[s]['name']}: {old[s]['listing_url']} -> {new[s]['listing_url']}" for s in new if s in old and old[s]["status"] == "ok" == new[s]["status"] and old[s]["listing_url"] != new[s]["listing_url"]])
    sect("Template changed", [f"{s} {new[s]['name']}: {old[s]['template']} -> {new[s]['template']}" for s in new if s in old and old[s]["template"] != new[s]["template"] and new[s]["status"] == "ok"])
    sect("Still failing (active sites)", [f"{s} {new[s]['name']}: {new[s]['failure_reason']}" for s in new if new[s]["status"] != "ok"])
    sect(f"Silent, live listing shows newer items than collected (>= {SILENT_RUNS} runs without a new item; template drift suspected)",
         [f"{r['site_id']} {r['name']}: {runs} runs, newest held {nh}, newest on listing {lv}, {r['listing_url']}" for r, runs, nh, lv in drift])
    sect(f"Quiet, listing loads but nothing newer visible (>= {SILENT_RUNS} runs without a new item)",
         [f"{r['site_id']} {r['name']}: {runs} runs, newest held {nh}, {r['listing_url']}" for r, runs, nh, lv in quiet])
    sect("Added to roster", [f"{s} {new[s]['name']}" for s in new if s not in old])
    sect("Left the roster (marked active=false, row kept; not counted as failures)", [f"{s} {old[s]['name']}" for s in departed if reg.is_active(old[s])])
    (root / "registry" / "changes").mkdir(exist_ok=True)
    out = root / "registry" / "changes" / f"{datetime.now(timezone.utc).date()}.md"
    out.write_text("\n".join(lines))
    print("wrote", out)
