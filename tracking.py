"""Role classification, evidence-based experience extraction and portable reports."""
import csv
import html
import json
import re
from pathlib import Path

ROLES = [
    'Instrumentation Engineer', 'Instrument & Control Engineer (I&C)',
    'DCS Engineer', 'Control Systems Engineer', 'Automation Engineer',
    'Process Control Engineer', 'SIS Engineer', 'ICSS Engineer',
    'Control Systems Specialist', 'Instrumentation and Automation Engineer',
]
SEARCH_TERMS = ROLES + ['I&C Engineer', 'Instrument Engineer', 'PLC SCADA Engineer']


def classify_role(title, description=''):
    t = re.sub(r'[-_/]', ' ', title.lower())
    if re.search(r'\b(qa|test automation|software|devops|ai workflow|business process automation|rpa|quality control|document control|cost control|project control|pest control)\b', t):
        return ''
    if 'automation' in t:
        industrial = re.search(r'\b(plc|scada|dcs|instrumentation|industrial automation|process control|manufacturing|iec 61131)\b', description.lower())
        software = re.search(r'\b(terraform|ansible|selenium|playwright|cypress|zapier|n8n|it automation|test frameworks)\b', description.lower())
        if software and not industrial:
            return ''
    if not re.search(r'\b(engineer|specialist)\b', t):
        return ''
    patterns = [
        (9, r'instrument.*automation|automation.*instrument'),
        (1, r'instrument.*control|control.*instrument|\bi\s*&\s*c\b|\be\s*&\s*i\b'),
        (7, r'\bicss\b|integrated control.*safety'),
        (6, r'\bsis\b|safety instrumented'),
        (2, r'\bdcs\b|distributed control'),
        (5, r'process control'),
        (8, r'control systems? specialist'),
        (3, r'controls?\b'),
        (0, r'\binstrument(?:ation)?\b'),
        (4, r'\bautomation\b|\bplc\b|\bscada\b'),
    ]
    for index, pattern in patterns:
        if re.search(pattern, t):
            return ROLES[index]
    return ''


def extract_experience(description):
    """Return explicit year statements and evidence; never infer from seniority."""
    text = re.sub(r'<[^>]+>', ' ', html.unescape(description or ''))
    text = re.sub(r'\s+', ' ', text)
    pattern = r'(?:(?:minimum(?: of)?|at least|over|more than)\s+)?\b(\d{1,2})(?:\s*(?:-|–|—|to)\s*(\d{1,2}))?\s*(\+)?\s*(?:years?|yrs?)\b'
    found = []
    for m in re.finditer(pattern, text, re.I):
        before = text[max(0, m.start()-65):m.start()]
        after = text[m.end():m.end()+100]
        # A year count must describe experience, not company age or project duration.
        if not (re.match(r"\s*(?:of\s+)?(?:relevant\s+|professional\s+|hands.on\s+|industrial\s+|related\s+|work\s+)*experience", after, re.I)
                or re.search(r'experience\s*(?:required|of|:|is|minimum|at least|a minimum of|with)?\s*$', before, re.I)):
            continue
        low = int(m[1]); high = int(m[2]) if m[2] else None
        if low > 50 or (high is not None and (high < low or high > 50)):
            continue
        label = f'{low}–{high} years' if high is not None else f'{low}+ years'
        found.append((low, high, label, text[max(0,m.start()-30):m.end()+100].strip()))
    if not found:
        return None, None, 'Not specified', ''
    if len(set((x[0], x[1]) for x in found)) > 1:
        return None, None, 'Multiple requirements — see description', ' | '.join(x[3] for x in found)
    return found[0]


