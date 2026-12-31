from unittest.mock import patch
from food import library, ledger, recipes, finder
import test_private_web_recipes as base
from unittest import TestCase
DAY=base.DAY

# Reuse the existing real Flask/SQLite harness but do not inherit its tests.
class RecipePickerTests(TestCase):
    food=base.WebRecipeTests.food
    token=base.WebRecipeTests.token
    login=base.WebRecipeTests.login
    def setUp(self):
        base.WebRecipeTests.setUp(self)
        self.login()
        self.page=self.client.get('/recipes/new')
        self.csrf=self.token(self.page,'csrf')

    def post(self,path,**data):
        return self.client.post('/recipes/ingredients/'+path,data={'csrf':self.csrf,**data})

    def test_picker_rendered(self):
        self.assertIn(b'id="recipe-food-search"',self.page.data)
        self.assertIn(b'id="barcode-start"',self.page.data)
        self.assertIn(b'name="ui_action"',self.page.data)

    def test_saved_barcode_no_provider_no_log(self):
        library.save_barcode_mapping(barcode='036000291452',food_id=self.apple)
        with patch('food.online_lookup.candidates') as provider:
            result=self.post('lookup',query='036000291452',barcode_format='gtin')
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json['saved']['food_id'],self.apple)
            provider.assert_not_called()
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])

    def test_online_review_save_only_library_and_existing_draft_still_valid(self):
        cand={'provider':'usda','id':123,'name':'Test pear','brand':'','kind':'Foundation'}
        food={'canonical_name':'Test pear','brand':None,'serving_description':'100 g','serving_amount':100,'serving_unit':'g',
              'verification_status':'verified','verification_source':'fdc.nal.usda.gov','source_item_id':'fdc-123',
              'source_url':'https://fdc.nal.usda.gov/food-details/123','calories':60,'protein_g':1,'carbohydrates_g':12,'fat_g':0,'fiber_g':2,'sugar_g':8,'sodium_mg':1}
        with patch('food.online_lookup.candidates',return_value=([cand],False)), patch('food.online_lookup.detail',return_value=food):
            result=self.post('lookup',query='036000291452',barcode_format='gtin')
            self.assertEqual(result.status_code,200)
            card=result.json['candidates'][0]
            review=self.post('select',candidate=card['candidate'],barcode=card['barcode'],action=card['action'])
            self.assertEqual(review.status_code,200)
            self.assertEqual(len(finder.list_food_locations()),2)
            state=review.json
            args=dict(food=state['food_json'],barcode=state['barcode'],action=state['action'],confirmed='yes')
            saved=self.post('save',**args)
            self.assertEqual(saved.status_code,200)
            self.assertEqual(self.post('save',**args).status_code,409)
            selected=saved.json['saved']
            self.assertEqual(library.get_barcode_food('036000291452')['food_id'],selected['food_id'])
            self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
            self.assertEqual(recipes.list_saved_recipes(),[])
            self.assertEqual(self.synced,[])
            data={'csrf':self.csrf,'action':self.token(self.page,'ui_action'),'editor_mode':'versioned',
                  'name':'Pear plate','meal_type':'lunch','yield_servings':'2','summary':'draft preserved','steps':'Mix and serve',
                  'ingredient_id':[str(self.apple),str(selected['food_id'])],
                  'ingredient_version':[str(library.get_active_nutrition(self.apple)['nutrition_version_id']),str(selected['nutrition_version_id'])],
                  'amount':['100 g','100 g']}
            final=self.client.post('/recipes/new',data=data)
            self.assertEqual(final.status_code,200)
            self.assertIn(b'80 kcal',final.data)
            self.assertIn(b'draft preserved',final.data)

    def test_stale_selected_version_rejected(self):
        original=library.get_active_nutrition(self.apple)['nutrition_version_id']
        library.add_user_nutrition_version(food_id=self.apple,verification_status='verified',verification_source='user_package_label',
            calories=150,protein_g=2,carbohydrates_g=5,fat_g=2,fiber_g=0,sugar_g=0,sodium_mg=10)
        data={'csrf':self.csrf,'action':self.token(self.page,'ui_action'),'editor_mode':'versioned',
            'name':'Changed','meal_type':'lunch','yield_servings':'1','steps':'Mix',
            'ingredient_id':[str(self.apple)],'ingredient_version':[str(original)],'amount':['100 g']}
        self.assertEqual(self.client.post('/recipes/new',data=data).status_code,409)

    def test_bad_barcode_does_not_search(self):
        with patch('food.online_lookup.candidates') as provider:
            self.assertEqual(self.post('lookup',query='036000291453',barcode_format='gtin').status_code,400)
            provider.assert_not_called()

    def test_missing_online_nutrition_cannot_be_added(self):
        cand={'provider':'usda','id':1,'name':'Incomplete','brand':'','kind':'Foundation'}
        with patch('food.online_lookup.candidates',return_value=([cand],False)), patch('food.online_lookup.detail',return_value={'calories':10}):
            result=self.post('lookup',query='Incomplete').json['candidates'][0]
            review=self.post('select',candidate=result['candidate'],barcode=result['barcode'],action=result['action'])
            self.assertEqual(review.status_code,409)
        self.assertEqual(len(finder.list_food_locations()),2)

    def test_incomplete_online_package_can_be_completed_without_leaving_recipe(self):
        cand={'provider':'off','id':'036000291452','name':'Partial cereal','brand':'Example','kind':'Community product'}
        food={'canonical_name':'Partial cereal','brand':'Example','serving_description':'30 g','serving_amount':30,'serving_unit':'g',
              'verification_status':'unverified','verification_source':'Open Food Facts community database','source_item_id':'036000291452',
              'source_url':'https://world.openfoodfacts.org/product/036000291452','calories':110,'protein_g':3,'carbohydrates_g':20,'fat_g':1,'fiber_g':None,'sugar_g':None,'sodium_mg':10}
        with patch('food.online_lookup.candidates',return_value=([cand],False)), patch('food.online_lookup.detail',return_value=food):
            result=self.post('lookup',query='036000291452',barcode_format='gtin').json['candidates'][0]
            review=self.post('select',candidate=result['candidate'],barcode=result['barcode'],action=result['action'])
            self.assertEqual(review.status_code,200)
            self.assertTrue(review.json['needs_label'])
            self.assertIsNone(review.json['food']['fiber_g'])
            self.assertEqual(review.json['food']['calories'],110)
            self.assertEqual(len(finder.list_food_locations()),2)
            args=dict(food=review.json['food_json'],barcode=review.json['barcode'],action=review.json['action'],confirmed='yes',
                      label_serving='30 g',label_calories='110',label_protein_g='3',label_carbohydrates_g='20',
                      label_fat_g='1',label_fiber_g='2',label_sugar_g='0',label_sodium_mg='10')
            self.assertEqual(self.post('save',**args).status_code,400)
            args['label_checked']='yes'
            self.assertEqual(self.post('save',**{**args, 'label_fiber_g':''}).status_code,400)
            self.assertEqual(self.post('save',**{**args, 'label_sugar_g':'NaN'}).status_code,400)
            self.assertEqual(self.post('save',**{**args, 'label_fat_g':'-1'}).status_code,400)
            self.assertEqual(self.post('save',**{**args, 'label_serving':'0 g'}).status_code,400)
            self.assertEqual(len(finder.list_food_locations()),2)
            saved=self.post('save',**args)
            self.assertEqual(saved.status_code,200)
            self.assertEqual(self.post('save',**args).status_code,409)
            selected=saved.json['saved']
            nutrients=library.get_active_nutrition(selected['food_id'])
            self.assertEqual(nutrients['verification_source'],'user_package_label')
            self.assertEqual(nutrients['sugar_g'],0)
            self.assertEqual(library.get_barcode_food('036000291452')['food_id'],selected['food_id'])
            self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
            self.assertEqual(recipes.list_saved_recipes(),[])
            self.assertEqual(self.synced,[])
            data={'csrf':self.csrf,'action':self.token(self.page,'ui_action'),'editor_mode':'versioned',
                  'name':'Cereal plate','meal_type':'lunch','yield_servings':'1','summary':'draft preserved','steps':'Mix and serve',
                  'ingredient_id':[str(self.apple),str(selected['food_id'])],
                  'ingredient_version':[str(library.get_active_nutrition(self.apple)['nutrition_version_id']),str(selected['nutrition_version_id'])],
                  'amount':['100 g','30 g']}
            final=self.client.post('/recipes/new',data=data)
            self.assertEqual(final.status_code,200)
            self.assertIn(b'draft preserved',final.data)

    def test_real_barcode_provider_missing_calories_in_recipe_only(self):
        product={"code":"036000291452","product":{"product_name":"Partial cereal","brands":"Example",
                "serving_size":"30 g","nutriments":{"proteins_serving":3,"sugars_serving":0}}}
        with patch.dict("os.environ", {"USDA_FDC_API_KEY":""}), patch("food.barcode_provider.requests.get") as provider:
            provider.return_value.json.return_value=product
            result=self.post('lookup',query='036000291452',barcode_format='gtin')
            self.assertEqual(result.status_code,200)
            candidate=result.json['candidates'][0]
            review=self.post('select',candidate=candidate['candidate'],barcode=candidate['barcode'],action=candidate['action'])
            self.assertEqual(review.status_code,200)
            self.assertTrue(review.json['needs_label'])
            self.assertIsNone(review.json['food']['calories'])
            self.assertEqual(review.json['food']['protein_g'],3)
            self.assertEqual(review.json['food']['sugar_g'],0)
            self.assertEqual(len(finder.list_food_locations()),2)
            from food import online_lookup
            self.assertEqual(online_lookup.candidates('036000291452'),([],False))

    def test_lookup_requires_login_and_csrf(self):
        self.assertEqual(self.app.test_client().post('/recipes/ingredients/lookup',data={'query':'pear'}).status_code,302)
        with patch('food.online_lookup.candidates') as provider:
            self.assertEqual(self.client.post('/recipes/ingredients/lookup',data={'csrf':'wrong','query':'pear'}).status_code,400)
            provider.assert_not_called()

    def test_tampered_candidate_and_save_payload_rejected(self):
        cand={'provider':'usda','id':9,'name':'Pear','brand':'','kind':'Foundation'}
        with patch('food.online_lookup.candidates',return_value=([cand],False)), patch('food.online_lookup.detail') as detail:
            result=self.post('lookup',query='Pear').json['candidates'][0]
            self.assertEqual(self.post('select',candidate=result['candidate'].replace('"id":9','"id":8'),
                barcode=result['barcode'],action=result['action']).status_code,409)
            detail.assert_not_called()
        self.assertEqual(self.post('save',food='{"calories":5}',action='forged',confirmed='yes').status_code,409)
        self.assertEqual(len(finder.list_food_locations()),2)

    def test_community_requires_label_check_and_no_diary_write(self):
        cand={'provider':'off','id':'036000291452','name':'Test cereal','brand':'Example','kind':'Community product'}
        food={'canonical_name':'Test cereal','brand':'Example','serving_description':'30 g','serving_amount':30,'serving_unit':'g',
              'verification_status':'unverified','verification_source':'Open Food Facts community database','source_item_id':'036000291452',
              'source_url':'https://world.openfoodfacts.org/product/036000291452','calories':110,'protein_g':3,'carbohydrates_g':20,'fat_g':1,'fiber_g':2,'sugar_g':4,'sodium_mg':10}
        with patch('food.online_lookup.candidates',return_value=([cand],False)), patch('food.online_lookup.detail',return_value=food):
            r=self.post('lookup',query='036000291452',barcode_format='gtin').json['candidates'][0]
            review=self.post('select',candidate=r['candidate'],barcode=r['barcode'],action=r['action']).json
            args=dict(food=review['food_json'],barcode=review['barcode'],action=review['action'],confirmed='yes')
            self.assertEqual(self.post('save',**args).status_code,400)
            self.assertEqual(len(finder.list_food_locations()),2)
            # Renew explicit provider selection after label confirmation.
            from unittest.mock import patch as clock_patch
            with clock_patch('private_web_recipe_picker.monotonic',return_value=999999999.):
                r=self.post('lookup',query='036000291452',barcode_format='gtin').json['candidates'][0]
            review=self.post('select',candidate=r['candidate'],barcode=r['barcode'],action=r['action']).json
            result=self.post('save',food=review['food_json'],barcode=review['barcode'],action=review['action'],confirmed='yes',label_checked='yes')
            self.assertEqual(result.status_code,200)
        fid=result.json['saved']['food_id']
        self.assertEqual(library.get_active_nutrition(fid)['verification_source'],'user_package_label')
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(self.synced,[])

    def test_safe_barcode_mapping_cannot_replace_another_food(self):
        library.save_barcode_mapping(barcode='036000291452',food_id=self.apple)
        with self.assertRaises(ValueError):
            library.save_barcode_mapping(barcode='036000291452',food_id=self.cheese,replace=False)
        self.assertEqual(library.get_barcode_food('036000291452')['food_id'],self.apple)
