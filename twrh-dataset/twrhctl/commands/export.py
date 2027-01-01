'''export（twrhctl 版，無 Django；由 django/rental/management/commands/export.py 搬來。
只有 --source snapshot（預設即是）；DB 路徑與 -u 拒跑。TWRHCTL_EXPORT_ZIP_DIR 可改月包落點）。'''
import argparse
import json
import shutil
from os import path, mkdir, remove, listdir, environ
from zipfile import ZipFile, ZIP_DEFLATED
from tempfile import mkdtemp
from datetime import datetime, date, timedelta
from twrhctl.base import BaseCommand, CommandError
from twrhctl import tz as timezone   # make_aware／localtime 同介面
from twrhctl.export import RawExport

# 公開資料集版本（docs/schema-1.0-draft.md §3.9、§3.11）：1.0 自 202612 月包起、1.1 自 202701 月包起。
# TWRH_EXPORT_SCHEMA 是停損開關（新版驗收沒過、當月照舊版出）；2026 年度包用 0.3
DEFAULT_SCHEMA = environ.get('TWRH_EXPORT_SCHEMA') or '1.1'
# 1.1 的月包併入臉書租屋社團的列。TWRH_EXPORT_FB=0（或 --no-fb）＝只出 591 的列，給臉書那一段
# 出事、要先把 591 出貨時用
FB_ENABLED = environ.get('TWRH_EXPORT_FB', '1') != '0'
# 臉書列併不進去的 exit code：flow 的 export stage 認它——月包沒出，但不擋當天的爬取
EXIT_FB_FAILED = 4

# TODO: uniq support postgres only

