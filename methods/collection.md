# Collection notes

Registry statuses: `ok` (listing found, first article parsed), `failed` with one of `no_listing_found`, `akamai_denied`,
`cloudflare_challenge`, `robots_txt`, `article_fetch_*`, `article_unparseable`, `no_website_in_roster`, `http_*`, or a request error.
Re-run `congress-press discover --only <site_id>` after a fix.

Registry columns added later (all optional on read): `active` (blank or `true` = active; `false` = left the roster), `departed_date`,
`feed_url`, `feed_status` (`feed_ok`, `no_feed_advertised`, `feed_unreadable`, `denied:<reason>`, `homepage_error:<reason>`).

Roster diff: primary source is congress-legislators; cross-checks are the House Clerk `MemberData.xml` (presence only, no websites)
and senate.gov `senators_cfm.xml` (presence and website host). Departure requires absence from the primary roster AND from the
chamber's official list. Reasons for a disagreement are listed in the report; the rule is to flag, not guess. Vacant seats appear in
the Clerk list without a bioguide id and are ignored.

Silent sites use `runs_since_new` in `state/sites.json` (crawl runs with a readable listing and no new item; reset by any new
item; not advanced when the listing could not be read). Sites without the counter yet are skipped.
