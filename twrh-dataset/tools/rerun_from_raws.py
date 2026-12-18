'''rerun_from_raws：從 raw 日包重跑 detail parser（architecture-roadmap 3-1）。

3-1 後 raw 的家在日包（raws/<vendor>/<date>.tar.zst＋index.jsonl，
production 在 S3 raw/ 樹；先 `aws s3 cp` 拉回本地目錄再跑——拍板：
debug／重算＝整包拉回，不做 S3 內部尋址）。修完 parser bug 後對歷史
日期重放，產出 parsed 分區（--parquet-dir），**不需重爬**。整份 dict 落在 vendor_extra。
S6 起沒有 DB：寫回 House 的 --commit 隨 DB 退場移除。

用法（在 twrh-dataset/ 下）：
  poetry run python tools/rerun_from_raws.py --from 2026-09-01 --to 2026-09-03
  poetry run python tools/rerun_from_raws.py --from 2026-09-04 --to 2026-09-05 \
      --parquet-dir artifacts        # 4b：重放結果直接落 parsed/<vendor>/<date>/rerun-<ts>.parquet
不給 --parquet-dir＝dry-run：只解析、統計成功率。

重放列的 `crawled_at` 是**當初爬到那一頁的時間**，不是重放的時間（2026-12-18 修正：之前寫
now，重放過的戶「物件最後更新時間」「在架天數」會跳到重放那天，「N 天前發佈」也會以重放日
回推）。來源＝同一天既有的 parsed 分區（--crawled-from，預設 --parquet-dir 或
TWRH_ARTIFACT_DIR；不含先前的 rerun-*）裡那一戶最後一筆 detail 列；找不到的戶退回日包裡
那個檔的時間（打包時間，同一天），並印出戶數。
'''
import argparse
import io
import json
import os
import subprocess
import sys
import tarfile
import traceback
from datetime import datetime, timedelta

sys.path.append('{}/..'.format(os.path.dirname(os.path.realpath(__file__))))
sys.path.append('{}/../django'.format(os.path.dirname(os.path.realpath(__file__))))

from scrapy.http import Request, HtmlResponse
from scrapy_twrh.items import RawHouseItem, GenericHouseItem
from scrapy_twrh.spiders.rental591 import util

from scrapy_twrh.spiders.rental591 import Rental591Spider
from rental import contracts

DEFAULT_RAW_DIR = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), '..', 'raws')


def iter_pack(pack_path):
    '''串流展開日包，yield (member_name, bytes)。'''
    for name, body, _mtime in iter_pack_with_time(pack_path):
        yield name, body


def iter_pack_with_time(pack_path):
    '''同 iter_pack，多給 tar 裡那個檔的 mtime（＝打包時間，不是爬取時間）。'''
    proc = subprocess.Popen(
        ['zstd', '-dcq', pack_path], stdout=subprocess.PIPE)
    with tarfile.open(mode='r|', fileobj=proc.stdout) as tar:
        for info in tar:
            if not info.isfile():
                continue
            yield info.name, tar.extractfile(info).read(), info.mtime
    if proc.wait() != 0:
        raise RuntimeError('zstd failed on {}'.format(pack_path))


def original_crawl_times(base_dir, vendor_dir, date_str):
    '''{house_id: 當初 detail 的 crawled_at}：讀 <base_dir>/parsed/<vendor>/<date>/ 既有分區
    （不含 rerun-*）每戶最後一筆帶 vendor_extra 的列（＝真的解析到一頁，不是 404 關閉列）。'''
    import glob
    import pyarrow.parquet as pq
    out = {}
    pattern = os.path.join(base_dir, 'parsed', vendor_dir, date_str, '*.parquet')
    for path in sorted(glob.glob(pattern)):
        if os.path.basename(path).startswith('rerun-'):
            continue
        have = pq.read_schema(path).names
        if 'vendor_extra' not in have:
            continue
        table = pq.read_table(path, columns=['vendor_house_id', 'crawled_at', 'vendor_extra'])
        ids = table.column('vendor_house_id').to_pylist()
        times = table.column('crawled_at').to_pylist()
        valid = table.column('vendor_extra').is_valid().to_pylist()
        for hid, at, ok in zip(ids, times, valid):
            if ok and at is not None and (hid not in out or at > out[hid]):
                out[hid] = at
    return out


