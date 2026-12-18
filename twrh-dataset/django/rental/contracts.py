'''normalized 契約（Phase 4：檔案分區的 schema 之家）。

架構計畫〈schema 演進紀律〉：raw 無 schema、vendor parse 中間產物
（detail_dict）不再持久化，落地的是我們控制的 normalized 契約。兩張表：

- **list stub**（4a）：list 頁的一次觀測，一筆＝一戶一輪；`fingerprint`
  存雜湊不存 title 原文（raw 365 天過期後 stub 仍可永存）。
- **parsed**（4b）：detail 成功解析後的 normalized 列（＝GenericHouseItem
  欄位），一筆＝一戶一次 detail；同日多輪各自一個 parquet。

契約只增不改：新欄位 nullable append；改語意＝新欄位＋棄用註記；讀取端
`union_by_name` 掃跨日分區。這裡不 import Django——manage.py 行程、
scrapy 行程與離線工具（rerun_from_raws）三處共用，且 4f 去 Django 時
它就是 models.py 的接替者。pyarrow 只在 parquet 寫入時才 import。
'''
import enum
import hashlib
import json
from datetime import date, datetime

LIST_STUB_VERSION = 1
PARSED_VERSION = 3   # 2：加 vendor_extra（2026-09-14）；3：加 DERIVED_FIELDS（schema 1.0）

# --- 型別代號（與 pyarrow 解耦，pack 時再映射） -------------------------------
STR, I32, I64, F64, BOOL, TS, JSON = 'str', 'i32', 'i64', 'f64', 'bool', 'ts', 'json'

# list stub：normalized 子集（list 頁本來就沒有 detail 欄位）；
# 不含 title／imgs／contact 姓名等原文，指紋另存雜湊
LIST_STUB_FIELDS = [
    ('vendor', STR),            # vendor 短名（'591'），對齊目錄／S3 key
    ('vendor_house_id', STR),
    ('date', STR),              # 日期 bucket（TWRH_TARGET_DATE）
    ('run', STR),               # flow run id：run／sweep-HHMM／manual
    ('seen_at', TS),            # 真實觀測時刻（記錄型時間戳，與 bucket 分開）
    ('fingerprint', STR),       # sha1(price, title)[:16]
    ('top_region', I32),
    ('sub_region', I32),
    ('property_type', I32),
    ('monthly_price', I64),
    ('min_monthly_price', I64),
    ('per_ping_price', F64),
    ('floor_ping', F64),
    ('floor', I32),
    ('total_floor', I32),
    ('is_rooftop', BOOL),
    ('dist_to_highest_floor', I32),
    ('n_bed_room', I32),
    ('n_living_room', I32),
    ('n_bath_room', I32),
    ('apt_feature_code', STR),
    ('rough_address', STR),
    ('contact', I32),
    ('can_cook', BOOL),
    ('allow_pet', BOOL),
    ('stub_version', I32),
]
LIST_FINGERPRINT_KEYS = ('price', 'title')

