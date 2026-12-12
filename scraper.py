from __future__ import annotations
"""
MENA Automation Companies Job Tracker  v3
──────────────────────────────────────────
Tracks instrumentation and control engineering roles across employers in MENA.
Strict location matching — no false positives like Romania.

Sources:
  • ABB          → Phenom People API
  • Honeywell    → Oracle HCM API
  • Emerson      → Oracle HCM API
  • Rockwell     → Workday CXS API
  • Yokogawa     → Workday CXS API
  • Siemens      → jobs.siemens.com REST API
  • LinkedIn / Indeed / Bayt / Wuzzuf → JobSpy
"""

import re
import argparse
import hashlib
from tracking import SEARCH_TERMS, classify_role, extract_experience, export_report
import time
import uuid
import sqlite3
import requests
from bs4 import BeautifulSoup
from datetime import date, datetime

try:
    import pandas as pd
    from jobspy import scrape_jobs as jobspy_scrape
    JOBSPY_AVAILABLE = True
except ImportError:
    JOBSPY_AVAILABLE = False

# ─────────────────────────────────────────────
# MENA COUNTRY DEFINITIONS
# strict set — must match a real MENA country/city
# ─────────────────────────────────────────────

# Each entry is a tuple: (display_name, [keywords that identify it])
MENA_COUNTRIES = [
    ("Egypt",                ["egypt", "cairo", "alexandria", "giza", "suez", "luxor", "aswan"]),
    ("Saudi Arabia",         ["saudi arabia", "saudi", "ksa", "riyadh", "jeddah", "dammam", "khobar", "dhahran", "mecca", "medina", "yanbu", "jubail"]),
    ("UAE",                  ["united arab emirates", "uae", "dubai", "abu dhabi", "sharjah", "ajman", "ras al khaimah", "fujairah", "al ain"]),
    ("Qatar",                ["qatar", "doha", "al wakrah", "al khor"]),
    ("Kuwait",               ["kuwait", "kuwait city"]),
    ("Bahrain",              ["bahrain", "manama", "riffa"]),
    ("Oman",                 ["oman", "muscat", "salalah", "sohar"]),
    ("Jordan",               ["jordan", "amman", "aqaba", "zarqa"]),
    ("Iraq",                 ["iraq", "baghdad", "basra", "erbil", "kirkuk"]),
    ("Lebanon",              ["lebanon", "beirut"]),
    ("Libya",                ["libya", "tripoli", "benghazi"]),
    ("Tunisia",              ["tunisia", "tunis"]),
    ("Algeria",              ["algeria", "algiers", "oran"]),
    ("Morocco",              ["morocco", "casablanca", "rabat", "marrakech", "tangier"]),
    ("Sudan",                ["sudan", "khartoum"]),
    ("Yemen",                ["yemen", "sanaa", "aden"]),
    ("Palestine",            ["palestine", "west bank", "gaza", "ramallah"]),
    ("Syria",                ["syria", "damascus", "aleppo"]),
    ("Iran",                 ["iran", "tehran"]),
    ("Israel",               ["israel", "tel aviv", "haifa"]),
    ("Mauritania",           ["mauritania", "nouakchott"]),
]

# Flat keyword list for fast matching
MENA_KEYWORDS = [kw for _, kws in MENA_COUNTRIES for kw in kws]

# Country name lookup (keyword → display name)
KEYWORD_TO_COUNTRY = {}
for country_name, kws in MENA_COUNTRIES:
    for kw in kws:
        KEYWORD_TO_COUNTRY[kw] = country_name

# For Siemens API — use canonical country names
SIEMENS_MENA_COUNTRIES = [
    "Egypt", "Saudi Arabia", "United Arab Emirates", "Qatar",
    "Kuwait", "Bahrain", "Oman", "Jordan", "Iraq", "Morocco", "Libya",
]

TARGET_COMPANIES = [
    "Honeywell", "ABB", "Emerson", "Rockwell Automation",
    "Siemens", "Schneider Electric", "Yokogawa",
]

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
}

