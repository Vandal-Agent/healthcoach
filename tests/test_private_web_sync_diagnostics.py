from datetime import date, timedelta
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import re

from werkzeug.security import generate_password_hash

import private_web
from private_web_sync_diagnostics import build_sync_coverage
from private_web_reports import make_reports_reader
from food.web_goal_planning import health_inputs
with patch('logging.basicConfig'):
    import app as bot_app


DAY = date(2026, 12, 25)


def sample_report(records):
    return {'sheet_available': True, 'completed': {'records_by_date': records}}


class SyncCoverageTests(TestCase):
    def test_coverage_uses_distinct_dates_and_matches_goal_inputs(self):
        d = lambda n: DAY - timedelta(days=n)
        report = sample_report({
            DAY: {'steps': 0, 'exercise_minutes': 0, 'total_burn': 2300},
            d(1): {'weight': '240.9', 'steps': 0, 'total_burn': 2210, 'exercise_minutes': 0, 'sleep_hours': 7.5},
            d(2).isoformat(): {'weight': 0, 'steps': '', 'total_burn': 0, 'exercise_minutes': None, 'sleep_hours': 0},
            d(3): {'steps': False, 'weight': 999, 'total_burn': 10001, 'exercise_minutes': -5, 'sleep_hours': 25},
            d(15): {'total_burn': 2400},
            d(29): {'total_burn': 2200},
            d(30): {'total_burn': 2000},
            d(-1): {'total_burn': 3300},
            'invalid': {'total_burn': 1800},
        })
        coverage = build_sync_coverage(report, DAY)
        self.assertEqual(len(coverage['days']), 15)
        self.assertEqual(coverage['days'][0]['day'], DAY)
        self.assertEqual(coverage['days'][14]['day'], d(14))
        self.assertEqual(coverage['counts']['steps'], 1)
        self.assertEqual(coverage['counts']['exercise_minutes'], 1)
        self.assertEqual(coverage['counts']['total_burn'], 1)
        self.assertEqual(coverage['days'][0]['steps'], 0)
        self.assertEqual(coverage['days'][1]['exercise_minutes'], 0)
        self.assertIsNone(coverage['days'][2]['steps'])
        self.assertIsNone(coverage['days'][2]['sleep_hours'])
        self.assertIsNone(coverage['days'][2]['total_burn'])
        self.assertTrue(all(coverage['days'][3][k] is None for k in coverage['counts']))
        self.assertEqual(coverage['burn_days'], health_inputs(report, DAY)['burn_days'])
        self.assertEqual(coverage['burn_dates'], [d(1), d(15), d(29)])
        self.assertEqual(coverage['latest_dates']['weight'], d(1))

    def test_burn_count_capped_at_latest_seven_and_zero_is_valid_for_steps(self):
        report = sample_report({DAY-timedelta(days=i): {'total_burn': 2300, 'steps': 0} for i in range(16)})
        coverage = build_sync_coverage(report, DAY)
        self.assertEqual(coverage['burn_days'], 7)
        self.assertEqual(coverage['burn_dates'][-1], DAY-timedelta(days=7))
        self.assertEqual(coverage['counts']['steps'], 14)
        self.assertEqual(coverage['latest_dates']['steps'], DAY)

    def test_tracker_unavailable_does_not_claim_missing_or_zero(self):
        self.assertIsNone(build_sync_coverage({'sheet_available': False}, DAY))
        self.assertIsNone(build_sync_coverage(None, DAY))


class SyncDiagnosticsRouteTests(TestCase):
    def setUp(self):
        self.reader = Mock(return_value=sample_report({DAY:{'steps': 0}, DAY-timedelta(days=1): {'weight': 240, 'total_burn': 2299}}))
        self.status = Mock(return_value='Last Apple Health sync: Dec 24 at 9:00 AM Pacific (not synced today)')
        self.sync = Mock()
        self.record_health = Mock()
        self.app = private_web.create_app(secret='x'*64, password_hash=generate_password_hash('test-password'),
            today=lambda: DAY, secure=False, metrics=Mock(), report_reader=self.reader, sync_status=self.status, sync=self.sync, record_health=self.record_health)
        self.client = self.app.test_client()

    def login(self):
        page = self.client.get('/login')
        self.client.post('/login', data={'csrf': re.search(rb'name="csrf" value="([^"]+)"', page.data)[1].decode(),
                                        'password': 'test-password'})

    def test_auth_once_per_page_stale_warning_and_burn_basis(self):
        self.assertEqual(self.client.get('/health/sync').status_code,302)
        self.reader.assert_not_called()
        self.status.assert_not_called()
        self.login()
        page = self.client.get('/health/sync')
        self.assertEqual(page.status_code,200)
        self.reader.assert_called_once_with(DAY,'goals',30)
        self.status.assert_called_once()
        self.sync.assert_not_called()
        self.assertIn('no-store',page.headers['Cache-Control'])
        self.assertIn(b'not synced today',page.data)
        self.assertIn(b'Sync needs attention',page.data)
        self.assertIn(b'1 of 7',page.data)
        self.assertIn(b'At least 3 completed days',page.data)
        self.assertIn(b'2,299 kcal',page.data)
        self.assertIn(b'Manual sleep and weight',page.data)
        self.assertEqual(page.data.count(b'data-sync-day='),15)
        csrf = re.search(rb'name="csrf" value="([^"]+)"', page.data)[1].decode()
        self.assertEqual(self.client.post('/health/sync', data={'csrf':csrf}).status_code,404)
        self.record_health.assert_not_called()
        self.sync.assert_not_called()

    def test_tracker_and_timestamp_failures_are_explicit(self):
        self.login()
        self.reader.side_effect=RuntimeError('private exceptional detail')
        self.status.side_effect=RuntimeError('private exceptional status')
        page=self.client.get('/health/sync')
        self.assertEqual(page.status_code,200)
        self.assertIn(b'Health Tracker unavailable',page.data)
        self.assertIn(b'Sync timestamp unavailable',page.data)
        self.assertNotIn(b'data-sync-day=',page.data)
        self.assertNotIn(b'private exceptional',page.data)
        self.sync.assert_not_called()

    def test_existing_reader_deduplicates_metrics_and_preserves_zero(self):
        row = lambda stamp, steps='', burn='', sleep='', weight='': [stamp,steps,burn,'',sleep,'',weight,'','','']+['']*10
        rows = [row('12/24/2026 06:00 AM', '900', '2200', '7', '240'),
                row('12/24/2026 09:00 PM','0', '', '0:00',''),
                row('12/25/2026 12:00 PM','20','900','','')]
        bot = SimpleNamespace(get_recent_rows_read_only=Mock(return_value=rows),
            build_completed_day_report_data=bot_app.build_completed_day_report_data, get_active_goals=lambda: [])
        report = make_reports_reader(bot)(DAY,'goals',30)
        coverage = build_sync_coverage(report,DAY)
        bot.get_recent_rows_read_only.assert_called_once_with(reference_date=DAY,days_back=29)
        self.assertEqual(coverage['days'][1]['steps'],0)
        self.assertEqual(coverage['days'][1]['sleep_hours'],7)
        self.assertEqual(coverage['days'][1]['total_burn'],2200)
        self.assertEqual(coverage['burn_days'],1)
