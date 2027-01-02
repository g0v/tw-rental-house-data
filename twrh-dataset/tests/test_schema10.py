'''schema 1.0 匯出：價格帳、重複鍵、新欄位推導、0.3 輸出不變。

    poetry run python -m unittest tests.test_schema10
'''
import csv
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import pyarrow as pa
import pyarrow.parquet as pq

from rental import contracts, dupkey, pricehist
from twrhctl.export import RawExport, schema10
from twrhctl.export.snapshot_source import SnapshotWindow

TPE = timezone(timedelta(hours=8))


def ts(day, hour=3):
    return datetime(2026, 12, day, hour, tzinfo=TPE)


def snapshot_row(hid, **over):
    row = {name: None for name, _ in contracts.SNAPSHOT_FIELDS}
    row.update({
        'vendor': '591', 'vendor_house_id': hid, 'date': '2026-12-01', 'deal_status': 0,
        'top_region': 0, 'sub_region': 1, 'property_type': 1, 'building_type': 0,
        'floor': 3, 'total_floor': 5, 'floor_ping': 8.04, 'apt_feature_code': '00010100',
        'rough_lat': 25.04412, 'rough_lng': 121.56789, 'monthly_price': 12000,
        'additional_fee': '{"eletricity": true}', 'facilities': '{"桌椅": true, "床": true}',
        'living_functions': '{"school": true}', 'transportation': '{"bus": 2}',
        'first_seen_at': ts(1), 'last_seen_at': ts(1), 'last_detail_at': ts(1),
        'crawled_at': ts(1), 'parser_version': '2.6.0',
        'snapshot_version': contracts.SNAPSHOT_VERSION,
    })
    row.update(over)
    return row


def write_snapshot(base, date_str, rows):
    path = os.path.join(base, 'snapshot', '591', date_str + '.parquet')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    schema = contracts.arrow_schema(contracts.SNAPSHOT_FIELDS)
    rows = sorted(rows, key=lambda r: r['vendor_house_id'])
    cols = {name: [contracts.coerce_value(r.get(name), kind) for r in rows]
            for name, kind in contracts.SNAPSHOT_FIELDS}
    pq.write_table(pa.table(cols, schema=schema), path)
    return path


EXTRA = {
    'tags': ['可報稅', '租金補貼'],
    'publish_info': ['此房屋在11月28日發佈'],
    'images': ['a.jpg', 'b.jpg', 'c.jpg', 'd.jpg', 'e.jpg'], 'photo_count': 12,
    'service': {'最短租期': '一年', '身份要求': '學生、上班族'},
    'misc': {'電費': ['一度5.5元'], '水費': ['臺水繳費'], '服務費': ['半個月租金'],
             '法定用途': ['見使照'], '裝潢程度': ['簡易裝潢'], '建物坪數': ['13.60坪 (不含公設)']},
}


