"""Explicit owner-only favorite selection for new foods saved in Recipe Builder."""
from unittest import TestCase
from unittest.mock import patch
from food import ledger, finder, recipes
import test_private_web_recipe_picker as picker

DAY = picker.DAY


class RecipePickerFavoritesTests(TestCase):
    food = picker.RecipePickerTests.food
    token = picker.RecipePickerTests.token
    login = picker.RecipePickerTests.login
    post = picker.RecipePickerTests.post

    def setUp(self):
        picker.RecipePickerTests.setUp(self)

    def test_new_ingredient_adds_only_selected_favorite_menus(self):
        candidate = {"provider":"usda","id":123,"name":"Test pear","brand":"","kind":"Foundation"}
        details = {"canonical_name":"Test pear","brand":None,"serving_description":"100 g",
                   "serving_amount":100,"serving_unit":"g","verification_status":"verified",
                   "verification_source":"fdc.nal.usda.gov","source_item_id":"fdc-123",
                   "source_url":"https://fdc.nal.usda.gov/food-details/123","calories":60,
                   "protein_g":1,"carbohydrates_g":12,"fat_g":0,"fiber_g":2,"sugar_g":8,"sodium_mg":1}
        with patch("food.online_lookup.candidates",return_value=([candidate],False)), patch("food.online_lookup.detail",return_value=details):
            lookup=self.post("lookup",query="Pear").json["candidates"][0]
            review=self.post("select",candidate=lookup["candidate"],barcode=lookup["barcode"],action=lookup["action"]).json
        args={"food":review["food_json"],"barcode":review["barcode"],"action":review["action"],"confirmed":"yes"}
        self.assertEqual(self.post("save",**args,favorite_meals=["breakfast","bogus"]).status_code,400)
        self.assertEqual(len(finder.list_food_locations()),2)
        self.assertFalse(ledger.list_food_favorites())
        save=self.post("save",**args,favorite_meals=["breakfast","afternoon snack","breakfast"])
        self.assertEqual(save.status_code,200,save.data)
        fid=save.json["saved"]["food_id"]
        self.assertEqual({(f["food_id"],f["meal_category"],f["quantity"]) for f in ledger.list_food_favorites()},
                         {(fid,"breakfast",1.0),(fid,"afternoon snack",1.0)})
        self.assertEqual(self.post("save",**args,favorite_meals=["lunch"]).status_code,409)
        self.assertEqual(len(ledger.list_food_favorites()),2)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(recipes.list_saved_recipes(),[])
        self.assertEqual(self.synced,[])
