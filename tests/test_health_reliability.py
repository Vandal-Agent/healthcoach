from datetime import datetime, date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch
from contextlib import ExitStack

with patch("logging.basicConfig"):
    import app


class FixedNow(datetime):
    @classmethod
    def now(cls, tz=None):
        dt = datetime(2026, 12, 23, 20, 0)
        return tz.localize(dt) if tz else dt


def row(sleep="", steps="", burn="", exercise="", rhr="", hrv="", cardio=""):
    return ["12/23/2026 06:00 AM", steps, burn, "", sleep, rhr, "", hrv,
            "", "", exercise, cardio] + [""] * 8


class ReliabilityTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(app, "APPLE_HEALTH_SYNC_FILE",
                                         str(self.root / "sync.json"), create=True))
        stack.enter_context(patch.object(app, "datetime", FixedNow))

    def test_missing_watch_metrics_not_zero(self):
        metrics = app.row_to_metrics(row())
        self.assertIsNone(metrics["steps"])
        self.assertIsNone(metrics["total_cals"])
        self.assertIsNone(metrics["active_cals"])
        report = app.build_progress_message("Today", metrics)
        self.assertIn("Steps: not recorded", report)
        self.assertIn("Total burn: not recorded", report)
        self.assertIn("Exercise: not recorded", report)

    def test_legitimate_zero_activity_retained_invalid_heart_readings_missing(self):
        metrics = app.row_to_metrics(row(steps="0", burn="0", exercise="0", rhr="0", hrv="nan", cardio="0"))
        self.assertEqual(metrics["steps"], 0)
        self.assertEqual(metrics["total_cals"], 0)
        self.assertEqual(metrics["exercise_minutes"], 0)
        self.assertIsNone(metrics["rhr"])
        self.assertIsNone(metrics["hrv"])
        self.assertIsNone(metrics["cardio_fitness"])
        report = app.build_progress_message("Today", metrics)
        self.assertIn("Steps: 0", report)
        self.assertIn("Exercise: 0 min", report)

    def test_invalid_sleep_is_missing_everywhere(self):
        for raw in ("", None, "0:00", 0, "0", "-1", "6:90", 25, "nan", "inf", "junk"):
            with self.subTest(raw=raw):
                self.assertIsNone(app.parse_sleep(raw))
                self.assertEqual(app.normalize_sleep_for_sheet(raw), "")
                self.assertEqual(app.format_sleep_for_humans(raw), "not recorded")
                with patch.object(app, "get_today_sleep_raw", return_value=raw):
                    self.assertFalse(app.sleep_is_recorded_for_today())
                    self.assertIn("No, sleep is not recorded", app.answer_sleep_status())
        self.assertAlmostEqual(app.parse_sleep("6:22"), 6 + 22/60)

    def test_legacy_zero_excluded_from_history_and_weekly(self):
        earlier = row(sleep="7:00")
        earlier[0] = "12/21/2026 08:00 AM"
        zero = row(sleep="0:00")
        zero[0] = "12/22/2026 08:00 AM"
        summary = app.build_completed_day_report_data(reference_date=date(2026,12,23), days=7, rows=[earlier,zero])
        self.assertEqual(summary["averages"]["sleep_hours"], 7)
        self.assertEqual(summary["recorded_days"]["sleep_hours"], 1)
        with patch.object(app,"get_recent_rows",return_value=[earlier,zero]):
            week = app.build_last_week_rows(date(2026,12,23))
        self.assertIsNone(week[-1]["sleep_hours"])

    def post(self, payload, existing=None, *, fail=False):
        sheet = MagicMock()
        sheet.get_all_values.return_value = [app.HEADERS] + ([existing] if existing is not None else [])
        if fail:
            sheet.append_row.side_effect = RuntimeError("sheet offline")
        with patch.object(app, "get_current_sheet", return_value=sheet):
            response = app.app.test_client().post("/webhook", json=payload)
        return response, sheet

    def test_automatic_sleep_preserves_valid_entry_and_accepts_first_reading(self):
        for incoming in ("0:00", "bad", "8:00", "6:90"):
            response, sheet = self.post({"sleep_hours":incoming, "steps":10}, row(sleep="6:22"))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(sheet.update.call_args.kwargs["values"][0][4], "6:22")
        response, sheet = self.post({"sleep_hours":"7:15"}, row(sleep="0:00"))
        self.assertEqual(sheet.update.call_args.kwargs["values"][0][4], "7:15")

    def test_manual_sleep_corrects_existing_and_rejects_zero(self):
        sheet = MagicMock()
        sheet.get_all_values.return_value = [app.HEADERS, row(sleep="6:22")]
        with patch.object(app,"get_current_sheet",return_value=sheet):
            self.assertFalse(app.set_today_sleep("0:00")[0])
            sheet.update.assert_not_called()
            self.assertTrue(app.set_today_sleep("7:15")[0])
            self.assertEqual(sheet.update.call_args.kwargs["values"][0][4],"7:15")
        self.assertFalse(Path(app.APPLE_HEALTH_SYNC_FILE).exists())

    def test_sync_marker_only_after_successful_health_payload(self):
        path = Path(app.APPLE_HEALTH_SYNC_FILE)
        self.post({"dietary_calories":500})
        self.assertFalse(path.exists())
        self.post({"sleep_hours":"0:00"})
        self.assertFalse(path.exists())
        failed, _ = self.post({"steps":1}, fail=True)
        self.assertEqual(failed.status_code,500)
        self.assertFalse(path.exists())
        response, _ = self.post({"steps":0})
        self.assertEqual(response.status_code,200)
        self.assertTrue(path.exists())
        with patch.object(app,"get_today_metrics",return_value=app.row_to_metrics(row())), patch.object(app,"list_food_entries",return_value=[]):
            for detailed in (False,True):
                report = app.format_today_report(date(2026,12,23), detailed=detailed)
                self.assertIn("Last Apple Health sync:",report)
                self.assertIn("8:00 PM", report)

    def test_step_receipt_requires_successful_step_payload_and_survives_heart_sync(self):
        self.post({"rhr":62})
        self.assertIsNone(app.read_last_steps_sync())
        self.post({"steps":0})
        before=app.read_last_steps_sync()
        self.assertIsNotNone(before)
        class Later(FixedNow):
            @classmethod
            def now(cls, tz=None):
                dt=datetime(2026,12,23,21,0)
                return tz.localize(dt) if tz else dt
        with patch.object(app,"datetime",Later):
            self.post({"rhr":65})
            self.assertEqual(app.read_last_steps_sync(),before)
            self.post({"steps":1},fail=True)
            self.assertEqual(app.read_last_steps_sync(),before)
            self.post({"steps":1})
            self.assertGreater(app.read_last_steps_sync(),before)

    def test_missing_marker_and_prior_day_and_bad_state(self):
        with patch.object(app,"get_today_metrics",return_value=None), patch.object(app,"list_food_entries",return_value=[]):
            self.assertIn("Last Apple Health sync: not yet recorded",app.format_today_report(date(2026,12,23)))
            Path(app.APPLE_HEALTH_SYNC_FILE).write_text("broken")
            self.assertIn("Last Apple Health sync: not yet recorded",app.format_today_report(date(2026,12,23)))
            self.post({"steps":100})
            class NextDay(FixedNow):
                @classmethod
                def now(cls,tz=None):
                    dt = datetime(2026,12,24,6)
                    return tz.localize(dt) if tz else dt
            with patch.object(app,"datetime",NextDay):
                self.assertIn("not synced today",app.format_today_report(date(2026,12,24)))

    def test_invalid_timed_heart_sample_does_not_erase_valid_legacy_reading(self):
        response, sheet = self.post({"rhr":0,"rhr_measured_at":"2026-12-23T12:00:00-08:00",
                                     "hrv":"nan","hrv_measured_at":"2026-12-23T12:00:00-08:00",
                                     "cardio_fitness":0,"cardio_fitness_measured_at":"2026-12-23T12:00:00-08:00"},
                                    row(rhr="62", hrv="28",cardio="32"))
        self.assertEqual(response.status_code,200)
        merged = sheet.update.call_args.kwargs["values"][0]
        self.assertEqual((merged[5],merged[7],merged[11]),("62","28","32"))

    def test_invalid_existing_weight_does_not_prevent_valid_sync(self):
        existing = row()
        existing[6] = "0"
        response, sheet = self.post({"weight":239.8}, existing)
        self.assertEqual(response.status_code,200)
        self.assertEqual(sheet.update.call_args.kwargs["values"][0][6],239.8)

    def test_invalid_boolean_sensor_data_is_not_a_measurement(self):
        metrics = app.row_to_metrics(row(rhr=True,hrv=True,cardio=True))
        self.assertIsNone(metrics["rhr"])
        self.assertIsNone(metrics["hrv"])
        self.assertIsNone(metrics["cardio_fitness"])

    def test_web_manual_entries_use_exact_date_and_preserve_other_readings(self):
        sheet = MagicMock()
        existing = row(sleep="6:22",steps="1200",rhr="62")
        existing[6] = "240.5"
        sheet.get_all_values.return_value = [app.HEADERS, existing]
        expected = date(2026,12,23)
        with patch.object(app,"get_sheet_for_date",return_value=sheet) as get_sheet, patch.object(app,"get_current_sheet") as current:
            self.assertTrue(app.set_today_sleep("7:15",expected_date=expected)[0])
            get_sheet.assert_called_with(expected)
            self.assertEqual(sheet.update.call_args.kwargs["values"][0][4],"7:15")
            self.assertEqual(sheet.update.call_args.kwargs["values"][0][6],"240.5")
            self.assertTrue(app.set_today_weight(239.8,expected_date=expected)[0])
            self.assertEqual(sheet.update.call_args.kwargs["values"][0][6],239.8)
            self.assertEqual(sheet.update.call_args.kwargs["values"][0][4],"6:22")
            current.assert_not_called()
            sheet.reset_mock()
            self.assertFalse(app.set_today_sleep("7:15",expected_date=date(2026,12,22))[0])
            self.assertFalse(app.set_today_weight(239.8,expected_date=date(2026,12,22))[0])
            sheet.update.assert_not_called()
            sheet.append_row.assert_not_called()
