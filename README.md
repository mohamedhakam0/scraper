# Egypt & MENA control engineering job tracker

Search across employers for the ten requested instrumentation, I&C, DCS, control systems, automation, process control, SIS, ICSS, control systems specialist, and instrumentation/automation roles. Additional I&C, instrument, and PLC/SCADA queries broaden discovery. Software/testing and unrelated quality/document/cost controls titles are excluded.

The standalone `jobs_report.html` shows company, location, country, extracted experience requirements and their supporting text, source links, first found, and last seen. Filter by role, employer, country and your years of experience. `jobs.csv` exports all matching records.

## Run

Requires Python 3.10+ (3.11 recommended).

```sh
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# Start with Egypt, then broaden the search.
python scraper.py --countries Egypt --skip-direct
# Full configured regional search, including existing direct career adapters:
python scraper.py
# Generate reports from the existing database without network requests:
python scraper.py --report-only
python -m unittest -v
```

A smaller live check:

```sh
python scraper.py --skip-direct --countries Egypt --sites indeed --terms "Instrumentation Engineer" --results 10
```

Options: `--countries` (quote multiword names; use `UAE`), `--terms`, `--sites linkedin indeed bayt`, `--results` per query (default 100), `--hours-old` (default 720), `--delay` seconds (default 2), `--skip-direct`, `--report-only`.

## Scope and limits

- Configured countries: Egypt, Saudi Arabia, UAE, Qatar, Kuwait, Bahrain, Oman, Jordan, Iraq, Lebanon, Libya, Tunisia, Algeria, Morocco, Sudan, Yemen, Palestine, Syria, Iran, Israel, Mauritania. This is an explicit configurable regional scope, not a claim about a universal definition of MENA.
- LinkedIn and Bayt queries cover the configured region; Indeed queries only use supported country sites. Each source is isolated so one blocked board does not stop other searches. Check console output for source failures; empty results do not prove there are no jobs.
- Existing direct adapters cover ABB, Honeywell, Emerson, Rockwell, Yokogawa, Siemens and Schneider. Their private ATS endpoints can change or stop working; they supplement board searches. Workday detail retrieval supplies descriptions where available.
- A full run issues many queries. Adjust countries, sites and terms to fit runtime and source limits. No scraper can guarantee every vacancy. No authentication bypass is implemented.
- Matching is based on English titles. Arabic/French-only postings and generic titles may be missed. Location matching uses explicit country names then known cities; ambiguous or absent locations can still require manual review.
- Experience extraction uses explicit numeric years associated with experience. Missing text is **Not specified**; multiple distinct requirements are flagged for manual review, not turned into a misleading minimum. Seniority is never used to guess years. Some direct sources only supply teasers.
- URLs deduplicate repeated observations. First-found dates are preserved; descriptions and last-seen dates refresh. Syndicated listings with different URLs can remain separate. Existing historical records are migrated without pretending they were seen today. Listings are never marked closed merely because a search did not return them.
- The report includes all matching stored jobs, including historical records, with no 800-row cutoff. The experience filter compares stated minimums, not full eligibility.

## GitHub Actions

`.github/workflows/scrape_jobs.yml` runs daily at 07:00 UTC (09:00 Cairo in winter / 10:00 in summer). It validates the tracker, runs the search and commits the SQLite database, HTML report and CSV. The repository must allow workflow write access. The root `scrape_jobs.yml` is a copy for reference; GitHub only executes the file in `.github/workflows`.

Dependency and board parameters follow [JobSpy's documentation](https://github.com/speedyapply/JobSpy). `direct_sites.py` is a legacy module; the supported entry point is `scraper.py`.
