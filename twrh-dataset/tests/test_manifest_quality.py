'''manifest（twrhctl/manifests.py：由分區檔算）、斷言引擎（crawlerrequest/quality.py）、
checks.json、monthreport 的月窗疊加、manifest／qualitycheck 指令。'''
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from unittest import mock

from tests.helpers import (TEST_DATE, TempEnvTestCase, check_command, pack, run_command,
                           snapshot_row, write_shard, write_stubs)


def write_spec(path, checks, defaults=None):
    import yaml
    with open(path, 'w') as f:
        yaml.safe_dump({'version': 1,
                        'defaults': defaults or {'window': 30, 'min_history': 3, 'min_samples': 100},
                        'checks': checks}, f, allow_unicode=True)


class QualityEngineTests(unittest.TestCase):
    '''斷言引擎：min/max、near、樣本門檻、疊窗即算、缺席降級。'''

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='twrh-manifests-')
        self.dir = self._tmp.name
        self.assertions = os.path.join(self.dir, 'assertions.yaml')

    def tearDown(self):
        self._tmp.cleanup()

    def write_manifest(self, date_str, stage='detail', **payload):
        from crawlerrequest import manifest_files
        manifest_files.write_manifest({
            'schema': 1, 'stage': stage, 'date': date_str,
            'source': payload.pop('source', 'live'), **payload,
        }, base_dir=self.dir)

    def evaluate(self, date_str='2026-09-15'):
        from crawlerrequest import quality
        return quality.evaluate(date_str, assertions_path=self.assertions, base_dir=self.dir)

    @staticmethod
    def by_id(results, check_id):
        return next(r for r in results if r.check_id == check_id)

    def test_min_max_and_near(self):
        write_spec(self.assertions, [
            {'id': 'c.min', 'stage': 'detail', 'metric': 'queue.seeds', 'min': 1},
            {'id': 'c.max', 'stage': 'detail', 'metric': 'queue.residue', 'max': 0},
            {'id': 'c.near', 'stage': 'detail', 'metric': 'dist.median_floor', 'near': 4, 'tolerance': 1},
        ])
        self.write_manifest('2026-09-15', queue={'seeds': 0, 'residue': 3}, dist={'median_floor': 6})
        results = self.evaluate()
        for check_id in ('c.min', 'c.max', 'c.near'):
            r = self.by_id(results, check_id)
            self.assertFalse(r.ok)
            self.assertFalse(r.advisory)
            self.assertIn('FAIL', r.line())

    def test_small_sample_skips_hard_assert(self):
        write_spec(self.assertions, [
            {'id': 'c.dist', 'stage': 'detail', 'metric': 'dist.median_floor',
             'sample_n': 'dist.n', 'near': 4, 'tolerance': 1},
        ])
        self.write_manifest('2026-09-15', dist={'n': 50, 'median_floor': 99})
        r = self.by_id(self.evaluate(), 'c.dist')
        self.assertTrue(r.ok)
        self.assertIn('跳過', r.message)

    def test_rolling_median_bootstrap_then_drift(self):
        write_spec(self.assertions, [
            {'id': 'c.roll', 'stage': 'detail', 'metric': 'counts.n', 'rolling_median_within': 0.2},
        ])
        self.write_manifest('2026-09-15', counts={'n': 100})
        r = self.by_id(self.evaluate(), 'c.roll')
        self.assertTrue(r.ok)
        self.assertIn('bootstrap', r.message)
        for day in (11, 12, 13, 14):
            self.write_manifest('2026-09-{:02d}'.format(day), counts={'n': 100})
        self.write_manifest('2026-09-15', counts={'n': 50})
        r = self.by_id(self.evaluate(), 'c.roll')
        self.assertFalse(r.ok)
        self.assertFalse(r.advisory)
        self.write_manifest('2026-09-15', counts={'n': 90})
        self.assertTrue(self.by_id(self.evaluate(), 'c.roll').ok)

    def test_rolling_direction_down_ignores_rises(self):
        write_spec(self.assertions, [
            {'id': 'c.roll', 'stage': 'detail', 'metric': 'counts.n', 'rolling_median_within': 0.2,
             'direction': 'down'},
        ])
        for day in (11, 12, 13, 14):
            self.write_manifest('2026-09-{:02d}'.format(day), counts={'n': 100})
        self.write_manifest('2026-09-15', counts={'n': 170})
        r = self.by_id(self.evaluate(), 'c.roll')
        self.assertTrue(r.ok)
        self.assertIn('只看往下掉', r.message)
        self.write_manifest('2026-09-15', counts={'n': 50})
        self.assertFalse(self.by_id(self.evaluate(), 'c.roll').ok)

    def test_missing_metric_degrades_to_advisory(self):
        '''backfill manifest 缺 queue 節：不判紅、標 advisory。'''
        write_spec(self.assertions, [
            {'id': 'c.q', 'stage': 'detail', 'metric': 'queue.seeds', 'min': 1},
        ])
        self.write_manifest('2026-09-15', source='backfill', counts={'n': 5})
        r = self.by_id(self.evaluate(), 'c.q')
        self.assertFalse(r.ok)
        self.assertTrue(r.advisory)
        self.assertIn('backfill', r.message)

    def test_missing_manifest_is_hard_failure(self):
        write_spec(self.assertions, [
            {'id': 'c.q', 'stage': 'detail', 'metric': 'queue.seeds', 'min': 1},
        ])
        r = self.by_id(self.evaluate(), 'c.q')
        self.assertFalse(r.ok)
        self.assertFalse(r.advisory)
        self.assertIn('manifest 不存在', r.message)

    def test_committed_assertions_file_loads(self):
        from crawlerrequest import quality
        spec = quality.load_assertions()
        self.assertTrue(spec['checks'])
        self.assertTrue(all({'id', 'stage', 'metric'} <= set(c) for c in spec['checks']))