def rerun_page(spider, house_id, body, crawled_at=None):
    '''重放一頁 detail HTML，回傳 (detail_dict 或 None, GenericHouseItem 欄位 dict)。
    crawled_at：當初爬到的時間——刊登日（「N 天前發佈」）要以它回推，不是以現在。'''
    request = Request(**{
        **spider.gen_detail_request_args(util.DetailRequestMeta(id=house_id)),
        'callback': None,
    })
    response = HtmlResponse(
        request.url, status=200, request=request, body=body)
    detail_dict = None
    generic = {}
    for item in spider.default_parse_detail(response):
        if isinstance(item, RawHouseItem):
            if 'dict' in item and not item['is_list']:
                detail_dict = item['dict']
        elif isinstance(item, GenericHouseItem):
            generic.update(dict(item))
    if crawled_at is not None and detail_dict and 'vendor_posted_at' in generic:
        # 套件 2.6.0 起才有；parser 在行程內以 now 回推，這裡照當初的時間重算
        from scrapy_twrh.spiders.rental591.detail_derived import get_posted_at
        generic['vendor_posted_at'] = get_posted_at(detail_dict, crawled_at)
    return detail_dict, generic


def main():
    parser = argparse.ArgumentParser(
        description='Re-parse detail raw from daily packs through the current parser')
    parser.add_argument('--raw-dir', default=DEFAULT_RAW_DIR)
    parser.add_argument('--vendor', default='591 租屋網')
    parser.add_argument('--from', dest='date_from', required=True)
    parser.add_argument('--to', dest='date_to', required=True)
    parser.add_argument('--parquet-dir',
                        help='把重放結果寫成 parsed 分區檔：<dir>/parsed/<vendor>/<date>/rerun-<ts>.parquet（不需 DB）')
    parser.add_argument('--crawled-from',
                        help='找當初 crawled_at 的 artifacts 目錄（讀 parsed/<vendor>/<date>/）；'
                             '預設 --parquet-dir，再來是 TWRH_ARTIFACT_DIR')
    options = parser.parse_args()
    run_tag = 'rerun-' + datetime.now().strftime('%Y%m%d%H%M%S')
    parser_version = None
    try:
        from importlib.metadata import version
        parser_version = version('scrapy-tw-rental-house')
    except Exception:
        pass

    # 日包目錄用 vendor 短名（raws/591/，與 S3 raw/591/ 對齊）
    vendor_dir = options.vendor.split()[0]
    # 用 package 端的 spider（parser 就住在那），不用 dataset 的 Detail591Spider
    # ——後者建構時會開 PersistQueue
    spider = Rental591Spider()
    current = datetime.strptime(options.date_from, '%Y-%m-%d').date()
    end = datetime.strptime(options.date_to, '%Y-%m-%d').date()

    total = ok = failed = written = missing_pack = 0
    while current <= end:
        date_str = current.isoformat()
        pack_path = os.path.join(
            options.raw_dir, vendor_dir, date_str + '.tar.zst')
        current += timedelta(days=1)
        if not os.path.exists(pack_path):
            missing_pack += 1
            print('{}: no pack, skip'.format(date_str))
            continue
        print('=== {} ==='.format(pack_path))
        parquet_rows = []
        crawl_base = options.crawled_from or options.parquet_dir or os.environ.get('TWRH_ARTIFACT_DIR')
        crawl_times = original_crawl_times(crawl_base, vendor_dir, date_str) if crawl_base else {}
        n_pack_time = 0
        for member, body, mtime in iter_pack_with_time(pack_path):
            if not member.endswith('.detail.html'):
                continue
            house_id = member.rsplit('.', 2)[0]
            total += 1
            crawled_at = crawl_times.get(house_id)
            if crawled_at is None:
                n_pack_time += 1
                crawled_at = datetime.fromtimestamp(mtime).astimezone()
            try:
                detail_dict, generic = rerun_page(spider, house_id, body, crawled_at)
            except Exception:
                failed += 1
                print('parse error in {}'.format(member))
                traceback.print_exc()
                continue
            ok += 1
            if options.parquet_dir and generic:
                parquet_rows.append(contracts.coerce_row(contracts.parsed_row(
                    vendor_dir, house_id, date_str, run_tag, crawled_at,
                    parser_version, generic, vendor_extra=detail_dict), contracts.PARSED_FIELDS))
        if n_pack_time:
            print('{}: {} 戶找不到當初的 parsed 列，crawled_at 用日包的打包時間'.format(date_str, n_pack_time))
        if options.parquet_dir and parquet_rows:
            import pyarrow as pa
            import pyarrow.parquet as pq
            out_dir = os.path.join(options.parquet_dir, 'parsed', vendor_dir, date_str)
            os.makedirs(out_dir, exist_ok=True)
            out = os.path.join(out_dir, run_tag + '.parquet')
            pq.write_table(pa.Table.from_pylist(
                parquet_rows, schema=contracts.arrow_schema(contracts.PARSED_FIELDS)),
                out, compression='zstd')
            print('wrote {} rows -> {}'.format(len(parquet_rows), out))
            written += len(parquet_rows)

    print(json.dumps({
        'detail_pages': total, 'parsed_ok': ok, 'parse_failed': failed,
        'rows_written': written, 'missing_packs': missing_pack,
        'mode': 'parquet' if options.parquet_dir else 'dry-run',
    }, ensure_ascii=False))
    if failed:
        sys.exit(1)


if __name__ == '__main__':
    main()
