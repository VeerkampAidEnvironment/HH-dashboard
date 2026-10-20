import io
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing

from openpyxl import Workbook, load_workbook
from db import get_setting, set_setting
from fh_monitoring import aggregate, build_monitoring, import_monthly, status_for


def workbook(columns, rows):
    book = Workbook()
    sheet = book.active
    sheet.title = 'Sheet1'
    for index, header in enumerate(columns, 77):
        sheet.cell(2, index, header)
    for number, values in enumerate(rows, 4):
        for index, value in {2:'VHT One', 5:'VHT', 6:'Group One', 7:'Village One', 8:'Parish One', 9:'Sub One', 10:'District One', **values}.items():
            sheet.cell(number,index,value)
    return book


class MonthlyTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.execute('CREATE TABLE settings (key TEXT PRIMARY KEY,value TEXT NOT NULL)')

    def tearDown(self):
        self.db.close()

    def test_reupload_and_correct_counts(self):
        book=workbook(['2026-08 | households_visited'],[{77:10}])
        self.assertEqual(import_monthly(self.db,book.active),1)
        self.assertEqual(import_monthly(self.db,book.active),0)
        book.active.cell(4,77,0)
        self.assertEqual(import_monthly(self.db,book.active),1)
        self.assertEqual(build_monitoring(self.db,{})['totals']['households_visited']['value'],0)

    def test_duplicate_and_invalid_counts_rejected_atomically(self):
        for rows in ([{77:10},{77:10}], [{77:-1}], [{77:1.5}], [{77:'=1+2'}]):
            with self.assertRaises(ValueError):
                import_monthly(self.db,workbook(['2026-08 | households_visited'],rows).active)
            self.assertEqual(self.db.execute('SELECT count(*) FROM settings').fetchone()[0],0)

    def test_nutrition_missing_normal_not_total(self):
        import_monthly(self.db,workbook(['2026-08 | sam_male','2026-08 | sam_female','2026-08 | mam_male','2026-08 | mam_female'],[{77:2,78:3,79:4,80:5}]).active)
        data=build_monitoring(self.db,{})
        self.assertEqual(data['totals']['sam']['value'],5)
        self.assertIsNone(data['totals']['children_screened']['value'])
        self.assertIn('Screening total is incomplete',data['warnings'][-1])

    def test_cumulative_snapshots_and_calendar_gaps(self):
        import_monthly(self.db,workbook(['2026-06 | households_visited','2026-08 | households_visited','2026-06 | kitchen_gardens','2026-08 | kitchen_gardens'],[{77:10,78:20,79:6,80:8}]).active)
        data=build_monitoring(self.db,{'period_mode':'cumulative'})
        self.assertEqual(data['totals']['households_visited']['value'],30)
        self.assertEqual(data['totals']['kitchen_gardens']['value'],8)
        self.assertEqual(data['previous_month'],'2026-07')
        self.assertIsNone(data['comparisons'][0]['previous'])
        self.assertEqual([r['month'] for r in data['trend']],['2026-06','2026-07','2026-08'])
        self.assertIsNone(data['trend'][1]['value'])

    def test_incomplete_comparison_and_snapshot_no_carry_forward(self):
        import_monthly(self.db,workbook(['2026-07 | households_visited','2026-08 | households_visited','2026-07 | kitchen_gardens','2026-08 | homes_visited'],[{77:10,78:20,79:6,80:7},{2:'VHT Two',6:'Group Two',7:'Village Two',77:5,80:4}]).active)
        data=build_monitoring(self.db,{'period_mode':'cumulative'})
        self.assertIsNone(data['totals']['kitchen_gardens']['value'])
        self.assertEqual(data['totals']['kitchen_gardens']['missing'],2)
        self.assertIsNone(data['comparisons'][0]['change'])
        self.assertTrue(data['comparisons'][0]['partial'])

    def test_classifications_reconcile_and_csv_is_safe(self):
        from fh_monitoring import export_csv
        with self.assertRaisesRegex(ValueError,'exceed'):
            import_monthly(self.db,workbook(['2026-08 | children_screened','2026-08 | sam_male'],[{77:2,78:3}]).active)
        import_monthly(self.db,workbook(['2026-08 | households_visited'],[{2:'=unsafe',77:10}]).active)
        self.assertIn("'=unsafe",export_csv(build_monitoring(self.db,{})))

    def test_filters_rankings_rules_targets(self):
        import_monthly(self.db,workbook(['2026-08 | households_visited'],[{77:10},{2:'VHT Two',7:'Village Two',77:30}]).active)
        rule=dict(direction='higher',critical=15,good=20,excellent=30)
        set_setting(self.db,'fh_rules',{'households_visited':rule})
        data=build_monitoring(self.db,{})
        self.assertEqual([r['status'] for r in data['rankings']['vht']['rows']],['Exceeding expectations','Critical'])
        self.assertEqual(build_monitoring(self.db,{'fh_village':'Village One'})['totals']['households_visited']['value'],10)
        self.assertEqual(status_for(5,dict(direction='lower',critical=20,good=10,excellent=5)),'Exceeding expectations')


class MonthlyRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.path=Path(cls.tmp.name)/'test.db'
        shutil.copyfile(Path(__file__).resolve().parents[1]/'instance/arfsa.db',cls.path)
        cls.old=os.environ.get('ARFSA_DATABASE')
        os.environ['ARFSA_DATABASE']=str(cls.path)
        from app import create_app
        cls.app=create_app({'TESTING':True,'SECRET_KEY':'fh-tests'})

    @classmethod
    def tearDownClass(cls):
        if cls.old is None: os.environ.pop('ARFSA_DATABASE',None)
        else: os.environ['ARFSA_DATABASE']=cls.old
        cls.tmp.cleanup()

    def setUp(self):
        self.client=self.app.test_client()
        with closing(sqlite3.connect(self.path)) as db:
            user=db.execute("SELECT id FROM users WHERE is_active=1 LIMIT 1").fetchone()[0]
        with self.client.session_transaction() as s:
            s.update(authenticated=True,user_id=user,csrf_token='test-csrf')

    def test_page_report_export_and_settings(self):
        self.assertEqual(self.client.get('/dashboard?dataset=care').status_code,200)
        self.assertEqual(self.client.get('/fh/report').status_code,200)
        self.assertEqual(self.client.get('/fh/export.csv').status_code,200)
        self.assertEqual(self.client.post('/fh/settings',data={}).status_code,400)
        payload=dict(csrf_token='test-csrf',action='threshold',metric='households_visited',direction='higher',critical='10',good='20',excellent='30')
        self.assertEqual(self.client.post('/fh/settings',data=payload).status_code,302)
        response=self.client.get('/dashboard?dataset=care')
        self.assertIn(b'Performance thresholds',response.data)
        self.assertIn(b'households_visited',response.data)

    def test_fh_account_access_and_other_data_is_blocked(self):
        with closing(sqlite3.connect(self.path)) as db:
            row=db.execute("SELECT id FROM users WHERE access_scope='fh_dashboard' AND is_active=1 LIMIT 1").fetchone()
        if not row: self.skipTest('No FH account in source fixture')
        with self.client.session_transaction() as s: s['user_id']=row[0]
        for route in ('/dashboard?dataset=care','/fh/report','/fh/export.csv'):
            self.assertEqual(self.client.get(route).status_code,200)
        self.assertEqual(self.client.get('/bulk-upload').status_code,403)

    def test_existing_workbook_bulk_upload_and_target_roundtrip(self):
        source=load_workbook(Path(__file__).resolve().parents[1]/'data/Care groups monitoring DB.xlsx',read_only=True,data_only=True)
        book=Workbook();sheet=book.active;sheet.title='Sheet1'
        for row in source['Sheet1'].iter_rows(min_row=1,max_row=4,values_only=True): sheet.append(row)
        source.close()
        sheet.cell(2,77,'2026-08 | households_visited');sheet.cell(4,77,21)
        for expected in (b'1 FH monthly reports', b'No new beneficiaries'):
            stream=io.BytesIO();book.save(stream);stream.seek(0)
            response=self.client.post('/bulk-upload',data={'csrf_token':'test-csrf','dataset':'care','workbook':(stream,'Care groups monitoring DB.xlsx')})
            self.assertEqual(response.status_code,200)
            self.assertIn(expected,response.data)
        scope=dict.fromkeys(('district','subcounty','parish','village','health_facility','vht','group'),'')
        scope['vht']=sheet.cell(4,2).value
        payload=dict(csrf_token='test-csrf',action='target',metric='households_visited',month='2026-08',target=42,**{'scope_'+k:v for k,v in scope.items()})
        self.assertEqual(self.client.post('/fh/settings',data=payload).status_code,302)
        with self.app.app_context():
            from db import get_db
            data=build_monitoring(get_db(),{'month':'2026-08','fh_vht':scope['vht']})
            self.assertEqual(data['targets'][0]['percent'],50)
            self.assertEqual(data['targets'][0]['status'],'Critical')
        threshold=dict(csrf_token='test-csrf',action='threshold',basis='target',metric='households_visited',direction='higher',critical=10,good=40,excellent=90)
        self.client.post('/fh/settings',data=threshold)
        with self.app.app_context():
            from db import get_db
            self.assertEqual(build_monitoring(get_db(),{'month':'2026-08','fh_vht':scope['vht']})['targets'][0]['status'],'On track')
        payload['action']='delete_target'
        self.assertEqual(self.client.post('/fh/settings',data=payload).status_code,302)
        # Workbook errors roll back the entire upload.
        sheet.cell(4,77,-1)
        stream=io.BytesIO();book.save(stream);stream.seek(0)
        self.client.post('/bulk-upload',data={'csrf_token':'test-csrf','dataset':'care','workbook':(stream,'Care groups monitoring DB.xlsx')})
        with self.app.app_context():
            from db import get_db
            self.assertEqual(build_monitoring(get_db(),{'month':'2026-08','fh_vht':scope['vht']})['totals']['households_visited']['value'],21)


if __name__=='__main__': unittest.main()