def export_report(conn, html_path, csv_path='jobs.csv'):
    conn.row_factory = __import__('sqlite3').Row
    rows = [dict(r) for r in conn.execute('SELECT * FROM jobs ORDER BY last_seen DESC, date_found DESC')]
    rows = [r for r in rows if r.get('role') and r.get('country')]
    fields = ['title','role','company','experience','experience_evidence','location','country','date_posted','date_found','last_seen','source','job_url']
    with open(csv_path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fields, extrasaction='ignore'); writer.writeheader()
        for row in rows:
            writer.writerow({k: ("'"+str(row.get(k,'')) if str(row.get(k,'')).startswith(('=','+','-','@')) else row.get(k,'')) for k in fields})
    data = json.dumps(rows, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    template = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Egypt & MENA | Control Engineering Jobs</title><style>
body{margin:0;background:#0d1523;color:#edf3fc;font:16px system-ui}main{max-width:1300px;margin:auto;padding:36px 20px}h1{font-size:36px}p,.muted{color:#a9bbd4}section{display:flex;gap:12px;flex-wrap:wrap;margin:24px 0}input,select,button{padding:12px;border:1px solid #40516c;border-radius:8px;background:#18253a;color:white}label{display:flex;flex-direction:column;gap:6px;font-size:13px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}article{padding:22px;background:#18253a;border:1px solid #30415b;border-radius:14px}h2{font-size:20px}a{color:#6dd9ff}small{display:block;margin-top:12px;line-height:1.6}summary{cursor:pointer;margin:14px 0}.description{white-space:pre-wrap}#count{margin-bottom:20px}</style>
<main><p>ENGINEERING OPPORTUNITIES</p><h1>Egypt & MENA job tracker</h1><p>Instrumentation · Control systems · Industrial automation</p><p>Observed listings, not confirmed vacancies. “Last seen” means the last successful observation. Missing results do not imply closure. Experience is extracted from explicit text; alternatives require review.</p>
<section><label>Search<input id="query" placeholder="Job, company or keyword"></label><label>Country<select id="country"><option value="">All countries</option></select></label><label>Role<select id="role"><option value="">All roles</option></select></label><label>Company<select id="company"><option value="">All companies</option></select></label><label>Your experience (years)<input id="years" type="number" min="0" placeholder="Any"></label><label>Unknown experience<select id="unknown"><option value="include">Include</option><option value="exclude">Exclude</option></select></label><label>Sort<select id="sort"><option value="recent">Recently seen</option><option value="egypt">Egypt first</option><option value="experience">Minimum years</option></select></label></section><p><a href="jobs.csv" download>Download all tracked jobs (CSV)</a></p><div id="count"></div><div class="grid" id="grid"></div></main>
<script id="data" type="application/json">__DATA__</script><script>
const jobs=JSON.parse(document.getElementById('data').textContent), $=id=>document.getElementById(id);
for(const key of ['country','role','company']) for(const value of [...new Set(jobs.map(j=>j[key]).filter(Boolean))].sort()) {const o=document.createElement('option');o.value=value;o.textContent=value;$(key).append(o);}
function add(parent,tag,text,cls){const e=document.createElement(tag);e.textContent=text||'';if(cls)e.className=cls;parent.append(e);return e;}
function render(){const q=$('query').value.toLowerCase(), years=$('years').value;let list=jobs.filter(j=>(!q||[j.title,j.company,j.location,j.description].join(' ').toLowerCase().includes(q))&&['country','role','company'].every(k=>!$(k).value||j[k]===$(k).value)&&(j.experience_min==null?$('unknown').value==='include':years===''||j.experience_min<=Number(years)));
list.sort((a,b)=>$('sort').value==='egypt'?(Number(b.country==='Egypt')-Number(a.country==='Egypt')):$('sort').value==='experience'?(a.experience_min??999)-(b.experience_min??999):(b.last_seen||'').localeCompare(a.last_seen||''));$('count').textContent=`${list.length} of ${jobs.length} tracked jobs`;$('grid').replaceChildren();if(!list.length)add($('grid'),'p','No matching jobs. Try changing the filters.');
for(const j of list){const card=add($('grid'),'article','');add(card,'p',j.company||'Company not specified');add(card,'h2',j.title);add(card,'p',j.location);add(card,'strong',j.experience);add(card,'p',j.role,'muted');add(card,'small',`First found: ${j.date_found||'Unknown'} · Last seen: ${j.last_seen||'Unknown'} · ${j.source||''}`);if(j.date_posted)add(card,'small','Posted: '+j.date_posted);const details=add(card,'details','');add(details,'summary','Description & experience evidence');add(details,'p',j.experience_evidence||'No explicit year requirement found.');add(details,'p',j.description||'Description unavailable. Check the original listing.','description');if(/^https?:\\/\\//i.test(j.job_url)){const link=add(card,'a','View original listing →');link.href=j.job_url;link.target='_blank';link.rel='noopener noreferrer';}}
}for(const id of ['query','country','role','company','years','unknown','sort'])$(id).addEventListener('input',render);render();</script></html>'''
    Path(html_path).write_text(template.replace('__DATA__', data), encoding='utf-8')
