import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.modules.email_parser import EmailParser
from src.modules.linkedin_scraper import LinkedInScraper
from src.modules.matcher import JobMatcher
from src.modules.sheets_manager import SheetsManager
from src.modules.telegram_notifier import TelegramNotifier
from src.modules.telegram_source import TelegramJobSource
from main import JobAutomation


class FakeSheets:
    def __init__(self):
        self.saved = []

    def check_already_applied(self, _url):
        return False

    def log_candidate(self, job, status):
        self.saved.append((job, status))
        return True


class SafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matcher = JobMatcher('config/config.json')

    def test_tracking_parameters_do_not_defeat_deduplication(self):
        a = 'https://www.linkedin.com/jobs/view/data-analyst-123?trackingId=one'
        b = 'https://www.linkedin.com/jobs/view/data-analyst-123?trackingId=two'
        self.assertEqual(SheetsManager.canonical_url(a), SheetsManager.canonical_url(b))
        self.assertEqual(SheetsManager.canonical_url(a), 'https://www.linkedin.com/jobs/view/123')
        self.assertEqual(LinkedInScraper._canonical_url(a), LinkedInScraper._canonical_url(b))

    def test_one_character_r_is_not_found_inside_reporting(self):
        self.assertNotIn('r', self.matcher._extract_skills('Reporting analyst creates dashboards'))

    def test_explicit_r_skill_is_detected(self):
        self.assertIn('r', self.matcher._extract_skills('Analysis using R and ggplot2'))

    def test_senior_title_is_excluded(self):
        score, _, recommendation, reason = self.matcher.calculate_score('Senior Data Analyst', 'SQL Power BI')
        self.assertEqual(score, 0)
        self.assertEqual(recommendation, 'exclude')
        self.assertIn('senior', reason.lower())

    def test_support_role_is_excluded(self):
        score, _, recommendation, _ = self.matcher.calculate_score('Customer Support Analyst', 'voice process')
        self.assertEqual(score, 0)
        self.assertEqual(recommendation, 'exclude')

    def test_title_only_job_is_discovered_not_reviewed(self):
        score, skills, recommendation, _ = self.matcher.calculate_score('Data Analyst', '')
        self.assertGreaterEqual(score, 40)
        self.assertEqual(skills, [])
        self.assertEqual(recommendation, 'discovered')

    def test_email_url_is_canonical(self):
        url = EmailParser._canonical_url('https://www.naukri.com/job-listings-data-analyst-123?src=alert')
        self.assertEqual(url, 'https://www.naukri.com/job-listings-data-analyst-123')

    def test_identity_query_is_kept_but_tracking_is_removed(self):
        url = 'https://www.bain.com/careers/find-a-role/position/?jobid=111075&utm_source=telegram'
        expected = 'https://www.bain.com/careers/find-a-role/position?jobid=111075'
        self.assertEqual(SheetsManager.canonical_url(url), expected)
        self.assertEqual(TelegramJobSource.canonical_url(url), expected)

    def test_oracle_preview_url_becomes_stable_job_url(self):
        url = 'https://careers.americanexpress.com/en/sites/CX_1/jobs/preview/26016680/?keyword=analyst'
        self.assertEqual(
            TelegramJobSource.canonical_url(url),
            'https://careers.americanexpress.com/en/sites/CX_1/job/26016680'
        )

    def test_telegram_post_splits_jobs_and_excludes_social_links(self):
        text = '''American Express
Position: Analyst - Data Analytics
Location: Gurugram
Apply Now:
https://careers.example.com/job/101
Quest Global
Position: Data Analyst - Tableau Developer
Location: Hyderabad
Apply Now:
https://careers.example.com/job/102
Join WhatsApp: https://whatsapp.com/channel/example'''
        jobs = TelegramJobSource.candidates_from_text(
            text,
            ['https://careers.example.com/job/101?utm_source=tg',
             'https://careers.example.com/job/102',
             'https://whatsapp.com/channel/example'],
            'Telegram: test', 'https://t.me/test/1', '2026-11-19T10:00:00+00:00'
        )
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0]['company'], 'American Express')
        self.assertEqual(jobs[1]['company'], 'Quest Global')
        self.assertTrue(all('whatsapp' not in job['url'] for job in jobs))

    def test_telegram_support_role_is_rejected_before_fetch(self):
        jobs = TelegramJobSource.candidates_from_text(
            'Company Example\nRole: Customer Support Analyst\nhttps://jobs.example.com/1',
            ['https://jobs.example.com/1'], 'Telegram: test', '', '2026-11-19T10:00:00+00:00'
        )
        self.assertEqual(jobs, [])

    def test_telegram_summary_never_claims_application_submission(self):
        notifier = TelegramNotifier()
        notifier.token = 'test-token'
        notifier.chat_id = '123'
        notifier.expected_username = 'SoumyadipSAMCareerBot'
        notifier.base = 'https://api.telegram.org/bottest-token'
        get_response = Mock()
        get_response.json.return_value = {'ok': True, 'result': {'username': 'SoumyadipSAMCareerBot'}}
        get_response.raise_for_status.return_value = None
        post_response = Mock()
        post_response.json.return_value = {'ok': True, 'result': {}}
        post_response.raise_for_status.return_value = None
        with patch('src.modules.telegram_notifier.requests.get', return_value=get_response), \
             patch('src.modules.telegram_notifier.requests.post', return_value=post_response) as post:
            notifier.send_summary({'scanned': 5, 'saved': 1, 'review': 1, 'duplicates': 0, 'skipped': 4, 'errors': 0}, [{
                'title': 'Data Analyst', 'company': 'Example', 'location': 'Kolkata', 'url': 'https://example.com/job/1'
            }])
        message = post.call_args.kwargs['json']['text']
        self.assertNotIn('Application Submitted', message)
        self.assertIn('No applications were submitted automatically', message)

    def test_excluded_job_is_never_saved(self):
        automation = JobAutomation.__new__(JobAutomation)
        automation.sheets = FakeSheets()
        automation.matcher = self.matcher
        automation.stats = {'scanned': 0, 'saved': 0, 'review': 0, 'skipped': 0, 'duplicates': 0, 'errors': 0}
        automation.failures = []
        import logging
        automation.logger = logging.getLogger('safety-test')
        automation.process_job({
            'title': 'Senior Customer Support Analyst',
            'description': 'Voice process',
            'url': 'https://example.com/job/1',
            'company': 'Example',
        })
        self.assertEqual(automation.sheets.saved, [])
        self.assertEqual(automation.stats['skipped'], 1)


