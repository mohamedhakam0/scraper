import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import scraper
from tracking import ROLES, classify_role, extract_experience, export_report

class TrackerTests(unittest.TestCase):
    def test_roles(self):
        for role in ROLES:
            self.assertEqual(classify_role(role), role)
        for title in ['Quality Control Engineer', 'Software Automation Engineer', 'Document Controller', 'Test Automation Engineer']:
            self.assertFalse(classify_role(title))
        self.assertEqual(classify_role('Senior PLC Engineer'), 'Automation Engineer')
        self.assertFalse(classify_role('AI Workflow Automation Specialist'))
        self.assertFalse(classify_role('L3 Automation Engineer', 'Ansible Terraform IT automation'))
        self.assertEqual(classify_role('Automation Engineer', 'PLC SCADA Python'), 'Automation Engineer')

    def test_experience(self):
        self.assertEqual(extract_experience('Minimum 5 years of experience in DCS')[0], 5)
        self.assertEqual(extract_experience('3–7 years relevant experience')[:2], (3,7))
        self.assertEqual(extract_experience('Experience: 10+ years')[:2], (10,None))
        self.assertIsNone(extract_experience('Company founded 30 years ago.')[0])
        self.assertIsNone(extract_experience('5 years experience or 3 years experience with MSc')[0])
        self.assertEqual(extract_experience('Senior engineer')[2], 'Not specified')

    def test_country(self):
        self.assertIsNone(scraper.detect_country('Romania'))
        self.assertIsNone(scraper.detect_country('Cairo, Illinois, USA'))
        self.assertEqual(scraper.detect_country('Alexandria, Saudi Arabia'), 'Saudi Arabia')
        self.assertEqual(scraper.detect_country('Muscat, Oman'), 'Oman')

    def test_board_queries_all_employers_and_indeed_country(self):
        if not scraper.JOBSPY_AVAILABLE:
            self.skipTest('JobSpy dependencies unavailable')
        import pandas as pd
        frame = pd.DataFrame([{'title':'DCS Engineer', 'company':'Independent EPC',
            'location':'Cairo, Egypt', 'description':'4 years experience', 'job_url':'https://example.com/42',
            'date_posted':float('nan')}])
        with patch.object(scraper, 'jobspy_scrape', return_value=frame) as fetch:
            jobs = scraper.scrape_job_boards(['Egypt'], ['DCS Engineer'], ['indeed'], delay=0)
        self.assertEqual(fetch.call_args.kwargs['country_indeed'], 'Egypt')
        self.assertEqual(fetch.call_args.kwargs['search_term'], 'DCS Engineer')
        self.assertEqual(jobs[0]['company'], 'Independent EPC')
        self.assertEqual(jobs[0]['date_posted'], '')

    def test_tracking_migration_and_safe_export(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(scraper, 'DB_PATH', str(Path(tmp)/'jobs.db')):
            conn = scraper.init_db()
            job = scraper.normalize('<script>Company</script>', 'DCS Engineer', 'Cairo, Egypt', '5 years experience', 'https://example.com/job/1', 'test')
            job['date_found'] = '2025-01-01'
            self.assertEqual(scraper.save_jobs(conn,[job,job]), 1)
            job.update(description='7 years experience', date_found='2026-01-01')
            self.assertEqual(scraper.save_jobs(conn,[job]), 0)
            row = conn.execute('SELECT date_found,experience_min,last_seen FROM jobs').fetchone()
            self.assertEqual(row[0], '2025-01-01'); self.assertEqual(row[1], 7); self.assertTrue(row[2])
            export_report(conn, Path(tmp)/'report.html', Path(tmp)/'jobs.csv')
            self.assertNotIn('<script>Company</script>', (Path(tmp)/'report.html').read_text())
            conn.close()
            conn = scraper.init_db(); self.assertEqual(conn.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],1); conn.close()

if __name__ == '__main__':
    unittest.main()
