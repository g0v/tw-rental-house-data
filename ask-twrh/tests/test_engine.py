import os
import tempfile
import unittest

from dataquery.engine import Engine, QueryError
from tests import fixtures


class EngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = os.path.join(cls.tmp.name, 'w2')
        os.makedirs(cls.root)
        codes = fixtures.build(cls.root)
        cls.outside = os.path.join(cls.tmp.name, 'secret.csv')
        with open(cls.outside, 'w') as f:
            f.write('k,v\ntoken,hunter2\n')
        cls.engine = Engine(cls.root, codes, timeout=2).open()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def rows(self, sql, **kw):
        return self.engine.run(sql, **kw)['rows']

    # ---- 資料表 ----

    def test_freshness_marks_newest_snapshot_final_when_latest_caught_up(self):
        fresh = self.engine.describe()['freshness']
        self.assertEqual(fresh['snapshot'], {
            'newest_date': '2026-12-31', 'complete_through': '2026-12-31', 'provisional_date': None})
        self.assertEqual(fresh['houses'], {'through': '2026-12-31'})
        self.assertEqual(fresh['fb_posts'], {'newest_pack': '2026-12-31'})
        self.assertEqual(fresh['fb_extract'], {'newest_pack': '2026-12-31'})

    def test_freshness_marks_provisional_day(self):
        # 當天的暫定快照出現了、總表還停在前一天：不用重開引擎也要看得到
        path = os.path.join(self.root, 'snapshot/591/2027-01-01.parquet')
        with open(os.path.join(self.root, 'snapshot/591/2026-12-31.parquet'), 'rb') as src:
            data = src.read()
        with open(path, 'wb') as dst:
            dst.write(data)
        try:
            fresh = self.engine.freshness()
            self.assertEqual(fresh['snapshot'], {
                'newest_date': '2027-01-01', 'complete_through': '2026-12-31',
                'provisional_date': '2027-01-01'})
        finally:
            os.remove(path)

    def test_only_catalog_tables_can_be_read(self):
        raw = f"{self.root}/snapshot/591/2026-12-31.parquet"
        for sql in (
                f"select * from read_parquet('{raw}')",
                f"select * from '{raw}'",
                f"select * from parquet_scan('{raw}')",
                f"select * from glob('{self.root}/**')",
                f"select * from read_text('{raw}')",
                "select * from query('select 1')",
                "select * from duckdb_views()",
                "select * from _excluded",
                "select * from main.snapshot",
                "select * from information_schema.tables",
                f"with a as (select * from read_csv('{self.root}/ask-twrh/exclusions.csv')) select * from a",
                f"select (select count(*) from read_parquet('{raw}'))",
                f"explain select * from read_parquet('{raw}')",
                f"explain analyze select * from '{raw}'"):
            with self.assertRaises(QueryError, msg=sql):
                self.engine.run(sql)

    def test_ordinary_queries_still_work(self):
        for sql in (
                "with a as (select vendor_house_id from snapshot) select count(*) from a",
                "select u from (select unnest([1, 2, 3]) as u)",
                "select * from range(3)",
                "select count(*) from snapshot s join code_city c on true",
                "select * from unnest([1, 2]) t(x)",
                "explain select count(*) from houses"):
            self.engine.run(sql)

    def test_tables_listed(self):
        names = {t['name'] for t in self.engine.describe()['tables']}
        self.assertLessEqual({'snapshot', 'snapshot_full', 'houses', 'deal_events', 'fb_extract',
                              'code_city'}, names)

    def test_snapshot_has_date_and_no_vendor_extra(self):
        cols = [c['name'] for c in self.engine.describe('snapshot')['columns']]
        self.assertIn('snapshot_date', cols)
        self.assertNotIn('vendor_extra', cols)
        self.assertNotIn('filename', cols)
        self.assertIn('vendor_extra',
                      [c['name'] for c in self.engine.describe('snapshot_full')['columns']])

    def test_snapshot_by_day_and_schema_evolution(self):
        self.assertEqual(self.rows('select snapshot_date, count(*) from snapshot group by 1 order by 1'),
                         [['2026-12-30', 3], ['2026-12-31', 2]])
        # 第一天的檔案沒有 n_price_changes，union_by_name 補 NULL
        self.assertEqual(self.rows("select count(n_price_changes) from snapshot "
                                   "where snapshot_date = '2026-12-30'"), [[0]])

    def test_dup_key_matches_published_rule(self):
        # 與公開資料集的「重複物件群組編碼」同一把（twrh-dataset/django/rental/dupkey.py）：改了這裡，兩邊就對不起來
        import hashlib
        want = hashlib.sha1('17|1|0|1|3|5|10.2|a1b2|25.0331|121.5654'.encode()).hexdigest()[:16]
        rows = self.rows("select vendor_house_id, dup_key from snapshot where snapshot_date = '2026-12-31' order by 1")
        keys = {r[0]: r[1] for r in rows}
        self.assertEqual(keys['h1'], want)
        self.assertIsNone(keys['h2'])
        self.assertGreaterEqual(self.rows("select count(dup_key) from houses")[0][0], 1)

    def test_houses_reads_newest_latest_file(self):
        self.assertEqual(self.rows('select vendor_house_id from houses order by 1'),
                         [['h1'], ['h2'], ['h3']])

    def test_exclusions_apply_everywhere(self):
        for table in ('snapshot', 'snapshot_full', 'houses'):
            got = self.rows(f"select count(*) from {table} "
                            "where vendor_house_id in ('h4', 'h5') or author_key = 'gone'")
            self.assertEqual(got, [[0]], table)
        self.assertEqual(self.rows('select vendor_house_id from deal_events'), [['h2']])
        self.assertEqual(self.rows('select post_id from fb_extract order by 1'), [['p1'], ['p2']])

    def test_fb_posts_hide_author_unless_full(self):
        cols = [c['name'] for c in self.engine.describe('fb_posts')['columns']]
        self.assertIn('author_key', cols)
        self.assertNotIn('author_name', cols)
        self.assertNotIn('author_id', cols)
        # 同一位發文者的雜湊相同，可以分組
        self.assertEqual(self.rows('select count(distinct author_key), count(*) from fb_posts'), [[1, 2]])
        self.assertEqual(self.rows('select post_id, author_name from fb_posts_full order by 1'),
                         [['p1', '王小明'], ['p2', '王小明']])
        self.assertEqual(self.rows('select post_id from fb_heat'), [['p1']])

    def test_fb_units_unnest(self):
        self.assertEqual(self.rows('select pack_date, count(*) from '
                                   '(select pack_date, unnest(units) from fb_extract) group by 1'),
                         [['2026-12-31', 3]])

    def test_code_table(self):
        self.assertEqual(self.rows('select "代表" from code_city where "編碼" = 17'), [['台北市']])

    # ---- 邊界 ----

    def test_rejects_non_select(self):
        for sql in ("copy (select 1) to '%s/x.csv'" % self.root,
                    'create table t as select 1',
                    'drop view snapshot',
                    'insert into _excluded values (1, 2)',
                    "set memory_limit = '10GB'",
                    'install httpfs',
                    "attach '%s/x.db' as x" % self.root):
            with self.assertRaises(QueryError, msg=sql):
                self.engine.run(sql)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'x.csv')))

    def test_rejects_multiple_statements(self):
        with self.assertRaises(QueryError):
            self.engine.run('select 1; select 2')

    def test_cannot_read_outside_root(self):
        for sql in (f"select * from read_csv('{self.outside}')",
                    f"select * from read_text('{self.outside}')",
                    "select * from read_text('/proc/self/environ')",
                    "select * from read_csv('https://example.com/a.csv')",
                    f"select * from glob('{self.tmp.name}/*')"):
            with self.assertRaises(QueryError, msg=sql):
                self.engine.run(sql)

    def test_configuration_locked(self):
        with self.assertRaises(QueryError):
            self.engine.run("select set_config('enable_external_access', 'true')")
        self.assertEqual(self.engine.lookup("select current_setting('enable_external_access')", []), (False,))

    def test_timeout_then_usable(self):
        with self.assertRaises(QueryError) as ctx:
            self.engine.run('select count(*) from range(100000000000) t where t.range % 7 = 3')
        self.assertIn('秒', str(ctx.exception))
        self.assertEqual(self.rows('select 1'), [[1]])

    def test_row_cap(self):
        out = self.engine.run('select * from range(1000)', max_rows=10)
        self.assertEqual(out['row_count'], 10)
        self.assertTrue(out['truncated'])
        out = self.engine.run('select * from range(5)')
        self.assertFalse(out['truncated'])
        self.assertEqual(self.engine.run('select * from range(100000)', max_rows=10**9)['row_count'],
                         self.engine.hard_max_rows)

    def test_cell_and_output_cap(self):
        out = self.engine.run("select repeat('x', 10000)")
        self.assertIn('截斷', out['rows'][0][0])
        out = self.engine.run("select repeat('y', 3000) from range(200)")
        self.assertTrue(out['truncated'])
        self.assertLess(out['row_count'], 200)

    def test_values_are_json_safe(self):
        import json
        out = self.engine.run("select date '2026-12-31', timestamptz '2026-12-31 01:02:03+08', "
                              "1.5::decimal(5,2), [1, 2], {'a': 1}, null")
        json.dumps(out)
        self.assertEqual(out['rows'][0][0], '2026-12-31')
        self.assertEqual(out['rows'][0][2], 1.5)
        self.assertEqual(out['rows'][0][1], '2026-12-31T01:02:03+08:00')

    def test_sql_side_uses_taipei_time(self):
        # 台北 12/31 01:02 在 UTC 還是 12/30；SQL 裡取日期要拿到 12/31
        self.assertEqual(self.rows("select (timestamptz '2026-12-30 17:02:03+00')::date"), [['2026-12-31']])
        self.assertEqual(self.engine.lookup("select current_setting('TimeZone')", []), ('Asia/Taipei',))


