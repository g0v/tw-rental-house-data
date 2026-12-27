'''fbcost：臉書日包抽取花費的每日／每週／每月表（估算，由 token 用量換算；帳單以 Console 為準）。

    twrhctl fbcost                  # 讀 S3 fbrental/extract/*/summary.json（TWRH_RAW_BUCKET）
    twrhctl fbcost --dir <目錄>      # 讀本機 <目錄>/*/summary.json
    twrhctl fbcost --by daily       # 只印一種（daily／weekly／monthly）
'''
import glob
import json
import os

from twrhctl.base import BaseCommand, CommandError
from fbrental import cost, store

PREFIX = 'fbrental/extract/'
TITLES = (('daily', '每日'), ('weekly', '每週'), ('monthly', '每月'))


class Command(BaseCommand):
    help = 'Estimated extraction cost of fb-rental packs by day, week and month'

    def add_arguments(self, parser):
        parser.add_argument('--bucket', help='預設 TWRH_RAW_BUCKET')
        parser.add_argument('--dir', help='讀本機目錄，不讀 S3')
        parser.add_argument('--by', choices=[k for k, _ in TITLES])

    def handle(self, **options):
        summaries = []
        if options['dir']:
            for path in sorted(glob.glob(os.path.join(options['dir'], '*', 'summary.json'))):
                with open(path, encoding='utf-8') as f:
                    summaries.append((os.path.basename(os.path.dirname(path)), json.load(f)))
        else:
            bucket = options['bucket'] or store.bucket()
            if not bucket:
                raise CommandError('沒有 bucket：給 --bucket、--dir 或設 TWRH_RAW_BUCKET')
            import boto3
            s3 = boto3.client('s3')
            for key in sorted(store.list_keys(s3, bucket, PREFIX)):
                if key.endswith('/summary.json'):
                    body = s3.get_object(Bucket=bucket, Key=PREFIX + key)['Body'].read()
                    summaries.append((key.split('/')[0], json.loads(body)))
        if not summaries:
            self.stdout.write('沒有任何 summary.json')
            return
        tables = cost.rollup(summaries)
        for kind, title in TITLES:
            if options['by'] and options['by'] != kind:
                continue
            self.stdout.write('{}（美元，估算）'.format(title))
            self.stdout.write('  {:<12}{:>4}{:>10}{:>10}{:>10}'.format('期間', '包數', '相異文字', '送出', '花費'))
            for key, packs, texts, sent, usd in tables[kind]:
                self.stdout.write('  {:<12}{:>6}{:>14}{:>12}{:>12.4f}'.format(key, packs, texts, sent, usd))
