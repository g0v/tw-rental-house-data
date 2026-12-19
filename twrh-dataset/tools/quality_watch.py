'''quality_watch：每日巡檢——對 sync 回來的 manifests 重跑斷言，紅燈時產出 issue 內文。

由 .github/workflows/quality-watch.yml 每天早上跑（雲上日跑之外的第二雙眼睛）：
雲上 qualitycheck 只在自己跑到 quality stage 時才發得出 Slack，而且訊息會被洗掉；
這裡從 repo 外面看 S3 上的 manifest——日跑沒跑完（當日 manifest 不存在）也是紅，
紅燈變成一張沒人關就一直開著的 issue，並標出每條斷言已連續紅幾天。

    aws s3 sync s3://<bucket>/manifests/ /tmp/manifests
    python tools/quality_watch.py --date 2026-12-19 --manifest-dir /tmp/manifests --out body.md

輸出：stdout 印各斷言；--out 寫 issue／留言內文（markdown）；有 $GITHUB_OUTPUT 時寫
`red=true|false` 與 `failed=<id,id>`。exit code 一律 0（紅不紅由輸出判斷；--exit-code 時紅＝1）。
只需 pyyaml（不需 poetry 環境）。
'''
import argparse
import os
import sys
from datetime import date as date_cls

BASE = os.path.dirname(os.path.realpath(__file__))
sys.path.append(os.path.join(BASE, '..', 'django'))

from crawlerrequest import quality  # noqa: E402

GREEN_MARK = '<!-- quality-watch:green -->'


def build(date_str, assertions=None, manifest_dir=None):
    '''回 (failures, advisories, streaks, body markdown)。'''
    results = quality.evaluate(date_str, assertions, manifest_dir)
    failures = quality.hard_failures(results)
    advisories = [r for r in results if not r.ok and r.advisory]
    streaks = quality.red_streaks(date_str, assertions, manifest_dir) if failures else {}
    if not failures:
        body = '{}\n`{}` 的品質斷言全綠（{} 條 advisory）。確認原因已處理後請關閉這張 issue。'.format(
            GREEN_MARK, date_str, len(advisories))
        return failures, advisories, streaks, body
    lines = ['### {} 品質斷言：{} 條硬失敗'.format(date_str, len(failures)), '',
             '| 斷言 | 連續紅燈 | 觀測 |', '|---|---|---|']
    for r in failures:
        lines.append('| `{}` | 第 {} 天 | {} |'.format(
            r.check_id, streaks.get(r.check_id, 1), r.message.replace('|', '\\|')))
    if advisories:
        lines += ['', '<details><summary>advisory（{} 條，不判紅）</summary>'.format(len(advisories)), '']
        lines += ['- `{}` {}'.format(r.check_id, r.message) for r in advisories]
        lines += ['', '</details>']
    lines += ['', '查法見 `docs/ops-triage.md`；資料來源 `manifests/{}/`。'.format(date_str)]
    return failures, advisories, streaks, '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--date', default=date_cls.today().isoformat())
    parser.add_argument('--assertions', help='assertions.yaml 路徑覆寫')
    parser.add_argument('--manifest-dir', help='manifests 目錄覆寫')
    parser.add_argument('--out', help='issue 內文輸出檔（markdown）')
    parser.add_argument('--exit-code', action='store_true', help='紅燈時 exit 1')
    options = parser.parse_args()

    failures, advisories, _streaks, body = build(
        options.date, options.assertions, options.manifest_dir)
    for r in failures + advisories:
        print(r.line())
    print('{}: {} hard failure(s), {} advisory'.format(
        options.date, len(failures), len(advisories)))
    if options.out:
        with open(options.out, 'w') as f:
            f.write(body + '\n')
    gh_out = os.environ.get('GITHUB_OUTPUT')
    if gh_out:
        with open(gh_out, 'a') as f:
            f.write('red={}\n'.format('true' if failures else 'false'))
            f.write('failed={}\n'.format(','.join(r.check_id for r in failures)))
    sys.exit(1 if failures and options.exit_code else 0)


if __name__ == '__main__':
    main()
