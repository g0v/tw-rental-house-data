'''公開資料集 schema 1.0（docs/schema-1.0-draft.md §3）：新增欄位、deprecated 欄位、`_meta.json`。

0.3 的欄位表（raw_export.RawExport.headers＋家具欄）原樣保留在前，1.0 只在**後面**加欄、
把 deprecated 的 14 欄值固定成 `-`；`--schema 0.3` 走的是完全沒有這個模組的舊路徑
（2026 年度包維持 0.3，§3.9）。

新欄位的來源（2026-12-18 拍板：每晚算好存下來，export 只讀；重算是例外）：
- **snapshot 的推導欄**（contracts.DERIVED_FIELDS，parsed_version 3 起每晚由套件算好落地）
  與**價格 carry 欄**（first_monthly_price／n_price_changes，每晚摺疊遞推）：直接讀。
- **由已存欄位算**：重複物件群組編碼（rental/dupkey.py）、在架天數。
- **例外路徑**——列上沒有上面那些欄（`detail_parsed_version` < 3：上線前的 detail、內部
  重出的 10／11 月；`n_price_changes` 為 NULL）才補算：推導欄由 snapshot 攜帶的
  `vendor_extra` 經套件的純函數 `detail_derived.derive_detail_fields` 重算，價格兩欄查
  價格帳（rental/pricehist.py）。1.1 拿掉。
'''
import json
from datetime import date, datetime

from rental import dupkey, pricehist
from twrhctl import tz
from .field import Field

DATASET_VERSION = '1.0'
REMOVE_IN = '1.1'
SCHEMA_URL = 'https://rentalhouse.g0v.ddio.io/about-data-set/1.0'

# 例外路徑多讀的欄：整份 dict 只在建窗時逐批掃過、當場推導成小值，不留在記憶體。
# 照片數不看 snapshot 的 `imgs`：頁面相簿只給前五張，那一欄的長度封頂在 5（2026-12-18 實測），
# 真正的張數由 2.6.0 起的 parser 另外讀（dict 的 photo_count），更早的列不出值
HEAVY_COLUMNS = ('vendor_extra',)

# 0.3 欄位中 1.0 起值恆 `-` 的 14 欄（§3.4）：以 (column, field) 指認
DEPRECATED = {
    ('living_functions', 'school'), ('living_functions', 'park'),
    ('living_functions', 'dept_store'), ('living_functions', 'conv_store'),
    ('living_functions', 'traditional_mkt'), ('living_functions', 'night_mkt'),
    ('living_functions', 'hospital'),
    ('transportation', 'subway'), ('transportation', 'bus'),
    ('transportation', 'train'), ('transportation', 'hsr'),
    ('transportation', 'public_bike'),
    ('facilities', '桌子'), ('facilities', '椅子'),
}


def _join(values):
    return '|'.join(values) if values else None


def new_fields(enums):
    '''1.0 新增欄位，順序即 CSV 欄序（§3.3）。source 一律 `x_` 開頭，避免與 snapshot 欄撞名。

    草案原有「提供家具_桌椅？」：591 於 2026-12-15 前後把「桌椅」從物件頁的設備清單拿掉
    （12/16 起爬到的頁面 99% 沒有這一項），欄位還沒出貨就沒有來源，不加。'''
    return [
        Field('vendor_posted_at', '刊登平台刊登時間', source='x_vendor_posted_at'),
        Field('first_monthly_price', '首見月租金', source='x_first_monthly_price'),
        Field('n_price_changes', '價格變動次數', source='x_n_price_changes'),
        Field('days_listed', '在架天數', source='x_days_listed'),
        Field('dup_key', '重複物件群組編碼', source='x_dup_key'),
        Field('n_imgs', '照片數', source='x_n_imgs'),
        Field('electricity_fee_type', '電費計價方式', source='x_electricity_fee_type',
              enum=enums.ElectricityFeeType),
        Field('electricity_fee_per_kwh', '每度電價', source='x_electricity_fee_per_kwh'),
        Field('water_fee_type', '水費計價方式', source='x_water_fee_type',
              enum=enums.WaterFeeType),
        Field('charges_agent_fee', '收取服務費？', source='x_charges_agent_fee'),
        Field('agent_fee_months', '仲介服務費（月數）', source='x_agent_fee_months'),
        Field('min_lease_months', '最短租期（月）', source='x_min_lease_months'),
        Field('tenant_requirements', '身份要求', source='x_tenant_requirements'),
        Field('legal_use', '法定用途', source='x_legal_use', enum=enums.LegalUseType),
        Field('decoration_level', '裝潢程度', source='x_decoration_level',
              enum=enums.DecorationLevel),
        Field('floor_ping_building', '建物面積', source='x_floor_ping_building'),
        Field('tax_deductible', '可報稅？', source='x_tax_deductible'),
        Field('household_registration_ok', '可入籍？', source='x_household_registration_ok'),
        Field('accepts_rent_subsidy', '接受租金補貼？', source='x_accepts_rent_subsidy'),
        Field('is_social_housing', '社會住宅？', source='x_is_social_housing'),
        Field('tags', '平台標籤', source='x_tags'),
    ]


# 推導欄（＝contracts.DERIVED_NAMES；順序固定，例外路徑建窗時存成 tuple 省記憶體）
EXTRA_KEYS = (
    'vendor_posted_at', 'electricity_fee_type', 'electricity_fee_per_kwh',
    'water_fee_type', 'charges_agent_fee', 'agent_fee_months', 'min_lease_months',
    'tenant_requirements', 'legal_use', 'decoration_level', 'floor_ping_building',
    'tax_deductible', 'household_registration_ok',
    'accepts_rent_subsidy', 'is_social_housing', 'tags', 'n_imgs',
)


