#!/usr/bin/env python3
'''schema 1.0：替聚合產物（單月 Deduplicated、跨月 Raw／Deduplicated）寫 zip 內的 `_meta.json`。

    meta.py --kind deduplicated --csv result/deduplicated.csv --out tw-rental-data/_meta.json \\
            [--period 2026-Q4] <來源月包的 _meta.json>...
    meta.py --version-of <來源月包的 _meta.json>...     # 只印版本；各包不一致 exit 3

版本、說明頁網址照來源月包；列數與各平台列數由產物 CSV 實算；欄位狀態：與月包同名的欄
沿用月包的狀態，聚合自己產生的欄（重複物件數、常見約略地點…）依下表。只用標準函式庫。
'''
import argparse
import csv
import json
import sys
from datetime import datetime, timedelta, timezone

# 聚合產生的欄 → 它的狀態跟著哪一個月包欄；None＝聚合自有（0.3 就有的算穩定）
DERIVED_FROM = {
    '重複物件數': None, '最大物件編號': None, '最小物件編號': None,
    '最大物件首次發現時間': None, '最小物件首次發現時間': None,
    '常見約略地點_x': '約略地點_x', '常見約略地點_y': '約略地點_y',
    '房屋曾出租過': '房屋出租狀態', '最後出租時間': '出租大約時間',
    '最大出租所費天數': '出租所費天數', '常見刊登者編碼': '刊登者編碼',
    '最早刊登平台刊登時間': '刊登平台刊登時間', '最大價格變動次數': '價格變動次數',
    '最大在架天數': '在架天數', '最大照片數': '照片數', '最大重刊次數': '重刊次數',
}
EXPERIMENTAL = {'最低月租金', '最高月租金', '刊登者數'}   # 1.0 的 Deduplicated 新增


def version_of(paths):
    '''來源月包的 dataset_version；不一致就說明並 exit 3（呼叫的腳本當成「這一期不能併」）。'''
    versions = set()
    for path in paths:
        with open(path, encoding='utf-8') as fh:
            versions.add(str(json.load(fh).get('dataset_version')))
    if len(versions) != 1:
        sys.stderr.write('!!! 來源月包的 dataset_version 不一致：{}\n'.format(sorted(versions)))
        sys.exit(3)
    return versions.pop()


def field_status(header, source_fields):
    out = {}
    for name in header:
        if name in source_fields:
            out[name] = source_fields[name]
        elif name in EXPERIMENTAL:
            out[name] = {'status': 'experimental'}
        elif DERIVED_FROM.get(name):
            out[name] = source_fields.get(DERIVED_FROM[name], {'status': 'stable'})
        else:
            out[name] = {'status': 'stable'}
    return out


def main():
    if len(sys.argv) > 2 and sys.argv[1] == '--version-of':
        print(version_of(sys.argv[2:]))
        return
    ap = argparse.ArgumentParser()
    ap.add_argument('--kind', required=True, choices=['raw', 'deduplicated'])
    ap.add_argument('--csv', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--period')
    ap.add_argument('sources', nargs='+')
    args = ap.parse_args()

    sources = []
    for path in args.sources:
        with open(path, encoding='utf-8') as fh:
            sources.append(json.load(fh))
    sources.sort(key=lambda m: m.get('period', ''))
    versions = {m.get('dataset_version') for m in sources}
    if len(versions) != 1:
        sys.exit('!!! 來源月包的 dataset_version 不一致：{}'.format(sorted(map(str, versions))))
    base = sources[-1]

    vendors, rows = {}, 0
    with open(args.csv, encoding='utf-8', newline='') as fh:
        reader = csv.reader(fh)
        header = next(reader)
        at = header.index('租屋平台')
        for row in reader:
            rows += 1
            vendors[row[at]] = vendors.get(row[at], 0) + 1

    meta = {
        'dataset_version': base['dataset_version'],
        'encoding': 'utf-8',
        'kind': args.kind,
        'period': args.period or base['period'],
        'generated_at': datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds'),
        'vendors': {name: {'rows': n} for name, n in sorted(vendors.items())},
        'rows': rows,
        'source_packs': [{'period': m.get('period'), 'rows': m.get('rows'),
                          'generated_at': m.get('generated_at')} for m in sources],
        'schema_url': base['schema_url'],
        'codebook_url': base['codebook_url'],
        'fields': field_status(header, base.get('fields', {})),
        'known_issues': base.get('known_issues', []),
    }
    with open(args.out, 'w', encoding='utf-8') as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1)
    print('_meta.json: {} {} rows={}'.format(meta['kind'], meta['period'], rows))


if __name__ == '__main__':
    main()
