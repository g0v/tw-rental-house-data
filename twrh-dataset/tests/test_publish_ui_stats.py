'''tools/publish_ui_stats.py：下載頁資料列的版本標示與筆數（月度出貨步驟 4）。'''
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

from tests.helpers import ROOT_DIR

TOOL = os.path.join(ROOT_DIR, 'tools', 'publish_ui_stats.py')
CSV = '物件編號,月租金\n1,100\n2,200\n3,300\n'


def make_zip(path, ym, meta=None, counts=True):
    with zipfile.ZipFile(path, 'w') as z:
        # _meta.json 刻意排第一個：筆數不可以讀到它身上
        if meta is not None:
            z.writestr('tw-rental-data/_meta.json', json.dumps(meta))
        z.writestr(f'tw-rental-data/{ym}-raw.csv', CSV)
        if counts:
            z.writestr(f'tw-rental-data/{ym}-raw.json',
                       json.dumps({'_total': 3, '591 租屋網': 3}))
        z.writestr('tw-rental-data/編碼表/編碼表.縣市.csv', 'a,b\n')


class PublishUiStatsTests(unittest.TestCase):

    def run_tool(self, tmp, zips, month):
        stats = os.path.join(tmp, 'stats')
        os.makedirs(stats, exist_ok=True)
        with open(os.path.join(stats, '2026.json'), 'w', encoding='utf-8') as f:
            json.dump({'monthly': []}, f)   # 工具只 upsert 既有的年度檔
        cmd = [sys.executable, TOOL, '--stats-dir', stats, '--year', '2026',
               '--period', 'monthly', '--time', month]
        for z in zips:
            cmd += ['--zip', z]
        subprocess.run(cmd, check=True, capture_output=True)
        with open(os.path.join(stats, '2026.json'), encoding='utf-8') as f:
            return {r['type']: r for r in json.load(f)['monthly'] if r['time'] == month}

    def test_data_ver_follows_meta_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = os.path.join(tmp, '[202612][CSV][Raw] TW-Rental-Data.zip')
            dedup = os.path.join(tmp, '[202612][CSV][Deduplicated] TW-Rental-Data.zip')
            make_zip(raw, '202612', meta={'dataset_version': '1.0', 'kind': 'raw', 'rows': 3})
            make_zip(dedup, '202612', meta={'dataset_version': '1.0', 'kind': 'deduplicated',
                                            'rows': 3}, counts=False)
            rows = self.run_tool(tmp, [raw, dedup], '12')
            self.assertEqual(rows['原始資料']['data_ver'], '1.0')
            self.assertEqual(rows['消除重複住宅']['data_ver'], '1.0')
            self.assertEqual(rows['原始資料']['total_count'], 3)
            self.assertEqual(rows['原始資料']['sources'], [{'name': '591', 'count': 3}])
            self.assertEqual(rows['消除重複住宅']['total_count'], 3)
            self.assertEqual(rows['原始資料']['files'][0]['size_byte'], len(CSV.encode()))

    def test_sources_come_from_meta_vendors(self):
        # 1.1：一包有兩個來源；消除重複的包沒有 -raw.json，各來源列數只有 _meta.json 有
        vendors = {'591 租屋網': {'rows': 2}, '臉書租屋社團': {'rows': 1, 'posts': 1}}
        with tempfile.TemporaryDirectory() as tmp:
            dedup = os.path.join(tmp, '[202701][CSV][Deduplicated] TW-Rental-Data.zip')
            make_zip(dedup, '202701', meta={'dataset_version': '1.1', 'kind': 'deduplicated',
                                            'rows': 3, 'vendors': vendors}, counts=False)
            rows = self.run_tool(tmp, [dedup], '1')
            self.assertEqual(rows['消除重複住宅']['total_count'], 3)
            self.assertEqual(rows['消除重複住宅']['sources'],
                             [{'name': '591', 'count': 2}, {'name': '臉書租屋社團', 'count': 1}])

    def test_pack_without_meta_is_0_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = os.path.join(tmp, '[202611][CSV][Raw] TW-Rental-Data.zip')
            make_zip(raw, '202611')
            rows = self.run_tool(tmp, [raw], '11')
            self.assertEqual(rows['原始資料']['data_ver'], '0.3')
            self.assertEqual(rows['原始資料']['total_count'], 3)