class PriceLedgerTests(unittest.TestCase):
    def test_counts_changes_and_keeps_first_price(self):
        ledger = {}
        pricehist.apply_day(ledger, ['a', 'b'], [10000, 8000], '2026-09-01')
        pricehist.apply_day(ledger, ['a', 'b', 'c'], [10000, None, 5000], '2026-09-02')
        pricehist.apply_day(ledger, ['a', 'c'], [9500, 5000], '2026-09-03')
        pricehist.apply_day(ledger, ['a'], [10000], '2026-09-04')
        self.assertEqual(ledger['a'], ['2026-09-01', 10000, 10000, 2])
        self.assertEqual(ledger['b'], ['2026-09-01', 8000, 8000, 0])   # None 不算改價
        self.assertEqual(ledger['c'], ['2026-09-02', 5000, 5000, 0])

    def test_first_price_unknown_for_houses_present_on_day_one(self):
        ledger = {}
        pricehist.apply_day(ledger, ['old'], [10000], pricehist.LEDGER_START)
        pricehist.apply_day(ledger, ['new'], [7000], '2026-09-02')
        self.assertFalse(pricehist.first_price_known(ledger['old']))
        self.assertTrue(pricehist.first_price_known(ledger['new']))
        self.assertFalse(pricehist.first_price_known(None))

    def test_build_replays_from_latest_checkpoint_and_tolerates_a_missing_day(self):
        with tempfile.TemporaryDirectory() as base:
            os.environ['TWRH_ARTIFACT_DIR'] = base
            try:
                write_snapshot(base, '2026-09-01', [snapshot_row('1', monthly_price=10000)])
                write_snapshot(base, '2026-09-02', [snapshot_row('1', monthly_price=9000),
                                                    snapshot_row('2', monthly_price=5000)])
                # 09-03 沒有檔
                write_snapshot(base, '2026-09-04', [snapshot_row('1', monthly_price=9000),
                                                    snapshot_row('2', monthly_price=5500)])
                logs = []
                first = pricehist.build('591', '2026-09-02', log=logs.append)
                self.assertEqual(first['1'], ['2026-09-01', 10000, 9000, 1])
                self.assertTrue(os.path.exists(pricehist.ledger_path('591', '2026-09-02')))

                logs.clear()
                second = pricehist.build('591', '2026-09-04', log=logs.append)
                self.assertTrue(any('自檢查點 2026-09-02' in line for line in logs))
                self.assertTrue(any('!!!' in line and '2026-09-03' in line for line in logs))
                self.assertEqual(second['1'], ['2026-09-01', 10000, 9000, 1])
                self.assertEqual(second['2'], ['2026-09-02', 5000, 5500, 1])

                # 檢查點與從頭重放同值
                os.remove(pricehist.ledger_path('591', '2026-09-02'))
                os.remove(pricehist.ledger_path('591', '2026-09-04'))
                self.assertEqual(pricehist.build('591', '2026-09-04', log=logs.append), second)
            finally:
                os.environ.pop('TWRH_ARTIFACT_DIR', None)


class DupKeyTests(unittest.TestCase):
    def test_same_as_the_survey_tool(self):
        row = snapshot_row('1')
        # 序列化規則出現在已發布資料集：坪數一位小數、座標四位、None 為空字串、| 串接
        import hashlib
        expect = hashlib.sha1('0|1|1|0|3|5|8.0|00010100|25.0441|121.5679'.encode()).hexdigest()[:16]
        self.assertEqual(dupkey.dup_key(row), expect)
        self.assertEqual(dupkey.dup_key(dict(row, floor_ping=8.02)), expect)
        self.assertNotEqual(dupkey.dup_key(dict(row, floor=None)), expect)

    def test_no_key_without_coordinate_or_ping(self):
        for name in ('rough_lat', 'rough_lng', 'floor_ping'):
            self.assertIsNone(dupkey.dup_key(snapshot_row('1', **{name: None})))


class RelistTests(unittest.TestCase):
    def house(self, house_id, first, last, photos, key='k'):
        return (house_id, key, frozenset(photos), ts(first), ts(last))

    def test_links_to_the_latest_earlier_listing_with_the_same_photos(self):
        from rental import relist
        links = relist.link([
            self.house('1', 1, 3, 'abc'),
            self.house('2', 5, 8, 'abd'),         # 1 下架後才出現、兩張相同：重刊
            self.house('3', 6, 7, 'abc'),         # 與 2 重疊不到兩天：不指向 2，指向 1
            self.house('4', 10, 12, 'abd'),       # 2、3 都下架了，取最後出現最晚的 2
            self.house('5', 13, 14, 'axy'),       # 只共用一張：不算
            self.house('6', 13, 14, 'abc', key='other'),   # 別的群組
        ])
        self.assertEqual(links, {'2': ('1', 1, 2), '3': ('1', 1, 3), '4': ('2', 2, 2)})

    def test_needs_half_of_the_smaller_album(self):
        from rental import relist
        self.assertFalse(relist.same_photos(frozenset('abcde'), frozenset('abxyz')))
        self.assertTrue(relist.same_photos(frozenset('abcde'), frozenset('abx')))
        self.assertFalse(relist.same_photos(frozenset('a'), frozenset('a')))

    def test_a_group_whose_photos_were_on_two_listings_at_once_is_left_alone(self):
        from rental import relist
        links = relist.link([
            self.house('1', 1, 9, 'abc'),
            self.house('2', 2, 8, 'abc'),         # 同一組照片同時掛兩則：照片認不出是哪一間
            self.house('3', 12, 14, 'abc'),
        ])
        self.assertEqual(links, {})


