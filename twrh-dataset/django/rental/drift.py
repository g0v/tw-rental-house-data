'''站方改版偵測（2026-12-28 陽台事件後加）：每天替當日抓到的物件頁記兩份「比例表」，和前幾天比。

- values：解析後欄位的值分佈（幾成是 True、幾成大於 0、各編碼各佔幾成）。fill_rate 只看「有沒有值」，
  陽台數被讀成 0 也算有值；這一份看「值對不對」。
- shape：原始頁面（vendor_extra＝整份 detail_dict）的結構指紋——頁面上有哪些區塊、房屋資訊表有哪些
  項目、設備與標籤出現哪些名稱、幾個短欄位長什麼樣（數字換成 N）。站方一改版這份先變，不用等欄位壞掉。

兩份都是 {項目: 比例} 的表，比法相同（`compare`）：新出現、消失、大幅移動。純函數，不 import Django。

隱私：shape 只收白名單裡的欄位（設備、標籤、資訊表項目名與短值的樣式），且只留出現比例達 MIN_KEEP 的項目；
姓名、電話、標題、描述、照片網址一律不進表。
'''
import json
import re
import statistics
from collections import Counter

MIN_KEEP = 0.005          # 比例表只留出現在 0.5% 以上頁面的項目（也擋掉個別刊登才有的字）
MAX_ITEMS = 600
ENUM_MAX_DISTINCT = 15    # 整數欄位相異值不超過這個數，逐值記比例；超過只記「大於 0」的比例

# values 不看的欄位：識別碼、時間、版本
VALUE_SKIP = {'vendor_house_id', 'parsed_version', 'deal_status', 'n_day_deal'}

# shape 白名單
TOKEN_LISTS = ('supported_facility', 'unsupported_facility', 'tags')   # 名稱清單：逐項記
SUBKEY_DICTS = ('misc', 'service')                                     # 資訊表：記項目名與值的樣式
PATTERN_SCALARS = ('deposit', 'floor', 'floor_ping', 'building_type', 'property_type')
# 資訊表裡值是自由文字或個別數值的項目：只記項目名，不記值
SUBKEY_NO_VALUE = {'特色', '租金', '社區', '地址'}
MAX_PATTERN_LEN = 14

_NUM = re.compile(r'\d+(?:[.,]\d+)*')


def pattern(text):
    '''短字串的樣式：數字換成 N（'2陽台'→'N陽台'、'押金兩個月'不變、'15.5坪'→'N坪'）。'''
    return _NUM.sub('N', str(text).strip())


def _trim(counter, n):
    if not n:
        return {}
    items = [(k, c / n) for k, c in counter.items() if c / n >= MIN_KEEP]
    items.sort(key=lambda kv: (-kv[1], kv[0]))
    return {k: round(share, 4) for k, share in items[:MAX_ITEMS]}


def value_profile(rows):
    '''解析後的列 → {'n': 列數, 'shares': {項目: 比例}}。
    bool 欄記 `欄=true`；整數欄相異值少的逐值記 `欄=值`，多的記 `欄>0`；小數欄記 `欄>0`。'''
    n = len(rows)
    by_field = {}
    for row in rows:
        for field, value in row.items():
            if field in VALUE_SKIP or value is None:
                continue
            if isinstance(value, bool):
                by_field.setdefault(field, Counter())['true' if value else 'false'] += 1
            elif isinstance(value, int):
                by_field.setdefault(field, Counter())[value] += 1
            elif isinstance(value, float):
                by_field.setdefault(field, Counter())['>0' if value > 0 else '<=0'] += 1
    counts = Counter()
    for field, seen in by_field.items():
        if 'true' in seen or 'false' in seen:
            counts[field + '=true'] = seen.get('true', 0)
        elif '>0' in seen or '<=0' in seen:
            counts[field + '>0'] = seen.get('>0', 0)
        elif len(seen) <= ENUM_MAX_DISTINCT:
            for value, c in seen.items():
                counts['{}={}'.format(field, value)] = c
        else:
            counts[field + '>0'] = sum(c for value, c in seen.items() if value > 0)
    return {'n': n, 'shares': _trim(counts, n)}


def shape_tokens(extra):
    '''一頁的 detail_dict → 這一頁有的項目（set）。'''
    out = set()
    for key, value in extra.items():
        if value not in (None, '', [], {}):
            out.add('有 ' + key)
    for key in TOKEN_LISTS:
        for item in extra.get(key) or ():
            if isinstance(item, str) and len(item) <= MAX_PATTERN_LEN:
                out.add('{}: {}'.format(key, pattern(item)))
    for key in SUBKEY_DICTS:
        block = extra.get(key)
        if not isinstance(block, dict):
            continue
        for name, value in block.items():
            out.add('{}.{}'.format(key, name))
            if name in SUBKEY_NO_VALUE:
                continue
            for item in (value if isinstance(value, list) else [value]):
                if isinstance(item, str) and len(item) <= MAX_PATTERN_LEN:
                    out.add('{}.{}: {}'.format(key, name, pattern(item)))
    for key in PATTERN_SCALARS:
        value = extra.get(key)
        if isinstance(value, str) and len(value) <= MAX_PATTERN_LEN:
            out.add('{}: {}'.format(key, pattern(value)))
    return out


class ShapeCounter:
    '''逐頁累加（manifest 讀檔時一列一列餵，不把整天的 vendor_extra 留在記憶體）。'''

    def __init__(self):
        self.n = 0
        self.counts = Counter()

    def add(self, vendor_extra):
        if not vendor_extra:
            return
        if isinstance(vendor_extra, str):
            try:
                vendor_extra = json.loads(vendor_extra)
            except ValueError:
                return
        if not isinstance(vendor_extra, dict):
            return
        self.n += 1
        self.counts.update(shape_tokens(vendor_extra))

    def profile(self):
        return {'n': self.n, 'shares': _trim(self.counts, self.n)}


def _field(item):
    return re.split(r'[=>]', item, 1)[0]


def compare(today, history, min_share=0.03, ratio=3.0, abs_shift=0.15, skip_new_fields=False):
    '''今天的比例表 vs 前幾天的（各是 {項目: 比例}）→ 變化清單，最嚴重的在前。

    基準＝每個項目在 history 各天比例的中位數（那天沒有＝0）。
    - 新出現：今天 ≥ min_share，且是基準的 ratio 倍以上
    - 消失：基準 ≥ min_share，今天不到基準的 1/ratio
    - 移動：兩邊差了 abs_shift 以上
    回 [{'item', 'kind', 'today', 'ref'}]。'''
    if not history:
        return []
    out = []
    # 我們自己新增的欄位（多數的前幾天整欄都沒有）不算站方變化：上線那幾天不報
    fresh = set()
    if skip_new_fields:
        for field in {_field(k) for k in today}:
            have = sum(1 for h in history if any(_field(k) == field for k in h))
            if have * 2 < len(history):
                fresh.add(field)
    for item in set(today) | {k for h in history for k in h}:
        if _field(item) in fresh:
            continue
        now = today.get(item, 0.0)
        ref = statistics.median(h.get(item, 0.0) for h in history)
        if now >= min_share and now >= ref * ratio and now - ref >= min_share:
            kind = '新出現'
        elif ref >= min_share and now * ratio <= ref and ref - now >= min_share:
            kind = '消失'
        elif abs(now - ref) >= abs_shift:
            kind = '移動'
        else:
            continue
        out.append({'item': item, 'kind': kind, 'today': round(now, 4), 'ref': round(ref, 4)})
    out.sort(key=lambda d: -abs(d['today'] - d['ref']))
    return out
