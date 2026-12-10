---
license: cc0-1.0
pretty_name: Congress press releases
language: [en]
task_categories: [text-classification, text-retrieval]
tags: [congress, government, press-releases, public-records]
configs:
- config_name: press_releases
  data_files: "data/*.parquet"
  default: true
- config_name: fetch_errors
  data_files: "fetch_errors/*.parquet"
---

# Congress press releases

Press releases published on the official websites of current U.S. House and Senate members and congressional committees,
collected from those sites. Works of the U.S. Government. Code and the site registry:
[github.com/abigailhaddad/congress-press-releases](https://github.com/abigailhaddad/congress-press-releases).

## Configs

- `press_releases`: one row per press release.
- `fetch_errors`: every listing page or article that was attempted and not kept, with stage and reason.

## Columns (`press_releases`)

`url` (canonical, the dedupe key), `source_url` (as linked), `title`, `date` (ISO), `date_source` (meta, jsonld, time_tag, body_head
or listing), `body` (plain text), `body_chars`, `site_id` (bioguide id for members; committee id, `-min` suffix for a minority
site), `kind` (member or committee), `member_or_committee`, `chamber`, `party`, `state`, `district` (current roster values),
`side` (majority or minority, committees), `template` (site CMS family), `listing_url`, `fetched_at` (UTC).

## Method

Members and committees come from unitedstates/congress-legislators. For each site the crawler finds the press-release listing,
reads it newest to oldest by following the site's own pagination, and fetches each article for its full text. Collection is
incremental and resumes where the last run stopped. It honours robots.txt and rate limits, and records bot walls and other
failures instead of working around them. The registry (`registry/sites.csv` in the code repository) lists every site with its
listing URL, template and, for sites without a working scraper, the reason.

## Known weaknesses

- Not every site is covered; sites behind bot walls or with listings the crawler cannot parse are in the registry with a
  reason. Coverage per site depends on how far back its listing paginates; the history is filled in over successive runs.
- Current members and committees only; former members' sites are absent. Party, state and chamber are roster values at
  collection time.
- Some sites file other news types (op-eds, statements, media advisories) in the same listing; `scope` in the registry
  marks listings that are general news pages rather than press-release pages.
- Body text is extracted heuristically from the article page and can include a dateline, footer or boilerplate.
- Dates are taken from the page; sites that print dates without a year rely on the article page.