class DeriveExtraTests(unittest.TestCase):
    def test_from_stored_dict(self):
        got = dict(zip(schema10.EXTRA_KEYS, schema10.derive_extra(
            json.dumps(EXTRA, ensure_ascii=False), ts(3))))
        self.assertEqual(got['vendor_posted_at'], '2026-11-28')
        self.assertEqual(got['electricity_fee_type'], 3)
        self.assertEqual(got['electricity_fee_per_kwh'], 5.5)
        self.assertEqual(got['water_fee_type'], 1)
        self.assertIs(got['charges_agent_fee'], True)
        self.assertEqual(got['agent_fee_months'], 0.5)
        self.assertEqual(got['min_lease_months'], 12)
        self.assertEqual(got['tenant_requirements'], '學生|上班族')
        self.assertEqual(got['legal_use'], 15)
        self.assertEqual(got['decoration_level'], 2)
        self.assertEqual(got['floor_ping_building'], 13.6)
        self.assertIs(got['tax_deductible'], True)
        self.assertIs(got['is_social_housing'], False)
        self.assertEqual(got['tags'], '可報稅|租金補貼')
        self.assertEqual(got['n_imgs'], 12)
        # 2.5.0 以前的 dict 沒有 photo_count：相簿封頂五張，不出值
        old = {k: v for k, v in EXTRA.items() if k != 'photo_count'}
        self.assertIsNone(dict(zip(schema10.EXTRA_KEYS, schema10.derive_extra(old, ts(3))))['n_imgs'])
        self.assertIs(type(got['legal_use']), int)   # 不是 IntEnum：3.10 的 str() 會印成員名

    def test_without_a_dict_everything_is_blank(self):
        got = schema10.derive_extra(None, ts(3))
        self.assertEqual(got, tuple(None for _ in schema10.EXTRA_KEYS))


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = self.tmp.name
        os.environ['TWRH_ARTIFACT_DIR'] = self.base
        extra = json.dumps(EXTRA, ensure_ascii=False)
        write_snapshot(self.base, '2026-12-01', [
            snapshot_row('100', vendor_extra=extra, imgs='["a.jpg"]'),
            snapshot_row('200'),
        ])
        write_snapshot(self.base, '2026-12-02', [
            snapshot_row('100', date='2026-12-02', monthly_price=11000, vendor_extra=extra,
                         imgs='["a.jpg"]', last_seen_at=ts(2)),
            snapshot_row('200', date='2026-12-02', last_seen_at=ts(2)),
            snapshot_row('300', date='2026-12-02', first_seen_at=ts(2), last_seen_at=ts(2),
                         last_detail_at=ts(2), rough_lat=None, vendor_extra=extra,
                         deal_status=2, deal_time=ts(2)),
        ])

    def tearDown(self):
        os.environ.pop('TWRH_ARTIFACT_DIR', None)
        self.tmp.cleanup()

    def export(self, schema, ledger=None):
        tool = RawExport(schema=schema, ledger=ledger)
        out = os.path.join(self.base, 'out-' + schema)
        tool.print(ts(1, 0), ts(3, 0), print_enum=False, outfile=out)
        with open(out + '.csv', encoding='utf-8', newline='') as fh:
            rows = list(csv.reader(fh))
        return tool, rows[0], [dict(zip(rows[0], r)) for r in rows[1:]]

    def test_1_0_keeps_every_0_3_column_in_place_and_appends(self):
        _t3, head3, rows3 = self.export('0.3')
        ledger = pricehist.build('591', '2026-12-02', log=lambda _l: None)
        _t10, head10, rows10 = self.export('1.0', ledger)

        self.assertEqual(head10[:len(head3)], head3)
        self.assertEqual(len(head10), len(head3) + 21)
        self.assertEqual(len(set(head10)), len(head10))
        deprecated = {'附近有_學校？', '附近的公車站數', '提供家具_桌子？', '提供家具_椅子？'}
        for old, new in zip(rows3, rows10):
            for name in head3:
                if name in deprecated:
                    self.assertEqual(new[name], '-')
                else:
                    self.assertEqual(new[name], old[name], name)
        # 0.3 照舊出這些欄的值
        self.assertEqual(rows3[0]['附近有_學校？'], 'T')
        self.assertEqual(rows3[0]['提供家具_桌子？'], 'T')

    def test_1_0_new_columns(self):
        ledger = pricehist.build('591', '2026-12-02', log=lambda _l: None)
        _tool, _head, rows = self.export('1.0', ledger)
        by = {r['物件編號']: r for r in rows}

        a = by['100']
        self.assertEqual(a['刊登平台刊登時間'], '2026-11-28')
        self.assertEqual(a['首見月租金'], '12000')        # 12/2 改成 11000，首見價不變
        self.assertEqual(a['月租金'], '11000')
        self.assertEqual(a['價格變動次數'], '1')
        self.assertEqual(a['在架天數'], '1')
        self.assertEqual(len(a['重複物件群組編碼']), 16)
        self.assertEqual(a['照片數'], '12')
        self.assertEqual(a['電費計價方式'], '3')
        self.assertEqual(a['每度電價'], '5.5')
        self.assertEqual(a['收取服務費？'], 'T')
        self.assertEqual(a['仲介服務費（月數）'], '0.5')
        self.assertEqual(a['最短租期（月）'], '12')
        self.assertEqual(a['身份要求'], '學生|上班族')
        self.assertEqual(a['法定用途'], '15')
        self.assertNotIn('刊登者已驗證？', a)
        self.assertEqual(a['社會住宅？'], 'F')
        self.assertNotIn('提供家具_桌椅？', a)
        self.assertEqual(a['平台標籤'], '可報稅|租金補貼')

        b = by['200']                                     # 沒有 dict：推導欄全 '-'
        for name in ('刊登平台刊登時間', '電費計價方式', '法定用途', '可報稅？', '平台標籤', '照片數'):
            self.assertEqual(b[name], '-', name)
        self.assertEqual(b['重複物件群組編碼'], a['重複物件群組編碼'])
        self.assertEqual(b['價格變動次數'], '0')

        c = by['300']
        self.assertEqual(c['首見月租金'], '12000')
        self.assertEqual(c['重複物件群組編碼'], '-')      # 沒有座標不產生鍵
        self.assertEqual(c['在架天數'], '0')
        self.assertEqual(_tool.window.n_fallback, 3)      # 全是上線前的列：推導欄都由 vendor_extra 補算

    def test_1_0_reads_stored_columns_and_only_recomputes_for_older_rows(self):
        extra = json.dumps(EXTRA, ensure_ascii=False)
        stored = dict(
            detail_parsed_version=3, vendor_posted_at='2026-11-20', n_imgs=7, electricity_fee_type=1,
            water_fee_type=2, charges_agent_fee=False, min_lease_months=6.0, legal_use=1,
            decoration_level=0, tenant_requirements='["學生"]', tags='["可入籍"]',
            tax_deductible=False, household_registration_ok=True, accepts_rent_subsidy=False,
            is_social_housing=False, first_monthly_price=None, n_price_changes=4)
        write_snapshot(self.base, '2026-12-02', [
            # 列上已有推導欄與價格 carry 欄：照列上的出，vendor_extra 與價格帳都不看
            snapshot_row('100', date='2026-12-02', vendor_extra=extra, last_seen_at=ts(2), **stored),
            snapshot_row('200', date='2026-12-02', vendor_extra=extra, last_seen_at=ts(2)),
        ])
        asked = []

        def ledger():
            asked.append(1)
            return {'200': ['2026-11-30', 9000, 12000, 1]}
        tool, _head, rows = self.export('1.0', ledger)
        by = {r['物件編號']: r for r in rows}

        a = by['100']
        self.assertEqual((a['刊登平台刊登時間'], a['照片數'], a['電費計價方式']), ('2026-11-20', '7', '1'))
        self.assertEqual((a['每度電價'], a['收取服務費？'], a['仲介服務費（月數）']), ('-', 'F', '-'))
        self.assertEqual((a['最短租期（月）'], a['身份要求'], a['平台標籤']), ('6', '學生', '可入籍'))
        self.assertEqual((a['法定用途'], a['裝潢程度'], a['可入籍？'], a['可報稅？']), ('1', '0', 'T', 'F'))
        self.assertEqual((a['首見月租金'], a['價格變動次數']), ('-', '4'))

        b = by['200']                                     # 上線前的 detail：例外路徑
        self.assertEqual((b['刊登平台刊登時間'], b['照片數'], b['法定用途']), ('2026-11-28', '12', '15'))
        self.assertEqual((b['首見月租金'], b['價格變動次數']), ('9000', '1'))
        self.assertEqual((tool.window.n_fallback, tool.window.n_ledger), (1, 1))
        self.assertEqual(len(asked), 1)                   # 帳用到才建、只建一次

    def test_deposit_filed_under_other_by_an_older_parser_is_read_again_from_the_page(self):
        def row(house_id, text, version='2.6.2', **kw):
            kw.setdefault('deposit_type', 3)
            return snapshot_row(house_id, date='2026-12-02', last_seen_at=ts(2), parser_version=version,
                                monthly_price=10000, n_month_deposit=None, deposit=None,
                                vendor_extra=json.dumps(dict(EXTRA, deposit=text), ensure_ascii=False), **kw)
        write_snapshot(self.base, '2026-12-02', [
            row('100', '押金面議'), row('200', '押金25,000元'), row('300', '免押金'),
            row('400', '押金面議', version='2.7.0'),       # 新版套件解析的：照列上的出
            row('500', '押金另計'),                        # 不是這次事件的寫法：維持其他
        ])
        for schema, free in (('1.0', ('3', '-', '-')), ('1.1', ('4', '0.0', '0'))):
            _tool, _head, rows = self.export(schema)
            by = {r['物件編號']: (r['押金類型'], r['押金月數'], r['押金金額']) for r in rows}
            self.assertEqual(by['100'], ('2', '-', '-'))
            self.assertEqual(by['200'], ('1', '2.5', '25000'))
            self.assertEqual(by['300'], free)             # 免押金：1.1 才有編碼 4
            self.assertEqual(by['400'][0], '3')
            self.assertEqual(by['500'][0], '3')

    def test_1_0_never_builds_the_ledger_when_every_row_carries_the_price_columns(self):
        write_snapshot(self.base, '2026-12-02', [
            snapshot_row('100', date='2026-12-02', detail_parsed_version=3, electricity_fee_type=0,
                         first_monthly_price=12000, n_price_changes=0)])
        os.remove(os.path.join(self.base, 'snapshot', '591', '2026-12-01.parquet'))

        def ledger():
            raise AssertionError('不該建價格帳')
        tool, _head, rows = self.export('1.0', ledger)
        self.assertEqual((rows[0]['首見月租金'], rows[0]['價格變動次數']), ('12000', '0'))
        self.assertEqual(tool.window.n_fallback, 0)

    def test_meta(self):
        tool, head, _rows = self.export('1.0')
        meta = schema10.build_meta('raw', '2026-12', ts(3), tool.vendor_stats, tool.headers,
                                   parser_versions={'591 租屋網': tool.window.parser_versions})
        self.assertEqual(meta['dataset_version'], '1.0')
        self.assertEqual(meta['encoding'], 'utf-8')
        self.assertEqual(meta['rows'], 3)
        self.assertEqual(set(meta['fields']), set(head))
        self.assertEqual(meta['fields']['月租金'], {'status': 'stable'})
        self.assertEqual(meta['fields']['法定用途'], {'status': 'experimental'})
        self.assertEqual(meta['fields']['附近的公共自行車數（實驗中）'],
                         {'status': 'deprecated', 'remove_in': '1.1'})
        self.assertEqual(sum(1 for f in meta['fields'].values() if f['status'] == 'deprecated'), 14)
        self.assertEqual(meta['vendors']['591 租屋網']['parser_versions'], {'2.6.0': 3})

    def test_csv_has_no_bom(self):
        _tool, _head, _rows = self.export('1.0')
        with open(os.path.join(self.base, 'out-1.0.csv'), 'rb') as fh:
            self.assertEqual(fh.read(3), '物'.encode('utf-8'))

    def test_a_1_0_export_does_not_leak_into_a_later_0_3_one(self):
        self.export('1.0')
        _tool, _head, rows = self.export('0.3')
        self.assertEqual(rows[0]['附近有_學校？'], 'T')


