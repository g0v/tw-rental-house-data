'''公開資料集 schema 1.0（docs/schema-1.0-draft.md §3）：新增欄位、deprecated 欄位、`_meta.json`。

0.3 的欄位表（raw_export.RawExport.headers＋家具欄）原樣保留在前，1.0 只在**後面**加欄、
把 deprecated 的 14 欄值固定成 `-`；`--schema 0.3` 走的是完全沒有這個模組的舊路徑
（2026 年度包維持 0.3，§3.9）。

新欄位的三個來源：
- **vendor_extra**（snapshot 攜帶的最新一次 detail 的整份 dict）→ 套件的純函數
  `detail_derived.derive_detail_fields` 重算。不落 parsed 欄：規則還在「實驗中」，
  改規則＝重出，不必回填分區。
- **snapshot 既有欄**：照片數（`imgs`）、重複物件群組編碼（rental/dupkey.py）、在架天數。
- **價格帳**（rental/pricehist.py）：首見月租金、價格變動次數。
'''
import json
from datetime import date, datetime

from rental import dupkey, pricehist
from twrhctl import tz
from .field import Field

DATASET_VERSION = '1.0'
REMOVE_IN = '1.1'
SCHEMA_URL = 'https://rentalhouse.g0v.ddio.io/about-data-set/1.0'

# snapshot 讀取端為 1.0 多讀的欄：重的（整份 dict、照片網址）只在建窗時逐批掃過、
# 當場推導成小值，不留在記憶體
HEAVY_COLUMNS = ('vendor_extra', 'imgs')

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
    '''1.0 新增欄位，順序即 CSV 欄序（§3.3）。source 一律 `x_` 開頭，避免與 snapshot 欄撞名。'''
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
        Field('contact_verified', '刊登者已驗證？', source='x_contact_verified'),
        Field('tax_deductible', '可報稅？', source='x_tax_deductible'),
        Field('household_registration_ok', '可入籍？', source='x_household_registration_ok'),
        Field('accepts_rent_subsidy', '接受租金補貼？', source='x_accepts_rent_subsidy'),
        Field('is_social_housing', '社會住宅？', source='x_is_social_housing'),
        Field('facilities', '提供家具_桌椅？', field='桌椅'),
        Field('tags', '平台標籤', source='x_tags'),
    ]


# vendor_extra 推導出來、要留到出列時的欄（順序固定，建窗時存成 tuple 省記憶體）
EXTRA_KEYS = (
    'vendor_posted_at', 'electricity_fee_type', 'electricity_fee_per_kwh',
    'water_fee_type', 'charges_agent_fee', 'agent_fee_months', 'min_lease_months',
    'tenant_requirements', 'legal_use', 'decoration_level', 'floor_ping_building',
    'contact_verified', 'tax_deductible', 'household_registration_ok',
    'accepts_rent_subsidy', 'is_social_housing', 'tags', 'n_imgs',
)


def _plain(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return int(value)      # IntEnum → int（3.10 的 str(IntEnum) 會印成員名）
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return _join([str(v) for v in value])
    return value


def derive_extra(vendor_extra, imgs, crawled_at):
    '''一戶的重欄 → EXTRA_KEYS 順序的 tuple。vendor_extra 為 None（從未 detail 成功、或
    2026-09-14 前的列未回補）＝dict 推導欄全 None；照片數另看 imgs。'''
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
    if imgs:
        try:
            out['n_imgs'] = len(json.loads(imgs) if isinstance(imgs, str) else imgs)
        except (TypeError, ValueError):
            out['n_imgs'] = None
    return tuple(out[key] for key in EXTRA_KEYS)


def days_listed(first_seen, updated, deal_time):
    '''首見到成交日（有的話）或最後更新的天數；任一端缺就是 None。'''
    end = deal_time or updated
    if first_seen is None or end is None:
        return None
    days = (tz.localtime(end).date() - tz.localtime(first_seen).date()).days
    return days if days >= 0 else None


def decorate_row(row, raw, extra, ledger_entry):
    '''把 1.0 新欄位放進 export 列（key＝Field.source）。'''
    for key, value in zip(EXTRA_KEYS, extra or ()):
        row['x_' + key] = value
    row['x_dup_key'] = dupkey.dup_key(raw)
    row['x_days_listed'] = days_listed(raw.get('first_seen_at'), row.get('updated'),
                                       raw.get('deal_time'))
    if ledger_entry is not None:
        row['x_n_price_changes'] = ledger_entry[pricehist.N_CHANGES]
        if pricehist.first_price_known(ledger_entry):
            row['x_first_monthly_price'] = ledger_entry[pricehist.FIRST_PRICE]
    return row


def field_status(headers):
    '''`_meta.json` 的 fields：欄名（CSV 表頭）→ {status[, remove_in]}。'''
    new = {f.zh for f in new_fields(_EnumStub())}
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
               known_issues=None):
    '''zip 內的 `_meta.json`（§3.2）。vendor_rows：{vendor 名: 列數}（含 `_total` 會被略過）。'''
    vendors = {}
    for name, rows in vendor_rows.items():
        if name == '_total':
            continue
        entry = {'rows': rows}
        if parser_versions and parser_versions.get(name):
            entry['parser_versions'] = parser_versions[name]
        vendors[name] = entry
    return {
        'dataset_version': DATASET_VERSION,
        'encoding': 'utf-8',
        'kind': kind,
        'period': period,
        'generated_at': generated_at.isoformat(timespec='seconds'),
        'vendors': vendors,
        'rows': sum(entry['rows'] for entry in vendors.values()),
        'schema_url': SCHEMA_URL,
        'codebook_url': SCHEMA_URL + '#編碼表',
        'fields': field_status(headers),
        'known_issues': known_issues or [],
    }