if __name__ == '__main__':
    unittest.main()


class TitleFamilyTests(unittest.TestCase):
    """Word order and abbreviations must not hide a target role — or invent one."""

    @classmethod
    def setUpClass(cls):
        cls.matcher = JobMatcher('config/config.json')

    def _recommendation(self, title, description=''):
        return self.matcher.calculate_score(title, description)[2]

    def test_business_intelligence_in_any_word_order_is_kept(self):
        for title in ('Analyst - Business Intelligence', 'BI Analyst',
                      'Business Intelligence Analyst', 'Analyst, Business Intelligence'):
            self.assertNotEqual(self._recommendation(title), 'skip', title)

    def test_spelled_out_mis_is_kept(self):
        for title in ('Management Information System Executive',
                      'Management Information Systems Analyst', 'MIS Executive', 'MIS Analyst'):
            self.assertNotEqual(self._recommendation(title), 'skip', title)

    def test_reporting_and_insights_titles_are_kept(self):
        for title in ('Analyst, Client Reporting', 'IND_Analyst Cost Insights & Reporting',
                      'Reporting Analyst', 'Reporting Executive', 'Insights Analyst'):
            self.assertNotEqual(self._recommendation(title), 'skip', title)

    def test_off_role_titles_are_still_skipped(self):
        for title in ('Data Scientist', 'Data Engineer', 'Analytics Engineer',
                      'Enterprise Resources Planning Technical Consultant',
                      'MA&MR Analyst', 'Business Analyst', 'Healthcare Analytics',
                      'Operations Executive (RNCC)'):
            self.assertEqual(self._recommendation(title), 'skip', title)

    def test_seniority_and_support_exclusions_still_win(self):
        self.assertEqual(self._recommendation('Senior Data Analyst'), 'exclude')
        self.assertEqual(self._recommendation('Customer Service Executive'), 'exclude')
        self.assertEqual(self._recommendation('Walkin Drive - MIS- Sr. Analyst'), 'exclude')

    def test_skip_reason_names_what_it_saw(self):
        _, _, recommendation, reason = self.matcher.calculate_score('Data Scientist', '')
        self.assertEqual(recommendation, 'skip')
        self.assertIn('scientist', reason.lower())


