"""Weekly roster diff: current unitedstates/congress-legislators roster vs registry/sites.csv, cross-checked against two
official public lists (House Clerk MemberData.xml, senate.gov senators_cfm.xml). Matching is on bioguide id (= site_id), never
on name. Disagreements between sources are reported, not resolved by guessing.

Rules:
  added      in the roster, not in the registry                       -> row added, then probed
  removed    active in the registry, not in the roster                -> marked active=false + departed_date, ONLY when the
                                                                         chamber's official list also omits the member
  held       absent from the roster but still on the official list    -> flagged, left active
  changed    roster website differs from registry homepage            -> homepage updated, site re-probed
  reactivated inactive in the registry, back in the roster            -> active again, re-probed
"""
import json, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
import requests
from . import registry as reg, discover, http

SENATE_XML = "https://www.senate.gov/general/contact_information/senators_cfm.xml"
HOUSE_XML = "https://clerk.house.gov/xml/lists/MemberData.xml"
ISSUE_TITLE = "Roster changes pending review"
ROOT = reg.ROOT


def norm_site(u):
    """Compare websites ignoring scheme, www, case, trailing slash, and anything after the host path root."""
    u = (u or "").strip()
    if not u:
        return ""
    p = urlsplit(u if "//" in u else "//" + u)
    return (p.netloc.lower().removeprefix("www.") + p.path.rstrip("/")).lower()


def parse_senate(xml_text):
    out = {}
    for m in ET.fromstring(xml_text).iter("member"):
        bid = (m.findtext("bioguide_id") or "").strip()
        if bid:
            out[bid] = dict(name=(m.findtext("member_full") or "").strip(), website=(m.findtext("website") or "").strip())
    return out


def parse_house(xml_text):
    """MemberData.xml lists members (and vacancies, which carry no bioguideID). It has no website field: presence check only."""
    out = {}
    for m in ET.fromstring(xml_text).iter("member"):
        bid = (m.findtext("member-info/bioguideID") or "").strip()
        if bid:
            out[bid] = dict(name=(m.findtext("member-info/official-name") or "").strip(), website="")
    return out


def fetch_sources():
    # robots-agnostic government data files, fetched once each with the project's user agent
    senate = parse_senate(requests.get(SENATE_XML, headers={"User-Agent": http.UA}, timeout=60).content)
    house = parse_house(requests.get(HOUSE_XML, headers={"User-Agent": http.UA}, timeout=60).content)
    return senate, house


def diff(registry_rows, roster_rows, senate, house):
    """Pure function. registry_rows/roster_rows: lists of dicts with site_id, kind, name, chamber, homepage. Members only."""
    regm = {r["site_id"]: r for r in registry_rows if r["kind"] == "member"}
    ros = {r["site_id"]: r for r in roster_rows if r["kind"] == "member"}
    src = {"Senate": senate, "House": house}
    d = dict(added=[], removed=[], held=[], changed=[], reactivated=[], disagreements=[])
    for sid, r in ros.items():
        if sid not in regm:
            d["added"].append(r)
        else:
            o = regm[sid]
            if not reg.is_active(o):
                d["reactivated"].append(dict(r, old_homepage=o["homepage"]))
            elif norm_site(r["homepage"]) != norm_site(o["homepage"]):
                d["changed"].append(dict(r, old_homepage=o["homepage"]))
    for sid, o in regm.items():
        if sid in ros or not reg.is_active(o):
            continue
        in_src = sid in src.get(o["chamber"], {})
        (d["held"] if in_src else d["removed"]).append(o)
    # cross-check, by chamber, roster vs official list
    for ch, s in src.items():
        rch = {sid: r for sid, r in ros.items() if r["chamber"] == ch}
        for sid in sorted(set(rch) - set(s)):
            d["disagreements"].append(dict(kind="roster_only", site_id=sid, name=rch[sid]["name"], chamber=ch, detail=f"in congress-legislators, not on the {ch} official list"))
        for sid in sorted(set(s) - set(rch)):
            where = "in the roster under the other chamber" if sid in ros else "not in congress-legislators"
            d["disagreements"].append(dict(kind="source_only", site_id=sid, name=s[sid]["name"], chamber=ch, detail=f"on the {ch} official list, {where}"))
    for sid, s in senate.items():
        r = ros.get(sid)
        if r and s["website"] and r["homepage"] and norm_site(s["website"]).split("/")[0] != norm_site(r["homepage"]).split("/")[0]:  # host only: some sites live under /public
            d["disagreements"].append(dict(kind="website", site_id=sid, name=r["name"], chamber="Senate",
                                           detail=f"congress-legislators {r['homepage']} vs senate.gov {s['website']}"))
    return d


def counts(d):
    return {k: len(v) for k, v in d.items()}


def has_news(d):
    return any(d[k] for k in d)


