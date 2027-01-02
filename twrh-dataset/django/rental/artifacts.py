'''檔案分區的佈局與打包（Phase 4a／4b）。

樹（本機預設 twrh-dataset/artifacts；AWS 是 EFS /data/artifacts，
S3 同名前綴）：

    <artifact_dir>/scratch/<tree>/<vendor>/<date>/<run>.<host>.<pid>.jsonl   爬取行程直寫
    <artifact_dir>/list/<vendor>/<date>/<run>.jsonl.zst                       4a list stub
    <artifact_dir>/parsed/<vendor>/<date>/<run>.parquet                       4b parsed
    <artifact_dir>/deals/<vendor>/<date>/<run>.parquet                        4d deal events
    <artifact_dir>/snapshot/<vendor>/<date>.parquet                           4c snapshot（一天一檔）

一輪（flow run id：run／sweep-HHMM）一檔、**不做同日改寫**：sweep 每輪
自己的檔，讀取端 glob 整個日期目錄即當日全部。這是刻意與 rawpack
「同日聯集改寫日包」不同——避開覆蓋既有 S3 key 的整類事故
（2026-09-07）。同一 run 重跑（flow --from）才會與本地既有檔聯集。

寫入側：多 worker 各自 append 自己的 shard（單寫者、逐行 flush），
收尾 `manage.py artifactpack --tree list|parsed` 打成分區檔、上 S3、清
scratch。與 rental/raws.py 同理住在 django 樹（manage.py 行程看不到
crawler 套件）。
'''
import glob
import json
import os
import socket
import subprocess

from rental.raws import raw_dir, vendor_dirname  # noqa: F401
from rental import contracts

TREES = {
    'list': (contracts.LIST_STUB_FIELDS, 'jsonl.zst'),
    'parsed': (contracts.PARSED_FIELDS, 'parquet'),
    # 4d：deal591 成交事件，一輪一檔、事件全留（不去重）
    'deals': (contracts.DEAL_EVENT_FIELDS, 'parquet'),
}
# 4c：snapshot 不是 shard 打包而是摺疊產物——一天一檔 snapshot/<vendor>/<date>.parquet，
# 日跑先把昨日重摺成 final（輸入齊全）、再摺今日 provisional；final 覆寫 provisional
# 是這棵樹裡唯一刻意的同 key 覆寫（bucket 有 versioning）
SNAPSHOT_TREE = 'snapshot'
# S3c：全戶最新狀態總表 latest/<vendor>/daily/<date>.parquet（整張表、一天一檔、15 MB 級；
# lifecycle 14 天）＋ 每月 1 日另存 latest/<vendor>/monthly/<YYYY-MM>.parquet（永久檢查點）。
# 每日 delta 不另存：它就是當日 final snapshot 去掉 vendor_extra，已在 snapshot 樹裡
LATEST_TREE = 'latest'


def artifact_dir():
    '''預設跟 raws 同層（TWRH_RAW_DIR=/data/raws → /data/artifacts），
    不必為它多一個部署層 env。'''
    return os.environ.get(
        'TWRH_ARTIFACT_DIR',
        os.path.join(os.path.dirname(os.path.normpath(raw_dir())), 'artifacts'))


def run_id():
    '''flow 設 TWRH_RUN_ID（run／sweep-HHMM）；flow 之外的手動 scrapy 為 manual。'''
    return os.environ.get('TWRH_RUN_ID', 'manual')


def scratch_base():
    return os.path.join(artifact_dir(), 'scratch')


def scratch_dir(tree, vendor_short, date_str):
    return os.path.join(scratch_base(), tree, vendor_short, date_str)


def day_dir(tree, vendor_short, date_str):
    return os.path.join(artifact_dir(), tree, vendor_short, date_str)


def partition_path(tree, vendor_short, date_str, run):
    return os.path.join(day_dir(tree, vendor_short, date_str),
                        '{}.{}'.format(run, TREES[tree][1]))


def s3_key(tree, vendor_short, date_str, run):
    return '{}/{}/{}/{}.{}'.format(tree, vendor_short, date_str, run, TREES[tree][1])


