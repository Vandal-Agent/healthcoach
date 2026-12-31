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

class WebFoodManagementNavigationTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        for module in (database, finder, ledger, library, pantry, goals, recipes):
            if hasattr(module, "DATABASE_PATH"):
                stack.enter_context(patch.object(module,"DATABASE_PATH",root/"food.db"))
        database.initialize_database(root / "food.db")
        app = private_web.create_app(secret="x"*64,password_hash=generate_password_hash("test-password"),metrics=lambda d:{},today=lambda:date(2026,12,24),sync=lambda d:None,secure=False)
        app.testing=True
        self.client=app.test_client()
    def test_management_navigation(self):
        form=self.client.get("/login")
        token=re.search(rb'name="csrf" value="([^"]+)"',form.data)[1].decode()
        self.client.post("/login",data={"csrf":token,"password":"test-password"})
        home=self.client.get("/food")
        self.assertEqual(home.status_code,200)
        self.assertIn(b"Saved Recipes",home.data)
        self.assertIn(b"/recipes",home.data)
        self.assertIn(b"/library?kind=pantry",home.data)
        self.assertIn(b"/library?kind=library",home.data)
        self.assertEqual(self.client.get("/recipes").status_code,200)
        self.assertEqual(self.client.get("/library?kind=pantry").status_code,200)
        self.assertEqual(self.client.get("/library?kind=library").status_code,200)