def _plain(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return int(value)      # IntEnum → int（3.10 的 str(IntEnum) 會印成員名）
    if isinstance(value, float) and value.is_integer():
        return int(value)      # 12.0 → 12：parquet 的 F64 欄與套件算出的 int 出同一個字
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return _join([str(v) for v in value])
    return value


def derive_extra(vendor_extra, crawled_at):
    '''一戶的重欄 → EXTRA_KEYS 順序的 tuple。vendor_extra 為 None（從未 detail 成功、或
    2026-09-14 前的列未回補）＝全 None。'''
    # 延後 import：scrapy-tw-rental-house < 2.6.0 沒有這個模組，0.3 路徑不該因此載不進來
    from scrapy_twrh.spiders.rental591.detail_derived import derive_detail_fields

    out = dict.fromkeys(EXTRA_KEYS)
    if vendor_extra:
        detail_dict = json.loads(vendor_extra) if isinstance(vendor_extra, str) else vendor_extra
        if isinstance(detail_dict, dict):
            derived = derive_detail_fields(detail_dict, crawled_at)
            for key in EXTRA_KEYS:
                if key in derived:
                    out[key] = _plain(derived[key])
    return tuple(out[key] for key in EXTRA_KEYS)


DERIVED_SINCE = 3   # parsed_version：這版起 snapshot 列上有推導欄
# 1.0 多讀的 snapshot 欄
SNAPSHOT_COLUMNS = EXTRA_KEYS + ('detail_parsed_version', 'first_monthly_price',
                                 'n_price_changes', 'parser_version')
_JSON_LISTS = ('tenant_requirements', 'tags')


def needs_fallback(detail_parsed_version):
    return (detail_parsed_version or 0) < DERIVED_SINCE


def stored_extra(raw):
    '''snapshot 列上已存的推導欄 → EXTRA_KEYS 順序的 tuple（list 欄存的是 JSON 字串）。'''
    out = []
    for key in EXTRA_KEYS:
        value = raw.get(key)
        if key in _JSON_LISTS and isinstance(value, str):
            value = json.loads(value)
        out.append(_plain(value))
    return tuple(out)


def days_listed(first_seen, updated, deal_time):
    '''首見到成交日（有的話）或最後更新的天數；任一端缺就是 None。'''
    end = deal_time or updated
    if first_seen is None or end is None:
        return None
    days = (tz.localtime(end).date() - tz.localtime(first_seen).date()).days
    return days if days >= 0 else None


def decorate_row(row, raw, fallback_extra, ledger_entry):
    '''把 1.0 新欄位放進 export 列（key＝Field.source）。
    fallback_extra：例外路徑從 vendor_extra 補算的 tuple（列上已有推導欄時不看）；
    ledger_entry：零引數函數，列上沒有價格 carry 欄時才呼叫、回價格帳的一筆或 None。'''
    extra = fallback_extra if needs_fallback(raw.get('detail_parsed_version')) else stored_extra(raw)
    for key, value in zip(EXTRA_KEYS, extra or ()):
        row['x_' + key] = value
    row['x_dup_key'] = dupkey.dup_key(raw)
    row['x_days_listed'] = days_listed(raw.get('first_seen_at'), row.get('updated'),
                                       raw.get('deal_time'))
    if raw.get('n_price_changes') is not None:
        row['x_n_price_changes'] = raw['n_price_changes']
        row['x_first_monthly_price'] = raw.get('first_monthly_price')
        return row
    entry = ledger_entry()
    if entry is not None:
        row['x_n_price_changes'] = entry[pricehist.N_CHANGES]
        if pricehist.first_price_known(entry):
            row['x_first_monthly_price'] = entry[pricehist.FIRST_PRICE]
    return row


def field_status(headers):
    '''`_meta.json` 的 fields：欄名（CSV 表頭）→ {status[, remove_in]}。'''
    from . import schema11
    new = {f.zh for f in new_fields(_EnumStub())} | set(schema11.NEW_NAMES)
    out = {}
    for header in headers:
        if getattr(header, 'deprecated', False):
            out[header.zh] = {'status': 'deprecated', 'remove_in': REMOVE_IN}
        elif header.zh in new:
            out[header.zh] = {'status': 'experimental'}
        else:
            out[header.zh] = {'status': 'stable'}
    return out


class _EnumStub:
    def __getattr__(self, _name):
        return None


def build_meta(kind, period, generated_at, vendor_rows, headers, parser_versions=None,
               known_issues=None, version=DATASET_VERSION, vendor_extra=None):
    '''zip 內的 `_meta.json`（§3.2）。vendor_rows：{vendor 名: 列數}（含 `_total` 會被略過）。
    vendor_extra：{vendor 名: 要併進該 vendor 條目的 dict}（1.1 的臉書列：貼文數、日包起訖）。'''
    schema_url = SCHEMA_URL.replace(DATASET_VERSION, version)
    vendors = {}
    for name, rows in vendor_rows.items():
        if name == '_total':
            continue
        entry = {'rows': rows}
        if parser_versions and parser_versions.get(name):
            entry['parser_versions'] = parser_versions[name]
        entry.update((vendor_extra or {}).get(name) or {})
        vendors[name] = entry
    return {
        'dataset_version': version,
        'encoding': 'utf-8',
        'kind': kind,
        'period': period,
        'generated_at': generated_at.isoformat(timespec='seconds'),
        'vendors': vendors,
        'rows': sum(entry['rows'] for entry in vendors.values()),
        'schema_url': schema_url,
        'codebook_url': schema_url + '#編碼表',
        'fields': field_status(headers),
        'known_issues': known_issues or [],
    }
