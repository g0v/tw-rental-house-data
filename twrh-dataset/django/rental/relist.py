'''重刊偵測（資料集 1.1 的「疑似重刊自」「重刊次數」；schema 草案 §2.7）。

591 的物件編號不重用：同一間房下架後再刊登就是一個新編號。每月新刊登裡將近一半是這種
（2026 第四季實測），其中不少是為了回到列表最前面而反覆下架重貼，也有標成交後隔天重貼的。

判定（兩個平台共用的保守原則：分不出來就當成不同間）——新刊登 B 的前一則 A 要同時符合：
1. 同一個重複物件群組鍵（rental/dupkey.py）；
2. A 最後一次出現早於 B 第一次出現（同時在架的是重複刊登，不是重刊）；
3. 照片至少兩張相同，而且相同的張數不少於較少那一則的一半。只共用一張的，實際看圖約一半是公共空間
   （客廳、走廊）或與房子無關的圖；只有同刊登者、照片完全不同的常是同棟同層同坪的另一間。
4. 這個群組裡沒有「照片相同的兩則同時在架超過 CONCURRENT_DAYS 天」：那是一組照片掛好幾間，
   照片認不出是哪一間，整群不判（2026 第四季約 13% 的候選落在這種群組）。
符合的 A 有好幾個時取最後出現最晚的那個。重刊次數＝沿著「前一則」往回數的則數；
間隔天數＝B 第一次出現的日期減 A 最後一次出現的日期（每天抓一次，下架後立刻重貼是 1）。
總表每戶只留前幾張照片，比對的就是這幾張。

這是分析層的計算：只讀一份總表（latest/<vendor>/daily/<date>.parquet），匯出時才算，不進每日流程、
不落地；規則改了重出即可。不 import Django。
'''
import json
from collections import defaultdict

import pyarrow.parquet as pq

from rental import dupkey

COLUMNS = dupkey.KEY_COLS + ('vendor_house_id', 'imgs', 'additional_fee', 'first_seen_at', 'last_seen_at')


def photo_ids(imgs):
    '''圖檔路徑去 host、去 `!` 尺寸後綴：同一張圖在不同頁的網址只有這兩處會變。'''
    if not imgs:
        return frozenset()
    urls = json.loads(imgs) if isinstance(imgs, str) else imgs
    return frozenset(hash(u.split('//', 1)[-1].split('/', 1)[-1].split('!', 1)[0]) for u in urls if u)


def houses_of(path):
    '''總表 → 可以比對的戶：(編號, 群組鍵, 照片, 首次出現, 最後出現)。從未 detail 成功的戶沒有照片，略過。'''
    for batch in pq.ParquetFile(path).iter_batches(batch_size=20000, columns=list(COLUMNS)):
        for row in batch.to_pylist():
            if row['additional_fee'] is None or row['first_seen_at'] is None:
                continue
            key = dupkey.dup_key(row)
            photos = photo_ids(row['imgs'])
            if key is None or not photos:
                continue
            yield (row['vendor_house_id'], key, photos, row['first_seen_at'],
                   row['last_seen_at'] or row['first_seen_at'])


MIN_SHARED = 2
CONCURRENT_DAYS = 2


def same_photos(a, b):
    shared = len(a & b)
    return shared >= MIN_SHARED and shared * 2 >= min(len(a), len(b))


def has_concurrent(group):
    """群組裡有沒有照片相同、在架期間重疊超過 CONCURRENT_DAYS 天的兩則。group 已依首次出現排序。"""
    limit = CONCURRENT_DAYS * 86400
    for n, (_id, _key, photos, first, last) in enumerate(group):
        for other in group[:n]:
            if (min(last, other[4]) - first).total_seconds() > limit and same_photos(photos, other[2]):
                return True
    return False


def link(houses):
    '''houses：houses_of 的輸出。回 {編號: (前一則的編號, 重刊次數, 間隔天數)}，只含有前一則的戶。'''
    by_key = defaultdict(list)
    for house in houses:
        by_key[house[1]].append(house)
    out = {}
    for group in by_key.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda h: (h[3], h[0]))            # 依首次出現：前一則的重刊次數先算好
        if has_concurrent(group):
            continue
        for n, (house_id, _key, photos, first, _last) in enumerate(group):
            best = None
            for other in group[:n]:
                if other[4] < first and same_photos(photos, other[2]):
                    if best is None or other[4] > best[4]:
                        best = other
            if best is not None:
                out[house_id] = (best[0], out.get(best[0], (None, 0))[1] + 1,
                                 (first.date() - best[4].date()).days)
    return out


def build(path):
    return link(houses_of(path))
