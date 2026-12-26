from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from werkzeug.security import generate_password_hash
import re

from food import database, finder, ledger, library, pantry, goals
import private_web

DAY=date(2026,12,24)
PAST=date(2026,12,23)

class BarcodeScanTests(TestCase):
    def setUp(self):
        stack=ExitStack();self.addCleanup(stack.close)
        db=Path(stack.enter_context(TemporaryDirectory()))/"food.db"
        for mod in (database,finder,ledger,library,pantry,goals):
            stack.enter_context(patch.object(mod,"DATABASE_PATH",db))
        database.initialize_database(db)
        self.reader=Mock(return_value=([],False))
        self.app=private_web.create_app(secret="a"*64,password_hash=generate_password_hash("test"),
            metrics=lambda d:{},today=lambda:DAY,secure=False,sync=Mock(),online_food_candidates=self.reader)
        self.client=self.app.test_client()
    def token(self,page,name):
        return re.search(rb'name="'+name.encode()+rb'" value="([^"]+)"',page.data)[1].decode()
    def login(self):
        page=self.client.get("/login")
        self.client.post("/login",data={"csrf":self.token(page,"csrf"),"password":"test"})
    def form(self):
        page=self.client.get("/scan-barcode",query_string={"day":str(PAST),"meal":"lunch"})
        self.assertEqual(page.status_code,200)
        return {"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),"day":str(PAST),"meal":"lunch","query":"04252614","barcode_format":"upce"}
    def test_auth_explicit_lookup_expands_upce(self):
        self.assertEqual(self.client.get("/scan-barcode").status_code,302)
        self.reader.assert_not_called()
        self.login()
        form=self.form()
        self.reader.assert_not_called()
        r=self.client.post("/online-food/search",data=form)
        self.assertEqual(r.status_code,200)
        self.reader.assert_called_once_with("042100005264","auto")
        self.assertEqual(ledger.list_food_entries(entry_date=PAST),[])
    def test_bad_checksum_and_wrong_day_never_search(self):
        self.login()
        form=self.form()
        self.assertEqual(self.client.post("/online-food/search",data={**form,"query":"04252615"}).status_code,400)
        self.assertEqual(self.client.post("/online-food/search",data={**form,"day":str(DAY)}).status_code,409)
        self.reader.assert_not_called()
    def test_local_assets_manual_fallback_and_no_auto_lookup(self):
        self.login()
        page=self.client.get("/scan-barcode")
        self.assertIn(b"Start camera",page.data)
        self.assertIn(b"Stop camera",page.data)
        self.assertIn(b"Enter barcode",page.data)
        self.assertIn(b"zxing-library-0.21.3.min.js",page.data)
        self.assertNotIn(b"unpkg",page.data)
        self.reader.assert_not_called()
    def test_server_formats(self):
        from private_web_barcode_scan import normalize_scanned_barcode
        self.assertEqual(normalize_scanned_barcode("036000291452","gtin"),"036000291452")
        self.assertEqual(normalize_scanned_barcode("4006381333931","gtin"),"4006381333931")
        self.assertEqual(normalize_scanned_barcode("96385074","gtin"),"96385074")
        self.assertEqual(normalize_scanned_barcode("04252614","upce"),"042100005264")
        with self.assertRaises(ValueError): normalize_scanned_barcode("036000291453","gtin")
        with self.assertRaises(ValueError): normalize_scanned_barcode("bad","gtin")
