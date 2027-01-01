'''fbdaily：臉書租屋社團每日包的無人值守流程（雲上排程跑，一天兩次）。

    收件（fbingest）→ 最近幾天已歸檔、還沒有抽取結果的包逐一抽取（fbextract 的同一套）
    → 結果上傳 fbrental/extract/<包名>/{posts.jsonl,summary.json}（不覆寫）
    → 已歸檔的包各轉一份可查詢的表 fbrental/posts/<包名>/{raw,heat}.parquet（不覆寫；不花模型費，
      所以不限最近幾包——上線時一併補齊舊包）

每一步都可重跑：沒有新包就什麼都不做；批次還沒跑完就先收工，下一次接著等，不重送。
綠燈不出聲。出事（包驗證不過、抽取失敗、過了 --alert-after 點今天的包還沒到或還沒抽完）才發
Slack 並 exit 1。

    twrhctl fbdaily                       # 讀 TWRH_RAW_BUCKET
    twrhctl fbdaily --dry-run             # 只列出會做什麼，不歸檔、不送模型、不上傳
'''
import json
import os
import tempfile

import requests

from rental import tz
from twrhctl.base import BaseCommand, CommandError
from twrhctl.commands import fbingest
from fbrental import extract, pack, store, tables

EXTRACT_PREFIX = 'fbrental/extract/'
LOOKBACK_PACKS = 3       # 只補最近幾包：更早的不自動花錢，要補用 fbextract 手動跑
OUTPUTS = ('posts.jsonl', 'summary.json')
TABLES_PREFIX = 'fbrental/posts/'
TABLES_PER_RUN = 40      # 一次最多轉幾包（補舊包用；平常每次只有一包）


def pending_packs(archived, extracted, lookback=LOOKBACK_PACKS):
    '''archived：raw/fb-rental/ 下的檔名；extracted：fbrental/extract/ 下的相對 key。
    回最近 lookback 包裡還沒有 summary.json 的包名（不含 .zip），舊的在前。'''
    names = sorted(n[:-4] for n in archived if pack.parse_name('fb-rental-' + n))[-lookback:]
    return [n for n in names if n + '/summary.json' not in extracted]


def pending_tables(archived, converted, limit=TABLES_PER_RUN):
    '''還沒有 heat.parquet（＝還沒轉完）的包名，舊的在前，最多 limit 包。'''
    names = sorted(n[:-4] for n in archived if pack.parse_name('fb-rental-' + n))
    return [n for n in names if n + '/' + tables.OUTPUTS[-1] not in converted][:limit]


def notify(text, log):
    hook = os.environ.get('SLACK_WEBHOOK_URL', '')
    if not hook:
        log('(no SLACK_WEBHOOK_URL, notify skipped)')
        return
    try:
        requests.post(hook, json={'blocks': [{'type': 'section', 'text': {'type': 'mrkdwn', 'text': text}}]},
                      timeout=10).raise_for_status()
    except requests.RequestException as e:
        log('!!! Slack 通知失敗: {}'.format(str(e)[:80]))


