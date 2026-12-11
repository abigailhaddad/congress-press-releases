"""Automated checks. Run: python checks/run_checks.py [--data DIR | --hf]   (exit 1 on any failure)

Every bug found during development is encoded here. --hf streams each parquet shard from the dataset one at a time and
deletes it, so local disk stays small. Without --data/--hf only the registry/state checks run.
"""
import argparse, csv, json, re, sys, tempfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import pyarrow.parquet as pq
from congress_press import extract as ex, crawl

FAILS, WARNS = [], []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not ok:
        FAILS.append(name)


def warn(name, detail):
    print("WARN " + name + f"  [{detail}]"); WARNS.append(name)


def fam(host):
    h = host.lower().removeprefix("www.")
    return h


def registry_checks():
    rows = list(csv.DictReader(open(ROOT / "registry" / "sites.csv")))
    check("registry: not empty", len(rows) > 0, f"{len(rows)} rows")
    check("registry: site_id unique", len({r["site_id"] for r in rows}) == len(rows))
    ok = [r for r in rows if r["status"] == "ok"]
    bad = [r for r in rows if r["status"] != "ok"]  # includes departed members; reports count failures among active rows only
    check("registry: ok + failed == total", len(ok) + len(bad) == len(rows), f"{len(ok)} + {len(bad)} = {len(rows)}")
    check("registry: every failed site has a reason", all(r["failure_reason"] for r in bad))
    check("registry: every ok site has a listing_url on its own host", all(r["listing_url"] and fam(urlsplit(r["listing_url"]).netloc).split(".")[-2:] == fam(urlsplit(r["homepage"]).netloc).split(".")[-2:] for r in ok))
    # same-named offices under different parents must have distinct site_ids / chambers (e.g. "Committee on Appropriations")
    by_name = defaultdict(set)
    for r in rows:
        by_name[r["name"]].add((r["site_id"], r["chamber"], r["side"]))
    dup = {n: v for n, v in by_name.items() if len(v) > 1}
    check("registry: same-named entries are distinguishable by site_id", all(len({s for s, _, _ in v}) == len(v) for v in by_name.values()), f"{len(dup)} repeated names")
    return {r["site_id"]: r for r in rows}


def state_checks(reg):
    sp = ROOT / "state" / "sites.json"
    if not sp.exists():
        warn("state: no sites.json yet", ""); return {}
    st = json.loads(sp.read_text())
    check("state: every state site is in the registry", all(s in reg for s in st))
    n_seen = {}
    for sid in st:
        p = ROOT / "state" / "seen" / f"{sid}.txt"
        n_seen[sid] = len(p.read_text().split()) if p.exists() else 0
    check("state: items_total == seen-hash count per site", all(st[s].get("items_total", 0) == n_seen[s] for s in st),
          str([s for s in st if st[s].get("items_total", 0) != n_seen[s]][:5]))
    return n_seen


class Acc:
    def __init__(self):
        self.n = 0; self.urls = Counter(); self.per_site = Counter(); self.problems = defaultdict(list)
        self.site_meta = defaultdict(set); self.min_d = "9999"; self.max_d = "0000"; self.shards = 0
        self.per_template = Counter(); self.hashes = defaultdict(set); self.site_titles = Counter()


ENT = re.compile(r"&(?:amp|rsquo|lsquo|ldquo|rdquo|nbsp|quot|#\d{2,5}|#x[0-9a-f]{2,4});", re.I)
MOJI = re.compile("â€|Ã©|Ã¨|�")