class ShardWriter:
    '''一個行程對一個 (tree, vendor, date) 的 append-only jsonl shard。'''

    def __init__(self, tree):
        self.tree = tree
        self._files = {}

    def _handle(self, vendor_short, date_str):
        key = (vendor_short, date_str)
        if key not in self._files:
            target = scratch_dir(self.tree, vendor_short, date_str)
            os.makedirs(target, exist_ok=True)
            name = '{}.{}.{}.jsonl'.format(run_id(), socket.gethostname(), os.getpid())
            self._files[key] = open(os.path.join(target, name), 'a', encoding='utf-8')
        return self._files[key]

    def append(self, row):
        f = self._handle(row['vendor'], row['date'])
        f.write(json.dumps(row, ensure_ascii=False) + '\n')
        f.flush()

    def close(self):
        for f in self._files.values():
            f.close()
        self._files.clear()


# --- 讀 ---------------------------------------------------------------------

def _zstd_lines(path):
    proc = subprocess.Popen(['zstd', '-dcq', path], stdout=subprocess.PIPE)
    try:
        for line in proc.stdout:
            line = line.strip()
            if line:
                yield json.loads(line)
    finally:
        if proc.wait() != 0:
            raise RuntimeError('zstd failed on {}'.format(path))


def partition_files(tree, vendor_short, date_str, bucket=None):
    '''當日所有 run 的分區檔（本地；沒有且給了 bucket 就從 S3 拉回）。'''
    ext = '*.' + TREES[tree][1]
    target = day_dir(tree, vendor_short, date_str)
    local = sorted(glob.glob(os.path.join(target, ext)))
    if local or not bucket:
        return local
    import boto3
    s3 = boto3.client('s3')
    prefix = '{}/{}/{}/'.format(tree, vendor_short, date_str)
    os.makedirs(target, exist_ok=True)
    for page in s3.get_paginator('list_objects_v2').paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get('Contents', []):
            s3.download_file(bucket, obj['Key'],
                             os.path.join(target, os.path.basename(obj['Key'])))
    return sorted(glob.glob(os.path.join(target, ext)))


def list_partition_files(vendor_short, date_str, bucket=None):
    return partition_files('list', vendor_short, date_str, bucket)


def read_parquet_rows(tree, vendor_short, date_str, bucket=None):
    '''當日全部分區列（跨 run，list of dict；不含 scratch）。'''
    import pyarrow.parquet as pq
    rows = []
    for path in partition_files(tree, vendor_short, date_str, bucket):
        rows.extend(pq.read_table(path).to_pylist())
    return rows


def read_parsed_rows(vendor_short, date_str, bucket=None):
    return read_parquet_rows('parsed', vendor_short, date_str, bucket)


def read_deal_events(vendor_short, date_str, bucket=None):
    return read_parquet_rows('deals', vendor_short, date_str, bucket)


# --- snapshot（4c）------------------------------------------------------------

def snapshot_path(vendor_short, date_str):
    return os.path.join(artifact_dir(), SNAPSHOT_TREE, vendor_short, date_str + '.parquet')


def snapshot_s3_key(vendor_short, date_str):
    return '{}/{}/{}.parquet'.format(SNAPSHOT_TREE, vendor_short, date_str)


def snapshot_exists(vendor_short, date_str, bucket=None):
    return _fetch_snapshot(vendor_short, date_str, bucket) is not None


def _fetch_snapshot(vendor_short, date_str, bucket=None):
    '''本地檔路徑；沒有且給了 bucket 就從 S3 拉回；都沒有回 None。'''
    path = snapshot_path(vendor_short, date_str)
    if os.path.exists(path):
        return path
    if not bucket:
        return None
    import boto3
    from botocore.exceptions import ClientError
    s3 = boto3.client('s3')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        s3.download_file(bucket, snapshot_s3_key(vendor_short, date_str), path)
    except ClientError as err:
        if err.response.get('Error', {}).get('Code') in ('404', 'NoSuchKey', 'NotFound'):
            return None
        raise
    return path


