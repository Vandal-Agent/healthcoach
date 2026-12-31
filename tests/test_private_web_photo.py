from contextlib import ExitStack
from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import re
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image
from werkzeug.security import generate_password_hash
from food import database, finder, ledger, library, pantry, goals
import private_web

DAY = date(2026, 12, 24)
LABEL = {"kind":"label","result":{"readable":True,"product_name":"Test pretzels",
    "serving_description":"1 package (28g)","serving_amount":28,"serving_unit":"g","calories":140,
    "protein_g":2,"carbohydrates_g":19,"fat_g":5,"fiber_g":None,"fiber_less_than_g":1,
    "sugar_g":0,"sodium_mg":260}}
MEAL = {"kind":"meal","result":{"readable":True,"dish_name":"Test plate","visible_components":["Chicken"],
    "calories_low":300,"calories_high":500,"protein_low":20,"protein_high":40,
    "carbohydrates_low":10,"carbohydrates_high":30,"fat_low":4,"fat_high":12,
    "portion_assumptions":["one plate"],"uncertainty_notes":["oil unknown"]}}

def jpg():
    buf=BytesIO()
    Image.new("RGB",(20,20),"white").save(buf,"JPEG",exif=b"Exif\x00\x00"+"private metadata".encode())
    buf.seek(0)
    return buf

