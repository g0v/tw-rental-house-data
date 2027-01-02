'''fbrental：每日包驗證、貼文內編號、抽取（假的 batch client）。'''
import hashlib
import json
import os
import tempfile
import unittest
import zipfile

from fbrental import cost, extract, pack, schema, tables, units

DATE = '2026-12-27'


def raw_row(post_id, text, group='台北租屋', **extra):
    row = {'post_id': post_id, 'group_id': 'g1', 'group_name': group, 'posted_at': DATE + 'T10:00:00+08:00',
           'permalink': 'https://www.facebook.com/groups/g1/posts/{}/'.format(post_id),
           'author_id': 'a1', 'text': text}
    row.update(extra)
    return row


def make_pack(path, rows, date=DATE, revision=1, tamper=None, schema_version=2):
    body = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows).encode('utf-8')
    manifest = {'schema_version': schema_version, 'pack_date': date, 'revision': revision,
                'groups': [{'group_id': 'g1'}], 'late_posts': {'count': 0},
                'files': [{'path': 'fb-rental-raw/{}.jsonl'.format(date), 'rows': len(rows),
                           'sha256': hashlib.sha256(body).hexdigest()}]}
    if tamper:
        tamper(manifest)
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('manifest.json', json.dumps(manifest))
        z.writestr('fb-rental-raw/{}.jsonl'.format(date), body)


class PackTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'fb-rental-{}.zip'.format(DATE))

    def test_parse_name(self):
        self.assertEqual(pack.parse_name('fb-rental-2026-12-27.zip'), ('2026-12-27', 1))
        self.assertEqual(pack.parse_name('fb-rental-2026-12-27.r2.zip'), ('2026-12-27', 2))
        for bad in ('fb-rental-2026-12-27.r1.zip', 'fb-rental-20261227.zip', 'x.zip',
                    'fb-rental-2026-12-27.zip.tmp'):
            self.assertIsNone(pack.parse_name(bad), bad)
        self.assertEqual(pack.archive_name('2026-12-27', 1), '2026-12-27.zip')
        self.assertEqual(pack.archive_name('2026-12-27', 3), '2026-12-27.r3.zip')

    def test_good_pack(self):
        make_pack(self.path, [raw_row('1', '套房 8000'), raw_row('2', ''), raw_row('3', None)])
        report, errors = pack.validate(self.path, expect_date=DATE, expect_revision=1)
        self.assertEqual(errors, [])
        self.assertEqual((report['raw_rows'], report['raw_no_text']), (3, 2))

    def test_rejects(self):
        cases = {
            'sha256': dict(rows=[raw_row('1', 'a')], tamper=lambda m: m['files'][0].update(sha256='0' * 64)),
            '列數': dict(rows=[raw_row('1', 'a')], tamper=lambda m: m['files'][0].update(rows=9)),
            'post_id 重複': dict(rows=[raw_row('1', 'a'), raw_row('1', 'b')]),
            '缺欄位': dict(rows=[{'post_id': '1', 'text': 'a'}]),
            'schema_version': dict(rows=[raw_row('1', 'a')], schema_version=1),
            '與檔名': dict(rows=[raw_row('1', 'a')], date='2026-12-26'),
        }
        for needle, kwargs in cases.items():
            make_pack(self.path, **kwargs)
            _, errors = pack.validate(self.path, expect_date=DATE, expect_revision=1)
            self.assertTrue(errors and needle in errors[0], (needle, errors))

    def test_overlap_with_earlier_packs(self):
        make_pack(self.path, [raw_row('1', 'a'), raw_row('2', 'b')])
        _, errors = pack.validate(self.path, known_post_ids={'2', '9'})
        self.assertIn('已在先前的包出現過', errors[0])

    def test_not_a_zip(self):
        with open(self.path, 'w') as f:
            f.write('nope')
        self.assertEqual(pack.validate(self.path)[1], ['不是合法的 zip'])