def read_snapshot(vendor_short, date_str, bucket=None, columns=None):
    '''某日 snapshot 列（list of dict）；不存在回 None（與空列表區分）。
    columns：只讀這些欄（與檔內實有欄取交集；舊檔可能缺新欄）——總表 fold 不讀 vendor_extra。'''
    path = _fetch_snapshot(vendor_short, date_str, bucket)
    if path is None:
        return None
    import pyarrow.parquet as pq
    if columns is not None:
        have = set(pq.read_schema(path).names)
        columns = [c for c in columns if c in have]
    return pq.read_table(path, columns=columns).to_pylist()



# ---- 大欄不進 dict（vendor_extra）------------------------------------------------
# snapshot／parsed 的 vendor_extra 是整份 detail_dict 的 JSON 字串：8 萬列讀成 Python str
# 要 ~450 MB（中文 JSON 在 Python 是 UCS-2／4，arrow 裡是 UTF-8），fold 卻從不看內容——
# 只做「None 不蓋值」與整值搬移。所以 dict 列裡只放代號 ExtraRef，字串留在 arrow，
# write_snapshot 以 take 接回：產物逐 byte 不變，snapshotfold 峰值約減半（2026-09-30 量測）。
LEAN_COLUMNS = ('vendor_extra',)
SNAPSHOT_WRITE_ROWS = 25000


class ExtraRef:
    '''ExtraStore 裡一格的代號；fold 對它是不透明值（非 None 即「有值」）。'''
    __slots__ = ('slot',)

    def __init__(self, slot):
        self.slot = slot


class ExtraStore:
    '''收 vendor_extra 的 arrow 欄；column() 依列上的代號（或少數仍是字串的值）組回輸出欄。'''

    def __init__(self):
        self.chunks = []
        self.size = 0

    def add(self, array):
        base = self.size
        self.chunks.append(array)
        self.size += len(array)
        return base

    def _combined(self, arrow_type):
        # 只合併一次（每批 take 共用）；總量逼近 int32 offset 上限才改 large_string
        import pyarrow as pa
        if getattr(self, '_cache', None) is None:
            total = sum(c.nbytes for c in self.chunks)
            wide = pa.large_string() if total > 2**31 - 2**26 else arrow_type
            chunks = [c if c.type == wide else c.cast(wide) for c in self.chunks]
            self._cache = pa.concat_arrays(chunks) if chunks else pa.array([], type=wide)
            self.chunks = None   # 已併進 _cache，放掉原 chunk
        return self._cache

    def column(self, values, arrow_type):
        import pyarrow as pa
        import pyarrow.compute as pc
        combined = self._combined(arrow_type)
        idx, strays = [], []
        for value in values:
            if value is None:
                idx.append(None)
            elif isinstance(value, ExtraRef):
                idx.append(value.slot)
            else:   # 例：find_closed_rows 退路讀進來的整列（仍是字串）；罕見
                value = contracts.coerce_value(value, contracts.JSON)
                if value is None:
                    idx.append(None)
                else:
                    idx.append(self.size + len(strays))
                    strays.append(value)
        if strays:
            combined = pa.concat_arrays([combined, pa.array(strays, type=combined.type)])
        taken = combined.take(pa.array(idx, type=pa.int64()))
        # coerce_value 的約定：空字串＝None
        taken = pc.if_else(pc.equal(taken, ''), pa.scalar(None, taken.type), taken)
        return taken if taken.type == arrow_type else taken.cast(arrow_type)

def _lean_rows(path, store):
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    have = pq.read_schema(path).names
    lean = [name for name in LEAN_COLUMNS if name in have]
    refs = {}
    for name in lean:
        col = pq.read_table(path, columns=[name]).column(name).combine_chunks()
        base = store.add(col)
        valid = pc.is_valid(col).to_pylist()
        refs[name] = [ExtraRef(base + i) if ok else None for i, ok in enumerate(valid)]
        del col
    rows = pq.read_table(path, columns=[c for c in have if c not in lean]).to_pylist()
    pa.default_memory_pool().release_unused()
    for name, col_refs in refs.items():
        for row, ref in zip(rows, col_refs):
            row[name] = ref
    return rows