class QualityWatchTests(unittest.TestCase):
    '''巡檢與綠燈靜音：連續紅燈天數、週摘要材料、issue 內文、qualitycheck 的 Slack 時機。'''

    write_manifest = QualityEngineTests.write_manifest

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='twrh-manifests-')
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name
        self.assertions = os.path.join(self.dir, 'assertions.yaml')
        write_spec(self.assertions, [
            {'id': 'c.fill', 'stage': 'detail', 'metric': 'fill_rate.contact', 'min': 0.5},
            {'id': 'c.seeds', 'stage': 'detail', 'metric': 'queue.seeds', 'min': 1},
        ])
        # 9/11 綠、9/12–9/15 contact 連紅四天、9/15 另有 seeds 當天才紅
        for day, fill, seeds in (('2026-09-11', 0.98, 5), ('2026-09-12', 0.0, 5), ('2026-09-13', 0.0, 5),
                                 ('2026-09-14', 0.0, 5), ('2026-09-15', 0.0, 0)):
            self.write_manifest(day, fill_rate={'contact': fill}, queue={'seeds': seeds},
                                counts={'n_crawled': 100, 'n_new_item': 3})

    def test_red_streaks_count_consecutive_days(self):
        from crawlerrequest import quality
        streaks = quality.red_streaks('2026-09-15', self.assertions, self.dir)
        self.assertEqual(streaks, {'c.fill': 4, 'c.seeds': 1})
        self.assertEqual(quality.red_streaks('2026-09-11', self.assertions, self.dir), {})

    def test_streak_stops_at_a_day_without_manifests(self):
        from crawlerrequest import quality
        import shutil
        shutil.rmtree(os.path.join(self.dir, '2026-09-13'))
        self.assertEqual(quality.red_streaks('2026-09-15', self.assertions, self.dir)['c.fill'], 2)

    def test_week_overview_lists_red_days_and_gaps(self):
        from crawlerrequest import quality
        week = quality.week_overview('2026-09-15', self.assertions, self.dir)
        self.assertEqual([d for d, _f, _c in week][0], '2026-09-09')
        by_day = {d: f for d, f, _c in week}
        self.assertIsNone(by_day['2026-09-10'])            # 沒有 manifest 的日子
        self.assertEqual(by_day['2026-09-11'], [])
        self.assertEqual(by_day['2026-09-15'], ['c.fill', 'c.seeds'])

    def test_watch_body(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
        import quality_watch
        failures, _adv, _streaks, body = quality_watch.build('2026-09-15', self.assertions, self.dir)
        self.assertEqual(len(failures), 2)
        self.assertIn('| `c.fill` | 第 4 天 |', body)
        self.assertNotIn(quality_watch.GREEN_MARK, body)
        failures, _adv, _streaks, body = quality_watch.build('2026-09-11', self.assertions, self.dir)
        self.assertEqual(failures, [])
        self.assertIn(quality_watch.GREEN_MARK, body)

    def run_qualitycheck(self, date_str, *argv):
        with mock.patch.dict(os.environ, {'TWRH_MANIFEST_DIR': self.dir}), \
                mock.patch('twrhctl.commands.qualitycheck.send_slack') as slack, \
                mock.patch('twrhctl.commands.qualitycheck.sentry_sdk'):
            os.environ.pop('TWRH_QUALITY_GREEN_SLACK', None)
            code = run_command('qualitycheck', '--date', date_str, '--assertions', self.assertions, *argv)[0]
        return code, slack

    def test_green_is_quiet_except_monday_summary(self):
        code, slack = self.run_qualitycheck('2026-09-11')          # 週五、綠
        self.assertEqual(code, 0)
        slack.assert_not_called()
        code, slack = self.run_qualitycheck('2026-09-11', '--green-slack', 'daily')
        slack.assert_called_once()
        self.write_manifest('2026-09-21', fill_rate={'contact': 0.98}, queue={'seeds': 5},
                            counts={'n_crawled': 100})
        code, slack = self.run_qualitycheck('2026-09-21')          # 週一、綠 → 週摘要
        self.assertEqual(code, 0)
        slack.assert_called_once()
        self.assertIn('週摘要', slack.call_args.kwargs['title'])
        self.assertIn('2026-09-15', slack.call_args.args[0])       # 那一週的紅燈日
        code, slack = self.run_qualitycheck('2026-09-21', '--green-slack', 'never')
        slack.assert_not_called()

    def test_red_always_alerts(self):
        code, slack = self.run_qualitycheck('2026-09-15')
        self.assertEqual(code, 1)
        slack.assert_called_once()
        self.assertTrue(slack.call_args.kwargs['is_error'])


class ManifestChecksTests(unittest.TestCase):
    '''advisory 對帳判定落 manifests/<date>/checks.json：同 run 同 name 後寫者勝、不同 run 並存、缺檔回空殼。'''

    def test_record_and_load(self):
        from crawlerrequest import manifest_files as mf
        with tempfile.TemporaryDirectory() as base:
            self.assertEqual(mf.load_checks('2026-09-11', base)['runs'], {})
            mf.record_check('2026-09-11', 'run', 'seedcheck', 'crashed(exit -9)', '', base)
            mf.record_check('2026-09-11', 'run', 'seedcheck', 'AGREE', 'seedcheck: AGREE — {}', base)
            mf.record_check('2026-09-11', 'sweep-0502', 'filequeuecheck', 'DIFF', 'filequeuecheck: DIFF', base)
            runs = mf.load_checks('2026-09-11', base)['runs']
            self.assertEqual(runs['run']['seedcheck']['verdict'], 'AGREE')
            self.assertEqual(runs['run']['seedcheck']['line'], 'seedcheck: AGREE — {}')
            self.assertEqual(runs['sweep-0502']['filequeuecheck']['verdict'], 'DIFF')
            self.assertTrue(os.path.exists(mf.manifest_path('2026-09-11', 'checks', base)))

    def test_get_metric_dot_path(self):
        from crawlerrequest import manifest_files as mf
        m = {'queue': {'seeds': 3, 'errors': {}}, 'x': 1}
        self.assertEqual(mf.get_metric(m, 'queue.seeds'), 3)
        self.assertIsNone(mf.get_metric(m, 'queue.nope'))
        self.assertIsNone(mf.get_metric(m, 'x.y'))


class ManifestPartitionsTests(TempEnvTestCase):
    '''四份 manifest 由分區檔算（source: partitions），各帶 partitions 節（每 vendor 一塊；缺分區不出現）。'''

    def setUp(self):
        super().setUp()
        from twrhctl import manifests
        manifests._DayPartitions._cache.clear()
        self.manifests = manifests
        self.day = date.fromisoformat(TEST_DATE)

    def test_partitions_blocks(self):
        from rental import artifacts, snapshot, tz
        now = tz.now()
        deal_time = tz.make_aware(datetime(2026, 1, 15))
        write_shard('list', [{'vendor_house_id': 'a', 'seen_at': now.isoformat(), 'fingerprint': 'f'},
                             {'vendor_house_id': 'b', 'seen_at': now.isoformat(), 'fingerprint': 'g'}])
        write_shard('list', [{'vendor_house_id': 'a', 'seen_at': now.isoformat(), 'fingerprint': 'f'}],
                    run='sweep-0801')
        write_shard('parsed', [{'vendor_house_id': 'a', 'crawled_at': now.isoformat()},
                               {'vendor_house_id': 'c', 'crawled_at': now.isoformat()}])
        write_shard('deals', [{'vendor_house_id': 'b', 'seen_at': now.isoformat(),
                               'deal_time': deal_time.isoformat(), 'n_day_deal': 2}])
        for tree in ('list', 'parsed', 'deals'):
            pack(self, tree)
        artifacts.write_snapshot([
            snapshot_row('a', TEST_DATE, source='detail'),
            snapshot_row('b', TEST_DATE, source='list', deal_status=snapshot.DEAL, deal_source='deals')],
            '591', TEST_DATE)

        built = {}
        for path in self.manifests.build_all(self.day):
            with open(path) as f:
                mf = json.load(f)
            built[mf['stage']] = mf
        self.assertTrue(all(p.startswith(os.environ['TWRH_MANIFEST_DIR']) for p in
                            self.manifests.build_all(self.day)))
        self.assertEqual(built['list']['partitions']['591'],
                         {'n_stubs': 3, 'n_houses': 2, 'runs': ['run', 'sweep-0801']})
        self.assertEqual(built['detail']['partitions']['591'],
                         {'n_rows': 2, 'n_houses': 2, 'runs': ['run']})
        self.assertEqual(built['deals']['partitions']['591'],
                         {'n_events': 1, 'n_houses': 1, 'runs': ['run'], 'by_deal_date': {TEST_DATE: 1}})
        self.assertEqual(built['snapshot']['partitions']['591'],
                         {'n_total': 2, 'n_opened': 1, 'n_closed': 0, 'n_dealt': 1,
                          'by_source': {'detail': 1, 'list': 1}, 'by_deal_source': {'deals': 1}})
        self.assertEqual(built['snapshot']['counts']['n_total'], 2)
        self.assertEqual({mf['source'] for mf in built.values()}, {'partitions'})
        self.assertEqual(set(built['list']['partitions']), {'591'})     # 其他 vendor 無分區 → 不出現

    def test_partitions_absent_is_empty(self):
        m = self.manifests.build_snapshot_manifest(self.day)
        self.assertEqual((m['partitions'], m['counts']['n_total']), ({}, 0))

    def test_manifests_from_partitions(self):
        from rental import artifacts, tz
        at = tz.now()

        def row(hid, **kw):
            return snapshot_row(hid, TEST_DATE, **{'deal_status': 0, 'source': 'carry', **kw})
        artifacts.write_snapshot([
            row('d1', source='detail', floor=3, total_floor=5, monthly_price=9000, rough_lat=25.0,
                rough_address='台北市', first_seen_at=tz.make_aware(datetime(2026, 1, 15, 12))),
            row('l1', source='list', monthly_price=8000),
            row('c1'),                                    # 不在 list、沒 detail＝待確認關閉
            row('x1', deal_status=1, source='detail'),
            row('s1', deal_status=2, deal_time=at, n_day_deal=4, deal_source='deals'),
        ], '591', TEST_DATE)
        write_stubs(self, ['d1', 'l1'])
        write_shard('parsed', [{'vendor_house_id': 'd1', 'crawled_at': at.isoformat(), 'deal_status': 0,
                                'monthly_price': 9000, 'floor': 3, 'facilities': '{}', 'parsed_version': 2}])
        pack(self, 'parsed')
        lm = self.manifests.build_list_manifest(self.day)
        self.assertEqual(lm['source'], 'partitions')
        self.assertEqual(lm['counts']['n_in_list'], 2)
        self.assertEqual({k: lm['capture'][k] for k in (
            'n_open', 'n_open_in_list', 'n_confirmed_open', 'n_confirmed_open_in_list',
            'ratio', 'n_pending_absent')},
            {'n_open': 3, 'n_open_in_list': 2, 'n_confirmed_open': 1,
             'n_confirmed_open_in_list': 1, 'ratio': 1.0, 'n_pending_absent': 1})
        dm = self.manifests.build_detail_manifest(self.day)
        self.assertEqual(dm['counts'], {'n_crawled': 5, 'n_opened': 3, 'n_closed': 1,
                                        'n_dealt': 1, 'n_new_item': 1})
        # fill_rate 樣本＝parsed 分區（parser 的輸出），不是帶舊值的 snapshot
        self.assertEqual((dm['fill_rate']['n'], dm['fill_rate']['monthly_price'],
                          dm['fill_rate']['facilities'], dm['fill_rate']['rough_coordinate'],
                          dm['fill_rate']['rough_address']), (1, 1.0, 0.0, 0.0, 1.0))
        self.assertEqual(dm['dist']['n'], 3)
        self.assertEqual(self.manifests.build_deals_manifest(self.day)['counts']['n_events'], 1)
        sm = self.manifests.build_snapshot_manifest(self.day)
        self.assertEqual((sm['counts']['n_total'], sm['counts']['n_synthesized']), (5, 3))

    def test_deals_manifest_counts_events_by_deal_date(self):
        from rental import artifacts, snapshot, tz
        rows = [snapshot_row(hid, TEST_DATE, deal_status=snapshot.DEAL, source='carry',
                             deal_time=tz.make_aware(datetime(2026, 1, day)), n_day_deal=n)
                for hid, day, n in (('a', 15, 9), ('b', 14, 3), ('c', 14, 5))]
        rows.append(snapshot_row('open', TEST_DATE, deal_status=0, source='list'))
        artifacts.write_snapshot(rows, '591', TEST_DATE)
        m = self.manifests.build_deals_manifest(self.day)
        self.assertEqual(m['stage'], 'deals')
        self.assertEqual(m['counts']['n_events'], 3)
        self.assertEqual(m['by_deal_date'], {'2026-01-14': 2, '2026-01-15': 1})
        self.assertEqual(m['dist']['median_n_day_deal'], 5)
        self.assertEqual(m['queue']['seeds'], 0)

    def test_manifest_and_qualitycheck_commands(self):
        from crawlerrequest import manifest_files
        out = check_command(self, 'manifest', '--date', TEST_DATE, '--no-upload')
        self.assertIn('5 manifest(s) written', out)
        for stage in manifest_files.STAGES:
            self.assertIsNotNone(manifest_files.load_manifest(TEST_DATE, stage))
        spec = os.path.join(self.tmp, 'assertions.yaml')
        write_spec(spec, [{'id': 'snap.total', 'stage': 'snapshot', 'metric': 'counts.n_total', 'max': 0}])
        check_command(self, 'qualitycheck', '--date', TEST_DATE, '--assertions', spec)
        write_spec(spec, [{'id': 'snap.total', 'stage': 'snapshot', 'metric': 'counts.n_total', 'min': 1}])
        code, _out, err = run_command('qualitycheck', '--date', TEST_DATE, '--assertions', spec)
        self.assertEqual(code, 1, err)
        self.assertEqual(run_command('manifest', '--from', TEST_DATE)[0], 1)   # --from/--to 需成對


class MonthReportTests(unittest.TestCase):
    def test_stacks_daily_dists(self):
        from twrhctl.commands.monthreport import _stack_daily_dists
        out = _stack_daily_dists([
            {'n': 100, 'median_floor': 3, 'share_公寓': 0.2, 'rooftop_rate': 0.0},
            {'n': 300, 'median_floor': 5, 'share_公寓': 0.4, 'rooftop_rate': 0.02},
            {'n': 100, 'median_floor': 4, 'share_公寓': 0.2, 'rooftop_rate': 0.0}])
        self.assertEqual(out, {'n': 500, 'median_floor': 4, 'share_公寓': 0.32, 'rooftop_rate': 0.012})
        self.assertEqual(_stack_daily_dists([{'n': 0}]), {'n': 0})


if __name__ == '__main__':
    unittest.main()


class DriftTests(unittest.TestCase):
    '''站方改版偵測（rental/drift.py＋斷言引擎的 share_drift）。'''

    def test_value_profile_tells_zero_from_filled(self):
        from rental import drift
        rows = [{'vendor_house_id': str(i), 'n_balcony': i % 2, 'has_parking': i < 25,
                 'floor_ping': 10.5, 'monthly_price': 1000 * (i + 1)} for i in range(100)]
        shares = drift.value_profile(rows)['shares']
        self.assertEqual(shares['n_balcony=0'], 0.5)
        self.assertEqual(shares['has_parking=true'], 0.25)
        self.assertEqual(shares['floor_ping>0'], 1.0)
        self.assertEqual(shares['monthly_price>0'], 1.0)          # 相異值多的整數欄只記大於 0
        self.assertNotIn('vendor_house_id', ' '.join(shares))

    def test_shape_keeps_names_and_drops_personal_text(self):
        from rental import drift
        counter = drift.ShapeCounter()
        for i in range(200):
            counter.add(json.dumps({
                'author_name': '王先生{}'.format(i), 'author_phone': '0912-000-{:03d}'.format(i),
                'title': '近捷運採光佳 {}'.format(i), 'description': ['屋主自住裝潢'],
                'supported_facility': ['冷氣', '{}陽台'.format(1 + i % 2)],
                'misc': {'陽台': ['{}陽台'.format(1 + i % 2)], '特色': ['近學區{}'.format(i)]},
                'deposit': '押金二個月租金'}))
        profile = counter.profile()
        shares = profile['shares']
        self.assertEqual(profile['n'], 200)
        self.assertEqual(shares['supported_facility: N陽台'], 1.0)
        self.assertEqual(shares['misc.陽台: N陽台'], 1.0)
        self.assertEqual(shares['misc.特色'], 1.0)
        self.assertEqual(shares['deposit: 押金二個月租金'], 1.0)
        text = ' '.join(shares)
        for leaked in ('王先生', '0912', '採光', '自住', '近學區'):
            self.assertNotIn(leaked, text)

    def test_compare_reports_the_balcony_change(self):
        from rental import drift
        before = {'supported_facility: N陽台': 0.48, 'n_balcony=0': 0.31, 'tags: 新上架': 0.50}
        after = {'supported_facility: 桌椅': 0.65, 'n_balcony=0': 0.98, 'tags: 新上架': 0.55}
        found = {d['item']: d['kind'] for d in drift.compare(after, [before] * 5)}
        self.assertEqual(found, {'supported_facility: N陽台': '消失', 'supported_facility: 桌椅': '新出現',
                                 'n_balcony=0': '新出現'})
        self.assertEqual(drift.compare(before, [before] * 5), [])
        # 我們自己新加的欄位：前幾天多數沒有這個欄位，不報
        grown = dict(before, **{'legal_use=15': 0.6})
        self.assertEqual(drift.compare(grown, [before] * 5, skip_new_fields=True), [])

    def test_share_drift_check(self):
        from crawlerrequest import manifest_files, quality
        with tempfile.TemporaryDirectory() as base:
            def put(day, shares, n=9000):
                manifest_files.write_manifest({'stage': 'drift', 'date': day, 'source': 'test',
                                               'shape': {'n': n, 'shares': shares}}, base)
            for d in range(1, 7):
                put('2027-01-0{}'.format(d), {'supported_facility: N陽台': 0.48})
            put('2027-01-07', {'supported_facility: 桌椅': 0.65})
            spec = os.path.join(base, 'a.yaml')
            check = {'id': 'drift.shape', 'stage': 'drift', 'metric': 'shape.shares', 'sample_n': 'shape.n',
                     'min_samples': 5000, 'window': 7, 'min_history': 5, 'since': '2027-01-03',
                     'share_drift': {'min_share': 0.03, 'ratio': 3.0, 'abs_shift': 0.15}}
            write_spec(spec, [check])
            red = quality.evaluate('2027-01-07', spec, base)[0]
            self.assertFalse(red.ok)
            self.assertIn('消失 supported_facility: N陽台', red.message)
            self.assertTrue(quality.evaluate('2027-01-06', spec, base)[0].ok)
            self.assertTrue(quality.evaluate('2027-01-04', spec, base)[0].ok)      # history 不足：暫緩
            self.assertTrue(quality.evaluate('2027-01-02', spec, base)[0].ok)      # since 之前不算
            put('2027-01-07', {'supported_facility: 桌椅': 0.65}, n=300)            # 樣本太少：跳過
            self.assertTrue(quality.evaluate('2027-01-07', spec, base)[0].ok)