class Schema11Tests(ExportTests):
    '''1.1：停用的 14 欄移除、加三欄、臉書租屋社團的列接在同一份 CSV。'''

    def test_1_1_drops_deprecated_columns_and_appends_six(self):
        _t10, head10, rows10 = self.export('1.0')
        tool, head11, rows11 = self.export('1.1')
        kept = [name for name in head10 if tool.headers and name in head11]
        self.assertEqual(len(head10) - len(kept), 14)
        self.assertEqual(head11, kept + ['貼文內編號', '整層格局', '路名', '疑似重刊自', '重刊次數', '重刊間隔天數'])
        for old, new in zip(rows10, rows11):
            self.assertEqual([new[name] for name in kept], [old[name] for name in kept])
            self.assertEqual((new['貼文內編號'], new['整層格局'], new['路名']), ('1', '-', '-'))
            self.assertEqual((new['疑似重刊自'], new['重刊次數'], new['重刊間隔天數']), ('-', '-', '-'))   # 沒給重刊結果：不出值
        from twrhctl.export import schema11
        for address, road in (('松山區-八德路３段', '八德路三段'), ('板橋區-文化路249巷', '文化路'),
                              ('三重區-中正北路428巷7弄', '中正北路'), ('前鎮區-凱旋四路512號', '凱旋四路'),
                              ('西屯區-台灣大道三段', '台灣大道三段'), ('北屯區-松順一街135巷', '松順一街'),
                              ('西屯區-福上巷235弄', None), ('下營區-開化村158號', None), (None, None)):
            self.assertEqual(schema11.road_of(address), road)
        meta = schema10.build_meta('raw', '2026-12', ts(3), tool.vendor_stats, tool.headers, version='1.1')
        self.assertEqual((meta['dataset_version'], meta['schema_url'][-4:]), ('1.1', '/1.1'))
        self.assertEqual({f['status'] for f in meta['fields'].values()}, {'stable', 'experimental'})
        self.assertEqual(meta['fields']['路名'], {'status': 'experimental'})

    def test_1_1_relist_columns(self):
        tool = RawExport(schema='1.1', relist=lambda: {'300': ('100', 2, 4)})
        out = os.path.join(self.base, 'out-relist')
        tool.print(ts(1, 0), ts(3, 0), print_enum=False, outfile=out)
        with open(out + '.csv', encoding='utf-8', newline='') as fh:
            rows = {r['物件編號']: r for r in csv.DictReader(fh)}
        self.assertEqual((rows['300']['疑似重刊自'], rows['300']['重刊次數'], rows['300']['重刊間隔天數']), ('100', '2', '4'))
        self.assertEqual((rows['100']['疑似重刊自'], rows['100']['重刊次數'], rows['100']['重刊間隔天數']), ('-', '0', '-'))

    def fb_dirs(self, extracted=True):
        import hashlib
        import zipfile
        packs, extract = os.path.join(self.base, 'fbpacks'), os.path.join(self.base, 'fbextract')
        os.makedirs(packs, exist_ok=True)
        os.makedirs(os.path.join(extract, '2026-12-02'), exist_ok=True)
        raw = {'post_id': 'p1', 'group_id': 'g1', 'group_name': '台北租屋', 'text': '雅房',
               'posted_at': '2026-12-02T10:00:00+08:00', 'permalink': 'https://example.test/p1',
               'author_id': 'a1', 'poster_expectation': 'public'}
        body = (json.dumps(raw, ensure_ascii=False) + '\n').encode('utf-8')
        manifest = {'schema_version': 2, 'pack_date': '2026-12-02', 'revision': 1,
                    'files': [{'path': 'fb-rental-raw/2026-12-02.jsonl', 'rows': 1,
                               'sha256': hashlib.sha256(body).hexdigest()}]}
        with zipfile.ZipFile(os.path.join(packs, '2026-12-02.zip'), 'w') as z:
            z.writestr('manifest.json', json.dumps(manifest))
            z.writestr('fb-rental-raw/2026-12-02.jsonl', body)
        if extracted:
            post = {'post_id': 'p1', 'tk': 'k1', 'post_kind': '出租', 'region_city': '台北市',
                    'region_district': '松山區', 'road_name': '八德路4段',
                    'units': [{'unit_label': 'A', 'property_type': '套房', 'monthly_price_twd': 9500,
                               'n_bathroom': 1.5}]}
            with open(os.path.join(extract, '2026-12-02', 'posts.jsonl'), 'w', encoding='utf-8') as fh:
                fh.write(json.dumps(post, ensure_ascii=False) + '\n')
        return {'packs': packs, 'extract': extract}

    def run_command(self, fb):
        from twrhctl.commands.export import Command
        command = Command()
        command.zip_dir = os.path.join(self.base, 'zips')
        os.makedirs(command.zip_dir, exist_ok=True)
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):      # 價格帳重放整季的進度訊息
            command.export_everything(ts(1, 0), ts(2, 0), '202612', source='snapshot', schema='1.1',
                                      upload=False, last_day=ts(31, 0), fb=fb)
        import zipfile
        with zipfile.ZipFile(os.path.join(command.zip_dir, '[202612][CSV][Raw] TW-Rental-Data.zip')) as z:
            rows = list(csv.reader(z.read('tw-rental-data/202612-raw.csv').decode('utf-8').splitlines()))
            return (json.loads(z.read('tw-rental-data/_meta.json')),
                    json.loads(z.read('tw-rental-data/202612-raw.json')),
                    [dict(zip(rows[0], r)) for r in rows[1:]])

    def test_1_1_month_pack_carries_facebook_rows(self):
        meta, stats, rows = self.run_command(self.fb_dirs())
        self.assertEqual(stats, {'_total': 4, '591 租屋網': 3, '臉書租屋社團': 1})
        self.assertEqual(meta['rows'], 4)
        self.assertEqual(meta['vendors']['臉書租屋社團'],
                         {'rows': 1, 'posts': 1, 'packs': ['2026-12-02', '2026-12-02']})
        self.assertIn('parser_versions', meta['vendors']['591 租屋網'])
        self.assertNotIn('parser_versions', meta['vendors']['臉書租屋社團'])
        fb = rows[-1]
        self.assertEqual((fb['物件編號'], fb['租屋平台'], fb['貼文內編號'], fb['路名'], fb['衛浴數']),
                         ('p1-A', '臉書租屋社團', 'A', '八德路四段', '1.5'))
        self.assertEqual((fb['物件類型'], fb['約略地點_x'], fb['月租金']), ('9', '-', '9500'))
        self.assertEqual(len(set(len(r) for r in rows)), 1)

    def test_1_1_591_rows_carry_the_road_from_the_list_address(self):
        write_snapshot(self.base, '2026-12-02', [
            snapshot_row('100', date='2026-12-02', rough_address='松山區-八德路四段91巷', last_seen_at=ts(2))])
        _tool, _head, rows = self.export('1.1')
        self.assertEqual({r['物件編號']: r['路名'] for r in rows}['100'], '八德路四段')

    def test_1_1_without_facebook_says_so(self):
        meta, stats, _rows = self.run_command(None)
        self.assertEqual(stats, {'_total': 3, '591 租屋網': 3})
        self.assertEqual(meta['known_issues'], ['本期沒有臉書租屋社團的列',
                                                '本期「疑似重刊自」「重刊次數」「重刊間隔天數」沒有值（出貨時算不出來）'])   # 測試環境沒有總表

    def test_facebook_failure_ships_nothing_and_exits_with_its_own_code(self):
        from twrhctl.base import CommandError
        from twrhctl.commands import export as export_command
        os.environ.pop('SLACK_WEBHOOK_URL', None)
        with self.assertRaises(CommandError) as caught:
            self.run_command(self.fb_dirs(extracted=False))      # 有日包、沒有抽取結果 → 0 列
        self.assertEqual(caught.exception.returncode, export_command.EXIT_FB_FAILED)
        self.assertEqual(os.listdir(os.path.join(self.base, 'zips')), [])


