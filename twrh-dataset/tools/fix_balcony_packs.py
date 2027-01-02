#!/usr/bin/env python
'''重出已發布的 Raw 包：訂正陽台數與格局編碼（2026-12-28 事件，rental/balconyfix.py）。

    poetry run python tools/fix_balcony_packs.py --pack "<Raw zip>" --snapshots <snapshot 目錄> \\
        --from 2026-12-28 --to 2026-12-31 --out <輸出目錄> [--note "..."]

<snapshot 目錄>/<date>.parquet 是重摺之後的 snapshot（S3 `snapshot/591/` sync 回來的樣子）。每一戶取
--from..--to 之間最後一次出現的那一列；包裡「陽台數＝0」而重摺後大於 0 的列改掉陽台數、格局編碼，
1.0 起的包連「重複物件群組編碼」一起重算（它的組件含格局編碼），
其餘一個 byte 不動（逐欄位原樣替換，不重新序列化整份 CSV）。zip 其他成員照搬；有 `_meta.json` 的
更新 generated_at 並加一筆 revisions。只產出檔案，不上傳。
'''
import argparse
import json
import os
import sys
import zipfile
from collections import Counter
from datetime import date, datetime, timedelta

import pyarrow.parquet as pq

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fix_deposit_packs import TAIPEI, requote, split_raw, unquote  # noqa: E402
from rental import dupkey  # noqa: E402  （fix_deposit_packs 已把 django/ 放進 sys.path）


def last_values(snapshot_dir, start, end):
    '''house_id → (陽台數, 格局編碼, 重複物件群組編碼)：期間內最後一次出現在 snapshot 的那一列。
    群組編碼的組件含格局編碼，所以要跟著重算（rental/dupkey.py，與匯出同一份實作）。'''
    out = {}
    columns = ['vendor_house_id', 'n_balcony'] + list(dupkey.KEY_COLS)
    day = date.fromisoformat(start)
    while day <= date.fromisoformat(end):
        path = os.path.join(snapshot_dir, day.isoformat() + '.parquet')
        for row in pq.read_table(path, columns=columns).to_pylist():
            out[str(row['vendor_house_id'])] = (
                row['n_balcony'], row['apt_feature_code'], dupkey.dup_key(row))
        day += timedelta(days=1)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--pack', required=True)
    ap.add_argument('--snapshots', required=True)
    ap.add_argument('--from', dest='start', required=True)
    ap.add_argument('--to', dest='end', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--note', default='陽台數、格局編碼訂正（2026-12-28 起抓到的物件頁，陽台數原被記成 0）')
    args = ap.parse_args()

    values = last_values(args.snapshots, args.start, args.end)
    os.makedirs(args.out, exist_ok=True)
    target = os.path.join(args.out, os.path.basename(args.pack))
    stats = Counter()
    with zipfile.ZipFile(args.pack) as src, zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename.endswith('-raw.csv'):
                lines = data.decode('utf-8').split('\n')   # 這些欄位都沒有換行（驗：每行欄數相同）
                head = split_raw(lines[0].rstrip('\r'))
                names = [unquote(token) for token in head]
                hid, balcony = names.index('物件編號'), names.index('陽台數')
                code = next(i for i, name in enumerate(names) if name.startswith('格局編碼'))
                group = names.index('重複物件群組編碼') if '重複物件群組編碼' in names else None   # 1.0 起才有
                for n in range(1, len(lines)):
                    line = lines[n]
                    if not line.strip('\r'):
                        continue
                    stats['總列數'] += 1
                    cr = '\r' if line.endswith('\r') else ''
                    tokens = split_raw(line[:len(line) - len(cr)])
                    assert len(tokens) == len(head), '第 {} 行欄數不對'.format(n + 1)
                    fixed = values.get(unquote(tokens[hid]))
                    if fixed is None:
                        continue
                    if unquote(tokens[balcony]) != '0' or not fixed[0]:
                        # 沒被這次事件影響的列：順便核對群組編碼算得出同一個值（重算方法的驗證）
                        if group is not None and unquote(tokens[balcony]) == str(fixed[0]):
                            same = unquote(tokens[group]) == (fixed[2] or '-')
                            stats['未動的列群組編碼' + ('相符' if same else '不符')] += 1
                        continue
                    tokens[balcony] = requote(tokens[balcony], str(fixed[0]))
                    stats['陽台數訂正'] += 1
                    if unquote(tokens[code]) != '-' and fixed[1] and unquote(tokens[code]) != '_' + fixed[1]:
                        tokens[code] = requote(tokens[code], '_' + fixed[1])
                        stats['格局編碼訂正'] += 1
                        if group is not None and fixed[2] and unquote(tokens[group]) != fixed[2]:
                            tokens[group] = requote(tokens[group], fixed[2])
                            stats['群組編碼訂正'] += 1
                    lines[n] = ','.join(tokens) + cr
                data = '\n'.join(lines).encode('utf-8')
            elif os.path.basename(info.filename) == '_meta.json':
                meta = json.loads(data)
                now = datetime.now(TAIPEI).isoformat(timespec='seconds')
                meta.setdefault('revisions', []).append({'at': now, 'note': args.note})
                meta['generated_at'] = now
                data = json.dumps(meta, ensure_ascii=False, indent=2).encode('utf-8')
            dst.writestr(info, data)
    print(os.path.basename(args.pack), dict(stats))
    print(target)


if __name__ == '__main__':
    main()
