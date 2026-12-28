from datetime import datetime, timezone, timedelta
import re
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import gspread
from werkzeug.security import generate_password_hash
import private_web
import private_web_runtime
with patch("logging.basicConfig"):
    import app

NOW = datetime(2026, 12, 28, 1, tzinfo=timezone.utc)
READING = {"lean_body_mass_lb":"143.456789", "lean_body_mass_measured_at":"2026-12-22T08:00:00-08:00",
           "body_fat_percent":"25.12345", "body_fat_measured_at":"2026-12-22T16:00:00Z"}

class Tab:
    def __init__(self): self.rows=[]; self.reads=0
    def get_all_values(self): self.reads+=1; return [list(r) for r in self.rows]
    def append_rows(self, rows, **kw): self.rows.extend([list(r) for r in rows])
    def update(self, *, range_name, values, **kw):
        assert range_name == "A1:D1"
        assert len(values) == 1
        if self.rows: self.rows[0] = list(values[0])
        else: self.rows.append(list(values[0]))
    def append_row(self,row,**kw): self.rows.append(list(row))

class Spreadsheet:
    def __init__(self): self.tabs={}
    def worksheet(self, name):
        if name not in self.tabs: raise gspread.WorksheetNotFound(name)
        return self.tabs[name]
    def add_worksheet(self, title, rows, cols):
        assert title not in self.tabs
        self.tabs[title]=Tab(); return self.tabs[title]

class BodyCompositionTests(TestCase):
    def setUp(self):
        from health_body_composition import BodyCompositionStore
        self.sheet=Spreadsheet(); self.open=Mock(return_value=self.sheet)
        self.store=BodyCompositionStore(self.open)

    def test_first_measurement_and_repeat_across_restart(self):
        from health_body_composition import BodyCompositionStore
        self.assertEqual(self.store.record(READING,NOW),2)
        first=self.store.summary(NOW)
        self.assertEqual(first['lean_body_mass_lb']['latest'],143.456789)
        self.assertEqual(first['body_fat_percent']['latest'],25.12345)
        self.assertEqual(first['lean_body_mass_lb']['measured_at'],'2026-12-22T16:00:00+00:00')
        calls=self.open.call_count
        self.assertEqual(self.store.record(READING,NOW),0)
        self.assertEqual(self.open.call_count,calls)
        self.assertEqual(BodyCompositionStore(self.open).record(READING,NOW),0)
        self.assertEqual(len(self.sheet.tabs['Body Composition'].rows),3)

    def test_missing_invalid_or_old_samples_never_create_sheet(self):
        for data in ({}, {'lean_body_mass_lb':'missing','lean_body_mass_measured_at':'missing'},
                     {'lean_body_mass_lb':True,'lean_body_mass_measured_at':READING['lean_body_mass_measured_at']},
                     dict(READING,lean_body_mass_lb='nan',body_fat_percent=101),
                     dict(READING,lean_body_mass_measured_at='2026-11-01T12:00:00Z',body_fat_measured_at='2027-01-01T12:00:00Z'),
                     dict(READING,lean_body_mass_measured_at='2026-12-22',body_fat_measured_at='2026-12-22T12:00:00')):
            self.assertEqual(self.store.record(data,NOW),0)
        self.open.assert_not_called()
        self.assertEqual(self.store.summary(NOW),{})
        self.assertEqual(self.sheet.tabs,{})

    def test_backdated_distinct_sample_and_missing_preserve_latest_and_trend(self):
        self.store.record(READING,NOW)
        newer=dict(READING,lean_body_mass_lb=145.5,lean_body_mass_measured_at='2026-12-27T08:00:00-08:00',body_fat_percent='missing')
        self.assertEqual(self.store.record(newer,NOW),1)
        self.assertEqual(self.store.record(dict(READING,lean_body_mass_lb='999'),NOW),0)
        s=self.store.summary(NOW)
        self.assertEqual(s['lean_body_mass_lb']['latest'],145.5)
        self.assertAlmostEqual(s['lean_body_mass_lb']['change'],145.5-143.456789)
        self.assertEqual(s['body_fat_percent']['latest'],25.12345)
        self.assertIsNone(s['body_fat_percent']['change'])

    def test_google_empty_sheet_placeholder_is_initialized(self):
        from health_body_composition import HEADERS
        tab=self.sheet.add_worksheet('Body Composition',500,4)
        tab.rows=[[]]  # Google returns one empty row for a blank sheet.
        self.assertEqual(self.store.summary(NOW),{})
        self.assertEqual(self.store.record(READING,NOW),2)
        self.assertEqual(tab.rows[0],HEADERS)
        self.assertEqual(len(tab.rows),3)
        self.assertEqual(self.store.record(READING,NOW),0)

    def test_nonblank_unexpected_header_never_overwritten(self):
        tab=self.sheet.add_worksheet('Body Composition',500,4)
        tab.rows=[['Existing content'],['Keep this too']]
        with self.assertRaises(ValueError): self.store.record(READING,NOW)
        self.assertEqual(tab.rows,[['Existing content'],['Keep this too']])

    def test_empty_row_with_nonempty_data_below_is_not_overwritten(self):
        tab=self.sheet.add_worksheet('Body Composition',500,4)
        tab.rows=[[],['existing']]
        with self.assertRaises(ValueError): self.store.record(READING,NOW)
        self.assertEqual(tab.rows,[[],['existing']])

    def test_independent_spreadsheets_and_no_write_on_read(self):
        from health_body_composition import BodyCompositionStore
        second_sheet=Spreadsheet(); second=BodyCompositionStore(lambda:second_sheet)
        self.store.record(READING,NOW)
        self.assertEqual(second.summary(NOW),{})
        self.assertEqual(second_sheet.tabs,{})
        second.record(dict(READING,lean_body_mass_lb=110),NOW)
        self.assertEqual(second.summary(NOW)['lean_body_mass_lb']['latest'],110)
        self.assertEqual(self.store.summary(NOW)['lean_body_mass_lb']['latest'],143.456789)