class PhotoTests(TestCase):
    def setUp(self):
        stack=ExitStack();self.addCleanup(stack.close)
        root=Path(stack.enter_context(TemporaryDirectory()))
        for module in (database,finder,ledger,library,pantry,goals):
            stack.enter_context(patch.object(module,"DATABASE_PATH",root/"food.db"))
        database.initialize_database(root/"food.db")
        self.reader=Mock(return_value=LABEL)
        self.lookup=Mock()
        self.synced=[]
        self.app=private_web.create_app(secret="a"*64,password_hash=generate_password_hash("test"),
            metrics=lambda d:{},today=lambda:DAY,sync=self.synced.append,secure=False,
            photo_reader=self.reader,barcode_lookup=self.lookup)
        self.app.testing=True
        self.client=self.app.test_client()
    def token(self,response,name):
        return re.search(rb'name="'+name.encode()+rb'" value="([^"]+)"',response.data)[1].decode()
    def login(self, client=None):
        client=client or self.client
        form=client.get("/login")
        client.post("/login",data={"csrf":self.token(form,"csrf"),"password":"test"})
    def scan(self, *, data=None, day=str(DAY), meal="lunch", client=None):
        client=client or self.client
        form=client.get("/photo",query_string={"day":day,"meal":meal})
        return client.post("/photo",data={"csrf":self.token(form,"csrf"),"action":self.token(form,"action"),
            "day":day,"meal":meal,"photo":data or (jpg(),"photo.jpg","image/jpeg")})
    def review(self,upload,operation="both",quantity="2",name="Test pretzels",day=str(DAY),meal="lunch",client=None):
        client=client or self.client
        return client.post("/photo/review",data={"csrf":self.token(upload,"csrf"),"action":self.token(upload,"action"),
            "operation":operation,"quantity":quantity,"name":name,"day":day,"meal":meal})
    def confirm(self,review,client=None,compared=False):
        client=client or self.client
        data={"csrf":self.token(review,"csrf"),"action":self.token(review,"action"),"compared":"yes" if compared else ""}
        return client.post("/photo/confirm",data=data)
    def test_label_both_preview_confirmation_replay(self):
        self.login()
        upload=self.scan()
        self.assertEqual(upload.status_code,200)
        self.assertIn(b"140",upload.data)
        self.assertIn(b"&lt;1",upload.data)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(pantry.list_pantry_items(),[])
        self.assertNotIn(b"private metadata",self.reader.call_args.args[0])
        review=self.review(upload)
        self.assertEqual(review.status_code,200)
        self.assertIn(b"280",review.data)
        self.assertEqual(pantry.list_pantry_items(),[])
        response=self.confirm(review)
        self.assertEqual(response.status_code,303)
        self.assertEqual(self.confirm(review).status_code,409)
        self.assertEqual(ledger.get_daily_totals(DAY)["calories"],280)
        self.assertEqual(pantry.list_pantry_items()[0]["calories"],140)
        self.assertEqual(self.synced,[DAY])
    def test_package_save_adds_selected_favorites_without_logging(self):
        self.login()
        review=self.review(self.scan(),operation="save")
        self.assertIn(b'name="favorite_meals" value="breakfast"',review.data)
        data={"csrf":self.token(review,"csrf"),"action":self.token(review,"action"),
              "favorite_meals":["breakfast","lunch"]}
        self.assertEqual(self.client.post("/photo/confirm",data=data).status_code,303)
        fid=pantry.list_pantry_items()[0]["food_id"]
        self.assertEqual({(f["food_id"],f["meal_category"],f["quantity"]) for f in ledger.list_food_favorites()},
                         {(fid,"breakfast",1),(fid,"lunch",1)})
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(self.synced,[])
        self.reader.return_value=MEAL
        review=self.review(self.scan(),operation="log",name="Test plate",quantity="1")
        self.assertNotIn(b'name="favorite_meals"',review.data)
        data={"csrf":self.token(review,"csrf"),"action":self.token(review,"action"),
              "favorite_meals":["dinner"]}
        self.assertEqual(self.client.post("/photo/confirm",data=data).status_code,400)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])

    def test_unauthorized_invalid_image_and_provider_failure(self):
        self.assertEqual(self.client.get("/photo").status_code,302)
        self.login()
        self.assertEqual(self.scan(data=(BytesIO(b"<svg>"),"fake.jpg","image/jpeg")).status_code,400)
        self.reader.assert_not_called()
        self.reader.side_effect=RuntimeError("secret-provider-error")
        r=self.scan()
        self.assertEqual(r.status_code,503); self.assertNotIn(b"secret-provider-error",r.data)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
    def test_meal_fraction_estimate_and_no_pantry_save(self):
        self.login()
        self.reader.return_value=MEAL
        upload=self.scan(day="2026-12-23")
        self.assertIn(b"300",upload.data)
        self.assertEqual(self.review(upload,operation="both",quantity="0.5").status_code,400)
        review=self.review(upload,operation="log",quantity="0.5",name="Chicken plate",day="2026-12-23",meal="dinner")
        self.assertIn(b"200",review.data)
        self.assertEqual(self.confirm(review).status_code,303)
        entries=ledger.list_food_entries(entry_date="2026-12-23")
        self.assertEqual(entries[0]["calories"],200)
        self.assertTrue(entries[0]["quantity_is_estimated"])
        self.assertEqual(pantry.list_pantry_items(),[])
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
    def test_unknown_and_no_action(self):
        self.login()
        self.reader.return_value=None
        self.assertEqual(self.scan().status_code,422)
        self.assertEqual(pantry.list_pantry_items(),[])
    def test_pending_session_bound_and_stale_pantry(self):
        self.login()
        review=self.review(self.scan(),operation="save")
        second=self.app.test_client();self.login(second)
        self.assertEqual(second.post("/photo/confirm",data={"csrf":self.token(second.get("/photo"),"csrf"),
            "action":self.token(review,"action")}).status_code,409)
        pantry.add_pantry_item(display_name="Test pretzels")
        self.assertEqual(self.confirm(review).status_code,409)
        self.assertEqual(pantry.list_pantry_items()[0]["food_id"],None)
    def test_large_upload_only_on_photo_route(self):
        self.login()
        form=self.client.get("/photo")
        # A valid >16KiB body must reach the photo validation, not fail global limit.
        body=BytesIO(b"x"*20000)
        self.assertEqual(self.scan(data=(body,"bad.jpg","image/jpeg")).status_code,400)
        self.assertEqual(self.client.post("/add",data={"csrf":self.token(form,"csrf"),"query":"x"*20000}).status_code,413)

    def test_barcode_existing_local_links_and_logs_without_new_food(self):
        product=library.add_food_with_nutrition(canonical_name="Test milk",serving_description="1 cup",
            serving_amount=1,serving_unit="cup",verification_status="verified",
            verification_source="user_package_label",calories=100,protein_g=8)
        food_id=product["food"]["food_id"]
        code="036000291452"
        library.save_barcode_mapping(barcode=code,food_id=food_id)
        self.reader.return_value={"kind":"barcode","result":{"readable":True,"barcode":code}}
        from food.barcode_provider import lookup_local_barcode_nutrition
        self.lookup.side_effect=lookup_local_barcode_nutrition
        self.login()
        upload=self.scan()
        self.assertIn(code.encode(),upload.data)
        review=self.review(upload,operation="both")
        self.assertIn(b"Test milk",review.data)
        self.assertEqual(self.confirm(review).status_code,303)
        self.assertEqual(ledger.get_daily_totals(DAY)["calories"],200)
        self.assertEqual(pantry.list_pantry_items()[0]["food_id"],food_id)
        self.assertEqual(library.get_barcode_food(code)["food_id"],food_id)

    def test_new_external_barcode_and_unknown_fallback(self):
        code="036000291452"
        self.reader.return_value={"kind":"barcode","result":{"readable":True,"barcode":code}}
        self.lookup.return_value={"found":False}
        self.login()
        page=self.scan()
        self.assertIn(b"no usable nutrition",page.data)
        self.assertEqual(pantry.list_pantry_items(),[])
        self.lookup.return_value={"found":True,"food":{"canonical_name":"New product",
            "serving_description":"1 pack","serving_amount":1,"serving_unit":"serving"},
            "nutrition":{"calories":140,"protein_g":2},
            "verification":{"status":"community_data","source":"Open Food Facts"}}
        upload=self.scan()
        self.assertIn(b"Community/unverified",upload.data)
        review=self.review(upload,operation="save")
        self.assertEqual(self.confirm(review).status_code,400)
        self.assertEqual(self.confirm(review,compared=True).status_code,303)
        self.assertEqual(library.get_barcode_food(code)["calories"],140)
        self.assertEqual(pantry.list_pantry_items()[0]["calories"],140)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(self.synced,[])

    def test_token_csrf_before_paid_scan_and_scan_replay(self):
        self.login()
        form=self.client.get("/photo")
        data={"csrf":"bad","action":self.token(form,"action"),"day":str(DAY),"meal":"breakfast",
                "photo":(jpg(),"food.jpg","image/jpeg")}
        self.assertEqual(self.client.post("/photo",data=data).status_code,400)
        self.reader.assert_not_called()
        data.update(csrf=self.token(form,"csrf"),photo=(jpg(),"food.jpg","image/jpeg"))
        self.assertEqual(self.client.post("/photo",data=data).status_code,200)
        data.update(photo=(jpg(),"food.jpg","image/jpeg"))
        self.assertEqual(self.client.post("/photo",data=data).status_code,409)
        self.reader.assert_called_once()
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])

    def test_expired_confirmation_never_writes(self):
        self.login()
        review=self.review(self.scan())
        with patch("private_web_photo.monotonic",return_value=10**12):
            self.assertEqual(self.confirm(review).status_code,409)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(pantry.list_pantry_items(),[])

    def test_cancel_invalidates_pending_review(self):
        self.login()
        review=self.review(self.scan())
        tokens=re.findall(rb'name="action" value="([^"]+)"',review.data)
        self.assertEqual(len(tokens),2)
        r=self.client.post("/photo/cancel",data={"csrf":self.token(review,"csrf"),
            "action":tokens[-1].decode(),"stage":"confirm"})
        self.assertEqual(r.status_code,303)
        self.assertEqual(self.confirm(review).status_code,409)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])

    def test_production_provider_only_enabled_for_configured_openai(self):
        from threading import RLock
        from types import SimpleNamespace
        import private_web_runtime
        bot=SimpleNamespace(TELEGRAM_UPDATE_LOCK=RLock(),HEALTH_ROW_LOCK=RLock(),
            get_recent_rows_read_only=Mock(return_value=[]),row_to_metrics=Mock(),
            format_last_apple_health_sync=lambda:None,sync_food_ledger_totals_to_sheet=Mock())
        env={"HEALTH_PRIVATE_WEB_ENABLED":"1","HEALTH_PRIVATE_WEB_SECRET":"a"*64,
             "HEALTH_PRIVATE_WEB_PASSWORD_HASH":generate_password_hash("test"),
             "HEALTH_PRIVATE_WEB_HOST":"health.example.com"}
        base="https://health.example.com"
        for provider,key,status in (("gemini","configured",403),("openai","",403),("openai","configured",200)):
            with self.subTest(provider=provider,key_configured=bool(key)):
                client=private_web_runtime.make_live_app(bot,{**env,"HEALTH_AUTO_PHOTO_PROVIDER":provider,
                      "HEALTH_OPENAI_PHOTO_API_KEY":key}).test_client()
                form=client.get("/login",base_url=base)
                client.post("/login",base_url=base,data={"csrf":self.token(form,"csrf"),"password":"test"})
                page=client.get("/photo",base_url=base)
                self.assertEqual(page.status_code,status)
