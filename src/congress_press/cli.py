import argparse, json
from . import discover, crawl


def main(argv=None):
    ap = argparse.ArgumentParser(prog="congress-press")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("discover", help="rebuild registry/sites.csv")
    d.add_argument("--only", nargs="*"); d.add_argument("--workers", type=int, default=8)
    c = sub.add_parser("crawl", help="collect new press releases; stream to Hugging Face")
    c.add_argument("--only", nargs="*"); c.add_argument("--budget", type=int, default=150, help="max new items per site per run")
    c.add_argument("--max-pages", type=int, default=400); c.add_argument("--workers", type=int, default=16)
    c.add_argument("--no-upload", action="store_true", help="write shards to cache/ instead of Hugging Face")
    c.add_argument("--limit", type=int)
    sub.add_parser("reprobe", help="monthly: re-probe failed + changed sites, write registry/changes/<date>.md")
    sub.add_parser("rebuild-state", help="rewrite state/ from the rows stored on Hugging Face")
    a = ap.parse_args(argv)
    if a.cmd == "reprobe":
        discover.reprobe()
    elif a.cmd == "rebuild-state":
        crawl.rebuild_state()
    elif a.cmd == "discover":
        discover.main(workers=a.workers, only=a.only)
    else:
        crawl.run(only=a.only, budget=a.budget, max_pages=a.max_pages, upload=not a.no_upload, workers=a.workers, limit=a.limit)


if __name__ == "__main__":
    main()