if __name__ == '__main__':
    unittest.main()


class BalconyFixTests(unittest.TestCase):
    '''2026-12-28 事件：591 把陽台從設備清單拿掉，舊版套件讀成 0。'''

    def row(self, **over):
        import json
        extra = {'misc': {'陽台': ['2陽台'], '屋齡': ['32年']}, 'supported_facility': ['冷氣', '桌椅']}
        base = {'vendor_house_id': '1', 'n_balcony': 0, 'apt_feature_code': '00020301',
                'parser_version': '2.7.0', 'vendor_extra': json.dumps(extra, ensure_ascii=False)}
        base.update(over)
        return base

    def test_reads_the_count_from_the_info_table(self):
        from rental import balconyfix
        self.assertEqual(balconyfix.correct(self.row()),
                         {'n_balcony': 2, 'apt_feature_code': '02020301'})
        self.assertEqual(balconyfix.count({'misc': {'陽台': ['陽台']}}), 1)
        self.assertIsNone(balconyfix.count({'misc': {'屋齡': ['32年']}}))
        self.assertIsNone(balconyfix.count('{"description": ["有陽台的好房"]}'))
        self.assertIsNone(balconyfix.count(None))

    def test_leaves_other_rows_alone(self):
        from rental import balconyfix
        self.assertEqual(balconyfix.correct(self.row(n_balcony=1)), {})              # 本來就有值
        self.assertEqual(balconyfix.correct(self.row(parser_version='2.7.1')), {})   # 新版套件自己讀得對
        self.assertEqual(balconyfix.correct(self.row(vendor_extra=None)), {})
        self.assertEqual(balconyfix.correct(self.row(vendor_extra='{"misc": {}}')), {})
        # 不是整層住家：沒有格局編碼，只改陽台數
        self.assertEqual(balconyfix.correct(self.row(apt_feature_code=None)),
                         {'n_balcony': 2, 'apt_feature_code': None})

    def test_fold_applies_it_to_detail_rows(self):
        from rental import snapshot
        parsed = self.row(deal_status=0, crawled_at=ts(1), parsed_version=3, monthly_price=10000)
        out = snapshot.fold([], [], [parsed], [], '2026-12-30')
        self.assertEqual(out[0]['n_balcony'], 2)
        self.assertEqual(out[0]['apt_feature_code'], '02020301')

    def test_lean_reader_applies_it(self):
        import tempfile
        import pyarrow as pa
        import pyarrow.parquet as pq
        from rental import artifacts
        rows = [self.row(), self.row(vendor_house_id='2', n_balcony=1, apt_feature_code='01020301'),
                self.row(vendor_house_id='3', vendor_extra=None)]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'run.parquet')
            pq.write_table(pa.Table.from_pylist(rows), path)
            lean = artifacts._lean_rows(path, artifacts.ExtraStore())
            artifacts._fix_balcony(path, lean)
        by_id = {r['vendor_house_id']: r for r in lean}
        self.assertEqual((by_id['1']['n_balcony'], by_id['1']['apt_feature_code']), (2, '02020301'))
        self.assertEqual(by_id['2']['n_balcony'], 1)
        self.assertEqual(by_id['3']['n_balcony'], 0)