def scan_table(t, acc, reg, today):
    for r in t.to_pylist():
        acc.n += 1
        u = r["url"]; acc.urls[u] += 1; acc.per_site[r["site_id"]] += 1; acc.hashes[r["site_id"]].add(crawl.h12(u))
        acc.per_template[r["template"]] += 1; acc.site_titles[(r["site_id"], r["title"].strip().lower())] += 1
        if len((r["title"] or "").split()) < 3: acc.problems["title_under_3_words"].append(u)
        if r["body"].lstrip()[:40].lower().startswith(("skip to", "modal search", "menu", "home /")): acc.problems["body_starts_with_menu_chrome"].append(u)
        if re.search(r"(?:^|\n)(?:Print|Email|Share|Tweet|Previous Article|Next Article)\s*$", r["body"]): acc.problems["body_ends_with_share_chrome"].append(u)
        P = acc.problems
        if not r["body"] or len(r["body"].strip()) < 50 or r["body_chars"] != len(r["body"]):
            P["empty_or_inconsistent_body"].append(u)
        if not r["title"] or not r["title"].strip():
            P["empty_title"].append(u)
        d = r["date"]
        if not d or ex.parse_date(d) != d:
            P["date_unparseable"].append(u)
        else:
            if d > today: P["date_in_future"].append(u)
            if d < "1995-01-01": P["date_before_1995"].append(u)
            acc.min_d, acc.max_d = min(acc.min_d, d), max(acc.max_d, d)
        if ex.canonical_url(u) != u:
            P["url_not_canonical"].append(u)
        if ENT.search(r["body"] or "") or ENT.search(r["title"] or ""):
            P["html_entity_left_in_text"].append(u)
        if MOJI.search(r["body"] or "") or MOJI.search(r["title"] or ""):
            P["mojibake"].append(u)
        if re.search(r"<(p|div|span|br|a)\b", r["body"] or "", re.I):
            P["html_tags_in_body"].append(u)
        if r["site_id"] not in reg:
            P["site_id_not_in_registry"].append(u)
        else:
            g = reg[r["site_id"]]
            if (g["chamber"], g["name"], g["kind"]) != (r["chamber"], r["member_or_committee"], r["kind"]):
                P["row_disagrees_with_registry_name_or_chamber"].append(u)
            if fam(urlsplit(u).netloc).split(".")[-2:] != fam(urlsplit(g["homepage"]).netloc).split(".")[-2:]:
                P["url_host_not_registry_host"].append(u)
        acc.site_meta[r["site_id"]].add((r["member_or_committee"], r["chamber"]))


def data_checks(reg, n_seen, shards):
    acc, today = Acc(), date.today().isoformat()
    for t in shards:
        acc.shards += 1; scan_table(t, acc, reg, today)
    print(f"-- scanned {acc.n} rows in {acc.shards} shards; dates {acc.min_d}..{acc.max_d}")
    for k in ["empty_or_inconsistent_body", "empty_title", "date_unparseable", "date_in_future", "url_not_canonical", "html_entity_left_in_text",
              "mojibake", "html_tags_in_body", "site_id_not_in_registry", "row_disagrees_with_registry_name_or_chamber", "url_host_not_registry_host"]:
        check(f"data: {k} == 0", not acc.problems[k], f"{len(acc.problems[k])} e.g. {acc.problems[k][:2]}")
    if acc.problems["date_before_1995"]:
        warn("data: dates before 1995", f"{len(acc.problems['date_before_1995'])} e.g. {acc.problems['date_before_1995'][:2]}")
    rep = [(k, c) for k, c in acc.site_titles.items() if c >= 3]
    check("data: no title repeated 3+ times within one site (site-name / nav-label titles)", not rep, f"{rep[:3]}")
    for k in ("title_under_3_words", "body_starts_with_menu_chrome", "body_ends_with_share_chrome"):
        check(f"data: {k} == 0", not acc.problems[k], f"{len(acc.problems[k])} e.g. {acc.problems[k][:2]}")
    dups = [u for u, c in acc.urls.items() if c > 1]
    check("data: canonical url unique across all shards", not dups, f"{len(dups)} duplicated e.g. {dups[:2]}")
    check("data: each site_id carries exactly one name+chamber", all(len(v) == 1 for v in acc.site_meta.values()))
    # both directions: registry-ok sites with no rows, and rows only from ok sites
    ok_ids = {s for s, r in reg.items() if r["status"] == "ok"}
    check("data: rows only from registry-ok sites", set(acc.per_site) <= ok_ids, str(sorted(set(acc.per_site) - ok_ids)[:5]))
    silent = sorted(ok_ids - set(acc.per_site))
    if silent:
        warn("data: registry-ok sites with zero rows (check fetch_errors / not yet crawled)", f"{len(silent)} e.g. {silent[:5]}")
    # reconcile to state
    if n_seen:
        mism = {s: (n_seen[s], acc.per_site.get(s, 0)) for s in n_seen if n_seen[s] != acc.per_site.get(s, 0)}
        check("reconcile: state seen-count == parquet rows per site", not mism, f"{len(mism)} mismatched e.g. {dict(list(mism.items())[:3])}")
        hm = [s for s in n_seen if set(open(ROOT / 'state' / 'seen' / f'{s}.txt').read().split()) != acc.hashes.get(s, set())] if n_seen else []
        check("reconcile: seen hashes == parquet url hashes per site", not hm, str(hm[:5]))
    lr = ROOT / "state" / "last_run.json"
    return acc


