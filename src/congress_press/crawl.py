"""Crawl each registry site's listing newest -> oldest, fetch each new article, stream rows to Hugging Face in batches.

Incremental: state/seen/<site_id>.txt holds hashes of canonical URLs already collected; state/sites.json holds a backfill
cursor (next listing page to read) per site. A run (1) reads from page 1 until a page with no new items, then
(2) continues the backfill from the cursor until the per-site budget is spent or the listing ends.
Nothing is dropped silently: rows not kept are written to the fetch_errors table with a stage and reason.
"""
import csv, hashlib, io, json, os, shutil, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
import pyarrow as pa, pyarrow.parquet as pq
from . import http, extract as ex, overrides as ov

OVERRIDES = ov.load()  # site_id -> listing reader for the few sites the generic one can't parse (config/listing_overrides.csv)

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "state"
CACHE = ROOT / "cache"
REPO_ID = "abigailhaddad/congress-press-releases"
BATCH = 500

SCHEMA = pa.schema([
    ("url", pa.string()), ("source_url", pa.string()), ("title", pa.string()), ("date", pa.string()),
    ("date_source", pa.string()), ("body", pa.string()), ("body_chars", pa.int32()), ("site_id", pa.string()),
    ("kind", pa.string()), ("member_or_committee", pa.string()), ("chamber", pa.string()), ("party", pa.string()),
    ("state", pa.string()), ("district", pa.string()), ("side", pa.string()), ("template", pa.string()),
    ("listing_url", pa.string()), ("fetched_at", pa.string()),
])
ERR_SCHEMA = pa.schema([("site_id", pa.string()), ("stage", pa.string()), ("url", pa.string()), ("reason", pa.string()), ("at", pa.string())])


def h12(u):
    return hashlib.sha1(u.encode()).hexdigest()[:12]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Sink:
    """Collects rows; every BATCH rows writes one parquet shard, uploads it as one commit, deletes it."""

    def __init__(self, upload, tag):
        self.upload, self.tag, self.rows, self.errs, self.n, self.lock = upload, tag, [], [], 0, threading.Lock()
        self.uploaded_rows = self.uploaded_errs = 0
        self.api = None
        if upload:
            from huggingface_hub import HfApi
            self.api = HfApi()
        CACHE.mkdir(exist_ok=True)

    def add(self, row):
        with self.lock:
            self.rows.append(row)
            if len(self.rows) >= BATCH:
                self._flush_rows()

    def err(self, site_id, stage, url, reason):
        with self.lock:
            self.errs.append(dict(site_id=site_id, stage=stage, url=url, reason=str(reason)[:300], at=now()))
            if len(self.errs) >= 5000:
                self._flush_errs()

    def _put(self, local, remote):
        if not self.upload:
            return
        for a in range(6):
            try:
                self.api.upload_file(path_or_fileobj=str(local), path_in_repo=remote, repo_id=REPO_ID, repo_type="dataset",
                                     commit_message=f"add {remote}")
                return
            except Exception as e:
                time.sleep(20 * (a + 1))
                if a == 5:
                    raise

    def _flush_rows(self):
        if not self.rows:
            return
        rows, self.rows = self.rows, []
        self.n += 1
        name = f"{self.tag}-{self.n:05d}.parquet"
        p = CACHE / name
        pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), p, compression="zstd")
        self._put(p, f"data/{name}")
        self.uploaded_rows += len(rows)
        if self.upload:
            p.unlink()

    def _flush_errs(self):
        if not self.errs:
            return
        errs, self.errs = self.errs, []
        self.n += 1
        name = f"{self.tag}-{self.n:05d}.parquet"
        p = CACHE / ("err-" + name)
        pq.write_table(pa.Table.from_pylist(errs, schema=ERR_SCHEMA), p, compression="zstd")
        self._put(p, f"fetch_errors/{name}")
        self.uploaded_errs += len(errs)
        if self.upload:
            p.unlink()

    def close(self):
        with self.lock:
            self._flush_rows(); self._flush_errs()


def load_state():
    p = STATE / "sites.json"
    return json.loads(p.read_text()) if p.exists() else {}


def load_seen(site_id):
    p = STATE / "seen" / f"{site_id}.txt"
    return set(p.read_text().split()) if p.exists() else set()


def save_seen(site_id, seen):
    (STATE / "seen").mkdir(parents=True, exist_ok=True)
    (STATE / "seen" / f"{site_id}.txt").write_text("\n".join(sorted(seen)) + "\n")


DEADLINE = None  # epoch seconds; set by run(max_minutes=...). Past it, sites stop at a resumable point instead of being killed mid-batch
GLOBAL_SEEN: set = set()  # hashes of every URL already collected by ANY site (committees republish member releases)
_gl = threading.Lock()


def past_deadline():
    return DEADLINE is not None and time.time() >= DEADLINE


