'''逐戶價格帳（schema 1.0 的「首見月租金」「價格變動次數」）。

    帳(D) = fold(帳(D−1), snapshot(D) 的 [vendor_house_id, monthly_price])

只採我們自己每日觀測到的月租金，不採平台宣稱的價格歷史（抓資料原則）。每戶四個值：
第一次觀測到月租金的日期與金額、最後一次觀測到的金額、金額改變的次數。

**這是例外路徑**（2026-12-18 拍板）：平日這兩個值是 snapshot 的 carry 欄
（`first_monthly_price`／`n_price_changes`，rental/snapshot.py 每晚遞推）。帳只用在
carry 欄還不存在的地方——
- snapshotfold 遇到前日 snapshot 沒有這兩欄（上線那一晚、之後重摺更早的日子）：建 as-of
  前日的帳當 price_seed；
- 上線前就關閉、之後又回列的戶（總表那列沒有這兩欄）：查最近一份檢查點；
- export 遇到窗內沒有這兩欄的列（上線前就不再攜帶的戶、內部重出的 10／11 月）。

帳由上一份檢查點（`pricehist/<vendor>/<date>.parquet`，date＝帳的 as-of 日）之後的每日
snapshot 重放出來，放完存成新的檢查點。沒有任何檢查點＝從 LEDGER_START 重放全部 snapshot
（本地沒有的日檔自 bucket 拉）。某天的 snapshot 不存在：印 `!!!` 後略過——隔天的觀測仍會
記到這次改價，少的只是改價落在哪一天。

LEDGER_START 當天就在 snapshot 裡的戶，我們不知道它更早的價格：`first_price_known`
對這些戶回 False，「首見月租金」不出值；「價格變動次數」則是 LEDGER_START 以來的次數。

不 import Django。
'''
import os
from datetime import date as date_cls, timedelta

from rental import artifacts

LEDGER_START = '2026-09-01'   # snapshot 譜系的第一天
TREE = 'pricehist'
COLUMNS = ('vendor_house_id', 'first_date', 'first_price', 'last_price', 'n_changes')
# 帳的一筆：[first_date, first_price, last_price, n_changes]
FIRST_DATE, FIRST_PRICE, LAST_PRICE, N_CHANGES = range(4)


def apply_day(ledger, house_ids, prices, date_str):
    '''把一天的觀測摺進帳（就地修改）。月租金為 None＝那天沒有價格可比，不動。'''
    for hid, price in zip(house_ids, prices):
        if price is None:
            continue
        cur = ledger.get(hid)
        if cur is None:
            ledger[hid] = [date_str, price, price, 0]
        elif cur[LAST_PRICE] != price:
            cur[LAST_PRICE] = price
            cur[N_CHANGES] += 1
    return ledger


def first_price_known(entry):
    return entry is not None and entry[FIRST_DATE] > LEDGER_START


def ledger_path(vendor_short, date_str):
    return os.path.join(artifacts.artifact_dir(), TREE, vendor_short, date_str + '.parquet')


def ledger_s3_key(vendor_short, date_str):
    return '{}/{}/{}.parquet'.format(TREE, vendor_short, date_str)


