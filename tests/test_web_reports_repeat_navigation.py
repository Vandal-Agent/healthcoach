from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch
import re
from werkzeug.security import generate_password_hash
from food import database, finder, ledger, library, pantry, goals, recipes
import private_web


class ReportsRepeatNavigationTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        for module in (database, finder, ledger, library, pantry, goals, recipes):
            if hasattr(module, "DATABASE_PATH"):
                stack.enter_context(patch.object(module, "DATABASE_PATH", root / "food.db"))
        database.initialize_database(root / "food.db")
        app = private_web.create_app(secret="x"*64, password_hash=generate_password_hash("test-password"), metrics=lambda d:{}, today=lambda:date(2026,12,24), sync=lambda d:None, secure=False)
        app.testing=True
        self.client=app.test_client()

    def test_reports_and_repeat_navigation(self):
        login = self.client.get("/login")
        csrf = re.search(rb'name="csrf" value="([^"\s]+)"', login.data)[1].decode()
        self.client.post("/login", data={"csrf":csrf, "password":"test-password"})
        home = self.client.get("/food")
        self.assertEqual(home.status_code, 200)
        self.assertIn(b"/reports", home.data)
        self.assertIn(b"Repeat", home.data)
        self.assertEqual(self.client.get("/reports").status_code, 200)
        self.assertEqual(self.client.get("/repeat").status_code, 200)
        picker = self.client.get("/add?meal=breakfast")
        self.assertIn(b"Type what I ate", picker.data)
        self.assertIn(b"Repeat previous meal", picker.data)
        self.assertEqual(self.client.get("/typed-food?meal=breakfast").status_code, 200)
