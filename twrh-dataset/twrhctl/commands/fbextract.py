'''fbextract：臉書租屋社團每日包的欄位抽取（語言模型，Message Batches API）。

    twrhctl fbextract --date 2026-12-27            # 讀 raw/fb-rental/<date>.zip（TWRH_RAW_BUCKET）
    twrhctl fbextract --file <zip>                 # 本機的包
結果寫 <TWRH_ARTIFACT_DIR>/fbrental/extract/<date>/{posts.jsonl,summary.json}，跨日快取在
fbrental/cache/。需要 ANTHROPIC_API_KEY 與 anthropic 套件（pyproject 的選用群組 fb：
`poetry install --with fb`）。中斷後同指令重跑即續跑，不重送已送出的批次。
當天新貼文之外，heat 裡文字被改過的舊貼文（text_if_changed）也一起抽，輸出列帶 edited=true。
'''
import os
import tempfile

from twrhctl.base import BaseCommand, CommandError
from fbrental import extract, pack, store


class Command(BaseCommand):
    help = 'Extract structured fields from an fb-rental day pack'

    def add_arguments(self, parser):
        parser.add_argument('--date', help='YYYY-MM-DD')
        parser.add_argument('--revision', type=int, default=1)
        parser.add_argument('--file', help='本機的 zip（不讀 S3）')
        parser.add_argument('--bucket', help='預設 TWRH_RAW_BUCKET')
        parser.add_argument('--effort', default=extract.DEFAULT_EFFORT)
        parser.add_argument('--out', help='輸出目錄（預設 fbrental/extract/<date>）')
        parser.add_argument('--no-cache', action='store_true', help='不讀也不寫跨日快取')

    def handle(self, **options):
        with tempfile.TemporaryDirectory() as tmp:
            path = options['file']
            if not path:
                if not options['date']:
                    raise CommandError('給 --date 或 --file')
                bucket = options['bucket'] or store.bucket()
                if not bucket:
                    raise CommandError('沒有 bucket：給 --bucket 或設 TWRH_RAW_BUCKET')
                import boto3
                path = os.path.join(tmp, 'pack.zip')
                key = store.RAW_PREFIX + pack.archive_name(options['date'], options['revision'])
                boto3.client('s3').download_file(bucket, key, path)
            report, errors = pack.validate(path)
            if errors:
                raise CommandError('包驗證不過:\n    ' + '\n    '.join(errors))
            date = report['pack_date']
            source = pack.archive_name(date, report['revision'])[:-4]
            out_dir = options['out'] or store.work_dir('extract', source)
            cache_dir = None if options['no_cache'] else store.work_dir('cache')
            day = pack.Pack(path)
            summary = extract.run(day.raw_rows(), out_dir, source, cache_dir=cache_dir,
                                  effort=options['effort'], log=self.stdout.write,
                                  edited=list(extract.edited_rows(day.heat_rows())))
        if summary['missing_posts']:
            raise CommandError('{} 則貼文沒有抽取結果，見 {}/summary.json'.format(
                len(summary['missing_posts']), out_dir))
