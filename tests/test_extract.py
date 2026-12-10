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