def read_snapshot_lean(vendor_short, date_str, store, bucket=None):
    '''同 read_snapshot，但 LEAN_COLUMNS 以 ExtraRef 代號放進 dict、字串留在 store。'''
    path = _fetch_snapshot(vendor_short, date_str, bucket)
    if path is None:
        return None
    return _lean_rows(path, store)


def read_parsed_rows_lean(vendor_short, date_str, store, bucket=None):
    '''同 read_parsed_rows，但 vendor_extra 走 store（見 ExtraStore）。'''
    rows = []
    for path in partition_files('parsed', vendor_short, date_str, bucket):
        part = _lean_rows(path, store)
        _fix_balcony(path, part)
        rows.extend(part)
    return rows


def _fix_balcony(path, rows):
    '''2026-12-28 事件（rental/balconyfix.py）：陽台數被舊版套件讀成 0 的 detail 列，從原文訂正。
    這裡 vendor_extra 已經換成代號，fold 看不到原文，所以在讀檔時做；只有有候選列的檔才多讀一次那一欄。'''
    from rental import balconyfix
    import pyarrow.parquet as pq
    todo = [i for i, row in enumerate(rows)
            if row.get('vendor_extra') is not None and balconyfix.candidate(row)]
    if not todo:
        return
    texts = pq.read_table(path, columns=['vendor_extra']).column('vendor_extra')
    for i in todo:
        rows[i].update(balconyfix.correct({**rows[i], 'vendor_extra': texts[i].as_py()}))

# ---- S3c 總表 ------------------------------------------------------------------

def latest_path(vendor_short, date_str):
    return os.path.join(artifact_dir(), LATEST_TREE, vendor_short, 'daily', date_str + '.parquet')


def latest_s3_key(vendor_short, date_str):
    return '{}/{}/daily/{}.parquet'.format(LATEST_TREE, vendor_short, date_str)


def latest_monthly_s3_key(vendor_short, date_str):
    return '{}/{}/monthly/{}.parquet'.format(LATEST_TREE, vendor_short, date_str[:7])


def _fetch_latest(vendor_short, date_str, bucket=None):
    path = latest_path(vendor_short, date_str)
    if os.path.exists(path):
        return path
    if not bucket:
        return None
    import boto3
    from botocore.exceptions import ClientError
    s3 = boto3.client('s3')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        s3.download_file(bucket, latest_s3_key(vendor_short, date_str), path)
    except ClientError as err:
        if err.response.get('Error', {}).get('Code') in ('404', 'NoSuchKey', 'NotFound'):
            return None
        raise
    return path


def latest_exists(vendor_short, date_str, bucket=None):
    return _fetch_latest(vendor_short, date_str, bucket) is not None


def read_latest(vendor_short, date_str, bucket=None, columns=None):
    '''某日總表列（list of dict）；不存在回 None。columns：只讀這些欄（十幾萬戶 × 60 欄
    攤成 dict 很吃記憶體；rental.known 只要三欄）。'''
    path = _fetch_latest(vendor_short, date_str, bucket)
    if path is None:
        return None
    import pyarrow.parquet as pq
    return pq.read_table(path, columns=columns).to_pylist()


def iter_latest_rows(vendor_short, date_str, bucket=None, columns=None):
    '''某日總表逐列產出（iter_batches，不整張攤成 list）；不存在回 None。'''
    path = _fetch_latest(vendor_short, date_str, bucket)
    if path is None:
        return None
    import pyarrow.parquet as pq

    def rows():
        for batch in pq.ParquetFile(path).iter_batches(batch_size=_ROW_BATCH, columns=columns):
            yield from batch.to_pylist()
    return rows()


def read_latest_rows_for(vendor_short, date_str, hids, bucket=None):
    '''總表裡這些戶的列 {hid: row}；總表不存在回 None（呼叫端退回掃 snapshot）。
    filter pushdown 逐 row group 過濾，不整張讀進來（總表只增不減，2026-09-30 已 16 萬列）。'''
    path = _fetch_latest(vendor_short, date_str, bucket)
    if path is None:
        return None
    if not hids:
        return {}
    import pyarrow.parquet as pq
    table = pq.read_table(path, filters=[('vendor_house_id', 'in', sorted(hids))])
    return {r['vendor_house_id']: r for r in table.to_pylist()}