class SecurePrimaryTests(TestCase):
    def setUp(self):
        self.bot=SimpleNamespace(TELEGRAM_UPDATE_LOCK=RLock(),HEALTH_ROW_LOCK=RLock(),
            get_recent_rows_read_only=Mock(return_value=[]),row_to_metrics=Mock(),format_last_apple_health_sync=lambda:None,
            sync_food_ledger_totals_to_sheet=Mock(),webhook=Mock(return_value=({'status':'ok'},200)))
        self.env={'HEALTH_PRIVATE_WEB_ENABLED':'1','HEALTH_PRIVATE_WEB_HOST':'primary.example.com',
                  'HEALTH_PRIVATE_WEB_SECRET':'a'*64,'HEALTH_PRIVATE_WEB_PASSWORD_HASH':generate_password_hash('test-only'),
                  'HEALTH_SYNC_TOKEN':'x'*64}
        self.base='https://primary.example.com'
        self.headers={'Authorization':'Bearer '+'x'*64}

    def test_primary_opt_in_route_requires_correct_bearer_host_and_tls(self):
        c=private_web_runtime.make_live_app(self.bot,self.env).test_client()
        for headers,base in (({},self.base),({'Authorization':'Bearer wrong'},self.base),
                             (self.headers,'http://primary.example.com'),(self.headers,'https://wrong.example.com')):
            self.assertIn(c.post('/webhook',base_url=base,headers=headers,json=READING).status_code,(400,401))
        self.assertEqual(c.post('/webhook',base_url=self.base,headers=self.headers,json=[]).status_code,400)
        self.assertEqual(c.post('/webhook',base_url=self.base,headers=self.headers,data='x'*17000,content_type='application/json').status_code,413)
        self.bot.webhook.assert_not_called()
        self.assertEqual(c.post('/webhook',base_url=self.base,headers=self.headers,json=READING).status_code,200)
        self.bot.webhook.assert_called_once()
        self.assertEqual(c.get('/health',base_url=self.base,headers=self.headers).status_code,302)

    def test_unconfigured_primary_does_not_enable_private_api(self):
        self.env.pop('HEALTH_SYNC_TOKEN')
        c=private_web_runtime.make_live_app(self.bot,self.env).test_client()
        self.assertEqual(c.post('/webhook',base_url=self.base,headers=self.headers,json=READING).status_code,404)

    def test_direct_legacy_webhook_rejects_body_composition_and_optional_disable(self):
        with patch.object(app,'get_current_sheet') as get_sheet,patch.dict('os.environ',{'HEALTH_LEGACY_WEBHOOK_DISABLED':'0'}):
            c=app.app.test_client()
            self.assertEqual(c.post('/webhook',json=READING).status_code,401)
            get_sheet.assert_not_called()
        with patch.object(app,'get_current_sheet') as get_sheet,patch.dict('os.environ',{'HEALTH_LEGACY_WEBHOOK_DISABLED':'1'}):
            self.assertEqual(app.app.test_client().post('/webhook',json={'steps':10}).status_code,401)
            get_sheet.assert_not_called()

    def test_secure_primary_real_handler_records_sample(self):
        from health_body_composition import BodyCompositionStore
        spreadsheet=Spreadsheet(); store=BodyCompositionStore(lambda:spreadsheet)
        sheet=Mock(); sheet.get_all_values.return_value=[app.HEADERS]
        now=datetime.now(timezone.utc)
        payload={'steps':2000,'lean_body_mass_lb':'140.5','lean_body_mass_measured_at':(now-timedelta(days=1)).isoformat()}
        with patch.object(app,'BODY_COMPOSITION_STORE',store),patch.object(app,'get_current_sheet',return_value=sheet),patch.object(app,'save_last_apple_health_sync'):
            c=private_web_runtime.make_live_app(app,self.env).test_client()
            response=c.post('/webhook',base_url=self.base,headers=self.headers,json=payload)
            self.assertEqual(response.status_code,200,response.data)
            self.assertEqual(store.summary(now)['lean_body_mass_lb']['latest'],140.5)
            self.assertEqual(sheet.append_row.call_args.args[0][1],2000)

    def test_scale_only_does_not_create_daily_row_even_with_unknown_key(self):
        from health_body_composition import BodyCompositionStore
        store=BodyCompositionStore(lambda:Spreadsheet())
        now=datetime.now(timezone.utc)
        with patch.object(app,'BODY_COMPOSITION_STORE',store),patch.object(app,'get_current_sheet') as get_sheet,patch.object(app,'save_last_apple_health_sync'):
            c=private_web_runtime.make_live_app(app,self.env).test_client()
            payload={'lean_body_mass_lb':'140.5','lean_body_mass_measured_at':now.isoformat(),'extra':'ignore'}
            self.assertEqual(c.post('/webhook',base_url=self.base,headers=self.headers,json=payload).status_code,200)
            get_sheet.assert_not_called()

    def test_body_storage_failure_does_not_prevent_daily_metrics(self):
        store=Mock(); store.record.side_effect=RuntimeError('private error')
        sheet=Mock(); sheet.get_all_values.return_value=[app.HEADERS]
        with patch.object(app,'BODY_COMPOSITION_STORE',store),patch.object(app,'get_current_sheet',return_value=sheet),patch.object(app,'save_last_apple_health_sync'):
            c=private_web_runtime.make_live_app(app,self.env).test_client()
            response=c.post('/webhook',base_url=self.base,headers=self.headers,json=dict(READING,steps=2010))
            self.assertEqual(response.status_code,503)
            self.assertNotIn(b'private error',response.data)
            self.assertEqual(sheet.append_row.call_args.args[0][1],2010)

    def test_legacy_disable_keeps_authenticated_endpoint(self):
        sheet=Mock(); sheet.get_all_values.return_value=[app.HEADERS]
        with patch.dict('os.environ',{'HEALTH_LEGACY_WEBHOOK_DISABLED':'1'}),patch.object(app,'get_current_sheet',return_value=sheet),patch.object(app,'save_last_apple_health_sync'):
            self.assertEqual(app.app.test_client().post('/webhook',json={'steps':10}).status_code,401)
            c=private_web_runtime.make_live_app(app,self.env).test_client()
            self.assertEqual(c.post('/webhook',base_url=self.base,headers=self.headers,json={'steps':10}).status_code,200)
            self.assertEqual(sheet.append_row.call_args.args[0][1],10)

