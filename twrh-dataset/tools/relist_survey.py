#!/usr/bin/env python
'''重刊量測（schema 草案 §2.7；分析層，不進 pipeline）。只讀一份總表 latest/<vendor>/daily/<date>.parquet。

    poetry run python tools/relist_survey.py --latest DIR/2026-12-31.parquet --from 2026-10-01

重刊候選＝新刊登 B 之前有舊刊登 A：同「重複物件群組鍵」、A 最後出現早於 B 首次出現（不同時在架，
同時在架的是重複刊登不是重刊），而且同刊登者或照片有交集。一個 B 只指最近的那個 A。
591 的編號不重用，沒有確定的真值；用照片當旁證：兩邊都有照片時，照片過半相同＝同一間，
完全不同＝可能是同棟同層同坪的另一間（同一個刊登者把另一間拿出來租）。

報：每月新刊登的重刊率、證據組合、照片旁證、間隔天數、租金變化；另報規則抓不到的——
照片過半相同但群組鍵不同（重刊時改了坪數或樓層的寫法）。
'''
import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

import pyarrow.parquet as pq

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'django'))
from rental import dupkey  # noqa: E402

COLS = dupkey.KEY_COLS + ('vendor_house_id', 'monthly_price', 'author_key', 'imgs', 'contact',
                          'first_seen_at', 'last_seen_at', 'deal_status', 'additional_fee')


def photo_ids(imgs):
    '''圖檔路徑去 host、去 `!` 尺寸後綴：同一張圖在不同頁的網址只有這兩處會變。'''
    if not imgs:
        return frozenset()
    urls = json.loads(imgs) if isinstance(imgs, str) else imgs
    return frozenset(u.split('//', 1)[-1].split('/', 1)[-1].split('!', 1)[0] for u in urls if u)


def load(path):
    houses = []
    pf = pq.ParquetFile(path)
    for batch in pf.iter_batches(batch_size=20000, columns=list(COLS)):
        for row in batch.to_pylist():
            if row['additional_fee'] is None or row['first_seen_at'] is None:
                continue        # 從未 detail 成功的戶：沒有照片與刊登者，也不會出現在資料集
            houses.append({
                'id': row['vendor_house_id'], 'key': dupkey.dup_key(row),
                'author': row['author_key'], 'photos': photo_ids(row['imgs']),
                'price': row['monthly_price'], 'first': row['first_seen_at'],
                'last': row['last_seen_at'] or row['first_seen_at'],
                'open': row['deal_status'] == 0, 'contact': row['contact'],
            })
    return houses


def overlap(a, b):
    '''照片旁證：both＝兩邊都有照片時的重疊比（對較小的那本相簿），否則 None。'''
    if not a or not b:
        return None
    return len(a & b) / min(len(a), len(b))


def bucket_overlap(r):
    if r is None:
        return '至少一邊沒照片'
    if r == 0:
        return '照片完全不同'
    return '照片過半相同' if r >= 0.5 else '照片少數相同'


def bucket_days(d):
    for edge, label in ((1, '隔天內'), (7, '2–7 天'), (30, '8–30 天'), (90, '31–90 天')):
        if d <= edge:
            return label
    return '90 天以上'


def pct(n, d):
    return '{:.1%}'.format(n / d) if d else '-'