class UnitKeyTests(unittest.TestCase):

    def keys(self, *labels):
        return units.unit_keys([{'unit_label': label} for label in labels])

    def test_labels_and_ordinals(self):
        self.assertEqual(self.keys('3B', ' Room C ', 'Ａ'), ['3B', 'RoomC', 'A'])
        self.assertEqual(self.keys(None), ['#1'])
        self.assertEqual(self.keys(None, None, ''), ['#1', '#2', '#3'])
        # 部分有房號：沒房號的用它在貼文裡的位置，刪掉別間不影響有房號的
        self.assertEqual(self.keys('樓中樓', None), ['樓中樓', '#2'])

    def test_duplicate_labels(self):
        self.assertEqual(self.keys('2樓', '2樓', '1樓', '2樓'), ['2樓', '2樓~2', '1樓', '2樓~3'])

    def test_house_id(self):
        self.assertEqual(units.house_id('295742', '3B'), '295742-3B')


def post_array(n, price, label=None, basis='明寫'):
    return [n, '出租', '台北市', '大安區', basis, None, 2, '屋主', None, None, False, False, None, None, None,
            '羅斯福路三段', None, [[label, '套房', True, price, 8, 3, None, None, None]]]


class FakeBatches:
    '''照請求內容回覆；drop 指定的文字第一輪不回（測第二輪補送）。'''

    def __init__(self, drop_once=()):
        self.created = []
        self.drop_once = set(drop_once)

    def create(self, requests):
        self.created.append(requests)
        return type('B', (), {'id': 'batch{}'.format(len(self.created))})()

    def retrieve(self, batch_id):
        return type('B', (), {'processing_status': 'ended'})()

    def results(self, batch_id):
        for request in self.created[int(batch_id[5:]) - 1]:
            posts = json.loads(request['params']['messages'][0]['content'])
            rows = []
            for p in posts:
                if p['text'] in self.drop_once:
                    self.drop_once.discard(p['text'])
                    continue
                rows.append(post_array(p['n'], int(p['text'].split()[-1])))
            usage = type('U', (), {'to_dict': lambda self: {'input_tokens': 10, 'output_tokens': 5}})()
            message = type('M', (), {'usage': usage, 'stop_reason': 'end_turn', 'content': [
                type('C', (), {'type': 'text', 'text': json.dumps({'p': rows})})()]})()
            yield type('R', (), {'custom_id': request['custom_id'],
                                 'result': type('X', (), {'type': 'succeeded', 'message': message})()})()


class FakeClient:
    def __init__(self, **kwargs):
        self.messages = type('Msgs', (), {'batches': FakeBatches(**kwargs)})()


class ExtractTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_extract(self, rows, name, client, cache=True):
        out = os.path.join(self.tmp.name, name)
        summary = extract.run(rows, out, name, cache_dir=os.path.join(self.tmp.name, 'cache') if cache else None,
                              client=client, log=lambda *_: None, sleep=lambda _: None)
        with open(os.path.join(out, 'posts.jsonl'), encoding='utf-8') as f:
            return summary, {r['post_id']: r for r in map(json.loads, f)}

    def test_decode_rejects_bad_rows(self):
        self.assertEqual(schema.decode(post_array(0, 8000))['units'][0]['monthly_price_twd'], 8000)
        self.assertEqual(schema.decode(post_array(0, 8000))['road_name'], '羅斯福路三段')
        for mutate in (lambda r: r.pop(), lambda r: r.__setitem__(1, '出售'),
                       lambda r: r.__setitem__(10, None), lambda r: r[-1][0].pop()):
            row = post_array(0, 8000)
            mutate(row)
            with self.assertRaises(ValueError):
                schema.decode(row)

    def test_same_text_extracted_once_and_applied_to_every_post(self):
        rows = [raw_row('1', '套房 8000', group='甲'), raw_row('2', '套房 8000', group='乙'),
                raw_row('3', '雅房 5000'), raw_row('4', '')]
        client = FakeClient()
        summary, posts = self.run_extract(rows, 'd1', client)
        sent = json.loads(client.messages.batches.created[0][0]['params']['messages'][0]['content'])
        self.assertEqual([(p['group'], p['text']) for p in sent], [('甲、乙', '套房 8000'), ('台北租屋', '雅房 5000')])
        self.assertEqual(sorted(posts), ['1', '2', '3'])
        self.assertEqual(posts['2']['units'][0]['monthly_price_twd'], 8000)
        self.assertEqual((summary['distinct_texts'], summary['cache_hits'], summary['missing_posts']), (2, 0, []))

    def test_edited_posts_and_unavailable_marker(self):
        heat = [{'post_id': '9', 'group_name': '甲', 'text_if_changed': '（無法提供） 套房 8000'},
                {'post_id': '8', 'group_name': '甲', 'text_if_changed': '雅房 4500'},
                {'post_id': '7', 'group_name': '甲', 'text_if_changed': None}]
        rows = [raw_row('1', '套房 8000', group='甲'), raw_row('2', '(無法提供) 雅房 5000')]
        client = FakeClient()
        out = os.path.join(self.tmp.name, 'd1')
        summary = extract.run(rows, out, 'd1', client=client, log=lambda *_: None, sleep=lambda _: None,
                              edited=list(extract.edited_rows(heat)))
        with open(os.path.join(out, 'posts.jsonl'), encoding='utf-8') as f:
            posts = {r['post_id']: r for r in map(json.loads, f)}
        sent = json.loads(client.messages.batches.created[0][0]['params']['messages'][0]['content'])
        # 前綴不送給模型；去掉前綴後和原文相同的只抽一次
        self.assertEqual([p['text'] for p in sent], ['套房 8000', '雅房 5000', '雅房 4500'])
        self.assertEqual(sorted(posts), ['1', '2', '8', '9'])
        self.assertEqual([(p, posts[p]['edited'], posts[p]['listing_unavailable']) for p in sorted(posts)],
                         [('1', False, False), ('2', False, True), ('8', True, False), ('9', True, True)])
        self.assertEqual(posts['8']['units'][0]['monthly_price_twd'], 4500)
        self.assertEqual((summary['edited_posts'], summary['listing_unavailable']), (2, 2))

    def test_rental_without_units_is_retried_then_accepted(self):
        empty = post_array(0, 8000)
        empty[-1] = []
        chunk = [{'tk': 'k1'}]
        got = {}
        self.assertEqual(len(extract.absorb(json.dumps({'p': [empty]}), chunk, got, retry_empty=True)), 1)
        self.assertEqual(got, {})
        self.assertEqual(extract.absorb(json.dumps({'p': [empty]}), chunk, got), [])
        self.assertEqual(got['k1']['units'], [])
        listed_elsewhere = post_array(0, 8000)
        listed_elsewhere[-1], listed_elsewhere[11] = [], True
        got = {}
        self.assertEqual(extract.absorb(json.dumps({'p': [listed_elsewhere]}), chunk, got, retry_empty=True), [])

    def test_bad_row_records_text_key_and_posts(self):
        typo = post_array(1, 8000)
        typo[1] = '求郁'
        string_n = post_array(0, 5000)
        string_n[0] = '0'
        chunk = [{'tk': 'k0'}, {'tk': 'k1'}]
        got = {}
        bad = extract.absorb(json.dumps({'p': [typo, string_n, ['x']]}), chunk, got)
        self.assertEqual(got, {})
        self.assertEqual([b.rsplit(' tk=', 1)[1] if ' tk=' in b else None for b in bad], ['k1', 'k0', None])
        self.assertEqual(extract.bad_posts(bad, {'7': 'k1', '3': 'k1', '5': 'k0', '9': 'k9'}),
                         {'k0': ['5'], 'k1': ['3', '7']})

    def test_missing_rows_are_resent(self):
        client = FakeClient(drop_once=['雅房 5000'])
        summary, posts = self.run_extract([raw_row('1', '套房 8000'), raw_row('3', '雅房 5000')], 'd1', client)
        self.assertEqual(len(client.messages.batches.created), 2)
        self.assertEqual(len(client.messages.batches.created[1]), 1)
        self.assertEqual(sorted(posts), ['1', '3'])

    def test_cross_day_cache(self):
        self.run_extract([raw_row('1', '套房 8000', group='甲')], 'd1', FakeClient())
        client = FakeClient()
        # 同文字、社團不同：當初地區是「明寫」所以沿用；新文字照送
        summary, posts = self.run_extract([raw_row('5', '套房 8000', group='乙'), raw_row('6', '雅房 5000')],
                                          'd2', client)
        self.assertEqual(summary['cache_hits'], 1)
        sent = json.loads(client.messages.batches.created[0][0]['params']['messages'][0]['content'])
        self.assertEqual([p['text'] for p in sent], ['雅房 5000'])
        self.assertEqual(posts['5']['units'][0]['monthly_price_twd'], 8000)

    def test_cache_miss_when_region_was_inferred_from_other_groups(self):
        entry = {'tk': extract.text_key('套房 8000'), 'groups': ['甲'], 'src': 'd1',
                 'd': {'region_basis': '推定'}}
        item = {'tk': entry['tk'], 'text': '套房 8000', 'groups': ['乙']}
        self.assertEqual(extract.cache_hits([item], {entry['tk']: entry}), {})
        item['groups'] = ['甲']
        self.assertEqual(len(extract.cache_hits([item], {entry['tk']: entry})), 1)

    def test_resume_does_not_resubmit(self):
        rows = [raw_row('1', '套房 8000')]
        first = FakeClient()
        self.run_extract(rows, 'd1', first, cache=False)
        again = FakeClient()
        again.messages.batches.created = first.messages.batches.created   # 同一批次還查得到
        self.run_extract(rows, 'd1', again, cache=False)
        self.assertEqual(len(again.messages.batches.created), 1)


class GuardTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_too_many_texts_sends_nothing(self):
        client = FakeClient()
        with self.assertRaises(RuntimeError):
            extract.run([raw_row('1', '套房 8000'), raw_row('2', '雅房 5000')], os.path.join(self.tmp.name, 'd1'),
                        'd1', client=client, log=lambda *_: None, max_texts=1)
        self.assertEqual(client.messages.batches.created, [])

    def test_wait_limit_then_resume(self):
        client = FakeClient()
        batches = client.messages.batches
        batches.retrieve = lambda batch_id: type('B', (), {'processing_status': 'in_progress'})()
        ticks = iter(range(0, 100000, 100))
        out = os.path.join(self.tmp.name, 'd1')
        kwargs = dict(client=client, log=lambda *_: None, sleep=lambda _: None)
        with self.assertRaises(extract.Pending):
            extract.run([raw_row('1', '套房 8000')], out, 'd1', wait_seconds=250, clock=lambda: next(ticks),
                        **kwargs)
        batches.retrieve = lambda batch_id: type('B', (), {'processing_status': 'ended'})()
        summary = extract.run([raw_row('1', '套房 8000')], out, 'd1', wait_seconds=250, **kwargs)
        self.assertEqual(len(batches.created), 1)
        self.assertEqual(summary['missing_posts'], [])


class DailyTests(unittest.TestCase):

    def test_pending_packs(self):
        from twrhctl.commands import fbdaily
        archived = {'2026-12-24.zip': 1, '2026-12-25.zip': 1, '2026-12-26.zip': 1, '2026-12-27.zip': 1,
                    '2026-12-27.r2.zip': 1, 'notes.txt': 1}
        extracted = {'2026-12-26/summary.json': 1, '2026-12-27/posts.jsonl': 1}
        self.assertEqual(fbdaily.pending_packs(archived, extracted), ['2026-12-27', '2026-12-27.r2'])
        self.assertEqual(fbdaily.pending_packs({}, {}), [])


class TablesTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_fixed_schema_and_extra(self):
        import pyarrow.parquet as pq
        path = os.path.join(self.tmp.name, 'fb-rental-{}.zip'.format(DATE))
        make_pack(path, [raw_row(1, '套房 8000', reactions='3', brand_new_field={'a': 1}),
                         raw_row('2', None, shared_text=None)])
        counts = tables.write(pack.Pack(path), self.tmp.name, DATE)
        self.assertEqual(counts, {'raw.parquet': 2, 'heat.parquet': 0})
        raw = pq.read_table(os.path.join(self.tmp.name, 'raw.parquet'))
        self.assertEqual(raw.schema.names, [n for n, _ in tables.RAW_FIELDS] + ['pack', 'extra'])
        self.assertEqual(str(raw.schema.field('shared_text').type), 'string')     # 整欄空也是字串型別
        rows = raw.to_pylist()
        self.assertEqual((rows[0]['post_id'], rows[0]['reactions'], rows[0]['pack']), ('1', 3, DATE))
        self.assertEqual(json.loads(rows[0]['extra']), {'brand_new_field': {'a': 1}})
        self.assertIsNone(rows[1]['extra'])
        heat = pq.read_table(os.path.join(self.tmp.name, 'heat.parquet'))
        self.assertEqual(heat.schema.names, [n for n, _ in tables.HEAT_FIELDS] + ['pack', 'extra'])

    def test_pending_tables(self):
        from twrhctl.commands import fbdaily
        archived = {'2026-12-25.zip': 1, '2026-12-26.zip': 1, '2026-12-26.r2.zip': 1, 'junk.txt': 1}
        converted = {'2026-12-25/raw.parquet': 1, '2026-12-25/heat.parquet': 1, '2026-12-26/raw.parquet': 1}
        self.assertEqual(fbdaily.pending_tables(archived, converted), ['2026-12-26', '2026-12-26.r2'])
        self.assertEqual(fbdaily.pending_tables(archived, converted, limit=1), ['2026-12-26'])


class CostTests(unittest.TestCase):

    def test_estimate(self):
        usage = {'input_tokens': 1000000, 'cache_read_input_tokens': 1000000,
                 'cache_creation_input_tokens': 1000000, 'output_tokens': 1000000}
        self.assertEqual(cost.estimate('claude-haiku-5-5', usage), round((0.1 + 0.01 + 0.125 + 0.5) / 2, 4))
        self.assertIsNone(cost.estimate('unknown', usage))

    def test_rollup(self):
        tables = cost.rollup([('2026-12-27', {'cost_usd': 0.3, 'distinct_texts': 10, 'cache_hits': 4}),
                              ('2026-12-28', {'cost_usd': 0.2, 'distinct_texts': 5, 'cache_hits': 0}),
                              ('2026-12-28.r2', {'model': 'claude-haiku-5-5', 'usage': {'output_tokens': 400000}})])
        self.assertEqual([r[0] for r in tables['daily']], ['2026-12-27', '2026-12-28'])
        self.assertEqual(tables['daily'][1], ('2026-12-28', 2, 5, 5, 0.3))
        self.assertEqual([(r[0], r[4]) for r in tables['weekly']], [('2026-W52', 0.3), ('2026-W53', 0.3)])
        self.assertEqual(tables['monthly'], [('2026-12', 3, 15, 11, 0.6)])