DB_PATH    = "jobs.db"
HTML_PATH  = "jobs_report.html"


# ─────────────────────────────────────────────
# LOCATION HELPERS  — strict matching
# ─────────────────────────────────────────────

def detect_country(location_text: str) -> str | None:
    """Return MENA country display name if location_text matches, else None."""
    t = location_text.lower()
    # Explicit country names take precedence over ambiguous city names.
    for country, kws in MENA_COUNTRIES:
        names = [country.lower(), kws[0]]
        for name in names:
            if re.search(r'(?<![a-z])' + re.escape(name) + r'(?![a-z])', t):
                return country
    # Avoid common overseas cities with the same name (e.g. Cairo, Illinois).
    if re.search(r'\b(usa|united states|canada|illinois|virginia|romania|india|uk|united kingdom)\b', t):
        return None
    for kw, country in KEYWORD_TO_COUNTRY.items():
        # Use word-boundary style check: keyword must appear as a standalone phrase
        # (not as a substring of another word — e.g. "oman" inside "roman")
        pattern = r'(?<![a-z])' + re.escape(kw) + r'(?![a-z])'
        if re.search(pattern, t):
            return country
    return None


def is_mena(location_text: str) -> bool:
    return detect_country(location_text) is not None


# ─────────────────────────────────────────────
# NORMALIZE
# ─────────────────────────────────────────────

def normalize(company, title, location, description, url, source, job_id=None):
    country = detect_country(location) or ""
    return {
        "id":          (job_id or url)[:200],
        "title":       (title       or "").strip(),
        "company":     (company     or "").strip(),
        "location":    (location    or "").strip(),
        "country":     country,
        "description": (description or ""),
        "job_url":     (url         or "").strip(),
        "date_posted": "",
        "date_found":  date.today().isoformat(),
        "source":      (source      or "").strip(),
    }


# ─────────────────────────────────────────────
# DATABASE
# ─────────────────────────────────────────────

