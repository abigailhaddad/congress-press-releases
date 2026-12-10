"""Reconcile registry -> state -> Hugging Face rows. Prints a table of counts and what each covers. Streams shards (no local copy kept)."""
import csv, json, sys, tempfile
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import pyarrow.parquet as pq
from huggingface_hub import HfApi, hf_hub_download
from congress_press import crawl

reg = list(csv.DictReader(open(ROOT / "registry" / "sites.csv")))
st = json.loads((ROOT / "state" / "sites.json").read_text())
api = HfApi()
files = api.list_repo_files(crawl.REPO_ID, repo_type="dataset")
rows = Counter(); dates = {}; urls = set(); n = 0; dup = 0
for f in files:
    if f.startswith("data/") and f.endswith(".parquet"):
        p = hf_hub_download(crawl.REPO_ID, f, repo_type="dataset", cache_dir=tempfile.gettempdir() + "/cpr_hf")
        t = pq.read_table(p, columns=["url", "site_id", "date"]).to_pylist()
        for r in t:
            n += 1
            if r["url"] in urls: dup += 1
            urls.add(r["url"]); rows[r["site_id"]] += 1
            lo, hi = dates.get(r["site_id"], ("9999", "0"))
            dates[r["site_id"]] = (min(lo, r["date"]), max(hi, r["date"]))
        Path(p).resolve().unlink(missing_ok=True)
errs = Counter(); ne = 0
for f in files:
    if f.startswith("fetch_errors/"):
        p = hf_hub_download(crawl.REPO_ID, f, repo_type="dataset", cache_dir=tempfile.gettempdir() + "/cpr_hf")
        for r in pq.read_table(p).to_pylist():
            errs[(r["stage"], r["reason"][:40])] += 1; ne += 1
        Path(p).resolve().unlink(missing_ok=True)
ok = [r for r in reg if r["status"] == "ok"]
print(f"registry rows: {len(reg)}  ok: {len(ok)}  failed: {len(reg)-len(ok)}")
print(f"ok sites attempted in state: {sum(1 for r in ok if r['site_id'] in st)}; with >=1 row on HF: {sum(1 for r in ok if rows[r['site_id']])}")
print(f"state items_total sum: {sum(v.get('items_total',0) for v in st.values())}   HF rows: {n}   duplicate URLs on HF: {dup}   distinct: {len(urls)}")
print(f"sites done (backfill reached end of listing): {sum(1 for v in st.values() if v.get('done'))} of {len(st)}")
print(f"fetch_errors rows: {ne}"); [print("  ", k, v) for k, v in errs.most_common(12)]
bad = [(s, st[s].get("items_total", 0), rows[s]) for s in st if st[s].get("items_total", 0) != rows[s]]
print("state vs HF per-site mismatches:", len(bad), bad[:5])
print("rows by template:", Counter(next(r["template"] for r in reg if r["site_id"] == s) for s in rows for _ in range(rows[s])))
print("date range:", min(v[0] for v in dates.values()), max(v[1] for v in dates.values()))
