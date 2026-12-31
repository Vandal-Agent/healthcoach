from contextlib import ExitStack
from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import re
from PIL import Image
from werkzeug.security import generate_password_hash
from food import database, finder, ledger, library, pantry, goals
from private_web import create_app
from food.openai_restaurant import parse_web_response, analyze_menu_photo_openai

class RestaurantTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        for mod in (database, finder, ledger, library, pantry, goals):
            stack.enter_context(patch.object(mod, "DATABASE_PATH", root/"food.db"))
        database.initialize_database(root/"food.db")
        self.day = date(2026,12,24)
        self.food = library.add_food_with_nutrition(canonical_name="Grilled chicken", restaurant="Test Cafe",
            serving_description="1 entree", serving_amount=1, serving_unit="serving",
            verification_status="verified", verification_source="official_restaurant",
            source_url="https://example.com/menu", calories=450, protein_g=45)["food"]["food_id"]
        ledger.add_food_entry(entry_date=self.day,meal_category="breakfast",food_id=self.food,quantity=1,logging_source="manual")
        stack.enter_context(patch.object(goals,"get_latest_weight_goal_calculation",
            return_value={"calorie_target_low":1800,"calorie_target_high":1950}))
        self.online=Mock(return_value={"items":[{"item_name":"Fish plate","calories":300,"protein_g":35,
            "details":"Grilled fish","source_url":"https://example.com/menu","source_title":"Menu"}]})
        self.photo=Mock(return_value={"readable":True,"restaurant_name":"Test cafe","candidates":[
            {"item_name":"Salad","printed_calories":250,"printed_protein_g":None,"visible_details":"Vegetables",
            "recommendation_reason":"Vegetable-rich"}]})
        self.synced=[]
        self.app=create_app(secret="x"*64,password_hash=generate_password_hash("test-password"),today=lambda:self.day,
            metrics=lambda d:{},sync=self.synced.append,secure=False,restaurant_search=self.online,restaurant_photo=self.photo)
        self.app.testing=True
        self.client=self.app.test_client()
        form=self.client.get("/login")
        self.client.post("/login",data={"csrf":self.token(form,"csrf"),"password":"test-password"})
    def token(self,res,name):
        return re.search(rb'name="'+name.encode()+rb'" value="([^"]+)"',res.data)[1].decode()
    def form(self,page,endpoint):
        fragment=page.data.split(('action="'+endpoint+'"').encode())[1].split(b'</form>')[0]
        return {n:re.search(rb'name="'+n.encode()+rb'" value="([^"]+)"',fragment)[1].decode() for n in ("csrf","action")}
    def test_saved_search_and_goals(self):
        res=self.client.get("/restaurant?query=Test+Cafe&meal=dinner")
        self.assertEqual(res.status_code,200)
        for text in (b"Grilled chicken", b"1,500", b"85", b"45"):
            self.assertIn(text,res.data)
        self.online.assert_not_called()
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],450)
        self.assertIn(b"/restaurant",self.client.get("/food").data)
    def test_online_explicit_and_once(self):
        page=self.client.get("/restaurant?query=Test+Cafe")
        path="/restaurant/online"
        data=self.form(page,path)|{"query":"Test Cafe","day":str(self.day),"meal":"dinner"}
        self.assertEqual(self.client.post(path,data={**data,"csrf":"bad"}).status_code,400)
        self.online.assert_not_called()
        res=self.client.post(path,data=data)
        self.assertEqual(res.status_code,200)
        self.assertIn(b"Fish plate",res.data)
        self.assertIn(b"https://example.com/menu",res.data)
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        self.online.assert_called_once_with("Test Cafe")
        self.assertEqual(self.synced,[])
    def test_photo_missing_protein_and_once(self):
        page=self.client.get("/restaurant")
        data=self.form(page,"/restaurant/photo")|{"day":str(self.day),"meal":"dinner"}
        def upload():
            buf=BytesIO(); Image.new("RGB",(30,30)).save(buf,format="PNG");buf.seek(0)
            return data|{"photo":(buf,"menu.png")}
        r=self.client.post("/restaurant/photo",data=upload())
        self.assertEqual(r.status_code,200)
        self.assertIn(b"Salad",r.data)
        self.assertIn(b"Not printed",r.data)
        self.assertEqual(self.client.post("/restaurant/photo",data=upload()).status_code,409)
        self.photo.assert_called_once()
        self.assertEqual(self.synced,[])
    def test_provider_failure_safe(self):
        self.online.side_effect=RuntimeError("secret provider body")
        page=self.client.get("/restaurant")
        r=self.client.post("/restaurant/online",data=self.form(page,"/restaurant/online")|
            {"query":"Test Cafe","day":str(self.day),"meal":"dinner"})
        self.assertEqual(r.status_code,503)
        self.assertNotIn(b"secret provider body",r.data)
    def test_saved_exact_logging_once(self):
        page=self.client.get("/restaurant?query=Test+Cafe&meal=dinner")
        data=self.form(page,"/add")|{"day":str(self.day),"meal":"dinner","food_id":str(self.food),"quantity":"0.5"}
        self.assertEqual(self.client.post("/add",data=data).status_code,303)
        self.assertEqual(self.client.post("/add",data=data).status_code,409)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],675)
    def test_unauthenticated(self):
        other=self.app.test_client()
        self.assertEqual(other.get("/restaurant").status_code,302)
        self.assertEqual(other.post("/restaurant/online",data={"query":"Test Cafe"}).status_code,302)
        self.online.assert_not_called()

    def test_unlinked_results_show_actual_sources_without_guessed_food(self):
        self.online.return_value={"items":[],"sources":[
            {"source_url":"https://example.com/menu","source_title":"Official menu"},
            {"source_url":"javascript:alert(1)","source_title":"Unsafe"}]}
        data=self.form(self.client.get("/restaurant"),"/restaurant/online")|{"query":"Test Cafe","day":str(self.day),"meal":"dinner"}
        res=self.client.post("/restaurant/online",data=data)
        self.assertEqual(res.status_code,200)
        self.assertIn(b"Menu sources found",res.data)
        self.assertIn(b"https://example.com/menu",res.data)
        self.assertNotIn(b"javascript:alert",res.data)
        self.assertEqual(self.synced,[])

    def test_online_displays_available_macros_individually(self):
        self.online.return_value={"items":[{"item_name":"Steak","calories":620,"protein_g":None,
            "carbohydrates_g":45,"fat_g":25,"sodium_mg":1000,"fiber_g":None,"sugar_g":0,
            "source_url":"https://example.com/menu","source_title":"Official menu"}]}
        data=self.form(self.client.get("/restaurant"),"/restaurant/online")|{"query":"Test Cafe","day":str(self.day),"meal":"dinner"}
        res=self.client.post("/restaurant/online",data=data)
        self.assertEqual(res.status_code,200)
        for value in (b"620",b"Carbs: 45 g",b"Fat: 25 g",b"Sodium: 1,000 mg",b"Sugar: 0 g",b"Protein: Not published"):
            self.assertIn(value,res.data)

    def _lookup_for_log(self, payload=None):
        if payload is not None:
            self.online.return_value=payload
        form=self.client.get("/restaurant?query=Test+Cafe&meal=dinner")
        result=self.client.post("/restaurant/online",data=self.form(form,"/restaurant/online")|
            {"query":"Test Cafe","day":str(self.day),"meal":"dinner"})
        self.assertEqual(result.status_code,200)
        return result

    def _review_restaurant(self, result, quantity="0.5", restaurant="Test Cafe"):
        link=re.search(rb'href="(/restaurant/log/[^"]+)"',result.data)[1].decode()
        page=self.client.get(link)
        self.assertEqual(page.status_code,200)
        review=self.client.post(link,data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),
            "restaurant":restaurant,"quantity":quantity,"day":str(self.day),"meal":"lunch"})
        self.assertEqual(review.status_code,200)
        return link,review

    def test_log_online_result_requires_confirm_scaling_and_no_replay(self):
        result=self._lookup_for_log()
        link,review=self._review_restaurant(result)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],450)
        self.assertIn(b"150",review.data)
        confirm=link+"/confirm"
        data={"csrf":self.token(review,"csrf"),"action":self.token(review,"action"),"confirmed":"yes"}
        response=self.client.post(confirm,data=data)
        self.assertEqual(response.status_code,303)
        entries=ledger.list_food_entries(entry_date=self.day)
        entry=next(e for e in entries if e["meal_category"]=="lunch")
        self.assertEqual(entry["calories"],150)
        self.assertEqual(entry["protein_g"],17.5)
        self.assertEqual(entry["quantity"],0.5)
        self.assertIsNone(entry["fat_g"])
        self.assertEqual(self.synced,[self.day])
        self.assertEqual(self.client.post(confirm,data=data).status_code,409)
        self.assertEqual(len(ledger.list_food_entries(entry_date=self.day)),2)
        self.online.assert_called_once_with("Test Cafe")

    def test_unknown_calories_no_log_button(self):
        result=self._lookup_for_log({"items":[{"item_name":"Unknown","calories":None,"protein_g":30,
            "source_url":"https://example.com/menu","source_title":"Menu"}]})
        self.assertNotIn(b'href="/restaurant/log/',result.data)

    def test_review_expiry_and_other_session(self):
        result=self._lookup_for_log()
        link=re.search(rb'href="(/restaurant/log/[^"]+)"',result.data)[1].decode()
        other=self.app.test_client()
        form=other.get("/login")
        other.post("/login",data={"csrf":self.token(form,"csrf"),"password":"test-password"})
        self.assertEqual(other.get(link).status_code,409)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],450)

    def test_existing_saved_food_unchanged_when_new_lookup_differs(self):
        from food.library import get_active_nutrition, find_food
        first=self._lookup_for_log()
        link,review=self._review_restaurant(first)
        self.assertEqual(self.client.post(link+"/confirm",data={"csrf":self.token(review,"csrf"),
            "action":self.token(review,"action"),"confirmed":"yes"}).status_code,303)
        old=find_food(canonical_name="Fish plate",serving_description="1 listed menu serving",restaurant="Test Cafe")
        self.assertEqual(get_active_nutrition(old["food_id"])["calories"],300)
        second=self._lookup_for_log({"items":[{"item_name":"Fish plate","calories":400,"protein_g":None,
            "source_url":"https://example.com/new-menu","source_title":"New menu"}]})
        link,review=self._review_restaurant(second,quantity="1")
        self.assertEqual(self.client.post(link+"/confirm",data={"csrf":self.token(review,"csrf"),
            "action":self.token(review,"action"),"confirmed":"yes"}).status_code,303)
        self.assertEqual(get_active_nutrition(old["food_id"])["calories"],300)
        records=[e for e in ledger.list_food_entries(entry_date=self.day) if e["meal_category"]=="lunch"]
        self.assertEqual(sorted(e["calories"] for e in records),[150,400])
        self.assertIsNone(next(e for e in records if e["calories"]==400)["protein_g"])
        version_id=next(e for e in records if e["calories"]==400)["nutrition_version_id"]
        with database.get_connection(database.DATABASE_PATH) as con:
            version=con.execute("SELECT source_url, verification_status FROM nutrition_versions WHERE nutrition_version_id=?",(version_id,)).fetchone()
        self.assertEqual(version["source_url"],"https://example.com/new-menu")
        self.assertEqual(version["verification_status"],"unverified")

    def test_stale_existing_record_and_tampered_confirm(self):
        first=self._lookup_for_log()
        link,review=self._review_restaurant(first)
        self.assertEqual(self.client.post(link+"/confirm",data={"csrf":self.token(review,"csrf"),
            "action":self.token(review,"action"),"confirmed":"yes","quantity":"99","meal":"breakfast"}).status_code,303)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],600)
        second=self._lookup_for_log()
        link,review=self._review_restaurant(second)
        old=library.find_food(canonical_name="Fish plate",serving_description="1 listed menu serving",restaurant="Test Cafe")
        library.add_user_nutrition_version(food_id=old["food_id"],calories=500,protein_g=None,
            carbohydrates_g=None,fat_g=None,fiber_g=None,sugar_g=None,sodium_mg=None)
        self.assertEqual(self.client.post(link+"/confirm",data={"csrf":self.token(review,"csrf"),
            "action":self.token(review,"action"),"confirmed":"yes"}).status_code,409)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],600)

    def test_photo_result_logs_only_printed_values(self):
        page=self.client.get("/restaurant")
        data=self.form(page,"/restaurant/photo")|{"day":str(self.day),"meal":"dinner"}
        buf=BytesIO(); Image.new("RGB",(30,30)).save(buf,format="PNG");buf.seek(0)
        result=self.client.post("/restaurant/photo",data=data|{"photo":(buf,"menu.png")})
        link,review=self._review_restaurant(result,quantity="1")
        self.assertEqual(self.client.post(link+"/confirm",data={"csrf":self.token(review,"csrf"),
            "action":self.token(review,"action"),"confirmed":"yes"}).status_code,303)
        entry=next(e for e in ledger.list_food_entries(entry_date=self.day) if e["meal_category"]=="lunch")
        self.assertEqual(entry["calories"],250)
        self.assertIsNone(entry["protein_g"])
        self.photo.assert_called_once()