# 總表的讀寫都串流（2026-09-30 分析：整張 to_pylist 的 latestfold ≈ 0.73 GB＋5.9 KB×列數，
# 總表每天 +4–6k 列，約 11 月撞 3 GB task）。寫出切 row group，讀回時 iter_batches 才真的逐段。
LATEST_ROW_GROUP = 50000
_ROW_BATCH = 10000


def latest_file(vendor_short, date_str, bucket=None):
    '''某日總表的本地檔路徑（必要時從 S3 拉回）；不存在回 None。'''
    return _fetch_latest(vendor_short, date_str, bucket)


def snapshot_file(vendor_short, date_str, bucket=None):
    '''某日 snapshot 的本地檔路徑（必要時從 S3 拉回）；不存在回 None。'''
    return _fetch_snapshot(vendor_short, date_str, bucket)


def parquet_num_rows(path):
    import pyarrow.parquet as pq
    return pq.ParquetFile(path).metadata.num_rows


def _sorted_by(pf, key):
    '''逐批檢查 key 欄非遞減（只讀這一欄、一批一批）。'''
    import pyarrow.compute as pc
    last = None
    for batch in pf.iter_batches(batch_size=_ROW_BATCH * 10, columns=[key]):
        col = batch.column(0)
        if len(col) == 0:
            continue
        if col.null_count:
            return False
        if last is not None and last > col[0].as_py():
            return False
        if len(col) > 1 and not pc.all(pc.greater_equal(col.slice(1), col.slice(0, len(col) - 1))).as_py():
            return False
        last = col[len(col) - 1].as_py()
    return True


def iter_sorted_rows(path, columns=None, key='vendor_house_id'):
    '''parquet 依 key 升冪逐列產出 dict（iter_batches，記憶體≈一批）。columns 與檔內
    實有欄取交集（舊檔可能缺新欄）。檔案若未依 key 排序（總表／snapshot 寫出時都排過，
    不該發生）就整檔讀進 arrow 做穩定排序再逐批產出，並印 NOTE。'''
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    pf = pq.ParquetFile(path)
    if columns is not None:
        have = set(pf.schema_arrow.names)
        columns = [c for c in columns if c in have]
    if _sorted_by(pf, key):
        for batch in pf.iter_batches(batch_size=_ROW_BATCH, columns=columns):
            yield from batch.to_pylist()
        return
    print('NOTE {} not sorted by {} — sorting in memory'.format(path, key))
    table = pf.read(columns=columns)
    table = table.take(pc.sort_indices(table, sort_keys=[(key, 'ascending')]))
    for batch in table.to_batches(max_chunksize=_ROW_BATCH):
        yield from batch.to_pylist()


def _write_latest_file(rows, path):
    '''依 vendor_house_id 升冪的總表列（可迭代）→ parquet，每 LATEST_ROW_GROUP 列一個
    row group、邊收邊寫。回傳列數。'''
    import pyarrow as pa
    import pyarrow.parquet as pq
    from rental import latest
    fields = latest.LATEST_FIELDS
    schema = contracts.arrow_schema(fields)
    n, buf, last = 0, [], None
    with pq.ParquetWriter(path, schema, compression='zstd') as writer:
        def flush():
            columns = [pa.array([contracts.coerce_value(r.get(name), kind) for r in buf], type=f.type)
                       for (name, kind), f in zip(fields, schema)]
            writer.write_table(pa.Table.from_arrays(columns, schema=schema),
                               row_group_size=LATEST_ROW_GROUP)
            buf.clear()
        for row in rows:
            hid = row['vendor_house_id']
            if last is not None and hid < last:
                raise ValueError('latest rows out of order: {} after {}'.format(hid, last))
            last = hid
            buf.append(row)
            n += 1
            if len(buf) >= LATEST_ROW_GROUP:
                flush()
        if buf or n == 0:
            flush()
    return n