class PreviewTest(unittest.TestCase):
    '''預覽資料集：抽取結果 → 1.0 欄名的列。'''
    HEADERS = ['物件編號', '租屋平台', '縣市', '鄉鎮市區', '房屋出租狀態', '月租金', '押金金額', '物件類型',
               '刊登者類型', '重複物件群組編碼', '約略地點_x']

    def setUp(self):
        from fbrental import preview
        self.preview = preview
        self.regions = preview.Regions({'臺北市': 11, '不明': 65535}, {'臺北市松山區': 1105})
        self.raw = {'post_id': 'p1', 'permalink': 'https://example.test/p1', 'author_id': 'a1',
                    'posted_at': '2026-12-30T02:54:10+08:00', 'poster_expectation': 'public'}
        self.post = {'post_id': 'p1', 'tk': 'k1', 'post_kind': '出租', 'region_city': '台北市',
                     'region_district': '松山區', 'deposit_months': 2, 'poster_type': '房客',
                     'units': [{'unit_label': 'A', 'property_type': '雅房', 'monthly_price_twd': 9500},
                               {'unit_label': None, 'property_type': '套房', 'monthly_price_twd': None}]}

    def rows(self, raws=None, posts=None, heat=None):
        rows, stats = self.preview.rows(self.HEADERS, raws or {'p1': self.raw}, posts or [self.post],
                                        self.regions, heat)
        names = self.HEADERS + list(self.preview.EXTRA_HEADERS)
        return [dict(zip(names, row)) for row in rows], stats

    def test_one_row_per_unit_with_1_0_codes(self):
        rows, stats = self.rows()
        self.assertEqual(stats['rows'], 2)
        second, first = rows     # 依物件編號排序：'#' 在字母前
        self.assertEqual((first['物件編號'], first['貼文內編號']), ('p1-A', 'A'))
        self.assertEqual((first['縣市'], first['鄉鎮市區'], first['物件類型']), (11, 1105, 3))
        self.assertEqual((first['押金金額'], first['刊登者類型'], first['約略地點_x']), (19000, 3, '-'))
        self.assertEqual((second['物件編號'], second['物件類型'], second['月租金'], second['押金金額']),
                         ('p1-#2', 9, '-', '-'))
        self.assertNotEqual(first['重複物件群組編碼'], second['重複物件群組編碼'])

    def test_layout_codes_and_url_only_for_public_groups(self):
        post = dict(self.post, flat_n_bedroom=3, flat_n_living_room=1, flat_n_bathroom=2,
                    units=[dict(self.post['units'][0], n_bedroom=1)])
        headers = self.HEADERS + ['物件網址', '格局編碼（陽台/衛浴/房/廳）']
        rows, _ = self.preview.rows(headers, {'p1': dict(self.raw, poster_expectation='open_apply')}, [post],
                                    self.regions)
        row = dict(zip(headers + list(self.preview.EXTRA_HEADERS), rows[0]))
        self.assertEqual((row['格局編碼（陽台/衛浴/房/廳）'], row['整層格局'], row['物件網址']),
                         ('_00000100', '_00020301', '-'))
        self.assertEqual(self.preview.layout_code(None, None, None, None), '-')
        self.assertEqual(self.preview.layout_code(None, 1.5, 3, 1), '_00010301')   # 小數無條件捨去

    def test_screened_group_and_non_rental_are_left_out(self):
        _, stats = self.rows(raws={'p1': dict(self.raw, poster_expectation='screened')})
        self.assertEqual((stats['rows'], stats['skipped_group']), (0, 1))
        _, stats = self.rows(posts=[dict(self.post, post_kind='求租')])
        self.assertEqual((stats['rows'], stats['skipped_kind']), (0, 1))

    def test_later_extraction_wins_and_status_follows_post_and_heat(self):
        edited = dict(self.post, units=[dict(self.post['units'][0], monthly_price_twd=9000)])
        rows, _ = self.rows(posts=[self.post, edited], heat={'p1': ('2026-12-30T03:00:00+08:00',
                                                                    '2026-12-31T03:00:00+08:00', True)})
        self.assertEqual([(r['月租金'], r['房屋出租狀態']) for r in rows], [(9000, 1)])
        rows, _ = self.rows(posts=[dict(self.post, closed_at_post=True)])
        self.assertEqual({r['房屋出租狀態'] for r in rows}, {2})

    def groups(self, raws, posts):
        names = self.HEADERS + ['路名']
        rows, _ = self.preview.rows(names, raws, posts, self.regions)
        rows = [dict(zip(self.preview.full_headers(names), row)) for row in rows]
        return {r['物件編號']: r['重複物件群組編碼'] for r in rows}, rows

    def test_same_text_in_another_post_shares_the_group(self):
        other = dict(self.post, post_id='p2')
        groups, _ = self.groups({'p1': self.raw, 'p2': dict(self.raw, post_id='p2')}, [self.post, other])
        self.assertEqual(groups['p1-A'], groups['p2-A'])
        self.assertEqual(groups['p1-#2'], groups['p2-#2'])
        # 不同刊登帳號照貼同一段文字：不併
        groups, _ = self.groups({'p1': self.raw, 'p2': dict(self.raw, post_id='p2', author_id='a2')},
                                [self.post, other])
        self.assertNotEqual(groups['p1-A'], groups['p2-A'])

    def test_same_author_road_and_room_label_share_the_group_across_texts(self):
        # 寫了房號也寫了路名 → 同刊登者、同行政區、同路名的同一個房號＝同一間（文字改了、調價了也認得）
        first = dict(self.post, road_name='羅斯福路3段')
        reworded = dict(first, post_id='p2', tk='k2',
                        units=[dict(first['units'][0], monthly_price_twd=9000), first['units'][1]])
        other_author = dict(first, post_id='p3', tk='k3')
        raws = {'p1': self.raw, 'p2': dict(self.raw, post_id='p2', text='完全重寫的另一段文字'),
                'p3': dict(self.raw, post_id='p3', author_id='a2')}
        groups, rows = self.groups(raws, [first, reworded, other_author])
        self.assertEqual(groups['p1-A'], groups['p2-A'])
        self.assertNotEqual(groups['p1-A'], groups['p3-A'])         # 不同刊登帳號不併
        self.assertNotEqual(groups['p1-#2'], groups['p2-#2'])       # 沒房號的單位：文字不同就不併
        self.assertEqual({r['路名'] for r in rows}, {'羅斯福路三段'})
        # 雅房以房間為單位：A 房租掉、貼文只剩另一間，那一間換了位置編碼也不變（有房號的）
        two = dict(first, units=[dict(first['units'][0]), dict(first['units'][0], unit_label='B')])
        only_b = dict(two, post_id='p2', tk='k2', units=[two['units'][1]])
        groups, _ = self.groups({'p1': self.raw, 'p2': dict(self.raw, post_id='p2', text='A 房已租')},
                                [two, only_b])
        self.assertEqual(groups['p1-B'], groups['p2-B'])

    def test_without_a_label_attributes_and_rent_tell_rooms_apart(self):
        unit = {'unit_label': None, 'property_type': '整層住家', 'monthly_price_twd': 30000, 'floor': 5,
                'floor_ping': 20.4, 'n_bedroom': 2}
        first = dict(self.post, road_name='八德路四段', units=[unit])
        rewritten = dict(first, post_id='p2', tk='k2')
        pricier = dict(first, post_id='p3', tk='k3', units=[dict(unit, monthly_price_twd=45000)])
        upstairs = dict(first, post_id='p4', tk='k4', units=[dict(unit, floor=6)])
        raws = {n: dict(self.raw, post_id=n, text=t) for n, t in
                (('p1', '原文'), ('p2', '整篇重寫'), ('p3', '原文'), ('p4', '原文'))}
        groups, _ = self.groups(raws, [first, rewritten, pricier, upstairs])
        self.assertEqual(groups['p1-#1'], groups['p2-#1'])          # 屬性與租金相同：整篇重寫也認得
        self.assertNotEqual(groups['p1-#1'], groups['p3-#1'])       # 同棟同層同坪、租金不同：不併
        self.assertNotEqual(groups['p1-#1'], groups['p4-#1'])

    def test_fingerprint_ignores_digits_but_rent_still_separates(self):
        # 什麼屬性都沒寫：靠文字指紋（去數字、標點）＋租金
        unit = {'unit_label': None, 'property_type': '套房', 'monthly_price_twd': 9300}
        post = dict(self.post, road_name='中山路', units=[unit])
        same_room = dict(post, post_id='p2', tk='k2')
        other_room = dict(post, post_id='p3', tk='k3', units=[dict(unit, monthly_price_twd=15000)])
        other_house = dict(post, post_id='p4', tk='k4')
        raws = {'p1': dict(self.raw, text='🥨北區 飯店式裝潢 租金 9300，12/28 可看'),
                'p2': dict(self.raw, post_id='p2', text='🥨北區  飯店式裝潢 租金9,300!1/3 可看'),
                'p3': dict(self.raw, post_id='p3', text='🥨北區 飯店式裝潢 租金 15000，12/28 可看'),
                'p4': dict(self.raw, post_id='p4', text='🥨南區 整棟新蓋 租金 9300，12/28 可看')}
        groups, _ = self.groups(raws, [post, same_room, other_room, other_house])
        self.assertEqual(groups['p1-#1'], groups['p2-#1'])          # 只改日期與標點
        self.assertNotEqual(groups['p1-#1'], groups['p3-#1'])       # 同一個範本、另一個價位＝另一間
        self.assertNotEqual(groups['p1-#1'], groups['p4-#1'])       # 文字不同

    def test_identical_rooms_in_one_post_stay_apart(self):
        unit = {'unit_label': None, 'property_type': '套房', 'monthly_price_twd': 9000, 'floor': 3}
        post = dict(self.post, units=[dict(unit), dict(unit)])
        again = dict(post, post_id='p2')
        groups, _ = self.groups({'p1': self.raw, 'p2': dict(self.raw, post_id='p2')}, [post, again])
        self.assertNotEqual(groups['p1-#1'], groups['p1-#2'])
        self.assertEqual(groups['p1-#1'], groups['p2-#1'])

    def test_headers_that_already_carry_the_extra_columns_are_not_extended(self):
        names = self.HEADERS + ['貼文內編號', '整層格局', '路名']
        self.assertEqual(self.preview.full_headers(names), names)
        self.assertEqual(self.preview.normalize_road(' 旱溪西路　３段 '), '旱溪西路三段')
        self.assertIsNone(self.preview.normalize_road(None))

    def test_region_lookup_ignores_the_tai_variant(self):
        regions = self.preview.Regions({'台北市': 11}, {'台北市松山區': 1105, '屏東縣霧台鄉': 929, '屏東縣': 9})
        self.assertEqual(regions.encode('臺北市', '松山區'), (11, 1105))
        self.assertEqual(regions.encode('花蓮縣', None), (65535, '-'))


