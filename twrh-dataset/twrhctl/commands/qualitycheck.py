'''qualitycheck（twrhctl 版，無 Django；由 django 同名指令搬來，行為相同）。

原說明：qualitycheck：assertions.yaml × 當日 manifest ＝ 單一告警通道（1-2）。

取代（平行週後）：statscheck 的當日斷言＋Slack、fill-rate monitor 的
掉幅比對、distcheck 的分佈斷言。訊息格式統一為
`[stage] 斷言 id 觀測值 vs 門檻`，並附當日摘要。

exit code：0＝綠（advisory 不算紅）、1＝有硬斷言失敗。

Slack：紅燈每次都發；綠燈預設只在週一發一則週摘要（`--green-slack weekly`，
env TWRH_QUALITY_GREEN_SLACK；`daily`＝舊行為每天發、`never`＝不發）。2026-12 刊登者欄
連紅四天的訊息埋在每天的綠燈日報裡沒被看到——頻道裡平常沒有訊息，紅燈才顯眼。
紅燈另由 GitHub Actions 的 quality-watch 開 issue（docs/ops-triage.md）。
go.sh 對本指令不中止 pipeline（與 statscheck 慣例一致——資料已入庫，
出不出貨是月度 gate 的事）；queue 對帳的硬中止在 queuefinalize。
'''
import os
from datetime import date, datetime

import sentry_sdk
from twrhctl.base import BaseCommand, CommandError

from crawlerrequest import manifest_files, quality
from crawlerrequest import manifest_files as manifests   # load_manifest 同一支
from twrhctl.notify import send_slack


GREEN_MODES = ('weekly', 'daily', 'never')