def write_latest(rows, vendor_short, date_str):
    '''總表 → latest/<vendor>/daily/<date>.parquet（tmp＋rename）。回傳 (path, n_rows)。
    rows 是 list 就先排序；其他可迭代物必須已依 vendor_house_id 升冪（串流寫、不整張持有）。'''
    if isinstance(rows, list):
        rows = sorted(rows, key=lambda r: r['vendor_house_id'])
    path = latest_path(vendor_short, date_str)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    n = _write_latest_file(rows, tmp)
    os.replace(tmp, path)
    return path, n


def fold_latest_file(prev_path, snapshot_path, out_path):
    '''總表 fold 的檔對檔串流版：out ＝ latest.merge_sorted(prev 總表, snapshot)。
    prev_path 為 None＝空的前日（重放起點）。記憶體≈一批，不隨總表列數成長。
    回傳 (n_rows, {deal_status: 戶數})。'''
    from rental import latest
    by = {}

    def counted(rows):
        for r in rows:
            by[r['deal_status']] = by.get(r['deal_status'], 0) + 1
            yield r

    prev_rows = iter_sorted_rows(prev_path) if prev_path else iter(())
    snap_rows = iter_sorted_rows(snapshot_path, columns=[name for name, _ in latest.LATEST_FIELDS])
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    n = _write_latest_file(counted(latest.merge_sorted(prev_rows, snap_rows)), out_path)
    return n, by


def upload_latest(bucket, vendor_short, date_str, path, monthly=False):
    '''總表上 S3：daily/ 同 key 覆寫是設計內的（重跑同一天）；monthly/ 是每月 1 日的檢查點。'''
    import boto3
    s3 = boto3.client('s3')
    keys = [latest_s3_key(vendor_short, date_str)]
    if monthly:
        keys.append(latest_monthly_s3_key(vendor_short, date_str))
    for key in keys:
        s3.upload_file(path, bucket, key)
        print('    uploaded s3://{}/{}'.format(bucket, key))
    return keys


def read_snapshot_rows_for(vendor_short, date_str, hids, bucket=None):
    '''某日 snapshot 裡指定戶的列（pyarrow 過濾，不整檔 to_pylist）；檔不存在回 []。'''
    if not hids:
        return []
    path = _fetch_snapshot(vendor_short, date_str, bucket)
    if path is None:
        return []
    import pyarrow.parquet as pq
    return pq.read_table(path, filters=[('vendor_house_id', 'in', sorted(hids))]).to_pylist()


def find_closed_rows(vendor_short, hids, before_date, days, bucket=None):
    '''往前掃 days 天（before_date 之前、不含）的 snapshot，取每戶最近的一列：
    給 fold 的 closed_rows（關閉多日後才進成交列表的戶）。回 {hid: row}。'''
    from datetime import date as date_cls, timedelta
    found, todo = {}, set(hids)
    day = date_cls.fromisoformat(before_date)
    for _ in range(days):
        if not todo:
            break
        day -= timedelta(days=1)
        for row in read_snapshot_rows_for(vendor_short, day.isoformat(), todo, bucket):
            hid = row['vendor_house_id']
            if hid in todo:
                found[hid] = row
                todo.discard(hid)
    return found


def write_snapshot(rows, vendor_short, date_str, extras=None):
    '''摺疊結果 → snapshot/<vendor>/<date>.parquet（tmp＋rename）。回傳 (path, n_rows)。
    extras：讀入時用的 ExtraStore（列上的 vendor_extra 是 ExtraRef 代號時必給）。
    每 SNAPSHOT_WRITE_ROWS 列一批建 arrow 欄、寫一個 row group：60 欄整份同時建
    再加上還在的 dict 列，8 萬列要多吃 ~0.5 GB（2026-09-30 量測）。'''
    import pyarrow as pa
    import pyarrow.parquet as pq
    fields = contracts.SNAPSHOT_FIELDS
    rows = sorted(rows, key=lambda r: r['vendor_house_id'])
    schema = contracts.arrow_schema(fields)
    n = len(rows)
    path = snapshot_path(vendor_short, date_str)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with pq.ParquetWriter(tmp, schema, compression='zstd') as writer:
        for start in range(0, max(n, 1), SNAPSHOT_WRITE_ROWS):
            batch = rows[start:start + SNAPSHOT_WRITE_ROWS]
            columns = []
            for (name, kind), arrow_field in zip(fields, schema):
                if extras is not None and name in LEAN_COLUMNS:
                    columns.append(extras.column([r.get(name) for r in batch], arrow_field.type))
                    continue
                columns.append(pa.array(
                    [contracts.coerce_value(r.get(name), kind) for r in batch], type=arrow_field.type))
            writer.write_table(pa.Table.from_arrays(columns, schema=schema))
            del batch, columns
    del rows
    os.replace(tmp, path)
    return path, n

