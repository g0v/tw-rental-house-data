#!/usr/bin/env python
'''重出已發布的 Raw 包：訂正押金類型／月數／金額（2026-11-17 事件，rental/depositfix.py）。

    poetry run python tools/fix_deposit_packs.py --pack "<Raw zip>" --parsed <parsed 分區目錄> \\
        --as-of 2026-11-30 --out <輸出目錄> [--note "..."]

<parsed 分區目錄>/<date>/<run>.parquet 是 S3 `parsed/591/` sync 回來的樣子。每一戶取 as-of（含）以前
最後一次 detail 的押金原文；包裡「押金類型＝其他」而原文是面議或定額的列改掉三欄，其餘一個 byte 不動
（逐欄位原樣替換，不重新序列化整份 CSV）。免押金在這些版本仍是「其他」。zip 其他成員照搬；有 `_meta.json` 的
更新 generated_at 並加一筆 revisions。只產出檔案，不上傳。
'''
import argparse
import csv
import glob
import io
import json
import os
import re
import sys
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone

import pyarrow.parquet as pq

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'django'))
from rental import depositfix  # noqa: E402

TEXT = re.compile(r'"deposit": "((?:[^"\\]|\\.)*)"')
TAIPEI = timezone(timedelta(hours=8))
LABEL = {depositfix.FIXED: '定額', depositfix.NEGOTIABLE: '面議'}


def last_texts(parsed_dir, as_of):
    '''house_id → as-of 以前最後一次 detail 的押金原文。'''
    out = {}
    for day in sorted(os.listdir(parsed_dir)):
        if day > as_of:
            break
        for path in sorted(glob.glob(os.path.join(parsed_dir, day, '*.parquet'))):
            pf = pq.ParquetFile(path)
            if 'vendor_extra' not in pf.schema_arrow.names:
                continue
            for batch in pf.iter_batches(batch_size=4000, columns=['vendor_house_id', 'vendor_extra']):
                ids, extras = batch.column(0).to_pylist(), batch.column(1)
                for i, house_id in enumerate(ids):
                    text = extras[i].as_py()
                    found = TEXT.search(text) if text else None
                    if found:
                        out[house_id] = json.loads('"' + found.group(1) + '"')
    return out


def split_raw(line):
    '''一行 CSV → 各欄的原始寫法（引號照留），好讓沒改的欄位一個 byte 不動。'''
    tokens, start, quoted = [], 0, False
    for i, ch in enumerate(line):
        if ch == '"':
            quoted = not quoted
        elif ch == ',' and not quoted:
            tokens.append(line[start:i])
            start = i + 1
    tokens.append(line[start:])
    return tokens


def unquote(token):
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return token[1:-1].replace('""', '"')
    return token


def requote(old, value):
    '''新值照原欄位的寫法：原本有引號就加引號。'''
    return '"{}"'.format(value) if old.startswith('"') else value


def fmt(value):
    return '-' if value is None else str(value)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--pack', required=True)
    ap.add_argument('--parsed', required=True)
    ap.add_argument('--as-of', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--note', default='押金類型、押金月數、押金金額訂正（面議與定額原被歸成其他）')
    args = ap.parse_args()

    texts = last_texts(args.parsed, args.as_of)
    os.makedirs(args.out, exist_ok=True)
    target = os.path.join(args.out, os.path.basename(args.pack))
    stats = Counter()
    with zipfile.ZipFile(args.pack) as src, zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename.endswith('-raw.csv'):
                original = data.decode('utf-8')
                lines = original.split('\n')        # 這些欄位都沒有換行（驗：每行欄數相同）
                head = split_raw(lines[0].rstrip('\r'))
                names = [unquote(token) for token in head]
                hid, kind, months, amount, price = (names.index(name) for name in (
                    '物件編號', '押金類型', '押金月數', '押金金額', '月租金'))
                n_rows = 0
                for n in range(1, len(lines)):
                    line = lines[n]
                    if not line.strip('\r'):
                        continue
                    n_rows += 1
                    cr = '\r' if line.endswith('\r') else ''
                    tokens = split_raw(line[:len(line) - len(cr)])
                    assert len(tokens) == len(head), '第 {} 行欄數不對'.format(n + 1)
                    if unquote(tokens[kind]) != str(depositfix.OTHER):
                        continue
                    stats['其他'] += 1
                    text = texts.get(unquote(tokens[hid]))
                    if text is None:
                        stats['沒有原文（維持其他）'] += 1
                        continue
                    try:
                        rent = float(unquote(tokens[price]))
                    except ValueError:
                        rent = None
                    fixed = depositfix.correct(text, rent)
                    if fixed is None:
                        stats['原文不是面議或定額（維持其他）'] += 1
                        continue
                    for column, value in zip((kind, months, amount), (str(fixed[0]), fmt(fixed[1]), fmt(fixed[2]))):
                        tokens[column] = requote(tokens[column], value)
                    lines[n] = ','.join(tokens) + cr
                    stats['改成' + LABEL[fixed[0]]] += 1
                rows = [None] * (n_rows + 1)
                data = '\n'.join(lines).encode('utf-8')
                stats['總列數'] = len(rows) - 1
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
