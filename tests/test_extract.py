import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from congress_press import extract as ex

LIST = """<html><body><nav><a href="/about-us-and-more-things">About us and more things</a></nav>
<div class="et_pb_module_header"><article><h3><a href="/2026/12/08/rep-smith-statement-on-the-budget-vote/">Rep. Smith Statement on the Budget Vote</a></h3>
<p class="d">Dec 8, 2026</p></article>
<article><h3><a href="/2026/12/07/rep-smith-announces-grant-for-county-roads/">Rep. Smith Announces Grant for County Roads</a></h3><p>December 7, 2026</p></article>
<article><h3><a href="/2026/12/01/rep-smith-visits-local-school-district/">Rep. Smith Visits Local School District</a></h3><p>12.01.26</p></article></div>
<footer><a href="/privacy-policy-and-terms-of-use">Privacy policy and terms of use</a></footer></body></html>"""


def test_listing_items_ignores_chrome_but_not_wrapper_classes():
    its = ex.listing_items(LIST, "https://smith.house.gov/media/press-releases")
    assert [i["date"] for i in its] == ["2026-12-08", "2026-12-07", "2026-12-01"]


def test_article_entities_and_title_cut():
    h = """<html><head><meta property="article:published_time" content="2026-12-08T10:00:00-05:00"></head><body><main>
    <nav>Home / News</nav><h1>Rep. O&rsquo;Rourke Statement on the Budget Vote</h1>
    <p>WASHINGTON &ndash; Today, Rep. O&rsquo;Rourke said &ldquo;this matters&rdquo; and more words follow here so the body is long enough
    to pass the two hundred character minimum for body selection in the extractor, which is what this test needs.</p></main></body></html>"""
    a = ex.parse_article(h, "https://x.house.gov/a")
    assert a["date"] == "2026-12-08" and a["title"].startswith("Rep. O’Rourke")
    assert "&rsquo;" not in a["body"] and "Home / News" not in a["body"] and "“this matters”" in a["body"]


def test_canonical_dedupe_variants():
    assert ex.canonical_url("http://www.x.house.gov/a/") == ex.canonical_url("https://x.house.gov/a?utm_medium=e#f")


def test_title_not_site_name_or_sidebar_form():
    h = """<html><head><title>Press Release | Congressman Rob Doe</title><meta property="og:title" content="Doe Leads Fight Against Cuts to Family Assistance"></head><body>
    <main><h1>Congressman Rob Doe</h1><aside><h2>Join My Email List</h2></aside><h2>Doe Leads Fight Against Cuts to Family Assistance</h2>
    <p>""" + "Text of the release goes here and continues for a while. " * 8 + """</p></main></body></html>"""
    a = ex.parse_article(h, "https://x.house.gov/a", "Doe Leads Fight Against Cuts to Family Assistance WASHINGTON - Today Rep. Doe said that the ...", None)
    assert a["title"] == "Doe Leads Fight Against Cuts to Family Assistance"


def test_listing_title_taken_from_heading_not_teaser():
    h = """<body><div><p>Dec 8, 2026</p><a href="/news/a-long-slug-for-the-first-item"><h3>Senator Roe Announces New Border Funding Bill</h3><p>WASHINGTON - Today Sen. Roe ...</p></a></div>
    <div><p>Dec 7, 2026</p><a href="/news/a-long-slug-for-second-item"><h3>Senator Roe Statement on the Budget Resolution</h3></a></div>
    <div><p>Dec 6, 2026</p><a href="/news/a-long-slug-for-third-item"><h3>Senator Roe Visits Rural Hospital in County</h3></a></div></body>"""
    its = ex.listing_items(h, "https://roe.senate.gov/news")
    assert [i["title"] for i in its][0] == "Senator Roe Announces New Border Funding Bill"


def test_title_slug_scoring_with_trailing_slash_url():
    h = """<html><head><meta property="og:title" content="Kennedy Announces Funding for Disaster Recovery - U.S. Senator John Kennedy"></head><body><main>
    <h1>Kennedy Announces Funding for Disaster Recovery</h1><h2>Read The Latest Updates</h2><p>""" + "Body text of the release. " * 12 + """</p></main></body></html>"""
    a = ex.parse_article(h, "https://k.senate.gov/2026/12/08/kennedy-announces-funding-for-disaster-recovery/", "Read The Latest Updates", None)
    assert a["title"] == "Kennedy Announces Funding for Disaster Recovery"