def upload_snapshot(bucket, vendor_short, date_str, path):
    '''snapshot 上 S3；同 key 覆寫是設計內的（final 蓋 provisional），印出來讓 log 看得到。'''
    import boto3
    from botocore.exceptions import ClientError
    s3 = boto3.client('s3')
    key = snapshot_s3_key(vendor_short, date_str)
    try:
        s3.head_object(Bucket=bucket, Key=key)
        print('    NOTE overwriting existing s3://{}/{} (snapshot refold)'.format(bucket, key))
    except ClientError as err:
        if err.response.get('Error', {}).get('Code') not in ('404', 'NoSuchKey', 'NotFound'):
            raise
    s3.upload_file(path, bucket, key)
    print('    uploaded s3://{}/{}'.format(bucket, key))
    return key


def read_list_stubs(vendor_short, date_str, bucket=None):
    '''yield 當日全部 stub 列（跨 run，含 scratch 裡尚未打包的）。'''
    for path in list_partition_files(vendor_short, date_str, bucket):
        yield from _zstd_lines(path)
    for path in sorted(glob.glob(os.path.join(
            scratch_dir('list', vendor_short, date_str), '*.jsonl'))):
        with open(path, encoding='utf-8') as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)


# --- 打包 -------------------------------------------------------------------

def pending_jobs(tree, date_str):
    '''scratch 裡待打包的 (vendor, date, run) → [shard paths]；日期取 <= 目標日
    （早於目標日＝前一天沒打包成功的孤兒，一併處理，與 rawpack 同規則）。'''
    jobs = {}
    base = os.path.join(scratch_base(), tree)
    if not os.path.isdir(base):
        return jobs
    for vendor in sorted(os.listdir(base)):
        vdir = os.path.join(base, vendor)
        if not os.path.isdir(vdir):
            continue
        for day in sorted(os.listdir(vdir)):
            if day > date_str or not os.path.isdir(os.path.join(vdir, day)):
                continue
            for shard in sorted(glob.glob(os.path.join(vdir, day, '*.jsonl'))):
                run = os.path.basename(shard).split('.', 1)[0]
                jobs.setdefault((vendor, day, run), []).append(shard)
    return jobs