class ProviderTests(TestCase):
    def test_grounded_source_mandatory(self):
        import json
        good={"item_name":"Chicken","calories":400,"protein_g":30,"details":"Grilled","source_url":"https://example.com/menu",
            "nutrition_status":"published"}
        def document(items):
            return {"status":"completed","output":[{"type":"web_search_call","status":"completed"},
                {"type":"message","role":"assistant","content":[{"type":"output_text","text":json.dumps({"items":items}),
                    "annotations":[{"type":"url_citation","url":"https://example.com/menu","title":"Official menu"}]}]}]}
        result=parse_web_response(document([good,good|{"source_url":"https://made-up.com"},good|{"nutrition_status":"not_published"}]))
        self.assertEqual(len(result["items"]),2)
        self.assertEqual(result["items"][0]["calories"],400)
        self.assertIsNone(result["items"][1]["calories"])
        self.assertEqual(result["items"][0]["source_title"],"Official menu")
    def test_photo_prompt_and_model(self):
        import json
        payload={"readable":True,"restaurant_name":"Cafe","candidates":[{"item_name":"Fish","printed_calories":500,
            "printed_protein_g":None,"visible_details":"Fish","recommendation_reason":"Grilled"}]}
        with patch("food.openai_restaurant.read_openai_photo",return_value=json.dumps(payload)) as reader:
            result=analyze_menu_photo_openai(b"x",mime_type="image/jpeg")
        self.assertIsNone(result["candidates"][0]["printed_protein_g"])
        self.assertIn("Never estimate",reader.call_args.args[2])

    def test_search_transport_bounded_and_no_key_in_payload(self):
        from food.openai_restaurant import search_restaurant_openai
        reply=Mock(status_code=200)
        reply.json.return_value={"status":"completed","output":[
            {"type":"web_search_call","status":"completed"},
            {"type":"message","role":"assistant","content":[{"type":"output_text","text":'{"items":[]}',"annotations":[]}]}]}
        with patch.dict("os.environ",{"HEALTH_OPENAI_PHOTO_API_KEY":"private-test-key"}),patch("food.openai_restaurant.requests.post",return_value=reply) as post:
            self.assertEqual(search_restaurant_openai("Cafe in Idaho"),{"items":[]})
        args,kwargs=post.call_args
        self.assertEqual(args[0],"https://api.openai.com/v1/responses")
        self.assertEqual(kwargs["json"]["max_tool_calls"],2)
        self.assertEqual(kwargs["json"]["include"],["web_search_call.action.sources"])
        self.assertFalse(kwargs["json"]["store"])
        self.assertFalse(kwargs["allow_redirects"])
        self.assertNotIn("private-test-key",str(kwargs["json"]))
        self.assertEqual(kwargs["json"]["input"],"Cafe in Idaho")
    def test_no_uncited_malicious_urls(self):
        from food.openai_restaurant import safe_url
        for bad in ("javascript:alert(1)", "data:text/html,x", "https://a:b@example.com", "https://example.com/\n"):
            self.assertIsNone(safe_url(bad))

    def test_missing_logs_do_not_assume_calorie_or_protein_budget(self):
        from private_web_restaurant import budget,rank,label_fit
        with patch("private_web_restaurant.ledger.list_food_entries",return_value=[]),patch(
            "private_web_restaurant.goals.get_latest_weight_goal_calculation",
            return_value={"calorie_target_low":1800,"calorie_target_high":1950}):
            context=budget(date(2026,12,24))
        self.assertIsNone(context["remaining"])
        self.assertIsNone(context["gap"])
        self.assertEqual(label_fit({"calories":400,"protein_g":30},context),"Calorie fit unknown")
        context.update(remaining=500,gap=30)
        items=[{"name":"Large dish","calories":800,"protein_g":70},{"name":"Small dish","calories":400,"protein_g":35}]
        self.assertEqual(rank(items,context)[0]["name"],"Small dish")

    def test_actual_item_citation_rescues_nonmatching_model_url(self):
        import json
        from food.openai_restaurant import parse_web_response
        rows=[{"item_name":"8 oz. Top Sirloin","details":"Grilled steak","nutrition_status":"not_published",
            "calories":300,"protein_g":40,"source_url":"https://wrong.example/steak"},
            {"item_name":"6 oz. Top Sirloin","details":"Smaller grilled steak","nutrition_status":"published",
            "calories":320,"protein_g":40,"source_url":"https://different.example/steak"},
            {"item_name":"Grilled Chicken Breast","details":"Grilled chicken","nutrition_status":"not_published",
            "calories":400,"protein_g":35,"source_url":"https://different.example/chicken"}]
        raw=json.dumps({"items":rows})
        annotations=[]
        for i,row in enumerate(rows):
            start=raw.index(json.dumps(row)[1:])
            annotations.append({"type":"url_citation","url":f"https://official.example/menu/{i}",
                "title":f"Official menu {i}","start_index":start,"end_index":start+len(json.dumps(row))-2})
        doc={"status":"completed","output":[{"type":"web_search_call","status":"completed"},
            {"type":"message","role":"assistant","content":[{"type":"output_text","text":raw,"annotations":annotations}]}]}
        result=parse_web_response(doc)["items"]
        self.assertEqual(len(result),3)
        self.assertEqual(result[1]["source_url"],"https://official.example/menu/1")
        self.assertEqual(result[1]["calories"],320)
        self.assertIsNone(result[0]["calories"])
        self.assertIsNone(result[2]["protein_g"])

    def test_exact_consulted_source_and_tracking_normalization(self):
        import json
        from food.openai_restaurant import parse_web_response
        base={"item_name":"Chicken","details":"Grilled","nutrition_status":"published","calories":350,"protein_g":30}
        raw=json.dumps({"items":[base|{"source_url":"https://www.example.com/menu/?utm_source=chatgpt.com"},
            base|{"source_url":"https://example.com/unsupported"}]})
        doc={"status":"completed","output":[{"type":"web_search_call","status":"completed","action":{"sources":[
            {"type":"url","url":"https://example.com/menu"}]}},
            {"type":"message","role":"assistant","content":[{"type":"output_text","text":raw,"annotations":[]}]}]}
        result=parse_web_response(doc)["items"]
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["source_url"],"https://example.com/menu")

    def test_no_unsafe_order_only_or_conflicting_citations(self):
        import json
        from food.openai_restaurant import parse_web_response
        base={"item_name":"Chicken","details":"Grilled","nutrition_status":"published","calories":350,"protein_g":30,
            "source_url":"https://other.example/menu"}
        raw=json.dumps({"items":[base]})
        # A citation without a URL match or per-item position cannot ground the item.
        doc={"status":"completed","output":[{"type":"web_search_call","status":"completed"},
            {"type":"message","role":"assistant","content":[{"type":"output_text","text":raw,
                "annotations":[{"type":"url_citation","url":"https://official.example/menu","title":"Menu"}]}]}]}
        self.assertEqual(parse_web_response(doc)["items"],[])

    def test_nutrition_fields_independent_and_explicit_calorie_recovery(self):
        import json
        from food.openai_restaurant import parse_web_response
        url="https://www.applebees.com/en/menu/seafood/blackened-cajun-salmon"
        rows=[
            {"item_name":"Blackened Cajun Salmon","details":"Grilled salmon with sides; the page explicitly lists 640 Cal.",
             "nutrition_status":"not_published","calories":None,"protein_g":None,"source_url":url},
            {"item_name":"Another entree","details":"Standard plate with sides",
             "nutrition":{"calories":620,"protein_g":None,"carbohydrates_g":45,"fat_g":25,"sodium_mg":1000,"fiber_g":None,"sugar_g":0},
             "source_url":url},
            {"item_name":"Unknown dish","details":"The sauce adds 100 Cal; the item may be 400–650 calories.",
             "nutrition_status":"not_published","source_url":url}]
        doc={"status":"completed","output":[{"type":"web_search_call","status":"completed"},
            {"type":"message","role":"assistant","content":[{"type":"output_text","text":json.dumps({"items":rows}),
              "annotations":[{"type":"url_citation","url":url,"title":"Official menu"}]}]}]}
        result=parse_web_response(doc)["items"]
        self.assertEqual(len(result),3)
        self.assertEqual(result[0]["calories"],640)
        self.assertIsNone(result[0]["protein_g"])
        self.assertEqual(result[1]["calories"],620)
        self.assertEqual(result[1]["carbohydrates_g"],45)
        self.assertEqual(result[1]["sodium_mg"],1000)
        self.assertEqual(result[1]["sugar_g"],0)
        self.assertIsNone(result[1]["protein_g"])
        self.assertIsNone(result[2]["calories"])

    def test_explicit_calorie_recovery_rejects_ambiguous_values(self):
        from food.openai_restaurant import explicit_published_calories
        for phrase in ("The menu explicitly lists 100 Cal per ounce.",
                       "The menu explicitly lists 400 Cal to 600 Cal.",
                       "The menu explicitly lists 100 Cal for the sauce.",
                       "The page explicitly lists 400 calories. The menu explicitly lists 600 calories.",
                       "This might be around 600 calories."):
            self.assertIsNone(explicit_published_calories(phrase),phrase)
        self.assertEqual(explicit_published_calories("The page explicitly lists 640 Cal."),640)