class Command(BaseCommand):
    help = 'Assert quality/assertions.yaml against the day\'s manifests'

    def add_arguments(self, parser):
        parser.add_argument('--date', help='YYYY-MM-DD（預設 TWRH_TARGET_DATE／今天）')
        parser.add_argument('--assertions', help='assertions.yaml 路徑覆寫')
        parser.add_argument(
            '--no-slack', action='store_true', help='只印結果，不發 Slack')
        parser.add_argument(
            '--green-slack', choices=GREEN_MODES,
            help='綠燈時的 Slack：weekly（預設，週一發週摘要）／daily／never')

    def weekly_summary(self, date_str, assertions):
        '''週摘要（週一綠燈時發）：近 7 天哪幾天紅、紅在哪幾條，加一週的量。'''
        week = quality.week_overview(date_str, assertions)
        red = [(day, failed) for day, failed, _c in week if failed]
        missing = [day for day, failed, _c in week if failed is None]
        lines = ['• 區間: `{}` – `{}`'.format(week[0][0], week[-1][0])]
        if red:
            lines.append('• 紅燈 `{}` 天'.format(len(red)))
            lines += ['    – `{}`: {}'.format(day, ', '.join(failed)) for day, failed in red]
        else:
            lines.append('• 紅燈 `0` 天')
        if missing:
            lines.append('• ⚠️ 沒有 manifest: `{}`'.format(', '.join(missing)))
        for label, key in (('總爬取數', 'n_crawled'), ('新增', 'n_new_item'),
                           ('已關閉', 'n_closed'), ('已成交', 'n_dealt')):
            values = [c[key] for _d, _f, c in week if isinstance(c.get(key), (int, float))]
            if values:
                lines.append('• {}: 合計 `{}`（日 `{}`–`{}`）'.format(
                    label, sum(values), min(values), max(values)))
        return '\n'.join(lines)

    def summary(self, date_str):
        '''當日摘要（綠燈訊息用；取代 statscheck 的 ✅ 日報）。'''
        detail = manifests.load_manifest(date_str, 'detail') or {}
        listm = manifests.load_manifest(date_str, 'list') or {}
        snapshot = manifests.load_manifest(date_str, 'snapshot') or {}
        counts = detail.get('counts', {})
        capture = listm.get('capture', {})
        lines = [
            '• 總爬取數: `{}`'.format(counts.get('n_crawled', '?')),
            '• 已關閉: `{}` / 已成交: `{}` / 新增: `{}`'.format(
                counts.get('n_closed', '?'), counts.get('n_dealt', '?'),
                counts.get('n_new_item', '?')),
        ]
        if capture.get('ratio') is not None:
            lines.append('• list 完整度（確認開放）: `{}/{}` (`{:.1%}`)，待確認關閉 `{}`'.format(
                capture.get('n_confirmed_open_in_list', capture.get('n_open_in_list')),
                capture.get('n_confirmed_open', capture.get('n_open')),
                capture['ratio'], capture.get('n_pending_absent', '?')))
        n_synth = snapshot.get('counts', {}).get('n_synthesized')
        if n_synth:
            lines.append('• 合成快照: `{}`'.format(n_synth))
        deals = manifests.load_manifest(date_str, 'deals') or {}
        n_events = deals.get('counts', {}).get('n_events')
        if n_events is not None:
            lines.append('• 成交事件（deals stage）: `{}`，中位 n_day_deal `{}`'.format(
                n_events, deals.get('dist', {}).get('median_n_day_deal', '?')))
        checks_line = self.checks_line(date_str)
        if checks_line:
            lines.append(checks_line)
        return '\n'.join(lines)

    def checks_line(self, date_str):
        '''雙軌 advisory 對帳（flow 記在 checks.json）：日跑 run 的三項判定一行帶出；
        非 AGREE（DIFF／crashed）標 ⚠️——這是 Phase 4 切換階梯的門檻，不能無聲。'''
        runs = manifest_files.load_checks(date_str).get('runs', {})
        run = runs.get('run', {})
        if not run:
            return None
        parts = []
        warn = False
        for name in ('seedcheck', 'filequeuecheck', 'parsedcheck',
                     'snapshotcheck-final', 'snapshotcheck'):
            verdict = run.get(name, {}).get('verdict', '—')
            if verdict != 'AGREE':
                warn = True
            parts.append('{} `{}`'.format(name, verdict))
        sweeps_off = [rid for rid, checks in runs.items() if rid != 'run'
                      and any(c.get('verdict') != 'AGREE' for c in checks.values())]
        line = '• 雙軌對帳: ' + ' / '.join(parts)
        if sweeps_off:
            line += '，sweep 非 AGREE: `{}`'.format(', '.join(sorted(sweeps_off)))
            warn = True
        return ('⚠️ ' if warn else '') + line

    def handle(self, *_args, **options):
        if options['date']:
            try:
                datetime.strptime(options['date'], '%Y-%m-%d')
            except ValueError:
                raise CommandError('--date 需為 YYYY-MM-DD')
            date_str = options['date']
        else:
            date_str = os.environ.get(
                'TWRH_TARGET_DATE') or date.today().isoformat()

        results = quality.evaluate(date_str, options['assertions'])
        for r in results:
            print(r.line())

        failures = [r for r in results if not r.ok and not r.advisory]
        advisories = [r for r in results if not r.ok and r.advisory]

        if failures:
            body = '\n'.join('• ' + r.line() for r in failures)
            if advisories:
                body += '\n*advisory*\n' + '\n'.join(
                    '• ' + r.line() for r in advisories)
            checks_line = self.checks_line(date_str)
            if checks_line:
                body += '\n' + checks_line
            body += '\n_manifests/{}/_'.format(date_str)
            print('{}: {} hard failure(s), {} advisory'.format(
                date_str, len(failures), len(advisories)))
            sentry_sdk.capture_message(
                'qualitycheck {}: {} failures'.format(date_str, len(failures)))
            if not options['no_slack']:
                send_slack(body, is_error=True,
                           title='🔴 品質斷言失敗 - {}'.format(date_str))
            raise CommandError(
                '{} hard failure(s) on {}'.format(len(failures), date_str))

        body = self.summary(date_str)
        if advisories:
            body += '\n*advisory*\n' + '\n'.join(
                '• ' + r.line() for r in advisories)
        print('{}: all assertions green ({} advisory)'.format(
            date_str, len(advisories)))
        mode = options.get('green_slack') or os.environ.get(
            'TWRH_QUALITY_GREEN_SLACK') or 'weekly'
        if mode not in GREEN_MODES:
            mode = 'weekly'
        if options['no_slack'] or mode == 'never':
            return
        if mode == 'daily':
            send_slack(body, is_error=False,
                       title='📊 租屋爬蟲品質 - {}'.format(date_str))
        elif date.fromisoformat(date_str).weekday() == 0:
            weekly = self.weekly_summary(date_str, options['assertions'])
            send_slack(weekly + '\n*今日*\n' + body, is_error=False,
                       title='📊 租屋爬蟲週摘要 - {}'.format(date_str))
