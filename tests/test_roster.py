"""Offline tests for roster diff, departed handling, source cross-check, issue dedupe, silent sites, feeds. No network."""
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from congress_press import roster_diff as R, registry as reg, discover, feeds, http


def m(sid, name="X", ch="House", site="https://x.house.gov", **kw):
    return dict(site_id=sid, kind="member", name=name, chamber=ch, party="D", state="CA", district="1", side="", homepage=site, **kw)


def test_diff_added_removed_changed_reactivated_held():
    regs = [m("A1", site="https://a.house.gov"), m("B1", site="https://b.house.gov"), m("C1", site="https://c.house.gov"),
            m("D1", site="https://d.house.gov", active="false"), m("E1", site="https://e.house.gov")]
    ros = [m("A1", site="https://www.a.house.gov/"), m("C1", site="https://newc.house.gov"), m("D1", site="https://d.house.gov"), m("F1", site="https://f.house.gov")]
    house = {s: {"name": s, "website": ""} for s in ("A1", "C1", "D1", "F1", "E1")}  # E1 still on the official list
    d = R.diff(regs, ros, {}, house)
    assert [x["site_id"] for x in d["added"]] == ["F1"]
    assert [x["site_id"] for x in d["removed"]] == ["B1"]
    assert [x["site_id"] for x in d["held"]] == ["E1"]  # absent from roster but official list still has it: flagged, not departed
    assert [x["site_id"] for x in d["changed"]] == ["C1"]  # A1 differs only by www and slash: not a change
    assert [x["site_id"] for x in d["reactivated"]] == ["D1"]


def test_match_on_bioguide_not_name():
    regs = [m("A1", name="John Smith", site="https://a.house.gov")]
    ros = [m("Z9", name="John Smith", site="https://a.house.gov")]  # same name and site, different person
    d = R.diff(regs, ros, {}, {"Z9": {"name": "", "website": ""}})
    assert [x["site_id"] for x in d["added"]] == ["Z9"] and [x["site_id"] for x in d["removed"]] == ["A1"]


def test_source_disagreements():
    ros = [m("S1", ch="Senate", site="https://www.s1.senate.gov/public"), m("H1"), m("H2")]
    senate = {"S1": {"name": "", "website": "https://other.senate.gov/"}, "S2": {"name": "Extra", "website": ""}}
    house = {"H1": {"name": "", "website": ""}, "H3": {"name": "Extra", "website": ""}}
    d = R.diff([], ros, senate, house)
    kinds = sorted((x["kind"], x["site_id"]) for x in d["disagreements"])
    assert kinds == [("roster_only", "H2"), ("source_only", "H3"), ("source_only", "S2"), ("website", "S1")]
    # same host but a /public path is not a disagreement
    d2 = R.diff([], [m("S1", ch="Senate", site="https://www.s1.senate.gov/public")], {"S1": {"name": "", "website": "https://s1.senate.gov/"}}, {})
    assert not [x for x in d2["disagreements"] if x["kind"] == "website"]


def test_apply_keeps_departed_rows_and_marks_them():
    regs = [m("A1"), m("B1", status="failed", failure_reason="no_listing_found")]
    d = R.diff(regs, [m("A1")], {}, {"A1": {}})
    new, probe = R.apply(d, regs, "2026-12-11")
    by = {r["site_id"]: r for r in new}
    assert len(new) == 2 and by["B1"]["active"] == "false" and by["B1"]["departed_date"] == "2026-12-11" and probe == []
    assert by["B1"]["failure_reason"] == "no_listing_found"  # history untouched


def test_registry_backward_compatible_and_roundtrip():
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "s.csv"
        p.write_text("site_id,kind,name,chamber,party,state,district,side,homepage,listing_url,template,scope,status,failure_reason,first_page_items,probed_at\nA,member,N,House,D,CA,1,,https://a.house.gov,,,,failed,no_listing_found,0,\n")
        rows = reg.read(p)
        assert reg.is_active(rows[0])  # old file with no active column
        rows[0]["active"] = "false"; rows[0]["departed_date"] = "2026-01-01"
        reg.write(rows, p)
        back = reg.read(p)
        assert back[0]["active"] == "false" and back[0]["departed_date"] == "2026-01-01" and not reg.is_active(back[0])
        reg.write([dict(back[0], active="true")], p)
        assert reg.read(p)[0]["departed_date"] == ""  # reactivated rows drop the date


def test_failed_probe_is_recorded_not_dropped(monkeypatch=None):
    orig = http.get
    http.get = lambda *a, **k: http.Result(a[0], 403, "Access Denied akamai reference #", blocked_by="akamai_denied")
    try:
        out = discover.discover_one(dict(m("F1", site="https://f.house.gov")))
    finally:
        http.get = orig
    assert out["status"] == "failed" and out["failure_reason"] == "akamai_denied"
    new, _ = R.apply(dict(added=[m("F1")], removed=[], held=[], changed=[], reactivated=[], disagreements=[]), [], "2026-12-11")
    assert [r["site_id"] for r in new] == ["F1"]


def test_issue_is_updated_not_duplicated():
    calls = []

    class P:
        def __init__(s, out=""): s.stdout = out

    def fake(cmd, **k):
        calls.append(cmd)
        return P(json.dumps([{"number": 7, "title": "Other"}, {"number": 9, "title": R.ISSUE_TITLE}]) if cmd[:3] == ["gh", "issue", "list"] else "")
    n, how = R.upsert_issue("body", run=fake)
    assert (n, how) == (9, "updated") and not any(c[2] == "create" for c in calls)

    def fake_none(cmd, **k):
        calls.append(cmd)
        return P("[]" if cmd[2] == "list" else "https://github.com/x/y/issues/1")
    n, how = R.upsert_issue("body", run=fake_none)
    assert how == "created"
    assert R.find_issue_number([{"number": 1, "title": R.ISSUE_TITLE + " old"}]) is None  # exact title only


def test_silent_sites():
    rows = [m("S1"), m("S2"), m("S3"), m("S4"), m("S5")]
    state = {"S1": dict(runs_since_new=20, newest="2026-11-01"), "S2": dict(runs_since_new=20, newest="2026-12-01"),
             "S3": dict(runs_since_new=3, newest="2026-01-01"), "S4": {}, "S5": dict(runs_since_new=30, newest="2026-01-01")}
    live = {"S1": "2026-12-05", "S2": "2026-12-01", "S3": "2026-12-05", "S4": "2026-12-05"}  # S5 listing unreadable: not live
    drift, quiet = discover.silent_sites(rows, state, live)
    assert [r["site_id"] for r, *_ in drift] == ["S1"] and [r["site_id"] for r, *_ in quiet] == ["S2"]


def test_feeds_parse_and_denial():
    html = '<head><link rel="alternate" type="application/rss+xml" href="/rss.xml"><link rel="alternate" type="text/html" href="/x"></head>'
    assert feeds.advertised_feeds(html, "https://a.house.gov/") == ["https://a.house.gov/rss.xml"]
    rss = "<rss><channel>" + "".join(f"<item><title>T{i}</title><link>https://a.house.gov/{i}</link><pubDate>Tue, 0{i} Dec 2026 10:00:00 GMT</pubDate></item>" for i in range(1, 4)) + "</channel></rss>"
    it = feeds.feed_items(rss)
    assert len(it) == 3 and it[0][2] == "2026-12-01"
    orig = http.get
    http.get = lambda *a, **k: http.Result(a[0], 403, "x", blocked_by="akamai_denied")
    try:
        assert feeds.check_site(dict(homepage="https://a.house.gov")) == ("", "denied:akamai_denied")
    finally:
        http.get = orig
