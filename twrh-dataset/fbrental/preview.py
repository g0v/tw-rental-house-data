'''臉書租屋社團的公開列（docs/schema-1.0-draft.md §3.8、§3.11）：抽取結果 → 與公開資料集同欄名的列。純函數。

一列＝一則出租貼文中的一個出租單位。欄位表由呼叫端給：2026-12 的搶先試用版是 1.0 的欄位表
＋ EXTRA_HEADERS；1.1 起的月包欄位表本身就含這幾欄（twrhctl/export/schema11.py）。
臉書貼文沒有的欄位一律 '-'。不公開的東西不進列：原文、作者姓名、照片、社團。
編碼沿用公開編碼表（2027-01-01 為臉書資料加了物件類型 9＝套房、刊登者類型 3＝房客）。'''
import collections
import hashlib
import json
import re
import unicodedata

from fbrental import units as unit_ids

VENDOR = '臉書租屋社團'
EXTRA_HEADERS = ('貼文內編號', '整層格局')
PUBLISHABLE = ('public', 'open_apply')     # screened：只進內部，不逐筆公開
URL_PUBLIC = ('public',)                   # 要申請才能加入的社團：列照出，貼文網址不出
EMPTY = '-'
UNKNOWN = 65535

PROPERTY_TYPE = {'整層住家': 0, '獨立套房': 1, '分租套房': 2, '雅房': 3, '車位': 4, '其他': 5,
                 '店面': 5, '辦公': 5, '套房': 9}
POSTER_TYPE = {'屋主': 0, '仲介業者': 2, '房客': 3}
ELECTRICITY_EXTRA = {'含電': 'F', '台電': 'T', '非台電定額': 'T', '依帳單分攤': 'T', '另計未具名': 'T'}
ELECTRICITY_TYPE = {'台電': 1, '依帳單分攤': 2, '非台電定額': 3, '含電': 0, '另計未具名': 0, '未提': 0}
CLOSED_STATUS = 1       # 已消失：貼文被移除或標為無法提供
DEAL_STATUS = 2         # 已出租：貼文自己寫已租


def short_hash(*parts):
    payload = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(payload.encode('utf-8')).hexdigest()[:16]


def _num(value):
    if value is None:
        return EMPTY
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def layout_code(balcony, bathroom, bedroom, living_room):
    '''1.0「格局編碼」的寫法：_ ＋ 陽台／衛浴／房／廳各兩碼。貼文沒寫的項目記 00；全都沒寫回 '-'。
    小數（臉書常見的 1.5 衛）無條件捨去：編碼每項只有兩位整數，半套不算一套。'''
    parts = (balcony, bathroom, bedroom, living_room)
    if all(p is None for p in parts):
        return EMPTY
    return '_' + ''.join('{:02d}'.format(int(p or 0)) for p in parts)


_SPACE = re.compile(r'\s+')
_SECTION = re.compile(r'([1-9])段')
_ZH_DIGIT = dict(zip('123456789', '一二三四五六七八九'))


def normalize_road(road):
    '''抽取出的路名 → 公開「路名」欄的寫法：全形轉半形、去空白、「3段」寫成「三段」。沒有回 None。'''
    if not road:
        return None
    text = _SPACE.sub('', unicodedata.normalize('NFKC', str(road)))
    return _SECTION.sub(lambda m: _ZH_DIGIT[m.group(1)] + '段', text) or None


_NOISE = re.compile(r'[\W_\d零一二三四五六七八九十百千萬兩]+')


def text_fingerprint(raw):
    '''貼文文字的指紋：去掉數字（含中文數字）、標點、表情、空白後的雜湊。只改價格、日期、電話的重貼
    指紋相同；換了房子的範本文（路名、周邊描述不同）指紋不同。每則貼文自己算得出來，不必兩兩比對。'''
    parts = [raw.get('text'), raw.get('shared_text')]
    text = ''.join(unicodedata.normalize('NFKC', str(part)) for part in parts if part and part != 'None')
    return short_hash('fbtext', _NOISE.sub('', text))


def _size(unit):
    '''認房間用的大小：坪數（取整）優先，沒有才用房數。都沒有回 None。'''
    ping = unit.get('floor_ping')
    if ping:
        return 'p{}'.format(round(float(ping)))
    bedroom = unit.get('n_bedroom')
    return 'b{}'.format(bedroom) if bedroom else None