class BodyCompositionWebTests(TestCase):
    def test_health_page_is_private_and_shows_real_date_and_trend(self):
        summary={'lean_body_mass_lb':{'latest':145.5,'measured_at':'2026-12-22T16:00:00+00:00','date_label':'Dec 22, 2026','change':2.0,'count':2},
                 'body_fat_percent':{'latest':25.0,'measured_at':'2026-12-22T16:00:00+00:00','date_label':'Dec 22, 2026','change':None,'count':1}}
        reader=Mock(return_value=summary)
        web=private_web.create_app(secret='a'*64,password_hash=generate_password_hash('test-only'),metrics=lambda day:{},secure=False,
               record_health=Mock(),body_composition_reader=reader)
        c=web.test_client(); self.assertEqual(c.get('/health').status_code,302);reader.assert_not_called()
        login=c.get('/login'); csrf=re.search(rb'name="csrf" value="([^"]+)"',login.data)[1].decode()
        c.post('/login',data={'csrf':csrf,'password':'test-only'})
        page=c.get('/health'); self.assertEqual(page.status_code,200)
        for value in (b'Lean body mass',b'145.5',b'Body fat',b'25.0',b'Dec 22, 2026',b'+2.0'):
            self.assertIn(value,page.data)
        reader.side_effect=RuntimeError('secret')
        page=c.get('/health');self.assertEqual(page.status_code,200);self.assertIn(b'Body composition unavailable',page.data);self.assertNotIn(b'secret',page.data)
