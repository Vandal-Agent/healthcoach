from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import conversation_engine
from food import database, finder, ledger, library, pantry

with patch("logging.basicConfig"):
    import app


class FixedTime(datetime):
    @classmethod
    def now(cls, tz=None):
        value = datetime(2026, 12, 21, 21, 0)
        return tz.localize(value) if tz else value


class TodayReportTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        for module in (database, finder, ledger, library, pantry):
            stack.enter_context(patch.object(module, "DATABASE_PATH", root / "food.db"))
        database.initialize_database(root / "food.db")
        stack.enter_context(patch.object(conversation_engine, "CONVERSATION_FILE", root / "conversations.json"))
        stack.enter_context(patch.object(app, "CHAT_ID", None))
        stack.enter_context(patch.object(app, "datetime", FixedTime))
        self.send = stack.enter_context(patch.object(app, "send_telegram_msg"))
        self.metrics = stack.enter_context(patch.object(app, "get_today_metrics", return_value={
            "steps": 2207, "total_cals": 905, "dietary_cals": 999, "protein": 99,
            "sleep_hours": None, "weight": None,
        }))
        self.sync = stack.enter_context(patch.object(app, "sync_food_ledger_totals_to_sheet"))
        self.apple = self.add_food("Apple", 95, .5)
        self.pizza = self.add_food("Tortilla pizza", 580, 30)
        self.apple_id = ledger.add_food_entry(entry_date="2026-12-21", meal_category="breakfast",
            food_id=self.apple, quantity=1, logging_source="telegram_manual")["food_entry_id"]
        self.pizza_id = ledger.add_food_entry(entry_date="2026-12-21", meal_category="dinner",
            food_id=self.pizza, quantity=.5, logging_source="telegram_manual")["food_entry_id"]
        ledger.add_food_entry(entry_date="2026-12-20", meal_category="lunch",
            food_id=self.pizza, quantity=3, logging_source="telegram_manual")
        conversation_engine.start_conversation(chat_id=123, conversation_type="healthcoach_menu",
                                                current_step="reports")

    def add_food(self, name, calories, protein):
        return library.add_food_with_nutrition(
            canonical_name=name, serving_description="1 serving", serving_amount=1,
            serving_unit="serving", verification_status="verified",
            verification_source="user_label", calories=calories, protein_g=protein,
        )["food"]["food_id"]

    def reply(self, value):
        self.send.reset_mock()
        app.process_telegram_update({"message": {"chat": {"id": 123}, "text": value}})
        return "\n".join(call.args[0] for call in self.send.call_args_list)

    def test_today_opens_overview_detailed_and_back(self):
        prompt = self.reply("Today")
        self.assertIn("Overview", prompt)
        self.assertIn("Detailed", prompt)
        self.assertEqual(app.menu_reply_markup(prompt)["keyboard"], [["Overview", "Detailed"], ["Back"]])
        self.assertIn("Reports Menu", self.reply("Back"))

    def test_overview_and_detailed_use_same_ledger_totals_and_preserve_health_stats(self):
        self.reply("Today")
        overview = self.reply("Overview")
        detail = self.reply("Detailed")
        for msg in (overview, detail):
            self.assertIn("Calories consumed: 385", msg)
            self.assertIn("Protein: 16g", msg)
            self.assertIn("Steps: 2207", msg)
            self.assertNotIn("Calories consumed: 999", msg)
        self.assertNotIn("Tortilla pizza", overview)
        self.assertIn("Breakfast", detail)
        self.assertIn("1 × Apple", detail)
        self.assertIn("Lunch — no food logged", detail)
        self.assertIn("Dinner", detail)
        self.assertIn("0.5 × Tortilla pizza", detail)
        self.assertIn("290 cal", detail)
        self.assertLess(detail.index("Breakfast"), detail.index("Dinner"))
        self.sync.assert_not_called()

    def test_changes_appear_in_both_views(self):
        self.reply("Today")
        self.reply("Overview")
        ledger.update_food_entry(self.pizza_id, quantity=1, meal_category="lunch")
        detail = self.reply("Detailed")
        overview = self.reply("Overview")
        for msg in (detail, overview):
            self.assertIn("Calories consumed: 675", msg)
        self.assertIn("Lunch", detail)
        self.assertIn("Dinner — no food logged", detail)

    def test_missing_health_sheet_still_shows_food_and_totals(self):
        self.metrics.side_effect = RuntimeError("sheet unavailable")
        self.reply("Today")
        detail = self.reply("Detailed")
        self.assertIn("Calories consumed: 385", detail)
        self.assertIn("Apple", detail)
        self.assertIn("Health metrics unavailable", detail)

    def test_empty_food_log_does_not_show_stale_sheet_intake(self):
        ledger.delete_food_entry(self.apple_id)
        ledger.delete_food_entry(self.pizza_id)
        self.reply("Today")
        for msg in (self.reply("Overview"), self.reply("Detailed")):
            self.assertIn("Calories consumed: 0", msg)
            self.assertIn("No foods logged", msg)
            self.assertNotIn("Calories consumed: 999", msg)
        self.sync.assert_not_called()

    def test_direct_menu_still_returns_home(self):
        self.reply("Today")
        self.assertIn("HealthCoach Menu", self.reply("/menu"))

    def test_detailed_long_report_does_not_drop_foods(self):
        for index in range(45):
            food_id = self.add_food(f"Test item {index:02}", 10, 1)
            ledger.add_food_entry(entry_date="2026-12-21", meal_category="lunch",
                food_id=food_id, quantity=1, logging_source="telegram_manual")
        self.reply("Today")
        detail = self.reply("Detailed")
        for index in range(45):
            self.assertIn(f"Test item {index:02}", detail)
        self.assertIn("Calories consumed: 835", detail)
        self.assertGreater(len(self.send.call_args_list), 1)
        self.assertTrue(all(len(c.args[0]) < 4096 for c in self.send.call_args_list))

    def tap(self, entry_id, action, day="2026-12-21"):
        with patch.object(app, "CHAT_ID", "123"), patch.object(app, "answer_food_receipt_callback"), patch.object(app, "close_food_receipt_choice"):
            self.send.reset_mock()
            app.process_telegram_update({"callback_query": {
                "id": "cb", "data": f"fcr:{day}:{entry_id}:{action}",
                "from": {"id": 123}, "message": {"chat": {"id": 123, "type": "private"}, "message_id": 101},
            }})
        return "\n".join(call.args[0] for call in self.send.call_args_list)

    def test_edit_option_only_appears_on_detailed_view(self):
        self.reply("Today")
        overview = self.reply("Overview")
        detail = self.reply("Detailed")
        self.assertNotIn(["Edit food"], app.menu_reply_markup(overview)["keyboard"])
        self.assertIn(["Edit food"], app.menu_reply_markup(detail)["keyboard"])

    def test_edit_exact_food_from_detailed_then_refresh(self):
        self.reply("Today")
        self.reply("Detailed")
        choices = self.reply("Edit food")
        self.assertIn("Apple", choices)
        self.assertIn("Tortilla pizza", choices)
        self.assertNotIn("2026-12-20", choices)
        buttons = [b for c in self.send.call_args_list
                   for row in c.kwargs["reply_markup"]["inline_keyboard"] for b in row]
        codes = {b["callback_data"] for b in buttons}
        self.assertIn(f"fcr:2026-12-21:{self.apple_id}:edit", codes)
        self.assertIn(f"fcr:2026-12-21:{self.pizza_id}:edit", codes)
        selected = self.tap(self.pizza_id, "edit")
        self.assertIn("Editing:", selected)
        self.assertIn("Tortilla pizza", selected)
        self.assertNotIn("Logged:", selected)
        self.tap(self.pizza_id, "amount")
        with patch.object(app, "CHAT_ID", "123"):
            changed = self.reply("1")
        self.assertIn("Updated Tortilla pizza", changed)
        self.assertIn("Today's detailed report", changed)
        self.assertIn("Calories consumed: 675", changed)
        self.assertIn("1 × Tortilla pizza", changed)

    def test_undo_exact_duplicate_from_detail(self):
        other = ledger.add_food_entry(entry_date="2026-12-21", meal_category="dinner",
            food_id=self.pizza, quantity=.5, logging_source="telegram_manual")["food_entry_id"]
        self.reply("Today")
        self.reply("Detailed")
        self.reply("Edit food")
        self.tap(other, "edit")
        buttons = [b for row in self.send.call_args.kwargs["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn({"text": "Delete entry", "callback_data": f"fcr:2026-12-21:{other}:delete"}, buttons)
        self.assertNotIn("Undo", [b["text"] for b in buttons])
        self.tap(other, "delete")
        buttons = [b for row in self.send.call_args.kwargs["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn({"text": "Confirm delete", "callback_data": f"fcr:2026-12-21:{other}:remove"}, buttons)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")), 3)
        result = self.tap(other, "remove")
        self.assertIn("Today's detailed report", result)
        self.assertIn("Calories consumed: 385", result)
        remaining = {row["food_entry_id"] for row in ledger.list_food_entries(entry_date="2026-12-21")}
        self.assertEqual(remaining, {self.apple_id, self.pizza_id})

    def test_select_deleted_food_does_not_edit_another_entry(self):
        self.reply("Today")
        self.reply("Detailed")
        self.reply("Edit food")
        ledger.delete_food_entry(self.apple_id)
        result = self.tap(self.apple_id, "edit")
        self.assertIn("no longer exists", result)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")), 1)
        self.sync.assert_not_called()

    def test_return_to_detail_without_edit(self):
        self.reply("Today")
        self.reply("Detailed")
        self.reply("Edit food")
        self.tap(self.pizza_id, "edit")
        result = self.tap(self.pizza_id, "report")
        self.assertIn("Today's detailed report", result)
        self.assertIn("Calories consumed: 385", result)
        self.sync.assert_not_called()

    def test_change_meal_from_report_refreshes_grouping_without_changing_total(self):
        self.reply("Today")
        self.reply("Detailed")
        self.reply("Edit food")
        self.tap(self.pizza_id, "edit")
        self.tap(self.pizza_id, "meal")
        result = self.tap(self.pizza_id, "meal2")
        self.assertIn("Today's detailed report", result)
        self.assertIn("Lunch — 290 cal", result)
        self.assertIn("Calories consumed: 385", result)
        self.assertIn("Dinner — no food logged", result)

    def test_cancel_amount_from_report_returns_to_detail_without_edit(self):
        self.reply("Today")
        self.reply("Detailed")
        self.reply("Edit food")
        self.tap(self.pizza_id, "edit")
        self.tap(self.pizza_id, "amount")
        with patch.object(app, "CHAT_ID", "123"):
            result = self.reply("Cancel")
        self.assertIn("Today's detailed report", result)
        self.assertIn("Calories consumed: 385", result)
        self.sync.assert_not_called()

    def report(self):
        self.reply("Today")
        return self.reply("Detailed")

    def test_report_quick_log_buttons_only_on_detail(self):
        self.reply("Today")
        overview = self.reply("Overview")
        detail = self.reply("Detailed")
        self.assertNotIn(["+ Breakfast", "+ Lunch"], app.menu_reply_markup(overview)["keyboard"])
        self.assertIn(["+ Breakfast", "+ Lunch"], app.menu_reply_markup(detail)["keyboard"])
        self.assertIn(["+ Dinner", "+ Snack"], app.menu_reply_markup(detail)["keyboard"])

    def test_report_favorite_uses_selected_meal_and_refreshes(self):
        ledger.save_food_favorite(food_id=self.pizza, quantity=.25, meal_category="lunch")
        self.report()
        result = self.reply("+ Lunch")
        self.assertIn("Quick Log — Lunch", result)
        self.assertIn("Tortilla pizza", result)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")), 2)
        result = self.reply("1")
        self.assertIn("Today's detailed report", result)
        self.assertIn("Calories consumed: 530", result)
        self.assertIn("Lunch — 145 cal", result)
        self.assertEqual([e["meal_category"] for e in ledger.list_food_entries(entry_date="2026-12-21") if e["quantity"] == .25], ["lunch"])
        self.sync.assert_called_once()
        self.assertEqual(conversation_engine.get_active_conversation(123)["current_step"], "today_report")

    def test_report_snack_favorite_is_not_dinner(self):
        ledger.save_food_favorite(food_id=self.apple, quantity=.5, meal_category="school snack")
        self.report()
        self.assertIn("Apple", self.reply("+ Snack"))
        result = self.reply("1")
        self.assertIn("Afternoon Snack — 47.5 cal", result)
        self.assertIn("Today's detailed report", result)

    def test_report_other_food_confirms_and_returns(self):
        self.report()
        self.reply("+ Lunch")
        self.reply("Other food")
        result = self.reply("Tortilla pizza")
        self.assertIn("servings", result.lower())
        result = self.reply("1")
        self.assertIn("Lunch", result)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")), 2)
        result = self.reply("Log It")
        self.assertIn("Today's detailed report", result)
        self.assertIn("Lunch — 580 cal", result)
        self.assertIn("Calories consumed: 965", result)
        self.sync.assert_called_once()

    def test_report_back_from_empty_favorites(self):
        self.report()
        self.assertIn("No favorites", self.reply("+ Lunch"))
        self.assertIn("Today's detailed report", self.reply("Back"))
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")), 2)
        self.sync.assert_not_called()

    def test_report_cancel_typed_food_returns_without_logging(self):
        self.report()
        self.reply("+ Breakfast")
        self.reply("Other food")
        self.reply("Apple")
        self.reply("0.5")
        result = self.reply("Cancel")
        self.assertIn("Today's detailed report", result)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")), 2)
        self.sync.assert_not_called()

    def test_report_favorite_duplicate_does_not_add_another(self):
        ledger.save_food_favorite(food_id=self.apple, quantity=.5, meal_category="lunch")
        self.report()
        self.reply("+ Lunch")
        self.reply("1")
        self.reply("+ Lunch")
        result = self.reply("1")
        self.assertIn("just logged", result)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")), 3)
        self.sync.assert_called_once()

    def test_report_date_rollover_prevents_log(self):
        ledger.save_food_favorite(food_id=self.apple, quantity=.5, meal_category="lunch")
        self.report()
        self.reply("+ Lunch")
        class Tomorrow(FixedTime):
            @classmethod
            def now(cls, tz=None):
                value = datetime(2026, 12, 22, 0, 1)
                return tz.localize(value) if tz else value
        with patch.object(app, "datetime", Tomorrow):
            result = self.reply("1")
        self.assertIn("Today's detailed report", result)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")), 2)
        self.assertEqual(ledger.list_food_entries(entry_date="2026-12-22"), [])
        self.sync.assert_not_called()

    def test_report_favorite_sync_failure_warns_but_refreshes(self):
        ledger.save_food_favorite(food_id=self.pizza, quantity=.25, meal_category="lunch")
        self.sync.side_effect = RuntimeError("sheet offline")
        self.report()
        self.reply("+ Lunch")
        result = self.reply("1")
        self.assertIn("Google Sheet totals could not be updated", result)
        self.assertIn("Today's detailed report", result)
        self.assertIn("Lunch — 145 cal", result)

    def test_report_other_food_midnight_confirmation_does_not_log(self):
        self.report()
        self.reply("+ Lunch")
        self.reply("Other food")
        self.reply("Tortilla pizza")
        self.reply("1")
        class Tomorrow(FixedTime):
            @classmethod
            def now(cls, tz=None):
                value = datetime(2026, 12, 22, 0, 1)
                return tz.localize(value) if tz else value
        with patch.object(app, "datetime", Tomorrow):
            result = self.reply("Log It")
        self.assertIn("Today's detailed report", result)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")), 2)
        self.assertEqual(ledger.list_food_entries(entry_date="2026-12-22"), [])
        self.sync.assert_not_called()

    def test_report_photo_does_not_discard_meal_selection(self):
        self.report()
        self.reply("+ Breakfast")
        self.reply("Other food")
        with patch.object(app, "download_telegram_photo") as download:
            app.process_telegram_update({"message":{"chat":{"id":123},"photo":[{"file_id":"test"}]}})
        download.assert_not_called()
        self.assertIn("Back", self.send.call_args.args[0])
        self.assertEqual(conversation_engine.get_active_conversation(123)["known_data"]["meal_category"], "breakfast")
        self.sync.assert_not_called()

    def yesterday_report(self):
        prompt=self.reply("Yesterday")
        self.assertIn("Yesterday's report",prompt)
        with patch.object(app,"get_recent_rows_read_only",return_value=[]):
            return self.reply("Detailed")

    def test_yesterday_report_shows_correct_entries_and_same_totals(self):
        self.assertIn("Yesterday", app.menu_reply_markup(app.healthcoach_reports_menu_text())["keyboard"][0])
        self.reply("Yesterday")
        previous_row=["12/20/2026 08:00 AM","8000","2400","400","7:00"]
        with patch.object(app,"get_recent_rows_read_only",return_value=[previous_row]) as past:
            overview=self.reply("Overview")
            detail=self.reply("Detailed")
        for msg in (overview,detail):
            self.assertIn("Yesterday's",msg)
            self.assertIn("Calories consumed: 1740",msg)
            self.assertIn("Steps: 8000",msg)
            self.assertNotIn("2207",msg)
            self.assertNotIn("Last Apple Health sync",msg)
        self.assertIn("3 × Tortilla pizza",detail)
        self.assertNotIn("Apple:", detail)
        self.assertNotIn("Tortilla pizza", overview)
        self.assertIn(["+ Breakfast","+ Lunch"],app.menu_reply_markup(detail)["keyboard"])
        self.assertIn(["Edit food"],app.menu_reply_markup(detail)["keyboard"])
        self.assertEqual(past.call_count,2)
        self.assertTrue(all(str(c.kwargs["reference_date"])=="2026-12-20" and c.kwargs["days_back"]==0 for c in past.call_args_list))
        self.sync.assert_not_called()

    def test_yesterday_favorite_add_refreshes_exact_date(self):
        ledger.save_food_favorite(food_id=self.apple,quantity=1,meal_category="breakfast")
        with patch.object(app,"get_recent_rows_read_only",return_value=[]):
            self.yesterday_report()
            msg=self.reply("+ Breakfast")
            self.assertIn("2026-12-20",msg)
            result=self.reply("1")
        self.assertIn("Yesterday's detailed report",result)
        self.assertIn("Calories consumed: 1835",result)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")),2)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-20")),2)
        self.assertEqual(str(self.sync.call_args.args[0]),"2026-12-20")

    def test_yesterday_other_food_add_and_cancel(self):
        with patch.object(app,"get_recent_rows_read_only",return_value=[]):
            self.yesterday_report()
            self.reply("+ Dinner")
            self.reply("Other food")
            self.reply("Apple")
            self.reply("1")
            result=self.reply("Log It")
            self.assertIn("Yesterday's detailed report",result)
            self.assertIn("Dinner — 95 cal",result)
            self.reply("+ Lunch")
            self.reply("Other food")
            result=self.reply("Cancel")
            self.assertIn("Yesterday's detailed report",result)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")),2)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-20")),2)

    def test_yesterday_edit_amount_meal_delete_and_return(self):
        entry=ledger.list_food_entries(entry_date="2026-12-20")[0]
        old_id=entry["food_entry_id"]
        with patch.object(app,"get_recent_rows_read_only",return_value=[]):
            self.yesterday_report()
            choices=self.reply("Edit food")
            self.assertIn("Tortilla pizza",choices)
            self.assertNotIn("Apple",choices)
            self.assertIn("Editing:",self.tap(old_id,"edit","2026-12-20"))
            self.tap(old_id,"amount","2026-12-20")
            with patch.object(app,"CHAT_ID","123"):
                result=self.reply("2")
            self.assertIn("Yesterday's detailed report",result)
            self.assertIn("Calories consumed: 1160",result)
            self.tap(old_id,"meal","2026-12-20")
            result=self.tap(old_id,"meal4","2026-12-20")
            self.assertIn("Dinner — 1160 cal",result)
            self.tap(old_id,"delete","2026-12-20")
            self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-20")),1)
            result=self.tap(old_id,"remove","2026-12-20")
            self.assertIn("Yesterday's detailed report",result)
            self.assertIn("Calories consumed: 0",result)
            result=self.tap(old_id,"report","2026-12-20")
            self.assertIn("Yesterday's detailed report",result)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")),2)
        self.assertEqual(ledger.list_food_entries(entry_date="2026-12-20"),[])

    def test_yesterday_report_rollover_no_wrong_date_add(self):
        ledger.save_food_favorite(food_id=self.apple,quantity=1,meal_category="breakfast")
        with patch.object(app,"get_recent_rows_read_only",return_value=[]):
            self.yesterday_report()
            self.reply("+ Breakfast")
            class Tomorrow(FixedTime):
                @classmethod
                def now(cls, tz=None):
                    value=datetime(2026,12,22,0,1)
                    return tz.localize(value) if tz else value
            with patch.object(app,"datetime",Tomorrow):
                result=self.reply("1")
            self.assertIn("Yesterday's detailed report",result)
            self.assertIn("Nothing was logged",result)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-20")),1)
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-21")),2)
        self.assertEqual(ledger.list_food_entries(entry_date="2026-12-22"),[])
        self.sync.assert_not_called()

    def test_yesterday_morning_review_shortcut(self):
        from datetime import date
        markup=app.morning_food_review_markup(date(2026,12,20))
        codes=[b["callback_data"] for row in markup["inline_keyboard"] for b in row]
        self.assertIn("mfr:2026-12-20:report",codes)
        with patch.object(app,"CHAT_ID","123"), patch.object(app,"answer_food_receipt_callback"), patch.object(app,"get_recent_rows_read_only",return_value=[]):
            app.process_telegram_update({"callback_query":{"id":"cb","data":"mfr:2026-12-20:report",
                "from":{"id":123},"message":{"chat":{"id":123,"type":"private"},"message_id":101}}})
        self.assertIn("Yesterday's detailed report",self.send.call_args.args[0])
        self.assertEqual(len(ledger.list_food_entries(entry_date="2026-12-20")),1)

    def test_yesterday_view_reads_existing_tracker_without_creating_sheet(self):
        from unittest.mock import MagicMock
        tracker = MagicMock()
        tracker.open.return_value.worksheet.side_effect = app.gspread.WorksheetNotFound("no month")
        self.reply("Yesterday")
        with patch.object(app,"get_gspread_client",return_value=tracker), patch.object(app,"get_sheet_for_date") as create_or_open:
            result=self.reply("Detailed")
        self.assertIn("Yesterday's detailed report",result)
        self.assertIn("Calories consumed: 1740",result)
        create_or_open.assert_not_called()
        tracker.open.return_value.add_worksheet.assert_not_called()