def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id          TEXT PRIMARY KEY,
            title       TEXT,
            company     TEXT,
            location    TEXT,
            country     TEXT,
            description TEXT,
            job_url     TEXT,
            date_posted TEXT,
            date_found  TEXT,
            source      TEXT
        )
    """)
    columns = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    for name, kind in {"country":"TEXT", "role":"TEXT", "experience_min":"INTEGER", "experience_max":"INTEGER", "experience":"TEXT", "experience_evidence":"TEXT", "last_seen":"TEXT"}.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {name} {kind}")
    for jid, title, desc, loc in conn.execute("SELECT id,title,description,location FROM jobs").fetchall():
        low, high, label, evidence = extract_experience(desc)
        conn.execute("UPDATE jobs SET role=?, country=?, experience_min=?, experience_max=?, experience=?, experience_evidence=? WHERE id=?",
                     (classify_role(title or '', desc or ''), detect_country(loc or ''), low, high, label, evidence, jid))
    conn.commit()
    return conn


def save_jobs(conn, jobs):
    new_count = 0
    for job in jobs:
        job = dict(job)
        role = classify_role(job.get('title',''), job.get('description',''))
        country = detect_country(job.get('location',''))
        if not role or not country or not job.get('job_url'):
            continue
        # URL is stable across queries; keep existing IDs for database upgrades.
        url = job['job_url'].split('#')[0]
        old = conn.execute('SELECT id FROM jobs WHERE job_url=? OR id=? LIMIT 1', (url, job.get('id',''))).fetchone()
        job['id'] = old[0] if old else hashlib.sha256(url.encode()).hexdigest()
        if old and not job.get('description'):
            job['description'] = conn.execute('SELECT description FROM jobs WHERE id=?', (old[0],)).fetchone()[0] or ''
        low, high, label, evidence = extract_experience(job.get('description',''))
        job.update(role=role, country=country, experience_min=low, experience_max=high,
                   experience=label, experience_evidence=evidence, last_seen=date.today().isoformat(), job_url=url)
        keys = ['id','title','company','location','country','description','job_url','date_posted','date_found','source','role','experience_min','experience_max','experience','experience_evidence','last_seen']
        updates = ','.join(f'{k}=excluded.{k}' for k in keys if k not in ('id','date_found','date_posted'))
        updates += ",date_posted=COALESCE(NULLIF(excluded.date_posted,''),jobs.date_posted)"
        conn.execute(f"INSERT INTO jobs ({','.join(keys)}) VALUES ({','.join('?' for _ in keys)}) ON CONFLICT(id) DO UPDATE SET {updates}", [job.get(k, '') for k in keys])
        new_count += old is None
    conn.commit()
    return new_count


# ─────────────────────────────────────────────
# SCRAPER 1 — ABB (Phenom People)
# ─────────────────────────────────────────────

def scrape_abb():
    print("\n[ABB] Phenom People API …")
    found = []
    page, size = 0, 50

    while True:
        try:
            resp = requests.post(
                "https://careers.abb/widgets",
                json={
                    "lang": "en_global", "deviceType": "desktop",
                    "country": "global", "pageName": "search-results",
                    "size": size, "from": page * size,
                    "jobs": True, "counts": True,
                    "all_fields": ["category", "country", "city", "type"],
                    "clearAll": False, "jdsource": "facets",
                    "isSliderEnable": False, "pageId": "page20",
                    "siteType": "external", "keywords": "",
                    "global": True, "selected_fields": {},
                    "sort": {"order": "desc", "field": "postedDate"},
                    "locationData": {}, "refNum": "ABB1GLOBAL",
                    "ddoKey": "refineSearch",
                },
                headers={**HTTP_HEADERS, "Content-Type": "application/json"},
                timeout=20,
            )
            resp.raise_for_status()
            data  = resp.json()
            res   = data.get("refineSearch", {})
            page_jobs = res.get("data", {}).get("jobs", [])
            total = res.get("totalHits", 0)

            if not page_jobs:
                break

            for job in page_jobs:
                loc   = job.get("location", "") or ""
                title = job.get("title",    "") or ""
                if is_mena(loc):
                    seq  = job.get("jobSeqNo", "")
                    slug = re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')
                    url  = f"https://careers.abb/global/en/job/{seq}/{slug}"
                    found.append(normalize(
                        "ABB", title, loc,
                        job.get("descriptionTeaser", ""),
                        url, "ABB Careers", f"abb_{seq}",
                    ))

            print(f"  page {page}: {len(page_jobs)} raw | {total} total | MENA: {len(found)}")
            if (page + 1) * size >= total:
                break
            page += 1
            time.sleep(0.8)
        except Exception as e:
            print(f"  [ABB ERROR] {e}")
            break

    print(f"  → {len(found)} ABB jobs")
    return found


# ─────────────────────────────────────────────
# SCRAPER 2 — Workday (Rockwell + Yokogawa)
# ─────────────────────────────────────────────

WORKDAY_COMPANIES = [
    # Rockwell: standard wd1 subdomain format
    {
        "company": "Rockwell Automation",
        "tenant":  "rockwellautomation",
        "site":    "External_Rockwell_Automation",
        "wd":      "wd1",
        "base_url": "https://rockwellautomation.wd1.myworkdayjobs.com",
    },
    # Yokogawa: uses jobs.myworkdaysite.com/recruiting/{tenant}/{site} format
    {
        "company": "Yokogawa",
        "tenant":  "yokogawa",
        "site":    "yokogawa-career-site",
        "wd":      "wd3",
        "base_url": "https://wd3.myworkdaysite.com",
    },
]


def scrape_workday_company(cfg):
    company  = cfg["company"]
    tenant   = cfg["tenant"]
    site     = cfg["site"]
    wd       = cfg["wd"]
    base_url = cfg["base_url"]
    print(f"\n[{company}] Workday CXS API …")
    found, offset, limit = [], 0, 50

    # Build the correct CXS API URL for each URL format
    if "myworkdaysite.com" in base_url:
        cxs_url  = f"{base_url}/wday/cxs/{tenant}/{site}/jobs"
        site_url = f"{base_url}/recruiting/{tenant}/{site}"
    else:
        cxs_url  = f"{base_url}/wday/cxs/{tenant}/{site}/jobs"
        site_url = f"{base_url}/en-US/{site}"

    while True:
        try:
            resp = requests.post(
                cxs_url,
                json={"appliedFacets": {}, "limit": limit, "offset": offset, "searchText": ""},
                headers={**HTTP_HEADERS, "Content-Type": "application/json",
                         "Referer": site_url},
                timeout=20,
            )
            resp.raise_for_status()
            data     = resp.json()
            postings = data.get("jobPostings", [])
            total    = data.get("total", 0)

            if not postings:
                break

            for p in postings:
                title = p.get("title",         "") or ""
                loc   = p.get("locationsText", "") or ""
                path  = p.get("externalPath",  "")
                job_url = f"{site_url}{path}"
                description = ''
                if classify_role(title) and (is_mena(loc) or 'locations' in loc.lower()):
                    try:
                        detail = requests.get(cxs_url.rsplit('/jobs', 1)[0] + path,
                                              headers=HTTP_HEADERS, timeout=20)
                        detail.raise_for_status()
                        info = detail.json().get('jobPostingInfo', {})
                        description = BeautifulSoup(info.get('jobDescription', ''), 'html.parser').get_text(' ', strip=True)
                        loc = ', '.join(filter(None, [info.get('location', loc), *info.get('additionalLocations', [])]))
                    except Exception as exc:
                        print(f'  [DETAIL ERROR] {company}/{path}: {exc}')
                if is_mena(loc):
                    found.append(normalize(
                        company, title, loc, description,
                        job_url, f"{company} Careers",
                        f"{tenant}_{path}",
                    ))

            print(f"  offset {offset}: {len(postings)} raw | {total} total | MENA: {len(found)}")
            if offset + limit >= total:
                break
            offset += limit
            time.sleep(1.2)
        except Exception as e:
            print(f"  [{company} ERROR] {e}")
            break

    print(f"  → {len(found)} {company} jobs")
    return found


# ─────────────────────────────────────────────
# SCRAPER 3 — Oracle HCM (Honeywell + Emerson)
# ─────────────────────────────────────────────

ORACLE_COMPANIES = [
    # Honeywell: site name is "Honeywell" (confirmed: /hcmUI/CandidateExperience/en/sites/Honeywell/jobs)
    {"company": "Honeywell", "domain": "ibqbjb.fa.ocs.oraclecloud.com", "site_number": "Honeywell"},
    # Emerson: site name is "CX_1" (confirmed: /hcmUI/CandidateExperience/en/sites/CX_1)
    {"company": "Emerson",   "domain": "hdjq.fa.us2.oraclecloud.com",   "site_number": "CX_1"},
]


def scrape_oracle_company(cfg):
    company, domain, site_number = cfg["company"], cfg["domain"], cfg["site_number"]
    print(f"\n[{company}] Oracle HCM API …")
    found, offset, limit = [], 0, 100

    while True:
        try:
            resp = requests.get(
                f"https://{domain}/hcmRestApi/resources/latest/recruitingCEJobRequisitions",
                params={
                    "onlyData": "true",
                    "expand": "requisitionList.workLocation,requisitionList.secondaryLocations",
                    "finder": f"findReqs;siteNumber={site_number}",
                    "facetsList": "LOCATIONS;CATEGORIES;ORGANIZATIONS;POSTING_DATES",
                    "limit": limit, "offset": offset,
                },
                headers={**HTTP_HEADERS,
                         "ora-irc-cx-userid": str(uuid.uuid4()),
                         "ora-irc-language": "en",
                         "content-type": "application/vnd.oracle.adf.resourceitem+json;charset=utf-8"},
                timeout=25,
            )
            resp.raise_for_status()
            data  = resp.json()
            items = data.get("items", [])
            if not items:
                break

            total    = items[0].get("TotalJobsCount", 0)
            req_list = items[0].get("requisitionList", [])
            if not req_list:
                break

            for job in req_list:
                title   = job.get("Title",                   "") or ""
                loc     = job.get("PrimaryLocation",         "") or ""
                country = job.get("PrimaryLocationCountry",  "") or ""
                combined = f"{loc}, {country}".strip(", ")
                jid      = str(job.get("Id", ""))
                job_url  = (f"https://{domain}/hcmUI/CandidateExperience/en"
                            f"/sites/{site_number}/job/{jid}")
                if is_mena(combined):
                    found.append(normalize(
                        company, title, combined,
                        job.get("ShortDescriptionStr", ""),
                        job_url, f"{company} Careers",
                        f"{company.lower()}_{jid}",
                    ))

            print(f"  offset {offset}: {len(req_list)} raw | {total} total | MENA: {len(found)}")
            if not data.get("hasMore", False) or offset + limit >= total:
                break
            offset += limit
            time.sleep(1.0)
        except Exception as e:
            print(f"  [{company} ERROR] {e}")
            break

    print(f"  → {len(found)} {company} jobs")
    return found


# ─────────────────────────────────────────────
# SCRAPER 4 — Siemens
# ─────────────────────────────────────────────

def scrape_siemens():
    """
    Siemens uses iCIMS at jobs.siemens.com/en_US/externaljobs/
    The search endpoint is a POST to their iCIMS search API.
    We search per MENA country and filter results.
    """
    print("\n[Siemens] iCIMS API (jobs.siemens.com) …")
    found = []
    seen_ids = set()

    # iCIMS search endpoint — discovered from XHR inspection of jobs.siemens.com
    search_url = "https://jobs.siemens.com/en_US/externaljobs/SearchJobsAJAX"

    # Country codes used in iCIMS facet filter
    siemens_country_map = {
        "Egypt":                "EGY",
        "Saudi Arabia":         "SAU",
        "United Arab Emirates": "ARE",
        "Qatar":                "QAT",
        "Kuwait":               "KWT",
        "Bahrain":              "BHR",
        "Oman":                 "OMN",
        "Jordan":               "JOR",
        "Iraq":                 "IRQ",
        "Morocco":              "MAR",
        "Libya":                "LBY",
        "Tunisia":              "TUN",
        "Algeria":              "DZA",
    }

    for country_name, country_code in siemens_country_map.items():
        offset = 0
        page_size = 25
        while True:
            try:
                params = {
                    "pr":     page_size,
                    "pg":     (offset // page_size) + 1,
                    "4838":   f'["{country_name}"]',   # country facet
                    "4838_format": "9118",
                    "listFilterMode": "1",
                }
                resp = requests.get(
                    "https://jobs.siemens.com/en_US/externaljobs/SearchJobs",
                    params=params,
                    headers={**HTTP_HEADERS, "Accept": "text/html,application/xhtml+xml"},
                    timeout=20,
                )
                # iCIMS returns HTML — parse it
                if resp.status_code != 200:
                    break

                soup = BeautifulSoup(resp.text, "html.parser")
                job_items = soup.select("li.iCIMS_JobsTable_HRTableRow, article.job-listing, .iCIMS_Clickable")

                if not job_items:
                    # Try alternate selectors for job rows
                    job_items = soup.select("tr.iCIMS_JobsTable_HRTableRow")

                if not job_items:
                    break

                batch_count = 0
                for item in job_items:
                    link = item.select_one("a[href*='/job/']") or item.select_one("a")
                    title_el = item.select_one(".iCIMS_JobsTable_Title, .job-title, h2, h3")
                    loc_el   = item.select_one(".iCIMS_JobsTable_Location, .job-location, .location")

                    title   = title_el.get_text(strip=True) if title_el else ""
                    loc     = loc_el.get_text(strip=True)   if loc_el   else country_name
                    job_url = link["href"] if link and link.get("href") else ""
                    if job_url and not job_url.startswith("http"):
                        job_url = "https://jobs.siemens.com" + job_url

                    jid = job_url.split("/job/")[-1].split("?")[0] if "/job/" in job_url else job_url
                    if jid in seen_ids:
                        continue
                    seen_ids.add(jid)

                    if title:
                        found.append(normalize(
                            "Siemens", title, f"{loc}, {country_name}" if loc else country_name,
                            "", job_url, "Siemens Careers", f"siemens_{jid}",
                        ))
                        batch_count += 1

                print(f"  {country_name} pg {(offset//page_size)+1}: {batch_count}")

                # Check if there are more pages
                next_btn = soup.select_one("a.iCIMS_NextPage, a[title='Next Page'], .pagination .next")
                if not next_btn or batch_count == 0:
                    break
                offset += page_size
                time.sleep(1.0)

            except Exception as e:
                print(f"  [Siemens/{country_name} ERROR] {e}")
                break

    print(f"  → {len(found)} Siemens jobs")
    return found


# ─────────────────────────────────────────────
# SCRAPER 5 — Schneider Electric
# Schneider uses SmartRecruiters — public REST API
# ─────────────────────────────────────────────

SCHNEIDER_MENA_COUNTRY_CODES = [
    "EG", "SA", "AE", "QA", "KW", "BH", "OM",
    "JO", "IQ", "LB", "LY", "TN", "DZ", "MA",
]


def scrape_schneider():
    """
    Schneider Electric uses SmartRecruiters.
    Company slug confirmed: 'SchneiderElectric' on SmartRecruiters public API.
    """
    print("\n[Schneider Electric] SmartRecruiters API …")
    found = []

    # SmartRecruiters uses ISO 3166-1 alpha-2 country codes
    country_code_map = {
        "EG": "Egypt", "SA": "Saudi Arabia", "AE": "United Arab Emirates",
        "QA": "Qatar",  "KW": "Kuwait",       "BH": "Bahrain",
        "OM": "Oman",   "JO": "Jordan",       "IQ": "Iraq",
        "LB": "Lebanon","LY": "Libya",         "TN": "Tunisia",
        "DZ": "Algeria","MA": "Morocco",
    }

    for cc, country_name in country_code_map.items():
        offset = 0
        while True:
            try:
                resp = requests.get(
                    "https://api.smartrecruiters.com/v1/companies/SchneiderElectric/postings",
                    params={"country": cc, "limit": 100, "offset": offset},
                    headers={**HTTP_HEADERS, "X-SmartToken": ""},
                    timeout=20,
                )
                if resp.status_code == 404:
                    # Try alternate slug
                    resp = requests.get(
                        "https://api.smartrecruiters.com/v1/companies/Schneider-Electric/postings",
                        params={"country": cc, "limit": 100, "offset": offset},
                        headers=HTTP_HEADERS, timeout=20,
                    )
                if resp.status_code not in (200, 201):
                    break

                data = resp.json()
                jobs = data.get("content", [])
                total = data.get("totalFound", 0)

                for job in jobs:
                    title = job.get("name", "") or ""
                    city  = (job.get("location") or {}).get("city", "") or ""
                    cname = ((job.get("location") or {}).get("country") or {}).get("label", "") or country_name
                    loc   = f"{city}, {cname}".strip(", ")
                    jid   = job.get("id", "")
                    job_url = f"https://jobs.smartrecruiters.com/SchneiderElectric/{jid}"
                    found.append(normalize(
                        "Schneider Electric", title, loc, "",
                        job_url, "Schneider Electric Careers",
                        f"schneider_{jid}",
                    ))

                print(f"  {cc} ({country_name}): {len(jobs)} | total {total}")

                if offset + 100 >= total or len(jobs) == 0:
                    break
                offset += 100
                time.sleep(0.4)

            except Exception as e:
                print(f"  [Schneider/{cc} ERROR] {e}")
                break

    print(f"  → {len(found)} Schneider jobs")
    return found


# ─────────────────────────────────────────────
# SCRAPER 6 — Job Boards (LinkedIn/Indeed/Bayt/Wuzzuf)
# ─────────────────────────────────────────────

def scrape_job_boards(countries=None, terms=None, sites=None, results_wanted=100, hours_old=720, delay=2):
    if not JOBSPY_AVAILABLE:
        raise RuntimeError('Install requirements.txt with Python 3.10+ to use job boards')
    results = []
    supported_indeed = {'Egypt','Saudi Arabia','UAE','Qatar','Kuwait','Bahrain','Oman','Morocco','Israel'}
    def clean(value):
        return '' if value is None or pd.isna(value) else str(value)
    for country in countries or [c for c, _ in MENA_COUNTRIES]:
        for term in terms or SEARCH_TERMS:
            for site in sites or ['linkedin','indeed','bayt']:
                if site == 'indeed' and country not in supported_indeed:
                    continue
                print(f'  [{site}] {country}: {term}', flush=True)
                try:
                    kwargs = dict(site_name=[site], search_term=term,
                                  location='United Arab Emirates' if country == 'UAE' else country,
                                  results_wanted=results_wanted, hours_old=hours_old,
                                  description_format='plain', fetch_description=True)
                    if site == 'indeed':
                        kwargs['country_indeed'] = 'United Arab Emirates' if country == 'UAE' else country
                    df = jobspy_scrape(**kwargs)
                    if df is not None:
                        for _, row in df.iterrows():
                            loc = ' '.join(clean(row.get(k)) for k in ['location','city','state','country']).strip()
                            if detect_country(loc) != country:
                                continue
                            job = normalize(clean(row.get('company')), clean(row.get('title')), loc,
                                            clean(row.get('description')), clean(row.get('job_url')),
                                            site, clean(row.get('id')))
                            job['date_posted'] = clean(row.get('date_posted'))
                            results.append(job)
                        for source, error in df.attrs.get('errors', {}).items():
                            print(f'  [SOURCE ERROR] {source}: {error}')
                except Exception as exc:
                    print(f'  [SOURCE ERROR] {site}/{country}/{term}: {exc}')
                time.sleep(delay)
    return results


# ─────────────────────────────────────────────
# HTML REPORT  — Ultra premium theme
# ─────────────────────────────────────────────

def generate_html(conn):
    export_report(conn, HTML_PATH)


def main():
    parser = argparse.ArgumentParser(description='Track instrumentation and control engineering jobs across MENA.')
    parser.add_argument('--countries', nargs='+', choices=[c for c, _ in MENA_COUNTRIES])
    parser.add_argument('--terms', nargs='+')
    parser.add_argument('--sites', nargs='+', choices=['linkedin','indeed','bayt'], default=['linkedin','indeed','bayt'])
    parser.add_argument('--results', type=int, default=100)
    parser.add_argument('--hours-old', type=int, default=720)
    parser.add_argument('--delay', type=float, default=2)
    parser.add_argument('--skip-direct', action='store_true')
    parser.add_argument('--report-only', action='store_true')
    args = parser.parse_args()
    conn = init_db()
    try:
        if not args.report_only:
            if not args.skip_direct:
                sources = [scrape_abb, *[lambda cfg=cfg: scrape_workday_company(cfg) for cfg in WORKDAY_COMPANIES],
                           *[lambda cfg=cfg: scrape_oracle_company(cfg) for cfg in ORACLE_COMPANIES], scrape_siemens, scrape_schneider]
                for scrape in sources:
                    jobs = scrape()
                    if args.countries:
                        jobs = [j for j in jobs if j['country'] in args.countries]
                    save_jobs(conn, jobs)
            jobs = scrape_job_boards(args.countries, args.terms, args.sites, args.results, args.hours_old, args.delay)
            print(f'New listings: {save_jobs(conn, jobs)}')
        generate_html(conn)
    finally:
        conn.close()


if __name__ == '__main__':
    main()