def table(title, counter, total, order=None):
    print('\n' + title)
    for key in (order or [k for k, _ in counter.most_common()]):
        if counter.get(key):
            print('  {:<14} {:>7,}  {}'.format(key, counter[key], pct(counter[key], total)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--latest', required=True)
    ap.add_argument('--from', dest='since', required=True, help='新刊登的起算日 YYYY-MM-DD（之前的只當舊刊登）')
    ap.add_argument('--examples', type=int, default=0, help='每種證據組合印幾組編號（人工看用）')
    args = ap.parse_args()
    since = datetime.strptime(args.since, '%Y-%m-%d').replace(tzinfo=timezone.utc)

    houses = load(args.latest)
    by_key, by_photo = defaultdict(list), defaultdict(list)
    for h in houses:
        if h['key']:
            by_key[h['key']].append(h)
        for p in h['photos']:
            by_photo[p].append(h)
    print('總表 {:,} 戶（曾 detail 成功），其中 {:,} 戶有群組鍵、{:,} 戶有照片'.format(
        len(houses), sum(1 for h in houses if h['key']), sum(1 for h in houses if h['photos'])))

    new = [h for h in houses if h['first'] >= since]
    monthly, monthly_new = Counter(), Counter()
    evidence, side, gaps, price, weak = Counter(), Counter(), Counter(), Counter(), Counter()
    examples = defaultdict(list)
    n_relist = n_crosskey = 0
    for b in new:
        month = b['first'].strftime('%Y-%m')
        monthly_new[month] += 1
        best = None
        for a in by_key.get(b['key'], ()) if b['key'] else ():
            if a['last'] >= b['first'] or a['id'] == b['id']:
                continue
            same_author = bool(a['author']) and a['author'] == b['author']
            shared = bool(a['photos'] & b['photos'])
            if not (same_author or shared):
                continue
            if best is None or a['last'] > best[0]['last']:
                best = (a, same_author, shared)
        if best is None:
            # 規則抓不到的：照片過半相同、但群組鍵不同（或沒有鍵）
            seen = Counter()
            for p in b['photos']:
                for a in by_photo[p]:
                    if a['id'] != b['id'] and a['last'] < b['first'] and a['key'] != b['key']:
                        seen[a['id']] += 1
            if seen and max(seen.values()) >= 0.5 * len(b['photos']):
                n_crosskey += 1
            continue
        a, same_author, shared = best
        n_relist += 1
        monthly[month] += 1
        ev = '同刊登者＋照片' if same_author and shared else ('只有同刊登者' if same_author else '只有照片')
        evidence[ev] += 1
        ov = bucket_overlap(overlap(a['photos'], b['photos']))
        side[(ev, ov)] += 1
        gaps[bucket_days((b['first'] - a['last']).days)] += 1
        if a['price'] and b['price']:
            price['同價' if a['price'] == b['price'] else ('漲價' if b['price'] > a['price'] else '降價')] += 1
        if ev == '只有同刊登者' and ov == '照片完全不同':
            weak['同價' if a['price'] == b['price'] else '不同價'] += 1
        if len(examples[(ev, ov)]) < args.examples:
            examples[(ev, ov)].append((a['id'], b['id']))

    print('\n{} 起的新刊登 {:,} 戶，重刊候選 {:,}（{}）'.format(
        args.since, len(new), n_relist, pct(n_relist, len(new))))
    for month in sorted(monthly_new):
        print('  {}  新刊登 {:>7,}  重刊 {:>7,}  {}'.format(
            month, monthly_new[month], monthly[month], pct(monthly[month], monthly_new[month])))
    table('證據組合', evidence, n_relist)
    print('\n照片旁證（每種證據組合內）')
    for ev in ('同刊登者＋照片', '只有同刊登者', '只有照片'):
        for ov in ('照片過半相同', '照片少數相同', '照片完全不同', '至少一邊沒照片'):
            if side.get((ev, ov)):
                print('  {:<10} {:<10} {:>7,}  {}'.format(ev, ov, side[(ev, ov)], pct(side[(ev, ov)], evidence[ev])))
                for pair in examples.get((ev, ov), ()):
                    print('      {} → {}'.format(*pair))
    table('「只有同刊登者、照片完全不同」的租金', weak, sum(weak.values()))
    table('與前一則的間隔', gaps, n_relist, ['隔天內', '2–7 天', '8–30 天', '31–90 天', '90 天以上'])
    table('租金變化', price, sum(price.values()), ['同價', '降價', '漲價'])
    print('\n規則抓不到：照片過半相同但群組鍵不同的新刊登 {:,}（{}）'.format(n_crosskey, pct(n_crosskey, len(new))))


if __name__ == '__main__':
    main()