# parsed：BaseHouse 全欄（vendor FK→短名字串、Point→lat/lng、JSON→字串、
# author 電話→雜湊）＋來源欄
PARSED_FIELDS = [
    ('vendor', STR),
    ('vendor_house_id', STR),
    ('date', STR),
    ('run', STR),
    ('crawled_at', TS),
    ('parser_version', STR),    # scrapy-tw-rental-house 版本
    ('top_region', I32),
    ('sub_region', I32),
    ('deal_time', TS),
    ('deal_status', I32),
    ('n_day_deal', I32),
    ('vendor_house_url', STR),
    ('monthly_price', I64),
    ('min_monthly_price', I64),
    ('deposit_type', I32),
    ('n_month_deposit', F64),
    ('deposit', I64),
    ('is_require_management_fee', BOOL),
    ('monthly_management_fee', I64),
    ('has_parking', BOOL),
    ('is_require_parking_fee', BOOL),
    ('monthly_parking_fee', I64),
    ('per_ping_price', F64),
    ('building_type', I32),
    ('property_type', I32),
    ('is_rooftop', BOOL),
    ('floor', I32),
    ('total_floor', I32),
    ('dist_to_highest_floor', I32),
    ('floor_ping', F64),
    ('n_living_room', I32),
    ('n_bed_room', I32),
    ('n_bath_room', I32),
    ('n_balcony', I32),
    ('apt_feature_code', STR),
    ('rough_address', STR),
    ('rough_lat', F64),
    ('rough_lng', F64),
    ('additional_fee', JSON),
    ('living_functions', JSON),
    ('transportation', JSON),
    ('has_tenant_restriction', BOOL),
    ('has_gender_restriction', BOOL),
    ('gender_restriction', I32),
    ('can_cook', BOOL),
    ('allow_pet', BOOL),
    ('has_perperty_registration', BOOL),
    ('facilities', JSON),
    ('contact', I32),
    ('author_key', STR),        # sha1(author 識別字串)[:16]，仲介行為分析用
    ('agent_org', STR),
    ('imgs', JSON),
    # vendor parse 的整份中間產物（現制 HouseEtc.detail_dict）原樣落地（2026-09-14 拍板，
    # parsed_version 2）：parser 只維護站方今天的版式、舊版式 parser 只在 git history／
    # 舊 release，raw 又只留 365 天——沒有這欄，parser 死掉的年代就沒有任何可讀產物。
    # snapshot 跟著攜帶（最新一次 detail 的 dict）；schema 1.0 的 vendor 獨有欄從這裡升格。
    ('vendor_extra', JSON),
    ('parsed_version', I32),
]

# parsed_version 3（schema 1.0，2026-12）：套件 2.6.0 起 detail item 帶的推導欄
# （scrapy_twrh rental591/detail_derived.py，全部出自同一頁 detail）。每晚算好落地，
# snapshot 跟著攜帶，export 只讀欄位；版本 3 之前的列才由 export 從 vendor_extra 補算。
# 與其他 parsed 欄不同：**版本 3 的 detail 列對這些欄是 None 也照蓋**（snapshot.fold）——
# 它們出自自由文字，「這次頁面沒寫」就是現況，留舊值會把刊登者刪掉的條件一直帶下去。
DERIVED_FIELDS = [
    ('vendor_posted_at', STR),           # 平台宣稱的刊登日 YYYY-MM-DD
    ('n_imgs', I32),                     # 「查看全部 N 張照片」
    ('electricity_fee_type', I32),
    ('electricity_fee_per_kwh', F64),
    ('water_fee_type', I32),
    ('charges_agent_fee', BOOL),
    ('agent_fee_months', F64),
    ('min_lease_months', F64),
    ('tenant_requirements', JSON),       # list[str]
    ('legal_use', I32),
    ('decoration_level', I32),
    ('floor_ping_building', F64),
    ('tax_deductible', BOOL),
    ('household_registration_ok', BOOL),
    ('accepts_rent_subsidy', BOOL),
    ('is_social_housing', BOOL),
    ('tags', JSON),                      # list[str]
]
DERIVED_NAMES = tuple(name for name, _ in DERIVED_FIELDS)
PARSED_FIELDS += DERIVED_FIELDS
# 推導一定會給值的欄（enum，沒寫＝0 未填）：item 有它＝這列是推導過的
# （591 的車位刊登套件只出基本欄、不推導，那些列照實標 2；export 本來就不出車位）
_DERIVED_MARKER = 'electricity_fee_type'

# deal event（4d 前置）：591 成交列表一筆＝一個事件；detail 404／list 消失不在這裡，
# 那是 snapshot 摺疊時的推導（deal_source='inferred'）
DEAL_EVENT_FIELDS = [
    ('vendor', STR),
    ('vendor_house_id', STR),
    ('date', STR),
    ('run', STR),
    ('seen_at', TS),
    ('deal_time', TS),          # vendor 給的成交日（台灣日曆日，+08:00 00:00）
    ('n_day_deal', I32),        # vendor 給的「N天成交」
    ('event_version', I32),
]
DEAL_EVENT_VERSION = 1