def crawl_site(reg, st, sink, budget, max_pages, today):
    sid = reg["site_id"]
    seen = load_seen(sid)
    stats = dict(listing_pages=0, new=0, dup=0, errors=0, stop_reason="", earliest=st.get("earliest"), newest=st.get("newest"))
    in_run = set()
    meta = {k: reg[k] for k in ("kind", "chamber", "party", "state", "district", "side", "template")}

    def walk(start_url, phase):
        url, visited, pages = start_url, set(), 0
        while url and pages < max_pages:
            if url in visited:
                return None, "loop_in_pagination"
            visited.add(url)
            if past_deadline():
                return url, "deadline"  # resume at this page next run
            r = http.get(url, timeout=30, retries=2)
            pages += 1; stats["listing_pages"] += 1
            if not r.ok:
                sink.err(sid, "listing", url, r.blocked_by or r.error or f"http_{r.status}")
                return url, f"listing_error:{r.blocked_by or r.error or r.status}"
            spec = OVERRIDES.get(sid)
            items = ov.items(spec, r.text, r.final_url) if spec else ex.listing_items(r.text, r.final_url)
            items = [i for i in items if i["date"]] or items
            if not items:
                return None, "end_of_listing"
            fresh = []
            for i in items:
                k = h12(ex.canonical_url(i["url"]))
                if k in seen or k in in_run:
                    continue
                if k in GLOBAL_SEEN:  # collected under another site_id: keep one row, count the drop
                    stats["dup_other_site"] = stats.get("dup_other_site", 0) + 1
                    continue
                in_run.add(k); fresh.append((k, i))
            if not fresh:
                if phase == "head":
                    return None, "caught_up"
                nxt = (ov.next_url(spec, r.final_url) if spec else ex.next_page_url(r.text, r.final_url, 0))
                if nxt is None:
                    return None, "end_of_listing"
                url = nxt; continue  # backfill: page entirely known -> skip ahead
            for k, i in fresh:
                if stats["new"] >= budget:
                    return url, "budget"  # resume at this page next time
                if past_deadline():
                    return url, "deadline"  # items already stored are in `seen`; the rest of this page is re-read next run
                a = http.get(i["url"], timeout=30, retries=2)
                if not a.ok:
                    stats["errors"] += 1; sink.err(sid, "article", i["url"], a.blocked_by or a.error or f"http_{a.status}"); continue
                art = ex.parse_article(a.text, a.final_url, i["title"], i["date"])
                if len(art["body"]) < 50:
                    stats["errors"] += 1; sink.err(sid, "article_empty_body", i["url"], f"body_chars={len(art['body'])}"); continue
                if not art["date"]:
                    stats["errors"] += 1; sink.err(sid, "article_no_date", i["url"], "no date found"); continue
                if art["date"] > today:
                    stats["errors"] += 1; sink.err(sid, "article_future_date", i["url"], art["date"]); continue
                with _gl:
                    if k in GLOBAL_SEEN:  # another site's thread stored it while we fetched
                        stats["dup_other_site"] = stats.get("dup_other_site", 0) + 1
                        continue
                    GLOBAL_SEEN.add(k)
                seen.add(k); stats["new"] += 1
                stats["earliest"] = min(filter(None, [stats["earliest"], art["date"]]))
                stats["newest"] = max(filter(None, [stats["newest"], art["date"]]))
                sink.add(dict(url=ex.canonical_url(i["url"]), source_url=i["url"], title=art["title"] or i["title"], date=art["date"],
                              date_source=art["date_source"], body=art["body"], body_chars=len(art["body"]), site_id=sid,
                              member_or_committee=reg["name"], listing_url=reg["listing_url"], fetched_at=now(), **meta))
            url = (ov.next_url(spec, r.final_url) if spec else ex.next_page_url(r.text, r.final_url, 0))
            if url is None:
                # no pager on the very first page read = a script-driven list or an unrecognised pager, not a short archive
                return None, "no_pager_link_on_first_page" if pages == 1 and start_url == reg["listing_url"] else "end_of_listing"
        return url, "max_pages" if url else "end_of_listing"

    # Phase 1 reads the head of the listing; phase 2 resumes the backfill cursor. A first run is all phase 2 from page 1.
    cursor, done = st.get("cursor"), st.get("done", False)
    why = ""
    try:
        if not seen:
            nxt, why = walk(reg["listing_url"], "backfill")
            cursor, done = nxt, why == "end_of_listing"
        else:
            _, why = walk(reg["listing_url"], "head")
            if why in ("caught_up", "end_of_listing") and not cursor and not done:
                cursor = reg["listing_url"]  # cursor lost (state rebuilt from the dataset): backfill from page 1, skipping known pages
            if why in ("caught_up", "end_of_listing") and cursor and not done:
                nxt, why = walk(cursor, "backfill")
                cursor, done = nxt, why == "end_of_listing"
    except Exception as e:  # never let one site kill the run
        sink.err(sid, "crawl_exception", reg["listing_url"], f"{type(e).__name__}: {e}")
        why = f"exception:{type(e).__name__}"
    save_seen(sid, seen)
    stats["stop_reason"] = why
    # silent-site bookkeeping: consecutive runs with a readable listing that yielded no new item (see discover.silent_sites)
    failed_read = why.startswith(("listing_error", "exception", "deadline"))
    runs_since_new = 0 if stats["new"] > 0 else (st.get("runs_since_new") or 0) + (0 if failed_read else 1)
    new_state = dict(st, cursor=None if done else cursor, done=bool(done), earliest=stats["earliest"],
                     newest=stats["newest"], items_total=len(seen), last_run=now(), last_stop_reason=why,
                     runs_since_new=runs_since_new, last_new_at=now() if stats["new"] > 0 else st.get("last_new_at"))
    return new_state, stats


