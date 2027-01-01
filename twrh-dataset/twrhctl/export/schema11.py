'''公開資料集 schema 1.1（docs/schema-1.0-draft.md §3.11；1.0 說明頁的「1.1 預告」）。

與 1.0 的差別：
- 1.0 標為停用的 14 欄移除（其餘欄位名稱、順序不變）。
- 後面加三欄：貼文內編號（591 的列恆為 1）、整層格局（591 的列恆為 `-`）、路名（兩個平台都有：
  591 取自列表頁的地址、截到路街與段；臉書取自貼文）。
- 再加三欄：疑似重刊自（前一則刊登的物件編號）、重刊次數、重刊間隔天數（rental/relist.py；臉書的列是 `-`，
  591 的列在重刊算不出來的那一期也是 `-`）。
- 臉書租屋社團的列接在 591 的列之後，同一份 CSV，以「租屋平台」區分；列由 fbrental/preview.py 產生。
'''
import csv
import json
import re

from .field import Field

DATASET_VERSION = '1.1'
SCHEMA_URL = 'https://rentalhouse.g0v.ddio.io/about-data-set/1.1'
FB_KNOWN_ISSUES = [
    '臉書租屋社團的列：欄位由語言模型自貼文原文抽取，判不出的留空；座標、建築類型等貼文沒有的欄位是 -',
    '臉書租屋社團的列：每則貼文只追蹤三天，沒有成交訊號；「房屋出租狀態」的 2 只代表貼文自己寫已出租',
    '臉書租屋社團的列：貼文沒寫房號時，「貼文內編號」是貼文裡出現的順序，只代表一個價位，不是可指認的房間',
    '臉書租屋社團的列：格局編碼與整層格局，貼文沒寫的項目（含陽台）記為 00，小數無條件捨去',
    '臉書租屋社團的列：要申請才能加入的社團，貼文網址不出',
    '臉書租屋社團的列：「首見月租金」「價格變動次數」「在架天數」不出值',
]


def new_fields():
    '''1.1 新增欄位，接在 1.0 的新增欄位之後。591 的列：貼文內編號＝1、整層格局 `-`、路名見 road_of。'''
    return [
        Field('unit_key', '貼文內編號', source='x_unit_key'),
        Field('flat_layout', '整層格局', source='x_flat_layout'),
        Field('road_name', '路名', source='x_road_name'),
        Field('relist_of', '疑似重刊自', source='x_relist_of'),
        Field('n_relist', '重刊次數', source='x_n_relist'),
        Field('relist_gap', '重刊間隔天數', source='x_relist_gap'),
    ]


NEW_NAMES = tuple(f.zh for f in new_fields())


SNAPSHOT_COLUMNS = ('rough_address',)     # 1.1 多讀的 snapshot 欄
_BEFORE_NUMBER = re.compile(r'^[^0-9０-９]+')
_ROAD = re.compile(r'^.*(?:路|街|大道)(?:[一二三四五六七八九十]+段)?')


def road_of(rough_address):
    '''591 列表頁的地址（「松山區-八德路三段」「板橋區-文化路249巷」）→ 路名（含段）。
    巷、弄、門牌一律截掉（地址模糊原則）；只有巷名或村里名、沒有路街的回 None。'''
    if not rough_address:
        return None
    from fbrental import preview
    # 先統一寫法（全形轉半形、「3段」寫成「三段」），再從第一個數字截斷
    text = preview.normalize_road(rough_address.split('-', 1)[-1])
    head = _BEFORE_NUMBER.match(text or '')
    road = _ROAD.match(head.group(0)) if head else None
    return road.group(0) if road else None


def decorate_row(row, raw, relist=None):
    '''591 的列：一個刊登就是一個出租單位；路名取自列表頁的地址。
    relist：rental.relist.build 的結果（{編號: (前一則, 重刊次數, 間隔天數)}）；None＝這一期算不出來，三欄不出值。'''
    row['x_unit_key'] = 1
    row['x_road_name'] = road_of(raw.get('rough_address'))
    if relist is not None:
        previous, count, gap = relist.get(raw['vendor_house_id'], (None, 0, None))
        row['x_relist_of'] = previous
        row['x_n_relist'] = count
        row['x_relist_gap'] = gap
    return row


def enum_regions(enums):
    '''套件的縣市／鄉鎮市區 enum → fbrental.preview.Regions（編碼與公開編碼表相同）。'''
    from fbrental import preview
    return preview.Regions({m.name: m.value for m in enums.TopRegionType},
                           {m.name: m.value for m in enums.SubRegionType})


def append_fb_rows(csv_path, stats_path, header_names, month, source, regions, log=print):
    '''把 month（YYYYMM）的臉書列接到已寫好 591 列的 CSV 後面，並把列數記進 <prefix>-raw.json。
    回 info：{'rows', 'posts', 'dates', 'not_extracted'}。'''
    from fbrental import monthly, preview
    raws, posts, heat, info = monthly.load(source, month)
    rows, stats = preview.rows(header_names, raws, posts, regions, heat)
    if preview.full_headers(header_names) != list(header_names):
        raise ValueError('欄位表缺臉書的欄位：{}'.format(preview.EXTRA_HEADERS))
    with open(csv_path, 'a', encoding='utf-8', newline='') as fh:
        csv.writer(fh).writerows(rows)
    with open(stats_path, encoding='utf-8') as fh:
        vendor_stats = json.load(fh)
    vendor_stats[preview.VENDOR] = stats['rows']
    vendor_stats['_total'] = vendor_stats.get('_total', 0) + stats['rows']
    with open(stats_path, 'w', encoding='utf-8') as fh:
        json.dump(vendor_stats, fh, ensure_ascii=False)
    info.update(rows=stats['rows'], posts=stats['posts'], vendor=preview.VENDOR)
    log('---- 臉書租屋社團：{} 天日包（{}）、{} 則貼文、{} 列{} ----'.format(
        len(info['dates']), '–'.join(info['dates'][::max(1, len(info['dates']) - 1)][:2]) or '無',
        stats['posts'], stats['rows'],
        '；還沒有抽取結果而沒收：' + '、'.join(info['not_extracted']) if info['not_extracted'] else ''))
    return info