class MissingDataTest(unittest.TestCase):
    def test_missing_tables_are_reported_not_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = Engine(tmp, os.path.join(tmp, 'nope')).open()
            self.assertEqual(engine.describe()['tables'], [])
            self.assertIn('snapshot', engine.describe()['unavailable'])
            self.assertEqual(engine.run('select 1')['rows'], [[1]])



class ReviewProfileTest(unittest.TestCase):
    '''盲點檢查員的入口：看不到自由文字。'''

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = os.path.join(cls.tmp.name, 'w2')
        os.makedirs(cls.root)
        codes = fixtures.build(cls.root)
        cls.engine = Engine(cls.root, codes, timeout=2, profile='review').open()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_cte_names_cannot_whitelist_real_objects(self):
        # 2027-01-02 資安檢查：CTE 名在來源檢查裡是放行的，但 CTE 只在自己的範圍有效——
        # 在不相干的子查詢宣告同名 CTE，外層的同名來源就變成真的檔案／內部表。
        raw = f'{self.root}/fbrental/posts/2026-12-31/raw.parquet'
        snap = f'{self.root}/snapshot/591/2026-12-31.parquet'
        for sql in (
            f'select * from "{raw}" where 1 in (with "{raw}" as (select 1 x) select 1)',
            f'select vendor_extra from "{snap}" where 1 in (with "{snap}" as (select 1 x) select 1)',
            'select * from _excluded where 1 in (with _excluded as (select 1) select 1)',
            'select * from duckdb_views where 1 in (with duckdb_views as (select 1) select 1)',
            'select * from sqlite_master where 1 in (with sqlite_master as (select 1) select 1)',
            'with _excluded as (select 1) select * from _excluded',
            'show tables', 'show all tables', 'describe snapshot',
            "select current_setting('allowed_directories')",
            "select getenv('HOME')",
        ):
            with self.subTest(sql=sql[:60]):
                with self.assertRaises(QueryError):
                    self.engine.run(sql)

    def test_ordinary_ctes_still_work(self):
        rows = self.engine.run('with t as (select top_region, monthly_price from snapshot) '
                               'select count(*) from t where top_region in (with u as (select 17 x) select x from u)')['rows']
        self.assertGreater(rows[0][0], 0)
        # 與開放的表同名的 CTE 無害（範圍外同名的就是那張開放的表）
        self.engine.run('with snapshot as (select 1 x) select * from snapshot')

    def test_errors_do_not_echo_data_location(self):
        with self.assertRaises(QueryError) as caught:
            self.engine.run('select no_such_column from snapshot')
        self.assertNotIn(self.root, str(caught.exception))

    def test_text_tables_are_not_there(self):
        names = {t['name'] for t in self.engine.describe()['tables']}
        self.assertTrue({'snapshot', 'houses', 'fb_extract', 'fb_heat'} <= names)
        for hidden in ('snapshot_full', 'fb_posts', 'fb_posts_full'):
            self.assertNotIn(hidden, names)
            with self.assertRaises(QueryError):
                self.engine.run(f'select * from {hidden}')

    def test_text_columns_are_dropped(self):
        cols = {c['name'] for c in self.engine.describe('fb_heat')['columns']}
        self.assertFalse({'text_if_changed', 'comment_directions', 'extra'} & cols)
        self.assertNotIn('vendor_extra', {c['name'] for c in self.engine.describe('snapshot')['columns']})

    def test_cannot_reach_the_files_directly(self):
        with self.assertRaises(QueryError):
            self.engine.run(f"select text from read_parquet('{self.root}/fbrental/posts/*/raw.parquet')")


if __name__ == '__main__':
    unittest.main()