def group_key(raw, post, unit, unit_key, city, district):
    '''「重複物件群組編碼」（2027-01-01 晚拍板，1.1 起）。每一列只看自己就算得出來，跨月一致；
    寧可少併，不併可能不同的房間。一律不跨刊登帳號（分不出是同一個業者還是轉貼）。依序：

    1. 有房號也有路名：帳號＋行政區＋路名＋房號。不看租金——同一個房號調價了也認得。
       雅房以房間為單位：同一則貼文的 A 房租掉了，B 房的編碼不變。
    2. 沒房號，但有路名、樓層、坪數或房數、租金：帳號＋行政區＋路名＋類型＋樓層＋坪數（或房數）＋租金。
       整層住家多半走這條（只有 5% 有房號）。
    3. 其餘：帳號＋文字指紋＋行政區＋路名＋這一間（房號，或它自己的屬性，都沒有才用貼文裡的順序）＋租金。

    2、3 要看租金：業者常拿同一個範本貼同一棟的不同房間，只差價格；什麼都沒寫時租金是唯一分得開的。
    代價是沒房號的房子調價後會算成兩間。12 月實測見 docs/schema-1.0-draft.md §3.11。'''
    author = raw['author_id']
    road = normalize_road(post.get('road_name'))
    label = unit_ids.normalize_label(unit.get('unit_label'))
    if road and label:
        return short_hash('fb', 'unit', author, unit_key, city, district, road)
    price = unit.get('monthly_price_twd')
    floor = unit.get('floor')
    kind = unit.get('property_type')
    size = _size(unit)
    if road and floor is not None and size and price:
        return short_hash('fb', 'attr', author, city, district, road, kind, floor, size, price)
    if label:
        which = 'L' + unit_key
    elif floor is not None or size:
        which = 'A{}|{}|{}'.format(kind, floor, size)
    else:
        which = 'P' + unit_key
    return short_hash('fb', 'text', author, text_fingerprint(raw), city, district, road, which, price)


def _time(iso):
    '''2026-12-30T02:54:10+08:00 → 2026-12-30 02:54:10 CST（1.0 的時間寫法；上游一律台北時間）'''
    return '{} {} CST'.format(iso[:10], iso[11:19]) if iso else EMPTY


class Regions:
    '''縣市、鄉鎮市區名稱 → 公開編碼表的編碼。來源可以是編碼表的 csv，也可以是套件的 enum；
    兩邊「台／臺」寫法不一，比對前一律當成「臺」。'''

    def __init__(self, cities, districts):
        self.cities = {_tai(name): code for name, code in dict(cities).items()}          # {'臺北市': 11}
        self.districts = {_tai(name): code for name, code in dict(districts).items()}    # {'臺北市中山區': 1103}

    def encode(self, city, district):
        city_code = self.cities.get(_tai(city)) if city else None
        if city_code is None:
            return self.cities.get('不明', UNKNOWN), EMPTY
        return city_code, self.districts.get(_tai('{}{}'.format(city, district or '')), EMPTY)


def _tai(name):
    return name.replace('台', '臺')