def render(d, today, limit=200):
    L = [f"# Roster changes {today}", "",
         "Matched on bioguide id. Sources: unitedstates/congress-legislators (primary), House Clerk MemberData.xml and senate.gov "
         "senators_cfm.xml (cross-check; the House list carries no websites, so website disagreements are checked for the Senate only). "
         "Members only; committees are handled by the monthly re-probe.", "",
         "Counts: " + ", ".join(f"{k} {n}" for k, n in counts(d).items()), ""]

    def sect(title, items, fmt):
        L.append(f"## {title} ({len(items)})"); L.append("")
        for x in items[:limit]:
            L.append("- " + fmt(x))
        if len(items) > limit:
            L.append(f"- ... {limit} of {len(items)} shown")
        L.append("")
    m = lambda x: f"{x['site_id']} {x['name']} ({x['chamber']}, {x.get('party', '')} {x.get('state', '')}{x.get('district', '')})"
    sect("Added to roster (row added and probed)", d["added"], lambda x: f"{m(x)}: {x['homepage'] or 'no website in roster'}")
    sect("Departed (marked active=false; rows and history kept)", d["removed"], lambda x: f"{x['site_id']} {x['name']} ({x['chamber']})")
    sect("Held: absent from roster but still on the chamber's official list (left active)", d["held"], lambda x: f"{x['site_id']} {x['name']} ({x['chamber']})")
    sect("Website changed (homepage updated, re-probed)", d["changed"], lambda x: f"{m(x)}: {x['old_homepage']} -> {x['homepage']}")
    sect("Returned to roster (reactivated, re-probed)", d["reactivated"], lambda x: f"{m(x)}: {x['homepage']}")
    sect("Source disagreements (not resolved here)", d["disagreements"], lambda x: f"[{x['kind']}] {x['site_id']} {x['name']}: {x['detail']}")
    return "\n".join(L)


def apply(d, registry_rows, today):
    """Return (new_registry_rows, rows_to_probe). Departed members keep their row; nothing is deleted."""
    rows = {r["site_id"]: dict(r) for r in registry_rows}
    order = [r["site_id"] for r in registry_rows]
    for o in d["removed"]:
        rows[o["site_id"]].update(active="false", departed_date=today)
    probe = []
    for r in d["added"] + d["changed"] + d["reactivated"]:
        base = {k: r.get(k, "") for k in ("site_id", "kind", "name", "chamber", "party", "state", "district", "side", "homepage")}
        base["active"] = "true"
        probe.append(base)
        if r["site_id"] not in rows:
            order.append(r["site_id"])
        rows[r["site_id"]] = dict(rows.get(r["site_id"], {}), **base, probed_at="")
    return [rows[s] for s in order], probe


def probe_rows(probe, workers=2):
    """discover_one with its own path cap (7 on house.gov, 24 elsewhere), the shared throttle and the house.gov cooldown. A failed
    probe comes back as a row with status=failed and a reason; it is never dropped."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(discover.discover_one, probe))


def find_issue_number(issues_json, title=ISSUE_TITLE):
    for i in issues_json:
        if i.get("title") == title:
            return i["number"]
    return None


def upsert_issue(body, run=subprocess.run, repo=None):
    """One open issue, updated in place; created only if no open issue has the exact title."""
    extra = ["--repo", repo] if repo else []
    out = run(["gh", "issue", "list", "--state", "open", "--search", f'"{ISSUE_TITLE}" in:title', "--json", "number,title", *extra],
              capture_output=True, text=True, check=True).stdout
    n = find_issue_number(json.loads(out))
    if len(body) > 60000:
        body = body[:60000] + "\n\n(truncated: full report in registry/changes/)"
    if n:
        run(["gh", "issue", "edit", str(n), "--body", body, *extra], check=True)
        return n, "updated"
    out = run(["gh", "issue", "create", "--title", ISSUE_TITLE, "--body", body, *extra], capture_output=True, text=True, check=True).stdout
    return out.strip(), "created"


def main(apply_changes=False, probe=False, issue=False, workers=2):
    today = datetime.now(timezone.utc).date().isoformat()
    rows = reg.read()
    senate, house = fetch_sources()
    d = diff(rows, [r for r in discover.roster()], senate, house)
    text = render(d, today)
    out = ROOT / "registry" / "changes" / f"roster-{today}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text(text)
    print(text)
    print("wrote", out)
    if apply_changes:
        new, to_probe = apply(d, rows, today)
        if probe and to_probe:
            done = {r["site_id"]: r for r in probe_rows(to_probe, workers)}
            new = [dict(r, **{k: v for k, v in done[r["site_id"]].items() if k not in ("active", "departed_date", "feed_url", "feed_status")}) if r["site_id"] in done else r for r in new]
        reg.write(new)
        print(f"registry updated: {len(rows)} -> {len(new)} rows; probed {len(to_probe) if probe else 0}")
    if issue and has_news(d):
        print("issue:", *upsert_issue(text))
    return d