def write_ledger(ledger, path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    ids = sorted(ledger)
    table = pa.table({
        'vendor_house_id': pa.array(ids, pa.string()),
        'first_date': pa.array([ledger[h][FIRST_DATE] for h in ids], pa.string()),
        'first_price': pa.array([ledger[h][FIRST_PRICE] for h in ids], pa.int64()),
        'last_price': pa.array([ledger[h][LAST_PRICE] for h in ids], pa.int64()),
        'n_changes': pa.array([ledger[h][N_CHANGES] for h in ids], pa.int32()),
    })
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    pq.write_table(table, tmp, compression='zstd')
    os.replace(tmp, path)
    return len(ids)


def read_ledger(path):
    import pyarrow.parquet as pq
    cols = pq.read_table(path, columns=list(COLUMNS)).to_pydict()
    return {hid: [cols['first_date'][i], cols['first_price'][i],
                  cols['last_price'][i], cols['n_changes'][i]]
            for i, hid in enumerate(cols['vendor_house_id'])}


def entries_for(vendor_short, as_of, house_ids, bucket=None):
    '''不晚於 as_of 的最近一份檢查點裡這些戶的帳 {hid: entry}；沒有檢查點回 {}。
    只把要的戶攤成 python 物件（整份帳五十幾萬戶）。'''
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    as_of = as_of if isinstance(as_of, str) else as_of.isoformat()
    if not house_ids:
        return {}
    existing = sorted(d for d in _checkpoint_dates(vendor_short, bucket) if d <= as_of)
    if not existing:
        return {}
    table = pq.read_table(_fetch_checkpoint(vendor_short, existing[-1], bucket), columns=list(COLUMNS))
    mask = pc.is_in(table.column('vendor_house_id'), value_set=pa.array(sorted(house_ids), pa.string()))
    cols = table.filter(mask).to_pydict()
    return {hid: [cols['first_date'][i], cols['first_price'][i],
                  cols['last_price'][i], cols['n_changes'][i]]
            for i, hid in enumerate(cols['vendor_house_id'])}


def _s3():
    import boto3
    return boto3.client('s3')


def _checkpoint_dates(vendor_short, bucket=None):
    '''本地與 bucket 上現有檢查點的 as-of 日期（字串集合）。'''
    found = set()
    local = os.path.dirname(ledger_path(vendor_short, 'x'))
    if os.path.isdir(local):
        found.update(name[:-len('.parquet')] for name in os.listdir(local)
                     if name.endswith('.parquet'))
    if bucket:
        prefix = '{}/{}/'.format(TREE, vendor_short)
        for page in _s3().get_paginator('list_objects_v2').paginate(Bucket=bucket, Prefix=prefix):
            for obj in page.get('Contents', []):
                name = obj['Key'][len(prefix):]
                if name.endswith('.parquet') and '/' not in name:
                    found.add(name[:-len('.parquet')])
    return found


def _fetch_checkpoint(vendor_short, date_str, bucket=None):
    path = ledger_path(vendor_short, date_str)
    if os.path.exists(path):
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _s3().download_file(bucket, ledger_s3_key(vendor_short, date_str), path)
    return path


def upload_checkpoint(bucket, vendor_short, date_str, path):
    '''檢查點上 S3；**同 key 已存在就不傳**（S3 上傳永不覆蓋，2026-09-07）。回傳是否有傳。'''
    from botocore.exceptions import ClientError
    s3, key = _s3(), ledger_s3_key(vendor_short, date_str)
    try:
        s3.head_object(Bucket=bucket, Key=key)
        print('    s3://{}/{} 已存在，不覆蓋'.format(bucket, key))
        return False
    except ClientError as err:
        if err.response.get('Error', {}).get('Code') not in ('404', 'NoSuchKey', 'NotFound'):
            raise
    s3.upload_file(path, bucket, key)
    print('    uploaded s3://{}/{}'.format(bucket, key))
    return True


def _read_day(path):
    import pyarrow.parquet as pq
    table = pq.read_table(path, columns=['vendor_house_id', 'monthly_price'])
    return table.column('vendor_house_id').to_pylist(), table.column('monthly_price').to_pylist()


def build(vendor_short, target, read_bucket=None, upload_bucket=None, log=print):
    '''回傳 as-of `target`（date 或 YYYY-MM-DD）的帳，並存成檢查點。

    起點＝不晚於 target 的最近一份檢查點；沒有就從 LEDGER_START 以空帳開始。'''
    target = target if isinstance(target, str) else target.isoformat()
    existing = sorted(d for d in _checkpoint_dates(vendor_short, read_bucket) if d <= target)
    if existing and existing[-1] == target:
        log('=== pricehist {} {}: 用既有檢查點'.format(vendor_short, target))
        return read_ledger(_fetch_checkpoint(vendor_short, target, read_bucket))

    if existing:
        base = existing[-1]
        ledger = read_ledger(_fetch_checkpoint(vendor_short, base, read_bucket))
        day = date_cls.fromisoformat(base) + timedelta(days=1)
        log('=== pricehist {} {}: 自檢查點 {}（{} 戶）往後重放'.format(
            vendor_short, target, base, len(ledger)))
    else:
        ledger = {}
        day = date_cls.fromisoformat(LEDGER_START)
        log('=== pricehist {} {}: 沒有檢查點，自 {} 重放全部 snapshot'.format(
            vendor_short, target, LEDGER_START))

    end, days, missing = date_cls.fromisoformat(target), 0, []
    while day <= end:
        date_str = day.isoformat()
        path = artifacts.snapshot_file(vendor_short, date_str, read_bucket)
        if path is None:
            missing.append(date_str)
        else:
            apply_day(ledger, *_read_day(path), date_str)
            days += 1
        day += timedelta(days=1)
    if missing:
        log('!!! pricehist: {} 天沒有 snapshot，略過：{}'.format(len(missing), ', '.join(missing)))

    path = ledger_path(vendor_short, target)
    n = write_ledger(ledger, path)
    log('=== pricehist {} {}: 重放 {} 天 -> {} 戶，{} 戶有改價 ({})'.format(
        vendor_short, target, days, n,
        sum(1 for entry in ledger.values() if entry[N_CHANGES]), path))
    if upload_bucket:
        try:
            upload_checkpoint(upload_bucket, vendor_short, target, path)
        except Exception as err:  # noqa: BLE001 — advisory：本地檔在，下個月會從更早的檢查點重放
            log('!!! pricehist upload failed: {}'.format(err))
    return ledger