def unit_checks():
    # regressions found while building; mirrored in tests/
    check("text: entity decode", ex.clean_text("Rep. O&rsquo;Rourke &amp; &quot;Co&quot;") == 'Rep. O’Rourke & "Co"')
    check("text: curly quotes kept, nbsp->space", ex.clean_text("it’s\xa0fine “x”") == "it’s fine “x”")
    check("date: month-name", ex.parse_date("December 9, 2026") == "2026-12-09")
    check("date: abbreviated + dot", ex.parse_date("Sept. 3, 2025") == "2025-09-03")
    check("date: 2-digit year numeric", ex.parse_date("12.09.26") == "2026-12-09")
    check("date: day-month-year", ex.parse_date("9 December 2026") == "2026-12-09")
    check("date: ISO datetime with T and offset (meta tags)", ex.parse_date("2026-12-08T10:00:00-05:00") == "2026-12-08")
    check("date: impossible rejected", ex.parse_date("February 30, 2026") is None)
    check("date: year-less listing date not guessed", ex.parse_date("Dec 09") is None)
    check("url: canonical strips www/utm/slash/fragment", ex.canonical_url("http://WWW.Foo.house.gov/a/b/?utm_source=x#top") == "https://foo.house.gov/a/b")


def roster_unit_checks():
    """Run every offline test in tests/test_roster.py as a named check (roster diff, departed rows, cross-check, issue dedupe, silent sites, feeds)."""
    sys.path.insert(0, str(ROOT))
    from tests import test_roster
    for n in sorted(dir(test_roster)):
        if n.startswith("test_"):
            try:
                getattr(test_roster, n)(); check("roster: " + n[5:], True)
            except Exception as e:
                check("roster: " + n[5:], False, f"{type(e).__name__}: {e}")


def registry_active_checks(reg):
    rows = list(reg.values())
    inactive = [r for r in rows if (r.get("active") or "").lower() == "false"]
    check("registry: inactive rows carry a departed_date", all(r.get("departed_date") for r in inactive))
    check("registry: active rows have no departed_date", all(not r.get("departed_date") for r in rows if r not in inactive))
    check("registry: active is blank/true/false only", all((r.get("active") or "true").lower() in ("true", "false") for r in rows))


def shards_local(d):
    for p in sorted(Path(d).glob("*.parquet")):
        yield pq.read_table(p)


def shards_hf():
    from huggingface_hub import HfApi, hf_hub_download
    api = HfApi()
    files = [f for f in api.list_repo_files(crawl.REPO_ID, repo_type="dataset") if f.startswith("data/") and f.endswith(".parquet")]
    for f in files:
        p = hf_hub_download(crawl.REPO_ID, f, repo_type="dataset", cache_dir=tempfile.gettempdir() + "/cpr_hfcache")
        yield pq.read_table(p)
        Path(p).resolve().unlink(missing_ok=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--data"); ap.add_argument("--hf", action="store_true")
    a = ap.parse_args()
    unit_checks()
    roster_unit_checks()
    reg = registry_checks()
    registry_active_checks(reg)
    n_seen = state_checks(reg)
    if a.data or a.hf:
        data_checks(reg, n_seen, shards_local(a.data) if a.data else shards_hf())
    print(f"\n{len(FAILS)} failed, {len(WARNS)} warnings")
    sys.exit(1 if FAILS else 0)
