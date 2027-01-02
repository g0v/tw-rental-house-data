#!/usr/bin/env python
'''站方改版偵測的重放／回補（rental/drift.py）：從 parsed 分區算每天的 drift manifest，逐日和前幾天比。

    poetry run python tools/drift_replay.py --from 2026-12-05 --to 2027-01-01 \\
        --artifact-dir ~/.cache/artifacts --out /tmp/drift [--vendor 591] [--history 14]

讀 <artifact-dir>/parsed/<vendor>/<date>/*.parquet（sync-dev-data.sh 拉回來的樣子），寫
<out>/<date>/drift.json（已存在就沿用，不重算），再印每天的變化清單。用途：改門檻前先看過去幾週
會不會誤報、事件那天會不會亮；新上線時替過去的日子補 drift.json（補出來的檔要不要上傳另外決定）。
只讀本機檔、只寫 --out。
'''
import argparse
import glob
import json
import os
import sys
from datetime import date, timedelta

import pyarrow.parquet as pq

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'django'))
from rental import drift  # noqa: E402

OPENED = 0


def build(day_dir, date_str):
    shape = drift.ShapeCounter()
    last = {}
    for path in sorted(glob.glob(os.path.join(day_dir, '*.parquet'))):
        for batch in pq.ParquetFile(path).iter_batches(batch_size=2000):
            for row in batch.to_pylist():
                extra = row.pop('vendor_extra', None)
                if row.get('deal_status') != OPENED:
                    continue
                shape.add(extra)
                prev = last.get(row['vendor_house_id'])
                if prev is None or (row.get('crawled_at') and prev.get('crawled_at')
                                    and row['crawled_at'] >= prev['crawled_at']):
                    last[row['vendor_house_id']] = row
    return {'schema_version': 1, 'stage': 'drift', 'date': date_str, 'source': 'replay',
            'values': drift.value_profile(list(last.values())), 'shape': shape.profile()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--from', dest='start', required=True)
    ap.add_argument('--to', dest='end', required=True)
    ap.add_argument('--artifact-dir', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--vendor', default='591')
    ap.add_argument('--history', type=int, default=14)
    ap.add_argument('--min-history', type=int, default=7)
    args = ap.parse_args()

    days, day = [], date.fromisoformat(args.start)
    while day <= date.fromisoformat(args.end):
        days.append(day.isoformat())
        day += timedelta(days=1)
    seen = []
    for date_str in days:
        target = os.path.join(args.out, date_str, 'drift.json')
        if os.path.exists(target):
            with open(target) as f:
                manifest = json.load(f)
        else:
            day_dir = os.path.join(os.path.expanduser(args.artifact_dir), 'parsed', args.vendor, date_str)
            if not os.path.isdir(day_dir):
                print('{}  沒有分區，跳過'.format(date_str))
                continue
            manifest = build(day_dir, date_str)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, 'w') as f:
                json.dump(manifest, f, ensure_ascii=False, indent=1, default=str)
        history = seen[-args.history:]
        line = '{}  n={:>6}  values {:>3} 項  shape {:>3} 項'.format(
            date_str, manifest['values']['n'], len(manifest['values']['shares']), len(manifest['shape']['shares']))
        if len(history) < args.min_history:
            print(line + '  （前面只有 {} 天，不比）'.format(len(history)))
        else:
            found = [(block, d) for block in ('values', 'shape')
                     for d in drift.compare(manifest[block]['shares'], [h[block]['shares'] for h in history])]
            print(line + ('  ✓' if not found else '  ✗ {} 項變化'.format(len(found))))
            for block, d in found[:12]:
                print('      [{}] {} {}：{:.1%}（前幾天 {:.1%}）'.format(block, d['kind'], d['item'], d['today'], d['ref']))
        seen.append(manifest)


if __name__ == '__main__':
    main()