def unit_row(raw, post, unit, unit_key, regions, first_seen=None, last_seen=None, closed=False):
    '''一個出租單位 → {欄名: 值}；沒列到的 1.0 欄位由 rows() 補 '-'。'''
    price = unit.get('monthly_price_twd')
    ping = unit.get('floor_ping')
    floor = unit.get('floor')
    total_floor = post.get('total_floor')
    months = post.get('deposit_months')
    city, district = regions.encode(post.get('region_city'), post.get('region_district'))
    if post.get('closed_at_post'):
        status = DEAL_STATUS
    elif closed or post.get('listing_unavailable'):
        status = CLOSED_STATUS
    else:
        status = 0
    return {
        '物件編號': unit_ids.house_id(raw['post_id'], unit_key),
        '租屋平台': VENDOR,
        '物件網址': raw['permalink'] if raw.get('poster_expectation') in URL_PUBLIC else EMPTY,
        '物件首次發現時間': _time(first_seen),
        '物件最後更新時間': _time(last_seen or first_seen),
        '縣市': city,
        '鄉鎮市區': district,
        '房屋出租狀態': status,
        '月租金': _num(price),
        '押金類型': 0 if months is not None else EMPTY,
        '押金月數': float(months) if months is not None else EMPTY,
        '押金金額': round(months * price) if months is not None and price else EMPTY,
        '每坪租金（含管理費與停車費）': price / ping if price and ping else EMPTY,
        '物件類型': PROPERTY_TYPE.get(unit.get('property_type'), UNKNOWN),
        '所在樓層': _num(floor),
        '建物樓高': _num(total_floor),
        '距頂樓層數': total_floor - floor if floor is not None and total_floor is not None
                      and total_floor >= floor else EMPTY,
        '坪數': float(ping) if ping is not None else EMPTY,
        '衛浴數': _num(unit.get('n_bathroom')),
        '房數': _num(unit.get('n_bedroom')),
        '客廳數': _num(unit.get('n_living_room')),
        '格局編碼（陽台/衛浴/房/廳）': layout_code(None, unit.get('n_bathroom'), unit.get('n_bedroom'),
                                         unit.get('n_living_room')),
        '額外費用_電費？': ELECTRICITY_EXTRA.get(post.get('electricity_type'), EMPTY),
        '刊登者類型': POSTER_TYPE.get(post.get('poster_type'), UNKNOWN),
        '刊登者編碼': short_hash('fb', raw['author_id']),
        '刊登平台刊登時間': raw['posted_at'][:10],
        '重複物件群組編碼': group_key(raw, post, unit, unit_key, city, district),
        '電費計價方式': ELECTRICITY_TYPE.get(post.get('electricity_type'), EMPTY),
        '每度電價': _num(post.get('electricity_per_kwh')),
        '貼文內編號': unit_key,
        # 雅房、分租套房所在那一層的格局，寫法同格局編碼
        '整層格局': layout_code(None, post.get('flat_n_bathroom'), post.get('flat_n_bedroom'),
                            post.get('flat_n_living_room')),
        '路名': normalize_road(post.get('road_name')) or EMPTY,
    }


def full_headers(headers):
    return list(headers) + [name for name in EXTRA_HEADERS if name not in headers]


def rows(headers, raws, posts, regions, heat=None):
    '''headers：公開欄位表（還沒有 EXTRA_HEADERS 的會補在後面）。raws：{post_id: raw 列}（只含要出貨的日包）。posts：抽取結果，依日包先後
    （同一則貼文後面的蓋前面的——改過的貼文以最後一次抽取為準）。heat：{post_id: (首次, 最後, 是否關閉)}。
    回 (列的 list, 統計 dict)。'''
    latest = {}
    for post in posts:
        latest[post['post_id']] = post
    stats = {'posts': 0, 'rows': 0, 'skipped_kind': 0, 'skipped_group': 0, 'skipped_no_raw': 0}
    full = full_headers(headers)
    out = []
    for post_id, post in latest.items():
        raw = raws.get(post_id)
        if raw is None:
            stats['skipped_no_raw'] += 1
            continue
        if raw.get('poster_expectation') not in PUBLISHABLE:
            stats['skipped_group'] += 1
            continue
        if post['post_kind'] != '出租' or not post['units']:
            stats['skipped_kind'] += 1
            continue
        first_seen, last_seen, closed = (heat or {}).get(post_id) or (None, None, False)
        stats['posts'] += 1
        units = [unit_row(raw, post, unit, key, regions, first_seen, last_seen, closed)
                 for unit, key in zip(post['units'], unit_ids.unit_keys(post['units']))]
        groups = collections.Counter(row['重複物件群組編碼'] for row in units)
        for row in units:
            # 同一則貼文裡兩間算出同一個編碼（同樓層同坪數同價、又沒房號）：一則貼文不會把同一間列兩次
            if groups[row['重複物件群組編碼']] > 1:
                row['重複物件群組編碼'] = short_hash(row['重複物件群組編碼'], row['貼文內編號'])
            out.append([row.get(name, EMPTY) for name in full])
    out.sort(key=lambda r: str(r[0]))
    stats['rows'] = len(out)
    return out, stats
