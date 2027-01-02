'''日包 → 可查詢的表（parquet）：貼文原文（raw）與熱度追蹤（heat）各一檔。

日包是 zip，查詢引擎（ask-twrh/dataquery）讀不到裡面；這裡把兩份 jsonl 原樣攤成固定欄位的 parquet，
放在 fbrental/posts/<包名>/。固定 schema＝跨日合併讀不會因為某天整欄是空的而型別對不上；
上游多給的欄位收進 extra（JSON 字串），不丟。純函數，不碰 S3。'''
import json
import os

import pyarrow as pa
import pyarrow.parquet as pq

S, I, F = pa.string(), pa.int64(), pa.float64()

RAW_FIELDS = [
    ('post_id', S), ('group_id', S), ('group_name', S), ('poster_expectation', S),
    ('creation_time', I), ('posted_at', S), ('permalink', S),
    ('text', S), ('shared_text', S), ('shared_text_source', S),
    ('reactions', I), ('comments', I),
    ('author_id', S), ('author_name', S), ('media_type', S), ('thumbnail_url', S),
]
HEAT_FIELDS = [
    ('post_id', S), ('group_id', S), ('group_name', S), ('posted_at', S),
    ('snapshot_at', S), ('age_hours', F), ('snapshot_kind', S), ('first_pack_date', S),
    ('n_reactions', I), ('n_comments_displayed', I), ('n_shares', I),
    ('status', S), ('closed_reason', S), ('closed_detected_at', S),
    ('comment_directions', S), ('text_sha256', S), ('text_if_changed', S),
]
OUTPUTS = ('raw.parquet', 'heat.parquet')      # heat 最後寫：它在＝這包做完了


def _coerce(value, kind):
    if value is None:
        return None
    if kind is S:
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    try:
        return int(value) if kind is I else float(value)
    except (TypeError, ValueError):
        return None


def to_table(rows, fields, pack_name):
    known = {name for name, _ in fields}
    columns = {name: [] for name, _ in fields}
    extras = []
    for row in rows:
        for name, kind in fields:
            columns[name].append(_coerce(row.get(name), kind))
        extra = {k: v for k, v in row.items() if k not in known}
        extras.append(json.dumps(extra, ensure_ascii=False) if extra else None)
    arrays = [pa.array(columns[name], type=kind) for name, kind in fields]
    arrays.append(pa.array([pack_name] * len(extras), type=S))
    arrays.append(pa.array(extras, type=S))
    return pa.Table.from_arrays(arrays, names=[name for name, _ in fields] + ['pack', 'extra'])


def write(day, out_dir, pack_name):
    '''day：pack.Pack。回 {檔名: 列數}。'''
    os.makedirs(out_dir, exist_ok=True)
    counts = {}
    for fname, rows, fields in (('raw.parquet', day.raw_rows(), RAW_FIELDS),
                                ('heat.parquet', day.heat_rows(), HEAT_FIELDS)):
        table = to_table(rows, fields, pack_name)
        pq.write_table(table, os.path.join(out_dir, fname), compression='zstd')
        counts[fname] = table.num_rows
    return counts
