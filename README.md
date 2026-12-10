# congress-press-releases

Press releases published on the official websites of current U.S. House and Senate members and congressional
committees. Public government data; the dataset is on Hugging Face at
[abigailhaddad/congress-press-releases](https://huggingface.co/datasets/abigailhaddad/congress-press-releases).

## Method

1. **Roster.** Current members and committees come from
   [unitedstates/congress-legislators](https://github.com/unitedstates/congress-legislators) (`legislators-current.json`,
   `committees-current.json`): website, chamber, party, state, district. Committees contribute a majority and, where listed, a
   minority site.
2. **Registry** (`registry/sites.csv`, rebuilt monthly by `congress-press discover`). For each site the homepage links and a list
   of common paths are tried until one listing page yields several article links, and the first article parses to a title,
   date and body. That page is the site's `listing_url`. The detected template (`house_evo_drupal`, `senate_articleblock`,
   `wordpress`, `house_documentquery_aspx`, `senate_cfm`, other) is recorded for reporting. A site that fails is kept in the
   registry with a `failure_reason`.
3. **Crawl** (`congress-press crawl`). Listing pages are read newest to oldest by following each site's own "next" link; each
   article is fetched for its full text. `state/seen/<site_id>.txt` holds hashes of collected URLs and `state/sites.json` a
   backfill cursor, so each run reads only new items, then continues the backfill up to a per-site budget.
4. **Storage.** Rows are written in shards of 500 to Hugging Face (one commit per shard) and deleted locally. Items that were
   fetched but not kept (fetch failure, bot wall, empty body, no date, future date) go to the dataset's `fetch_errors/` table
   with a stage and reason.
5. **Politeness.** `robots.txt` is honoured, at least one second between requests to a host, a shared delay across `house.gov`,
   and a ten-minute pause when an edge starts refusing requests. Bot walls are recorded as failures, not worked around.

Dedupe key: canonical URL (https, no `www.`, no fragment, tracking parameters dropped, no trailing slash).

## Checks

`python checks/run_checks.py` (registry arithmetic, text and date handling, and with `--hf` or `--data DIR` every row of the
dataset: no empty bodies, parseable non-future dates, unique canonical URLs, entities and mojibake, rows agree with the
registry, per-site counts reconcile with `state/`). `pytest` runs the unit checks. Each bug found is added there.

## Weaknesses

- Coverage is bounded by what the registry reaches; see `registry/sites.csv` (`status`, `failure_reason`). Sites behind a
  bot wall from the machine running the crawl are failures for that run.
- A listing's earliest reachable item is the site's pagination depth, not necessarily its first press release. `state/sites.json`
  records the earliest date reached per site.
- The roster is current members only. Former members' sites are not included; party, state and chamber are as of the roster
  date, not the date of the release.
- Template handling is heuristic: some sites mix press releases with other news types in one listing, and body extraction can
  include a dateline, boilerplate or "###" footer.
- "Press release" is whatever the site files under its press-release listing.
- Dates come from the article page (meta tag, JSON-LD, `time` element, then the text), falling back to the listing; `date_source`
  says which.
