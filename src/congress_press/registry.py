"""Registry CSV helpers. The registry stays one CSV; columns added later (active, departed_date, feed_url, feed_status) are
optional on read: a missing or blank `active` means active, so older copies of the file still load."""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "registry" / "sites.csv"
FIELDS = ["site_id", "kind", "name", "chamber", "party", "state", "district", "side", "homepage", "listing_url", "template",
          "scope", "status", "failure_reason", "first_page_items", "probed_at", "active", "departed_date", "feed_url", "feed_status"]


def is_active(r):
    return (r.get("active") or "").strip().lower() != "false"


def read(path=None):
    return list(csv.DictReader(open(path or PATH, newline="")))


def write(rows, path=None):
    out = []
    for r in rows:
        r = dict(r)
        r["active"] = "true" if is_active(r) else "false"
        if r["active"] == "true":
            r["departed_date"] = ""
        out.append(r)
    with open(path or PATH, "w", newline="") as f:
        w = csv.DictWriter(f, FIELDS, extrasaction="ignore", restval="")
        w.writeheader(); w.writerows(out)