def _read_shards(paths):
    for path in paths:
        with open(path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        yield json.loads(line)
                    except ValueError:
                        # worker 被 SIGKILL 時可能留半行；丟掉那一行、不丟整檔
                        print('    skip truncated line in {}'.format(path))


def _existing_rows(tree, path):
    if not os.path.exists(path):
        return []
    if tree == 'list':
        return list(_zstd_lines(path))
    import pyarrow.parquet as pq
    return pq.read_table(path).to_pylist()


def pack_run(tree, vendor_short, date_str, run, shard_paths, keep_scratch=False):
    '''一輪 shards → 分區檔。同 run 本地既有檔＝與之聯集（flow --from 重跑）。
    parsed 依 vendor_house_id 去重、後爬者勝；list／deals 是觀測／事件紀錄，全留。
    回傳 (path, n_rows)。'''
    fields, _ext = TREES[tree]
    rows = _existing_rows(tree, partition_path(tree, vendor_short, date_str, run))
    n_existing = len(rows)
    rows.extend(_read_shards(shard_paths))
    rows = [contracts.coerce_row(r, fields) for r in rows]
    if tree == 'parsed':
        latest = {}

        def stamp(row):
            return row['crawled_at'].isoformat() if row['crawled_at'] else ''
        for row in rows:
            key = row['vendor_house_id']
            if key not in latest or stamp(row) >= stamp(latest[key]):
                latest[key] = row
        rows = sorted(latest.values(), key=lambda r: r['vendor_house_id'])
    else:
        rows.sort(key=lambda r: (r['vendor_house_id'],
                                 r['seen_at'].isoformat() if r['seen_at'] else ''))

    path = partition_path(tree, vendor_short, date_str, run)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    if tree == 'list':
        proc = subprocess.Popen(['zstd', '-q', '-3', '-f', '-o', tmp],
                                stdin=subprocess.PIPE)
        for row in rows:
            row = dict(row)
            if row.get('seen_at') is not None:
                row['seen_at'] = row['seen_at'].isoformat()
            proc.stdin.write((json.dumps(row, ensure_ascii=False) + '\n').encode('utf-8'))
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError('zstd failed writing {}'.format(tmp))
    else:
        import pyarrow as pa
        import pyarrow.parquet as pq
        table = pa.Table.from_pylist(rows, schema=contracts.arrow_schema(fields))
        pq.write_table(table, tmp, compression='zstd')
    os.replace(tmp, path)
    if n_existing:
        print('    merged with existing {} rows of {}'.format(n_existing, os.path.basename(path)))
    if not keep_scratch:
        for shard in shard_paths:
            os.unlink(shard)
        for parent in {os.path.dirname(p) for p in shard_paths}:
            try:
                os.rmdir(parent)
            except OSError:
                pass
    return path, len(rows)


def upload(bucket, tree, vendor_short, date_str, run, path):
    '''上 S3。key 帶 run，正常情況永不與既有物件相撞；同 run 重跑（本地已
    聯集）才會覆蓋同 key，且覆蓋內容是超集——印出來讓 log 看得到。'''
    import boto3
    from botocore.exceptions import ClientError
    s3 = boto3.client('s3')
    key = s3_key(tree, vendor_short, date_str, run)
    try:
        s3.head_object(Bucket=bucket, Key=key)
        print('    NOTE overwriting existing s3://{}/{} (same run re-packed, union)'.format(
            bucket, key))
    except ClientError as err:
        if err.response.get('Error', {}).get('Code') not in ('404', 'NoSuchKey', 'NotFound'):
            raise
    s3.upload_file(path, bucket, key)
    print('    uploaded s3://{}/{}'.format(bucket, key))
    return key


def local_partitions(tree, date_str):
    '''本地 <tree>/<vendor>/<date>/ 下的分區檔 → [(vendor, run, path)]。'''
    out = []
    base = os.path.join(artifact_dir(), tree)
    if not os.path.isdir(base):
        return out
    ext = '.' + TREES[tree][1]
    for vendor in sorted(os.listdir(base)):
        ddir = os.path.join(base, vendor, date_str)
        if not os.path.isdir(ddir):
            continue
        for name in sorted(os.listdir(ddir)):
            if name.endswith(ext):
                out.append((vendor, name[:-len(ext)], os.path.join(ddir, name)))
    return out


def reupload_missing(bucket, tree, date_str):
    '''把本地已打包、S3 上還沒有的分區檔補上（上傳失敗後的補救，例如 S3 policy
    尚未 apply）。已存在的 key 一律不動。回傳 (uploaded, skipped)。'''
    import boto3
    from botocore.exceptions import ClientError
    s3 = boto3.client('s3')
    uploaded = skipped = 0
    for vendor, run, path in local_partitions(tree, date_str):
        key = s3_key(tree, vendor, date_str, run)
        try:
            s3.head_object(Bucket=bucket, Key=key)
            skipped += 1
            continue
        except ClientError as err:
            if err.response.get('Error', {}).get('Code') not in ('404', 'NoSuchKey', 'NotFound'):
                raise
        s3.upload_file(path, bucket, key)
        print('    uploaded s3://{}/{}'.format(bucket, key))
        uploaded += 1
    return uploaded, skipped