# snapshot（4c）：每日每戶一列＝parsed 全欄＋摺疊狀態（carry 欄）。
# 每日運行是一階遞迴 f(昨日 snapshot, 今日 stubs／parsed／deal events)，見 rental/snapshot.py
SNAPSHOT_CARRY_FIELDS = [
    ('source', STR),                     # detail｜list｜carry：今日這列的來源
    ('last_detail_at', TS),              # 上次 detail 成功解析（seed stale 判準）
    ('last_fingerprint', STR),           # 最後一次 list 指紋（今日或更早）
    ('fingerprint_at_last_detail', STR), # 上次 detail 當下的 list 指紋（seed 指紋判準＝與 last_fingerprint 比）
    ('days_absent', I32),                # 連續不在 list 的天數（seed 缺席判準）
    ('last_seen_at', TS),                # 最後一次出現在 list（seed 回列判準）
    ('first_seen_at', TS),               # 首見（n_day_deal 推導的起點）
    ('deal_source', STR),                # deals｜inferred：DEAL 狀態的來源（#10 拍板）
    ('snapshot_version', I32),
    # snapshot_version 2（schema 1.0，2026-12）
    ('detail_parsed_version', I32),      # 上次 detail 那列的 parsed_version（<3＝推導欄沒算過）
    ('first_monthly_price', I64),        # 第一次觀測到的月租金；2026-09-01 就在架的戶不可知＝NULL
    ('n_price_changes', I32),            # 月租金改變次數（2026-09-01 起）；NULL＝還沒觀測到月租金
]
SNAPSHOT_FIELDS = [f for f in PARSED_FIELDS if f[0] not in ('run', 'parsed_version')] \
    + SNAPSHOT_CARRY_FIELDS
SNAPSHOT_VERSION = 2

_SCALAR_FROM_ITEM = {name for name, _ in PARSED_FIELDS} - {
    'vendor', 'vendor_house_id', 'date', 'run', 'crawled_at',
    'parser_version', 'rough_lat', 'rough_lng', 'author_key', 'parsed_version',
    'vendor_extra'}


def short_hash(*parts):
    payload = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(payload.encode('utf-8')).hexdigest()[:16]


def list_fingerprint(raw_dict):
    '''list 指紋：只看 price／title（update_time 是相對字串會天天漂）。
    與 pipeline 舊制的 (price, title) 比對同義，只是改存雜湊。'''
    return short_hash(*[raw_dict.get(key) for key in LIST_FINGERPRINT_KEYS])


def _plain(value):
    '''item 值 → 可 JSON 化的 normalized 值。'''
    if isinstance(value, enum.Enum):
        return int(value) if isinstance(value, int) else value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def list_stub(vendor_short, house_id, date_str, run, seen_at, fingerprint,
              generic_fields):
    row = {
        'vendor': vendor_short,
        'vendor_house_id': str(house_id),
        'date': date_str,
        'run': run,
        'seen_at': seen_at.isoformat(),
        'fingerprint': fingerprint,
        'stub_version': LIST_STUB_VERSION,
    }
    for name, _ in LIST_STUB_FIELDS:
        if name in row:
            continue
        row[name] = _plain(generic_fields.get(name))
    return row


def parsed_row(vendor_short, house_id, date_str, run, crawled_at,
               parser_version, generic_fields, vendor_extra=None):
    '''vendor_extra：vendor parse 的整份中間 dict（RawHouseItem['dict']），存 JSON 字串；
    404／拒解析列沒有，留 NULL。'''
    row = {
        'vendor': vendor_short,
        'vendor_house_id': str(house_id),
        'date': date_str,
        'run': run,
        'crawled_at': crawled_at.isoformat(),
        'parser_version': parser_version,
        # 套件 < 2.6.0 的 item 沒有推導欄：照實標 2，export 才知道要從 vendor_extra 補算
        'parsed_version': PARSED_VERSION if generic_fields.get(_DERIVED_MARKER) is not None else 2,
        'rough_lat': None,
        'rough_lng': None,
        'author_key': None,
        'vendor_extra': coerce_value(vendor_extra, JSON) if vendor_extra else None,
    }
    coord = generic_fields.get('rough_coordinate')
    if coord is not None:
        # item 是 (lat, lng) tuple。pipeline 直接 Point(tuple) 入庫，所以本專案 DB 的
        # PointField 是 x=lat、y=lng（與 GIS 慣例 x=lng 相反；2026-09-09 parsedcheck
        # 實測確認）——讀 DB Point 時照這個約定拆，不要「修正」它
        if hasattr(coord, 'y') and hasattr(coord, 'x'):
            row['rough_lat'], row['rough_lng'] = float(coord.x), float(coord.y)
        else:
            row['rough_lat'], row['rough_lng'] = float(coord[0]), float(coord[1])
    author = generic_fields.get('author')
    if author:
        row['author_key'] = short_hash(str(author))
    for name in _SCALAR_FROM_ITEM:
        row[name] = _plain(generic_fields.get(name))
    return row