class MonthlyTests(unittest.TestCase):
    '''一個月的日包＋抽取結果 → 出列要的材料。'''

    def test_pick_archives_takes_the_latest_revision_of_each_day(self):
        from fbrental import monthly
        names = ['2027-01-02.zip', '2027-01-01.zip', '2027-01-01.r2.zip', '2026-12-31.zip', 'notes.txt']
        self.assertEqual(monthly.pick_archives(names, '202701'),
                         [('2027-01-01', '2027-01-01.r2'), ('2027-01-02', '2027-01-02')])

    def test_load_skips_days_without_extraction(self):
        from fbrental import monthly
        with tempfile.TemporaryDirectory() as tmp:
            packs, extracted = os.path.join(tmp, 'packs'), os.path.join(tmp, 'extract')
            os.makedirs(os.path.join(extracted, '2027-01-01'))
            os.makedirs(packs)
            make_pack(os.path.join(packs, '2027-01-01.zip'), [raw_row('p1', '雅房 9500')], date='2027-01-01')
            make_pack(os.path.join(packs, '2027-01-02.zip'), [raw_row('p2', '套房 12000')], date='2027-01-02')
            with open(os.path.join(extracted, '2027-01-01', 'posts.jsonl'), 'w', encoding='utf-8') as f:
                f.write(json.dumps({'post_id': 'p1', 'post_kind': '出租', 'units': []}) + '\n')
            raws, posts, heat, info = monthly.load(monthly.DirSource(packs, extracted), '202701')
        self.assertEqual((sorted(raws), [p['post_id'] for p in posts], heat), (['p1'], ['p1'], {}))
        self.assertEqual(info, {'dates': ['2027-01-01'], 'not_extracted': ['2027-01-02']})
