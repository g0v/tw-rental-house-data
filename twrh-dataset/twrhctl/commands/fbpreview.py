'''fbpreview：臉書租屋社團的預覽資料集（一個月一包，只在本機產出，不上傳）。

    twrhctl fbpreview --month 202612 --from 2026-12-19 --packs <日包目錄> --extract <抽取目錄> \\
        --like "<1.0 月包 zip>" --codebook ../csv-aggregator/編碼表 --out <輸出目錄>

<日包目錄>/<date>.zip、<抽取目錄>/<date>/posts.jsonl 都是 S3 同名前綴（raw/fb-rental/、fbrental/extract/）
sync 回來的樣子。欄位表讀自 --like 那份 1.0 月包，再加 fbrental.preview.EXTRA_HEADERS。
產出 [<month>][CSV][Preview] TW-Rental-Data.zip；上不上公開 bucket 由人決定。
'''
import csv
import glob
import io
import json
import os
import zipfile
from datetime import datetime, timedelta, timezone

from twrhctl.base import BaseCommand, CommandError
from fbrental import pack, preview

TAIPEI = timezone(timedelta(hours=8))
KNOWN_ISSUES = [
    '欄位由語言模型自貼文原文抽取，判不出的留空；同一段文字重抽，次要欄位可能有小幅差異',
    '每則貼文只追蹤三天，沒有成交訊號；「房屋出租狀態」的 2 只代表貼文自己寫已出租',
    '貼文沒寫房號時，「貼文內編號」是貼文裡出現的順序，只代表一個價位，不是可指認的房間',
    '「首見月租金」「價格變動次數」「在架天數」本期不出值',
]


def read_codebook(path):
    with open(path, encoding='utf-8', newline='') as f:
        return {row['代表']: int(row['編碼']) for row in csv.DictReader(f)}


class Command(BaseCommand):
    help = 'Build the fb-rental preview pack (local only)'

    def add_arguments(self, parser):
        parser.add_argument('--month', required=True, help='YYYYMM')
        parser.add_argument('--from', dest='date_from', help='只收這天（含）以後的日包，YYYY-MM-DD')
        parser.add_argument('--packs', required=True)
        parser.add_argument('--extract', required=True)
        parser.add_argument('--like', required=True, help='1.0 月包 zip，欄位表讀自它')
        parser.add_argument('--codebook', required=True, help='編碼表目錄')
        parser.add_argument('--out', required=True)

    def handle(self, **options):
        month = options['month']
        prefix = '{}-{}-'.format(month[:4], month[4:])
        dates = sorted(os.path.basename(p)[:-4] for p in glob.glob(os.path.join(options['packs'], prefix + '*.zip'))
                       if pack.parse_name('fb-rental-' + os.path.basename(p)))
        dates = [d for d in dates if not options['date_from'] or d >= options['date_from']]
        if not dates:
            raise CommandError('{} 沒有任何日包'.format(options['packs']))
        raws, posts, heat = {}, [], {}
        for date in dates:
            day = pack.Pack(os.path.join(options['packs'], date + '.zip'))
            for row in day.raw_rows():
                raws.setdefault(row['post_id'], row)
            for row in day.heat_rows():
                first, last, closed = heat.get(row['post_id']) or (row['snapshot_at'], row['snapshot_at'], False)
                heat[row['post_id']] = (min(first, row['snapshot_at']), max(last, row['snapshot_at']),
                                        closed or row.get('status') == 'closed')
            path = os.path.join(options['extract'], date, 'posts.jsonl')
            if not os.path.exists(path):
                raise CommandError('{} 還沒有抽取結果'.format(date))
            with open(path, encoding='utf-8') as f:
                posts.extend(json.loads(line) for line in f if line.strip())

        with zipfile.ZipFile(options['like']) as like:
            name = next(n for n in like.namelist() if n.endswith('-raw.csv'))
            with like.open(name) as f:
                headers = next(csv.reader(io.TextIOWrapper(f, encoding='utf-8', newline='')))
        book = options['codebook']
        regions = preview.Regions(read_codebook(os.path.join(book, '編碼表.縣市.csv')),
                                  read_codebook(os.path.join(book, '編碼表.鄉鎮市區.csv')))
        rows, stats = preview.rows(headers, raws, posts, regions, heat)

        full = headers + list(preview.EXTRA_HEADERS)
        body = io.StringIO(newline='')
        writer = csv.writer(body, lineterminator='\n')
        writer.writerow(full)
        writer.writerows(rows)
        meta = {
            'dataset_version': 'preview-{}'.format(datetime.now(TAIPEI).strftime('%Y%m%d')),
            'encoding': 'utf-8', 'kind': 'preview', 'period': '{}-{}'.format(month[:4], month[4:]),
            'generated_at': datetime.now(TAIPEI).isoformat(timespec='seconds'),
            'vendors': {preview.VENDOR: {'rows': stats['rows'], 'posts': stats['posts'],
                                         'packs': [dates[0], dates[-1]]}},
            'rows': stats['rows'],
            'based_on': '1.0',
            'extra_fields': list(preview.EXTRA_HEADERS),
            'extra_codes': {name: [list(pair) for pair in pairs] for name, pairs in preview.EXTRA_CODES.items()},
            'known_issues': KNOWN_ISSUES,
        }
        os.makedirs(options['out'], exist_ok=True)
        target = os.path.join(options['out'], '[{}][CSV][Preview] TW-Rental-Data.zip'.format(month))
        if os.path.exists(target):
            raise CommandError('{} 已存在，不覆寫'.format(target))
        with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('tw-rental-data/_meta.json', json.dumps(meta, ensure_ascii=False, indent=1))
            z.writestr('tw-rental-data/{}-preview-facebook.csv'.format(month), body.getvalue())
            for path in sorted(glob.glob(os.path.join(book, '*.csv'))):
                with open(path, encoding='utf-8') as f:
                    text = f.read()
                extra = preview.EXTRA_CODES.get(os.path.basename(path)) or []
                if extra and not text.endswith('\n'):
                    text += '\n'
                for code, label in extra:
                    text += '{},{},{}\n'.format(code, label, '預覽')
                z.writestr('tw-rental-data/編碼表/' + os.path.basename(path), text)
        self.stdout.write('{} 天日包（{}–{}）：{}'.format(len(dates), dates[0], dates[-1],
                                                   json.dumps(stats, ensure_ascii=False)))
        self.stdout.write(target)
