'''fbingest：臉書租屋社團每日包的收件。

incoming/fb-rental/ 裡還沒歸檔的包逐一下載、驗證（fbrental.pack.validate），通過才複製到
raw/fb-rental/；不通過的留在原地並回報，exit 1。兩邊都不覆寫。

    twrhctl fbingest                    # 讀 TWRH_RAW_BUCKET
    twrhctl fbingest --dry-run          # 只驗不歸檔
    twrhctl fbingest --file <zip>       # 只驗本機的一個包，不碰 S3
'''
import os
import tempfile

from twrhctl.base import BaseCommand, CommandError
from fbrental import pack, store

RECENT_PACKS = 3      # 與最近幾包比對 post_id 是否重複收錄


class Command(BaseCommand):
    help = 'Validate and archive incoming fb-rental day packs'

    def add_arguments(self, parser):
        parser.add_argument('--file', help='只驗本機的一個 zip')
        parser.add_argument('--bucket', help='預設 TWRH_RAW_BUCKET')
        parser.add_argument('--dry-run', action='store_true', help='只驗不歸檔')

    def handle(self, **options):
        if options['file']:
            return self.check_file(options['file'])
        bucket = options['bucket'] or store.bucket()
        if not bucket:
            raise CommandError('沒有 bucket：給 --bucket 或設 TWRH_RAW_BUCKET')
        import boto3
        s3 = boto3.client('s3')
        incoming = store.list_keys(s3, bucket, store.INCOMING_PREFIX)
        archived = store.list_keys(s3, bucket, store.RAW_PREFIX)
        todo = []
        for name in sorted(incoming):
            parsed = pack.parse_name(name)
            if parsed is None:
                self.stdout.write('!!! 檔名不合規，略過: {}'.format(name))
                continue
            if pack.archive_name(*parsed) not in archived:
                todo.append((name, parsed))
        if not todo:
            self.stdout.write('incoming/ 沒有待收的包（{} 個都已歸檔）'.format(len(incoming)))
            return
        failed = 0
        self.archived_now = []
        with tempfile.TemporaryDirectory() as tmp:
            known = self.recent_post_ids(s3, bucket, archived, tmp)
            for name, (date, revision) in todo:
                local = os.path.join(tmp, name)
                s3.download_file(bucket, store.INCOMING_PREFIX + name, local)
                # 重出的包本來就會與同日舊版重複，只和別天比
                report, errors = pack.validate(local, expect_date=date, expect_revision=revision,
                                               known_post_ids=known.get_except(date))
                if errors:
                    failed += 1
                    self.stdout.write('!!! {} 驗證不過:\n    {}'.format(name, '\n    '.join(errors)))
                    continue
                target = store.RAW_PREFIX + pack.archive_name(date, revision)
                self.stdout.write('{} 通過 {}'.format(name, report))
                if options['dry_run']:
                    self.stdout.write('    (dry-run) 不歸檔 → {}'.format(target))
                    continue
                s3.copy_object(Bucket=bucket, Key=target,
                               CopySource={'Bucket': bucket, 'Key': store.INCOMING_PREFIX + name})
                self.stdout.write('    歸檔 → s3://{}/{}'.format(bucket, target))
                self.archived_now.append(pack.archive_name(date, revision))
        if failed:
            raise CommandError('{} 個包驗證不過，留在 incoming/'.format(failed))

    def check_file(self, path):
        parsed = pack.parse_name(os.path.basename(path)) or (None, None)
        report, errors = pack.validate(path, expect_date=parsed[0], expect_revision=parsed[1])
        self.stdout.write(str(report))
        if errors:
            raise CommandError('驗證不過:\n    ' + '\n    '.join(errors))
        self.stdout.write('通過')

    def recent_post_ids(self, s3, bucket, archived, tmp):
        known = _KnownIds()
        # 歸檔名是 <date>[.rN].zip；多取幾個，重出的同日包才不會擠掉別天
        dated = sorted(n for n in archived if pack.parse_name('fb-rental-' + n))
        for name in dated[-RECENT_PACKS * 2:]:
            date = pack.parse_name('fb-rental-' + name)[0]
            local = os.path.join(tmp, 'known-' + name)
            s3.download_file(bucket, store.RAW_PREFIX + name, local)
            try:
                known.add(date, {str(r['post_id']) for r in pack.Pack(local).raw_rows()})
            except Exception as e:      # 舊格式的回補包讀不了就不比
                self.stdout.write('    （{} 讀不出 post_id，不納入重複比對：{}）'.format(name, str(e)[:60]))
        return known


class _KnownIds:
    def __init__(self):
        self.by_date = {}

    def add(self, date, ids):
        self.by_date.setdefault(date, set()).update(ids)

    def get_except(self, date):
        dates = sorted(d for d in self.by_date if d != date)[-RECENT_PACKS:]
        out = set()
        for d in dates:
            out |= self.by_date[d]
        return out
