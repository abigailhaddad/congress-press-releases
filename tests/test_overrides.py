"""config/listing_overrides.csv readers against the real listing pages saved 2026-12-19 (tests/data)."""
import pathlib

import pytest

from congress_press import crawl, discover, overrides as ov, registry as reg

D = pathlib.Path(__file__).parent / "data"
SPEC = ov.load()


def read(site, fname):
    return ov.items(SPEC[site], (D / fname).read_text(), SPEC[site]["listing_url"])


def test_thune_every_card_is_read_and_has_no_year():
    from bs4 import BeautifulSoup
    html = (D / "thune_press_2026-12-19.html").read_text()
    rows = read("T000250", "thune_press_2026-12-19.html")
    assert len(rows) == len(BeautifulSoup(html, "lxml").select("a.news-item")) == 12
    assert rows[0]["title"] == "Thune Joins The Hugh Hewitt Show"
    assert rows[0]["url"] == "https://www.thune.senate.gov/news/press-releases/thune-joins-the-hugh-hewitt-show-8/"
    assert all(r["date"] is None for r in rows)          # "Dec 18": no year, so the article page supplies the date
    assert len({r["url"] for r in rows}) == len(rows)


def test_jeffries_every_release_is_read_and_the_signup_and_locations_blocks_are_not():
    rows = read("J000294", "jeffries_press_2026-12-19.html")
    assert len(rows) == 10
    assert rows[0]["date"] == "2026-12-19" and rows[0]["title"].startswith("SPEAKER-DESIGNATE JEFFRIES AND INCOMING CHAIRS")
    assert rows[0]["url"].startswith("https://jeffries.house.gov/2026/12/19/")
    assert [r["date"] for r in rows] == sorted((r["date"] for r in rows), reverse=True)
    assert not any("Office Locations" in r["title"] for r in rows)


def test_a_block_with_no_link_is_an_error_not_a_skip():
    with pytest.raises(ValueError):
        ov.items(SPEC["J000294"], "<article><time>December 19, 2026</time><h1>A title here</h1></article>", "https://jeffries.house.gov/")


def test_pagers():
    t, j = SPEC["T000250"], SPEC["J000294"]
    assert ov.next_url(t, t["listing_url"]) == "https://www.thune.senate.gov/news/press-releases/?e-page-b9709a3=2"
    assert ov.next_url(t, "https://www.thune.senate.gov/news/press-releases/?e-page-b9709a3=7").endswith("=8")
    assert ov.next_url(j, j["listing_url"]) == "https://jeffries.house.gov/category/press-release/page/2/"
    assert ov.next_url(j, "https://jeffries.house.gov/category/press-release/page/5/").endswith("/page/6/")


def test_crawl_and_discovery_use_the_same_overrides_and_the_registry_agrees():
    assert set(crawl.OVERRIDES) == set(discover.OVERRIDES) == set(SPEC)
    rows = {r["site_id"]: r for r in reg.read()}
    for sid, spec in SPEC.items():
        assert rows[sid]["status"] == "ok" and rows[sid]["template"] == "override" and rows[sid]["listing_url"] == spec["listing_url"]