class Command(BaseCommand):
    help = 'Export house data by given time range'
    default_export_dir = 'tw-rental-data'
    # twrhctl/commands/ → twrh-dataset/datas（同 Django 版位置）；TWRHCTL_EXPORT_ZIP_DIR 覆寫給平行比對
    zip_dir = environ.get('TWRHCTL_EXPORT_ZIP_DIR') or path.join(
        path.dirname(path.realpath(__file__)), '../../datas')

    def parse_date(self, input):
        try: 
            return timezone.make_aware(datetime.strptime(input, '%Y%m%d'))
        except ValueError:
            raise argparse.ArgumentTypeError('Invalid date string: {}'.format(input))

    def add_arguments(self, parser):
        parser.add_argument(
            '-p',
            '--periodic-export',
            dest='is_periodic',
            default=False,
            const=True,
            nargs='?',
            help='perform periodic export'
        )

        parser.add_argument(
            '-u',
            '--unique',
            default=False,
            const=True,
            nargs='?',
            help='remove duplicated item or not'
        )

        parser.add_argument(
            '-e',
            '--enum',
            default=False,
            const=True,
            nargs='?',
            help='print enumeration or not'
        )

        parser.add_argument(
            '-f',
            '--from',
            dest='from_date',
            default=None,
            type=self.parse_date,
            help='from date, format: YYYYMMDD, default today'
        )

        parser.add_argument(
            '-t',
            '--to',
            dest='to_date',
            default=None,
            type=self.parse_date,
            help='to date, format: YYYYMMDD, default today'
        )

        parser.add_argument(
            '-o',
            '--outfile',
            default='rental_house',
            help='output file name, without postfix(.csv)'
        )

        parser.add_argument(
            '-j',
            '--json',
            default=False,
            const=True,
            nargs='?',
            help='export json or not, each top region will be put in seperated files'
        )

        parser.add_argument(
            '-b6',
            '--big6',
            default=False,
            const=True,
            nargs='?',
            help='only export 六都'
        )

        parser.add_argument(
            '--both',
            default=False,
            const=True,
            nargs='?',
            help='do all in one'
        )

        parser.add_argument(
            '--source',
            default='snapshot',
            choices=['db', 'snapshot'],
            help='S3a：db＝讀 House（現行）；snapshot＝讀 4c 的 snapshot 分區'
        )

        parser.add_argument(
            '--schema',
            default=DEFAULT_SCHEMA,
            choices=['0.3', '1.0', '1.1'],
            help='公開資料集版本：1.1（預設，202701 起）、1.0（202612 與 2026Q4）或 0.3（舊欄位表，年度包用）'
        )

        parser.add_argument(
            '--no-fb',
            action='store_true',
            help='1.1：不併入臉書租屋社團的列（同 TWRH_EXPORT_FB=0）'
        )

        parser.add_argument('--fb-packs', help='1.1：臉書日包的本機目錄（預設讀 TWRH_RAW_BUCKET 的 raw/fb-rental/）')
        parser.add_argument('--fb-extract', help='1.1：臉書抽取結果的本機目錄（預設讀 bucket 的 fbrental/extract/）')

        parser.add_argument(
            '--no-upload',
            action='store_true',
            help='1.0 的價格帳檢查點只寫本地、不上 S3（本機重放用）'
        )

        parser.add_argument(
            '-01',
            '--01-instead-of-truefalse',
            dest='use_01',
            default=False,
            const=True,
            nargs='?',
            help='use T/F to express boolean value in csv, instead of 1/0'
        )

    def target_now(self):
        """今天零點，吃 go.sh 的 TWRH_TARGET_DATE 日期釘選。

        export 過去不吃它是既有 caveat（dx-roadmap backlog）——補跑過去日期的
        pipeline 時，export 會落在真實當天而非目標日。補上後與
        rental.models / persist_queue / statscheck 的日期語意一致。
        """
        override = environ.get('TWRH_TARGET_DATE')
        if override:
            return timezone.make_aware(datetime.strptime(override, '%Y-%m-%d'))
        return timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)

    def handle_manual(self, **options):
        need_uniq = options['unique'] is not False
        print_enum = options['enum'] is not False
        want_json = options['json'] is not False
        use_tf = options['use_01'] is not True
        big6 = options['big6'] is not False
        from_date = options['from_date']
        to_date = options['to_date']
        all_in_one = options['both'] is not False

        if from_date is None:
            from_date = self.target_now()

        if to_date is None:
            to_date = self.target_now()

        if from_date > to_date:
            from_date, to_date = to_date, from_date

        to_date += timedelta(days=1)

        source = options['source']
        schema = options['schema']
        upload = not options['no_upload']

        if all_in_one:
          self.export_everything(from_date, to_date, options['outfile'], source=source,
                                 schema=schema, upload=upload, fb=self.fb_options(options),
                                 # --both 的窗比 -t 多一天（這裡的 to_date 已 +1、
                                 # export_everything 再 +1 當排他上界）——0.3 起的既有行為
                                 last_day=to_date)
        else:
          if need_uniq:
              raise CommandError('-u（Deduplicated）只有 DB 路徑，twrhctl 不支援（去重交給 csv-aggregator）')
          else:
              # to_date 已是窗尾＋1 天（排他），帳的 as-of 是窗尾那天
              tool = RawExport(source=source, schema=schema,
                               ledger=lambda: self.price_ledger(schema, to_date - timedelta(days=1), upload),
                               relist=lambda: self.relist_links(schema, to_date - timedelta(days=1)))

          tool.print(
              from_date,
              to_date,
              print_enum=print_enum,
              only_big6=big6,
              outfile=options['outfile'],
              export_json=want_json,
              use_tf=use_tf
          )

    def is_end_of_sth(self):
        today = self.target_now().date()
        tomorrow = today + timedelta(days=1)

        is_end_of_month = today.month != tomorrow.month
        is_end_of_quarter = False
        is_end_of_year = False

        if is_end_of_month:
            is_end_of_quarter = today.month % 3 == 0
            is_end_of_year = today.month == 12

        return {
            'month': is_end_of_month,
            'quarter': is_end_of_quarter,
            'year': is_end_of_year
        }

    def price_ledger(self, schema, as_of, upload=True):
        '''1.0 的「首見月租金」「價格變動次數」要的價格帳（rental/pricehist.py），as-of 窗尾那天。
        帳建不起來不擋出貨：兩欄整欄 '-'（實驗中欄位），印 !!! 留給事後補。'''
        if schema not in ('1.0', '1.1'):
            return None
        from rental import pricehist
        as_of = as_of.date() if hasattr(as_of, 'date') else as_of
        bucket = environ.get('TWRH_RAW_BUCKET')
        try:
            return pricehist.build('591', as_of, read_bucket=bucket,
                                   upload_bucket=bucket if upload else None)
        except Exception as err:  # noqa: BLE001
            print('!!! 價格帳建不起來，「首見月租金」「價格變動次數」本次不出值：{!r}'.format(err))
            return None

    def relist_links(self, schema, as_of):
        '''1.1 的「疑似重刊自」「重刊次數」「重刊間隔天數」（rental/relist.py）：讀窗尾那天的總表算。
        總表拿不到或算不出來不擋出貨：三欄整欄 '-'（實驗中欄位），印 !!! 留給事後補。'''
        if schema != '1.1':
            return None
        from rental import artifacts, relist
        as_of = as_of.date() if hasattr(as_of, 'date') else as_of
        try:
            table = artifacts.latest_file('591', as_of.isoformat(), environ.get('TWRH_RAW_BUCKET'))
            if table is None:
                raise FileNotFoundError('沒有 {} 的總表'.format(as_of))
            links = relist.build(table)
            print('---- 重刊：{} 戶有前一則（總表 {}）----'.format(len(links), as_of))
            self.relist_ok = True
            return links
        except Exception as err:  # noqa: BLE001
            print('!!! 重刊算不出來，「疑似重刊自」「重刊次數」「重刊間隔天數」本次不出值：{!r}'.format(err))
            self.relist_ok = False
            return None

    @staticmethod
    def fb_options(options):
        '''臉書列的來源設定；None＝不併（--no-fb／TWRH_EXPORT_FB=0）。'''
        if options.get('no_fb') or not FB_ENABLED:
            return None
        return {'packs': options.get('fb_packs'), 'extract': options.get('fb_extract')}

    def append_fb(self, tmp_dir, prefix, tool, period, fb):
        '''1.1：把該月臉書租屋社團的列接到 591 的列後面。回 schema11.append_fb_rows 的 info。
        任何失敗都收成 CommandError(EXIT_FB_FAILED)：月包不出（不拿少了一個來源的包默默出貨）、
        發 Slack；flow 看到這個 exit code 不擋當天的爬取。'''
        from rental import enums
        from twrhctl.commands.fbdaily import notify
        from twrhctl.export import schema11
        try:
            if len(period) != 7:
                raise ValueError('臉書的列只能整月併入，這次的期間是 {}'.format(period))
            from fbrental import monthly
            if fb.get('packs') or fb.get('extract'):
                if not (fb.get('packs') and fb.get('extract')):
                    raise ValueError('--fb-packs 與 --fb-extract 要一起給')
                source = monthly.DirSource(fb['packs'], fb['extract'])
            else:
                bucket = environ.get('TWRH_RAW_BUCKET')
                if not bucket:
                    raise ValueError('沒有臉書資料的來源：設 TWRH_RAW_BUCKET，或給 --fb-packs／--fb-extract')
                source = monthly.S3Source(bucket)
            info = schema11.append_fb_rows(
                path.join(tmp_dir, '{}-raw.csv'.format(prefix)), path.join(tmp_dir, '{}-raw.json'.format(prefix)),
                [h.zh for h in tool.headers], period.replace('-', ''), source, schema11.enum_regions(enums))
            if not info['rows']:
                raise ValueError('{} 沒有任何臉書列（有抽取結果的日包 {} 天、還沒抽取的 {} 天）'.format(
                    period, len(info['dates']), len(info['not_extracted'])))
        except Exception as err:  # noqa: BLE001
            text = ':warning: {} 月包沒出：臉書租屋社團的列併不進去（{!r}）\n修好後重跑 `twrhctl export -p`；' \
                   '要先只出 591 的列：加 `--no-fb`'.format(period, err)
            print('!!! ' + text, flush=True)
            notify(text, print)
            raise CommandError('臉書列併入失敗', returncode=EXIT_FB_FAILED)
        tool.vendor_stats[info['vendor']] = info['rows']
        tool.vendor_stats['_total'] += info['rows']
        return info

    def write_meta(self, tmp_dir, tool, period, kind='raw', schema='1.0', fb_info=None):
        '''schema 1.0 起：zip 內附 `_meta.json`（版本、列數、欄位狀態；§3.2）。'''
        from twrhctl.export import schema10, schema11
        from rental import vendors as vendor_registry
        parser_versions = None
        if tool.window is not None and tool.window.parser_versions:
            # parser 版本只屬於爬蟲來源（vendor 登錄裡的）；臉書的列沒有
            crawled = {ref.name for ref in vendor_registry.all()}
            parser_versions = {name: tool.window.parser_versions
                               for name in tool.vendor_stats if name in crawled}
        known_issues, vendor_extra = [], None
        if fb_info:
            known_issues = list(schema11.FB_KNOWN_ISSUES)
            if fb_info['not_extracted']:
                known_issues.append('臉書租屋社團的列：缺 {} 的日包（出貨時還沒有抽取結果）'.format(
                    '、'.join(fb_info['not_extracted'])))
            vendor_extra = {fb_info['vendor']: {'posts': fb_info['posts'],
                                                'packs': [fb_info['dates'][0], fb_info['dates'][-1]]}}
        elif schema == '1.1':
            known_issues = ['本期沒有臉書租屋社團的列']
        if schema == '1.1' and getattr(self, 'relist_ok', None) is False:
            known_issues.append('本期「疑似重刊自」「重刊次數」「重刊間隔天數」沒有值（出貨時算不出來）')
        meta = schema10.build_meta(kind, period, timezone.localtime(), tool.vendor_stats,
                                   tool.headers, parser_versions=parser_versions,
                                   known_issues=known_issues, version=schema, vendor_extra=vendor_extra)
        with open(path.join(tmp_dir, '_meta.json'), 'w', encoding='utf-8') as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=1)

    def zip_everything(self, tmp_dir, prefix, type='raw'):
        zip_name = path.join(self.zip_dir, '[{}][CSV][{}] TW-Rental-Data.zip'.format(prefix, type.capitalize()))
        csv_postfix = list(map(lambda name: '-{}{}'.format(type, name), ['-01.csv', '-01.json', '.csv', '.json']))
        with ZipFile(zip_name, 'w', compression=ZIP_DEFLATED) as zip:
            meta_path = path.join(tmp_dir, '_meta.json')
            if path.isfile(meta_path):
                zip.write(meta_path, arcname=path.join(self.default_export_dir, '_meta.json'))
            for postfix in csv_postfix:
                filename = '{}{}'.format(prefix, postfix)
                filepath = path.join(tmp_dir, filename)
                if path.isfile(filepath):
                    zip.write(filepath, arcname=path.join(self.default_export_dir, filename))

        for postfix in csv_postfix:
            filename = '{}{}'.format(prefix, postfix)
            filepath = path.join(tmp_dir, filename)
            if path.isfile(filepath):
                remove(filepath)

        zip_name = path.join(self.zip_dir, '[{}][JSON][{}] TW-Rental-Data.zip'.format(prefix, type.capitalize()))
        with ZipFile(zip_name, 'w', compression=ZIP_DEFLATED) as zip:
            for f in listdir(tmp_dir):
                zip.write(path.join(tmp_dir, f), arcname=path.join(self.default_export_dir, f))

    def export_everything(self, from_date, to_date, prefix, source='db', schema='0.3',
                          upload=True, last_day=None, fb=None):
        # last_day＝窗內最後一個日曆日（價格帳的 as-of、_meta 的 period）。periodic 傳進來的
        # to_date 就是它；--both 傳的是已 +1 的排他上界，由呼叫端另給（下面再 +1 是 0.3 起的
        # 既有行為：SnapshotWindow 逐日找檔，多出來那天沒有檔就略過）
        last_day = last_day or to_date

        to_date += timedelta(days=1)
        tmp_dir = mkdtemp()
        outfile_prefix = path.join(tmp_dir, prefix)

        print('#### Export everything in {} (schema {}) ####'.format(prefix, schema))
        # uniq = UniqExport()
        raw = RawExport(source=source, schema=schema,
                        ledger=lambda: self.price_ledger(schema, last_day, upload),
                        relist=lambda: self.relist_links(schema, last_day))

        # export tf raw + json
        raw.print(
            from_date,
            to_date,
            print_enum=False,
            outfile='{}-raw'.format(outfile_prefix)
        )

        if schema in ('1.0', '1.1'):
            period = self.period_of(from_date, last_day)
            fb_info = None
            if schema == '1.1' and fb is not None:
                try:
                    fb_info = self.append_fb(tmp_dir, prefix, raw, period, fb)
                except CommandError:
                    shutil.rmtree(tmp_dir)
                    raise
            self.write_meta(tmp_dir, raw, period, schema=schema, fb_info=fb_info)
        self.zip_everything(tmp_dir, prefix, 'raw')
        shutil.rmtree(tmp_dir)

        # skip uniq export as we have aggregator now~~~
        # # export tf uniq + json
        # tmp_dir = mkdtemp()
        # outfile_prefix = path.join(tmp_dir, prefix)

        # uniq.print(
        #     from_date,
        #     to_date,
        #     print_enum=False,
        #     outfile='{}-deduplicated'.format(outfile_prefix),
        #     export_json=True
        # )

        # self.zip_everything(tmp_dir, prefix, 'deduplicated')
        # shutil.rmtree(tmp_dir)

    @staticmethod
    def period_of(from_date, last_date):
        '''`_meta.json` 的 period：整月窗寫 YYYY-MM，其餘寫起訖日。'''
        first, last = from_date.date(), last_date.date()
        if first.day == 1 and (last + timedelta(days=1)).day == 1 \
                and (first.year, first.month) == (last.year, last.month):
            return first.strftime('%Y-%m')
        return '{}..{}'.format(first.isoformat(), last.isoformat())

    def handle_periodic(self, source='db', schema='0.3', fb=None):
        today = self.target_now()

        # 每月 1 日出「上個月」（2026-09-07）。S3a 起來源是 snapshot 分區、日期顯式，
        # flow 把它排在 snapshotfinal／latest 之後、爬取之前（2026-10-01）：要的是上月最後一天
        # 的 final snapshot，那一份在 1 日這場的 snapshotfinal stage 才摺出來（含最後一天全天
        # 的 sweep）。DB 路徑（回退）讀的是 House 現況，此刻已含 1 日的 list——回退期間
        # 剛好跨月時要手動 -f/-t 補。
        if today.day != 1:
            return

        last_month_end = (today - timedelta(days=1)).date()
        last_month_start = last_month_end.replace(day=1)
        month_prefix = last_month_start.strftime('%Y%m')
        self.export_everything(
            timezone.make_aware(datetime.combine(last_month_start, datetime.min.time())),
            timezone.make_aware(datetime.combine(last_month_end, datetime.min.time())),
            month_prefix, source=source, schema=schema, fb=fb)

        # don't do quarterly & annual export during periodic task,
        # as this task has to be run in a more powerful instance
        # quarterly export
        # if end_of_sth['quarter']:
        #     # we are at the end of quarter, no month underflow :)
        #     quarter_ago = today.replace(month=today.month-2, day=1)
        #     quarter_prefix = '{}Q{}'.format(today.year, int(today.month/3))
        #     self.export_everything(quarter_ago, today, quarter_prefix)

        # annual export
        # if end_of_sth['year']:
        #     year_ago = today.replace(month=1, day=1)
        #     year_prefix = '{}'.format(today.year)
        #     self.export_everything(year_ago, today, year_prefix)

    def handle(self, *args, **options):
        if options['source'] != 'snapshot':
            raise CommandError('--source db 需要 DB，twrhctl 只有 snapshot 路徑')
        is_periodic = options['is_periodic'] is not False

        if is_periodic:
            self.handle_periodic(source=options['source'], schema=options['schema'],
                                 fb=self.fb_options(options))
        else:
            self.handle_manual(**options)
