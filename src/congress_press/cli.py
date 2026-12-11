import argparse, json
from . import discover, crawl, roster_diff, feeds


def main(argv=None):
    ap = argparse.ArgumentParser(prog="congress-press")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("discover", help="rebuild registry/sites.csv")
    d.add_argument("--only", nargs="*"); d.add_argument("--workers", type=int, default=8)
    c = sub.add_parser("crawl", help="collect new press releases; stream to Hugging Face")
    c.add_argument("--only", nargs="*"); c.add_argument("--budget", type=int, default=150, help="max new items per site per run")
    c.add_argument("--max-pages", type=int, default=400); c.add_argument("--workers", type=int, default=16)
    c.add_argument("--no-upload", action="store_true", help="write shards to cache/ instead of Hugging Face")
    c.add_argument("--limit", type=int); c.add_argument("--max-minutes", type=float, default=None, help="stop starting new work after this long; finish and upload cleanly")
    sub.add_parser("reprobe", help="monthly: re-probe failed + changed sites, write registry/changes/<date>.md")
    r = sub.add_parser("roster-diff", help="weekly: compare the current roster to the registry (bioguide id), cross-check two official lists")
    r.add_argument("--apply", action="store_true", help="update registry/sites.csv (departed -> active=false, new/changed sites added)")
    r.add_argument("--probe", action="store_true", help="with --apply: probe added/changed/returned sites for a press-release listing")
    r.add_argument("--issue", action="store_true", help="open or update the single GitHub issue (needs gh + GH_TOKEN)")
    f = sub.add_parser("feeds", help="for walled sites, look for an RSS/Atom feed their own homepage advertises (public route only)")
    f.add_argument("--only", nargs="*"); f.add_argument("--all-failed", action="store_true")
    sub.add_parser("rebuild-state", help="rewrite state/ from the rows stored on Hugging Face")
    a = ap.parse_args(argv)
    if a.cmd == "roster-diff":
        roster_diff.main(apply_changes=a.apply, probe=a.probe, issue=a.issue)
    elif a.cmd == "feeds":
        feeds.main(only=a.only, all_failed=a.all_failed)
    elif a.cmd == "reprobe":
        discover.reprobe()
    elif a.cmd == "rebuild-state":
        crawl.rebuild_state()
    elif a.cmd == "discover":
        discover.main(workers=a.workers, only=a.only)
    else:
        crawl.run(only=a.only, budget=a.budget, max_pages=a.max_pages, upload=not a.no_upload, workers=a.workers, limit=a.limit, max_minutes=a.max_minutes)


if __name__ == "__main__":
    main()