# deal591 的成交事件 item 只帶這幾個 key（沒有 detail 欄位）——pipeline 用它分辨
# 「成交事件」與「detail 解析列」，兩者都是 GenericHouseItem。
# 必須與 scrapy_twrh deal_mixin 實際 yield 的 key 一致：2026-09-12 首夜漏了
# vendor_house_url，整晚 6,841 筆事件 is_deal_event 判假、deals 分區空
DEAL_EVENT_ITEM_KEYS = {'vendor', 'vendor_house_id', 'vendor_house_url',
                        'deal_status', 'deal_time', 'n_day_deal'}
DEAL_STATUS_DEAL = 2   # rental.enums.DealStatusType.DEAL（只增不改）


def is_deal_event(item):
    return item.get('deal_status') == DEAL_STATUS_DEAL and \
        item.get('deal_time') is not None and set(item.keys()) <= DEAL_EVENT_ITEM_KEYS


# detail 404／舊版模板拒解析時，package 只 yield 這三個 key（deal_status=NOT_FOUND）、沒有
# RawHouseItem——關閉訊號也要進 parsed 分區，snapshot 才摺得出 NOT_FOUND
# （2026-09-12 首個 snapshotcheck：3,924 戶 DB 已關閉、snapshot 仍 OPENED）
CLOSURE_ITEM_KEYS = {'vendor', 'vendor_house_id', 'deal_status'}
DEAL_STATUS_NOT_FOUND = 1   # rental.enums.DealStatusType.NOT_FOUND（只增不改）


def is_closure(item):
    return item.get('deal_status') == DEAL_STATUS_NOT_FOUND and \
        set(item.keys()) <= CLOSURE_ITEM_KEYS


def deal_event_row(vendor_short, house_id, date_str, run, seen_at, deal_time, n_day_deal):
    return {
        'vendor': vendor_short,
        'vendor_house_id': str(house_id),
        'date': date_str,
        'run': run,
        'seen_at': seen_at.isoformat(),
        'deal_time': _plain(deal_time),
        'n_day_deal': n_day_deal,
        'event_version': DEAL_EVENT_VERSION,
    }


# --- pyarrow 映射（只在 pack 時用） ---------------------------------------------

def arrow_schema(fields):
    import pyarrow as pa
    mapping = {
        STR: pa.string(), I32: pa.int32(), I64: pa.int64(), F64: pa.float64(),
        BOOL: pa.bool_(), TS: pa.timestamp('us', tz='UTC'), JSON: pa.string(),
    }
    return pa.schema([pa.field(name, mapping[kind], nullable=True)
                      for name, kind in fields])


def _parse_ts(value):
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value)


def coerce_value(value, kind):
    if value is None or value == '':
        return None
    if kind == TS:
        return _parse_ts(value)
    if kind in (I32, I64):
        return int(value)
    if kind == F64:
        return float(value)
    if kind == BOOL:
        return bool(value)
    if kind == JSON:
        return value if isinstance(value, str) else json.dumps(
            value, ensure_ascii=False, sort_keys=True)
    return str(value)


def coerce_row(row, fields):
    '''jsonl 列 → 符合 schema 的 python dict（缺欄補 None、型別收斂）。'''
    return {name: coerce_value(row.get(name), kind) for name, kind in fields}