def run(only=None, budget=150, max_pages=400, upload=True, workers=24, tag=None, limit=None, max_minutes=None):
    global DEADLINE
    DEADLINE = time.time() + max_minutes * 60 if max_minutes else None
    from .registry import is_active
    reg = [r for r in csv.DictReader(open(ROOT / "registry" / "sites.csv")) if r["status"] == "ok" and is_active(r)]  # departed members are not crawled
    if only:
        reg = [r for r in reg if r["site_id"] in only]
    if limit:
        reg = reg[:limit]
    tag = tag or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    state = load_state()
    for p in (STATE / "seen").glob("*.txt") if (STATE / "seen").exists() else []:
        GLOBAL_SEEN.update(p.read_text().split())
    reg.sort(key=lambda r: (state.get(r["site_id"], {}).get("items_total") or 0, r["site_id"]))  # least-collected first, so a deadline never starves the same sites twice
    sink = Sink(upload, tag)
    today = date.today().isoformat()
    summary = {}

    def one(r):
        if past_deadline():
            return  # not started: state untouched, picked up next run
        ns, stats = crawl_site(r, state.get(r["site_id"], {}), sink, budget, max_pages, today)
        with _gl:
            state[r["site_id"]] = ns; summary[r["site_id"]] = stats
            STATE.mkdir(exist_ok=True)
            (STATE / "sites.json").write_text(json.dumps(state, indent=1, sort_keys=True))  # checkpoint: survives a killed run
        print(f"{r['site_id']:12s} new={stats['new']:4d} err={stats['errors']:3d} {stats['stop_reason']}", flush=True)

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(one, reg))
    sink.close()
    STATE.mkdir(exist_ok=True)
    (STATE / "sites.json").write_text(json.dumps(state, indent=1, sort_keys=True))
    dups = sum(s.get("dup_other_site", 0) for s in summary.values())
    run_sum = dict(dup_url_dropped_already_held_by_other_site=dups, tag=tag, at=now(), sites_attempted=len(reg), rows_uploaded=sink.uploaded_rows, error_rows=sink.uploaded_errs,
                   new_items=sum(s["new"] for s in summary.values()), uploaded=upload,
                   sites_not_started=len(reg) - len(summary),
                   more_to_do=len(reg) > len(summary) or any(s["stop_reason"] in ("budget", "deadline") for s in summary.values()))  # drives the self-chaining workflow
    (STATE / "last_run.json").write_text(json.dumps(run_sum, indent=1))
    print(json.dumps(run_sum))
    return run_sum


def rebuild_state():
    """Make state/ agree with what is actually on Hugging Face: seen hashes = url hashes of stored rows, per site. Run after an
    interrupted run, so rows that were fetched but never uploaded are fetched again and nothing is double-counted."""
    import tempfile
    from collections import defaultdict
    from huggingface_hub import HfApi, hf_hub_download
    files = [f for f in HfApi().list_repo_files(REPO_ID, repo_type="dataset") if f.startswith("data/") and f.endswith(".parquet")]
    hs, dates = defaultdict(set), {}
    for f in files:
        p = hf_hub_download(REPO_ID, f, repo_type="dataset", cache_dir=tempfile.gettempdir() + "/cpr_hf")
        for r in pq.read_table(p, columns=["url", "site_id", "date"]).to_pylist():
            hs[r["site_id"]].add(h12(r["url"]))
            lo, hi = dates.get(r["site_id"], ("9999", "0")); dates[r["site_id"]] = (min(lo, r["date"]), max(hi, r["date"]))
        Path(p).resolve().unlink(missing_ok=True)
    state = load_state()
    (STATE / "seen").mkdir(parents=True, exist_ok=True)
    for p in (STATE / "seen").glob("*.txt"):
        if p.stem not in hs:
            p.unlink()
    for sid, s in hs.items():
        save_seen(sid, s)
        st = state.setdefault(sid, {})
        st.update(items_total=len(s), earliest=dates[sid][0], newest=dates[sid][1])
    for sid in list(state):
        if sid not in hs:
            del state[sid]
    (STATE / "sites.json").write_text(json.dumps(state, indent=1, sort_keys=True))
    print(f"rebuilt state from {len(files)} shards: {sum(len(v) for v in hs.values())} rows, {len(hs)} sites")