class DegradedSourceTests(unittest.TestCase):
    """A revoked App Password must degrade one source, never fail the whole run."""

    def test_authentication_failure_is_classified(self):
        import imaplib
        from src.modules.email_parser import EmailAuthError, EmailParser

        parser = EmailParser()
        parser.gmail_user = 'sam@example.com'
        parser.gmail_app_password = 'x' * 16
        parser.enabled = True
        with patch('src.modules.email_parser.imaplib.IMAP4_SSL') as imap:
            imap.return_value.login.side_effect = imaplib.IMAP4.error(
                b'[AUTHENTICATIONFAILED] Invalid credentials (Failure)')
            with self.assertRaises(EmailAuthError):
                parser.connect()
        self.assertIn('App Password', EmailAuthError.FIX)

    def test_missing_credentials_return_no_jobs_instead_of_crashing(self):
        from src.modules.email_parser import EmailParser

        parser = EmailParser()
        parser.gmail_user = ''
        parser.gmail_app_password = ''
        parser.enabled = False
        self.assertEqual(parser.get_all_jobs(), [])
        self.assertTrue(parser.errors)

    def test_email_body_is_fetched_without_marking_it_read(self):
        import imaplib
        from src.modules.email_parser import EmailParser

        parser = EmailParser()
        parser.mail = Mock()
        parser.mail.fetch.return_value = ('OK', [(b'1 (BODY[] {5}', b'From: naukri.com\r\n\r\n')])
        parser.parse_email(b'1')
        args = parser.mail.fetch.call_args[0]
        self.assertIn('PEEK', args[1])

    def test_warnings_keep_the_run_green_and_failures_do_not(self):
        automation = JobAutomation.__new__(JobAutomation)
        automation.failures = []
        automation.warnings = ['Gmail rejected the App Password']
        self.assertEqual(automation.exit_code(), 0)
        automation.failures = ['Required Google Sheets connection failed']
        self.assertEqual(automation.exit_code(), 1)

    def test_step_summary_is_written_when_github_asks_for_one(self):
        import os
        import tempfile
        automation = JobAutomation.__new__(JobAutomation)
        automation.logger = Mock()
        automation.stats = {'scanned': 12, 'saved': 2, 'review': 0, 'skipped': 9,
                            'duplicates': 1, 'errors': 0}
        automation.new_jobs = [{'title': 'Data Analyst', 'company': 'Acme',
                                'url': 'https://example.com/job/1', 'location': 'Kolkata'}]
        automation.warnings = ['Gmail rejected the App Password']
        automation.failures = []
        with tempfile.NamedTemporaryFile('r+', suffix='.md', delete=False) as handle:
            path = handle.name
        try:
            with patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': path}):
                automation.write_step_summary()
            body = Path(path).read_text(encoding="utf-8")
        finally:
            os.unlink(path)
        self.assertIn('SAM Career discovery', body)
        self.assertIn('Data Analyst', body)
        self.assertIn('App Password', body)
        self.assertIn('No application was submitted automatically', body)
        self.assertNotIn('Applied', body)


class DegradedRunTests(unittest.TestCase):
    """End-to-end: a rejected App Password must not turn the hourly run red."""

    def _automation(self):
        automation = JobAutomation.__new__(JobAutomation)
        automation.logger = Mock()
        automation.stats = {'scanned': 0, 'saved': 0, 'review': 0, 'skipped': 0,
                            'duplicates': 0, 'errors': 0}
        automation.failures = []
        automation.warnings = []
        automation.new_jobs = []
        automation.linkedin = Mock(errors=[])
        automation.telegram_source = Mock(errors=[], successful_channels=6,
                                          scanned_posts=10, collect_public=lambda **_: [])
        automation.telegram_inbox = Mock(collect_forwarded=lambda: [])
        automation.email_parser = Mock(errors=[])

        def no_email(**_kwargs):
            from src.modules.email_parser import EmailAuthError
            automation.email_parser.errors = []
            raise EmailAuthError('Gmail rejected the credentials')

        automation.email_parser.get_all_jobs.side_effect = no_email
        automation.notifier = Mock()
        automation.sheets = FakeSheets()
        return automation

    def test_gmail_auth_failure_is_a_warning_and_the_run_stays_green(self):
        automation = self._automation()
        automation.run_email_search()
        self.assertEqual(len(automation.warnings), 1)
        self.assertEqual(automation.failures, [])
        self.assertEqual(automation.exit_code(), 0)
        self.assertIn('skipped', automation.warnings[0].lower())
        self.assertIn('gmail', automation.warnings[0].lower())

    def test_summary_still_goes_out_when_a_source_is_degraded(self):
        automation = self._automation()
        automation.run_email_search()
        automation.send_telegram_summary()
        automation.notifier.send_summary.assert_called_once()

    def test_required_source_failure_is_still_red(self):
        automation = self._automation()
        automation._fail('Required Google Sheets connection failed')
        self.assertEqual(automation.exit_code(), 1)
