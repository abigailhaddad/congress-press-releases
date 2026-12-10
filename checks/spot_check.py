"""Independent spot-check: re-fetch live pages for a sample of dataset rows and compare field by field.

Independent of the scraper's extraction: the live page is reduced with a plain tag-strip (regex, no selectors), then the row's
title, date and body fragments are looked for in that text. Writes proof/spot_check.csv and proof/spot_check.md
(source URL, our value, what the live page shows). Sample = random + oldest + shortest bodies + entity/quote-heavy + each template.
Usage: python checks/spot_check.py --data DIR [--n 40]
"""
import argparse, csv, html, random, re, sys
from pathlib import Path
import pyarrow.parquet as pq
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from congress_press import http, extract as ex


def plain(h):
    h = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", h)
    h = re.sub(r"(?s)<[^>]+>", " ", h)
    t = html.unescape(h).replace("\xa0", " ")
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", t).strip()


def norm(s):
    return plain(s)


def squash(s):
    return re.sub(r"\s+", "", s)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--data", required=True); ap.add_argument("--n", type=int, default=40); ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rows = []
    for p in sorted(Path(a.data).glob("*.parquet")):
        rows += pq.read_table(p).to_pylist()
    rnd = random.Random(a.seed)
    pick = {}
    def add(r, why):
        pick.setdefault(r["url"], (r, why))
    for r in rnd.sample(rows, min(a.n, len(rows))): add(r, "random")
    for r in sorted(rows, key=lambda r: r["date"])[:5]: add(r, "oldest")
    for r in sorted(rows, key=lambda r: r["body_chars"])[:5]: add(r, "shortest_body")
    for r in sorted(rows, key=lambda r: -len(re.findall(r"[’“”–—]", r["body"])))[:5]: add(r, "most_curly_quotes_dashes")
    for r in [r for r in rows if re.search(r"&[a-z]+;|&#", r["body"])][:3]: add(r, "entity_like_text")
    by_t = {}
    for r in rows: by_t.setdefault(r["template"], []).append(r)
    for t, rs in by_t.items():
        for r in rnd.sample(rs, min(3, len(rs))): add(r, f"template:{t}")
    out = []
    for r, why in pick.values():
        res = http.get(r["source_url"], timeout=30, retries=1)
        rec = dict(url=r["url"], why=why, site_id=r["site_id"], template=r["template"], our_title=r["title"], our_date=r["date"], our_date_source=r["date_source"],
                   our_body_chars=r["body_chars"], our_body_start=r["body"][:150], our_body_end=r["body"][-150:], live_status=res.status or res.blocked_by or res.error)
        if res.ok:
            live = plain(res.text)
            nt = norm(r["title"])
            rec["title_found_on_live_page"] = squash(nt) in squash(live)
            d = r["date"]; y, m, dd = d.split("-")
            from datetime import date as D
            dt = D(int(y), int(m), int(dd))
            cands = {d, f"{dt.strftime('%B')} {dt.day}, {y}", f"{dt.strftime('%b')} {dt.day}, {y}", f"{dt.strftime('%b')}. {dt.day}, {y}", f"{m}.{dd}.{y[2:]}", f"{m}/{dd}/{y}", f"{dt.month}/{dt.day}/{y}", f"{m}.{dd}.{y}", f"{dt.strftime('%b')} {dd} {y}", f"{dt.strftime('%B')} {dd}, {y}", f"{dt.strftime('%A')}, {dt.strftime('%B')} {dt.day}, {y}"}
            rec["date_found_on_live_page"] = any(c in live or c in res.text for c in cands)
            ob = norm(r["body"])
            rec["body_start_found"] = squash(ob[:120]) in squash(live)
            rec["body_end_found"] = squash(ob[-120:]) in squash(live)
            rec["live_text_chars"] = len(live)
        out.append(rec)
    (ROOT / "proof").mkdir(exist_ok=True)
    keys = list(out[0].keys()); keys += [k for o in out for k in o if k not in keys]
    keys = list(dict.fromkeys(keys))
    with open(ROOT / "proof" / "spot_check.csv", "w", newline="") as f:
        w = csv.DictWriter(f, keys); w.writeheader(); w.writerows(out)
    ok = [o for o in out if o["live_status"] == 200]
    summ = {k: sum(bool(o.get(k)) for o in ok) for k in ("title_found_on_live_page", "date_found_on_live_page", "body_start_found", "body_end_found")}
    with open(ROOT / "proof" / "spot_check.md", "w") as f:
        f.write(f"# Spot check\n\nSample {len(out)} rows ({len(ok)} live pages fetched OK). Fields found on the live page (plain tag-strip, independent of the scraper): {summ}\n\n")
        for o in out:
            f.write(f"## {o['why']} | {o['site_id']} | {o['template']}\n- URL: {o['url']}\n- our title: {o['our_title']}\n- our date: {o['our_date']} ({o['our_date_source']})\n- live status: {o['live_status']}; title on page: {o.get('title_found_on_live_page')}; date on page: {o.get('date_found_on_live_page')}; body start/end on page: {o.get('body_start_found')}/{o.get('body_end_found')}\n- our body start: {o['our_body_start']!r}\n- our body end: {o['our_body_end']!r}\n\n")
    print(summ, "of", len(ok), "of", len(out))
    for o in ok:
        bad = [k for k in ("title_found_on_live_page", "date_found_on_live_page", "body_start_found", "body_end_found") if not o.get(k)]
        if bad: print("MISMATCH", o["url"], bad)

if __name__ == "__main__":
    main()