class Command(BaseCommand):
    help = 'Unattended daily fb-rental flow: ingest, extract, upload results'

    def add_arguments(self, parser):
        parser.add_argument('--bucket', help='預設 TWRH_RAW_BUCKET')
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--alert-after', type=int, default=12,
                            help='幾點（台北）之後，今天的包還沒到或還沒抽完就示警')
        parser.add_argument('--wait-minutes', type=int, default=180, help='等批次的上限，超過留給下一次')
        parser.add_argument('--max-texts', type=int,
                            default=int(os.environ.get('TWRH_FB_MAX_TEXTS', extract.DEFAULT_MAX_TEXTS)))

    def handle(self, **options):
        bucket = options['bucket'] or store.bucket()
        if not bucket:
            raise CommandError('沒有 bucket：給 --bucket 或設 TWRH_RAW_BUCKET')
        import boto3
        s3 = boto3.client('s3')
        problems, waiting = [], []

        ingest = fbingest.Command()
        ingest.stdout = self.stdout
        try:
            ingest.handle(file=None, bucket=bucket, dry_run=options['dry_run'])
        except CommandError as e:
            problems.append('收件：{}'.format(e))

        archived = store.list_keys(s3, bucket, store.RAW_PREFIX)
        extracted = store.list_keys(s3, bucket, EXTRACT_PREFIX)
        todo = pending_packs(archived, extracted)
        self.stdout.write('待抽取：{}'.format(todo or '無'))
        for name in todo:
            if options['dry_run']:
                continue
            try:
                self.extract_one(s3, bucket, name, options)
            except extract.Pending as e:
                waiting.append('{}：{}'.format(name, e))
            except Exception as e:      # 一包壞了不擋別包；全部列進示警
                problems.append('抽取 {}：{}'.format(name, str(e)[:300]))

        todo_tables = pending_tables(archived, store.list_keys(s3, bucket, TABLES_PREFIX))
        self.stdout.write('待轉表：{}'.format(todo_tables or '無'))
        for name in todo_tables:
            if options['dry_run']:
                continue
            try:
                self.tables_one(s3, bucket, name)
            except Exception as e:
                problems.append('轉表 {}：{}'.format(name, str(e)[:300]))

        now = tz.localtime()
        late = now.hour >= options['alert_after']
        today = now.strftime('%Y-%m-%d')
        if late and not options['dry_run']:
            if not any(n.startswith(today) for n in archived):
                problems.append('今天（{}）的包還沒到 incoming/'.format(today))
            problems.extend('還在等批次 ' + w for w in waiting)
        for w in waiting:
            self.stdout.write('等批次，下次續跑：{}'.format(w))
        if problems:
            text = ':warning: 臉書租屋日包\n' + '\n'.join('• ' + p for p in problems)
            self.stdout.write(text)
            notify(text, self.stdout.write)
            raise CommandError('{} 個問題'.format(len(problems)))

    def extract_one(self, s3, bucket, name, options):
        out_dir = store.work_dir('extract', name)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'pack.zip')
            s3.download_file(bucket, store.RAW_PREFIX + name + '.zip', path)
            _report, errors = pack.validate(path)
            if errors:
                raise RuntimeError('包驗證不過: ' + '; '.join(errors))
            day = pack.Pack(path)
            summary = extract.run(day.raw_rows(), out_dir, name, cache_dir=store.work_dir('cache'),
                                  log=self.stdout.write, edited=list(extract.edited_rows(day.heat_rows())),
                                  max_texts=options['max_texts'], wait_seconds=options['wait_minutes'] * 60)
        if summary['missing_posts']:
            raise RuntimeError('{} 則貼文沒有抽取結果（{}）'.format(
                len(summary['missing_posts']), json.dumps(summary['bad'][:3], ensure_ascii=False)))
        for fname in OUTPUTS:       # summary.json 最後傳：它在＝這包做完了
            key = '{}{}/{}'.format(EXTRACT_PREFIX, name, fname)
            if store.exists(s3, bucket, key):       # 上次傳到一半：已在的不覆寫，補沒傳的
                self.stdout.write('    已存在，不覆寫: {}'.format(key))
                continue
            s3.upload_file(os.path.join(out_dir, fname), bucket, key)
            self.stdout.write('    上傳 → s3://{}/{}'.format(bucket, key))

    def tables_one(self, s3, bucket, name):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'pack.zip')
            s3.download_file(bucket, store.RAW_PREFIX + name + '.zip', path)
            counts = tables.write(pack.Pack(path), tmp, name)
            for fname in tables.OUTPUTS:
                key = '{}{}/{}'.format(TABLES_PREFIX, name, fname)
                if store.exists(s3, bucket, key):
                    self.stdout.write('    已存在，不覆寫: {}'.format(key))
                    continue
                s3.upload_file(os.path.join(tmp, fname), bucket, key)
                self.stdout.write('    上傳 → s3://{}/{}（{} 列）'.format(bucket, key, counts[fname]))
