'''
raw dict -> the fields added in schema 1.0 (package 2.6.0).

Everything here is a pure function of the dict `get_detail_raw_attrs` returns,
plus the day the page was crawled. No spider, no response, no network - so the
same code runs at crawl time (`DetailMixin.gen_detail_shared_attrs`) and over
dicts stored long ago (twrh-dataset keeps the whole dict of every crawl and
derives the published columns from it).

Rules of the house:

- a field the page does not state is None, never a guess. 「5」 as an
  electricity fee might well be 5 NTD per kWh, it stays None.
- the dict shape of an older release must keep working, a key which is not
  there is simply "the page did not say".
'''
import re
from datetime import date, datetime, timedelta, timezone

from scrapy_twrh.spiders import enums

TAIPEI = timezone(timedelta(hours=8))

VALUE_SEPARATOR = '、'

# tag 591 shows on the page -> field. 591 renames tags often, the raw list is
# kept in `tags` for that reason.
TAG_FIELDS = {
    'tax_deductible': '可報稅',
    'household_registration_ok': '可入籍',
    'accepts_rent_subsidy': '租金補貼',
    'is_social_housing': '社會住宅',
}

ELECTRICITY_FIXED = {
    '臺電繳費': enums.ElectricityFeeType.依台電帳單,
    '平分賬單': enums.ElectricityFeeType.平分帳單,
}

WATER_FIXED = {
    '臺水繳費': enums.WaterFeeType.依台水帳單,
    '平分賬單': enums.WaterFeeType.平分帳單,
}

# 591 shortens 見使用執照 to 見使照 on most pages, both are the same value
LEGAL_USE_ALIAS = {
    '見使照': '見使用執照',
}

ZH_DIGIT = {
    '一': '1', '二': '2', '兩': '2', '三': '3', '四': '4', '五': '5',
    '六': '6', '七': '7', '八': '8', '九': '9', '十': '10',
}

NUMBER = r'(\d+(?:\.\d+)?)'
# 每度5元 / 每度 $5 / 每度：5
PER_KWH_AFTER = re.compile(r'每度\s*(?:電)?\s*[:：/／]?\s*(?:NT)?\$?\s*' + NUMBER)
# 夏季6元/度；非夏5 - a second price may hide in words no pattern reads
SEASONAL = re.compile(r'[夏冬季]')
# 5元/度 / 5.5/度 / 5元每度
PER_KWH_BEFORE = re.compile(NUMBER + r'\s*(?:元|塊|圓)?\s*(?:[/／]\s*|每)度')
# a price outside of this range is a typo or not a price per kWh at all
PER_KWH_RANGE = (1, 20)

LEASE_WORDS = {
    '半年': 6,
    '一年': 12,
    '兩年': 24,
    '二年': 24,
    '三個月': 3,
}
LEASE_PATTERN = re.compile(r'(\d+(?:\.\d+)?)\s*(年|個月|天)')

POSTED_ON = re.compile(r'(\d{1,2})月(\d{1,2})日發[佈布]')
POSTED_AGO = re.compile(r'(\d+)\s*(天|小時|分鐘)前發[佈布]')


def text_of(value):
    '''
    The raw parser stores a 房屋詳情 value as a list split on 、, a rule of
    the house as plain text. Give the text 591 showed in both cases.
    '''
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        value = VALUE_SEPARATOR.join(str(token) for token in value)
    value = str(value).strip()
    return value or None


def misc_text(detail_dict, *labels):
    '''
    Text of the first label which is there. 591 renames labels now and then,
    建物面積 became 建物坪數 in 2026-12, callers pass every name they know of,
    newest first.
    '''
    misc = detail_dict.get('misc') or {}
    if not isinstance(misc, dict):
        return None

    for label in labels:
        if label in misc:
            return text_of(misc[label])

    return None


def service_text(detail_dict, label):
    service = detail_dict.get('service') or {}
    return text_of(service.get(label)) if isinstance(service, dict) else None


def to_number(text):
    number = float(text)
    return int(number) if number.is_integer() else number


def parse_per_kwh(text):
    '''
    '平均5.5元/度' -> 5.5, '一度五元' -> 5, '5' -> None, '5元/月' -> None

    Only a price which the text ties to 度 counts. Two different prices, or
    any mention of a season, give None as there is no single answer.
    '''
    if not text:
        return None

    if SEASONAL.search(text) and '不分' not in text:
        return None

    text = re.sub(r'(?<![\d.])[一1每]\s*度', '每度', text)
    text = re.sub(
        r'[一二兩三四五六七八九十](?=\s*[元塊圓])',
        lambda matched: ZH_DIGIT[matched.group(0)],
        text
    )

    prices = {
        float(price)
        for pattern in (PER_KWH_AFTER, PER_KWH_BEFORE)
        for price in pattern.findall(text)
    }
    if len(prices) != 1:
        return None

    price = prices.pop()
    if not PER_KWH_RANGE[0] <= price <= PER_KWH_RANGE[1]:
        return None

    return to_number(price)


def get_utility_fee(detail_dict):
    ret = {}

    electricity = misc_text(detail_dict, '電費')
    if electricity is None:
        ret['electricity_fee_type'] = enums.ElectricityFeeType.未填
        ret['electricity_fee_per_kwh'] = None
    elif electricity in ELECTRICITY_FIXED:
        ret['electricity_fee_type'] = ELECTRICITY_FIXED[electricity]
        ret['electricity_fee_per_kwh'] = None
    else:
        ret['electricity_fee_type'] = enums.ElectricityFeeType.刊登者自訂
        ret['electricity_fee_per_kwh'] = parse_per_kwh(electricity)

    water = misc_text(detail_dict, '水費')
    if water is None:
        ret['water_fee_type'] = enums.WaterFeeType.未填
    else:
        ret['water_fee_type'] = WATER_FIXED.get(
            water, enums.WaterFeeType.刊登者自訂)

    return ret


def get_agent_fee(detail_dict):
    '''
    服務費: 不收服務費 / 收取服務費 / 半個月租金 / 1個月租金 / 9,500元

    Whether a fee is charged and how many months of rent it is are two
    fields, as most pages only say that there is one.
    '''
    fee = misc_text(detail_dict, '服務費')
    if fee is None:
        return {'charges_agent_fee': None, 'agent_fee_months': None}

    if '不收' in fee or '免' in fee:
        return {'charges_agent_fee': False, 'agent_fee_months': None}

    months = None
    if '半個月' in fee:
        months = 0.5
    else:
        matched = re.search(NUMBER + r'\s*個月', fee)
        if matched:
            months = to_number(matched.group(1))

    return {'charges_agent_fee': True, 'agent_fee_months': months}


def parse_lease_months(text):
    '''
    '一年' -> 12, '3年' -> 36, '2個月' -> 2, '14天' -> 0.5, '0' -> None
    '''
    if not text:
        return None

    if text in LEASE_WORDS:
        return LEASE_WORDS[text]

    matched = LEASE_PATTERN.fullmatch(text)
    if not matched:
        return None

    amount = float(matched.group(1))
    unit = matched.group(2)
    if unit == '年':
        months = amount * 12
    elif unit == '個月':
        months = amount
    else:
        months = round(amount / 30, 1)

    return to_number(months) if months > 0 else None


def get_legal_use(detail_dict):
    use = misc_text(detail_dict, '法定用途')
    if use is None:
        return enums.LegalUseType.未填

    use = LEGAL_USE_ALIAS.get(use, use)
    try:
        return enums.LegalUseType[use]
    except KeyError:
        # not a value of the official list, say 集合住宅 which is how a 使用執照
        # words it. The original text stays in the raw dict.
        return enums.LegalUseType.其他


def get_decoration_level(detail_dict):
    level = misc_text(detail_dict, '裝潢程度')
    if level is None:
        return enums.DecorationLevel.未填

    try:
        return enums.DecorationLevel[level]
    except KeyError:
        return None


def get_building_ping(detail_dict):
    '''
    '13.60坪 (不含公設)' -> 13.6, '見使照' -> None
    '''
    ping = misc_text(detail_dict, '建物坪數', '建物面積')
    if not ping:
        return None

    matched = re.match(NUMBER + r'\s*坪', ping.replace(',', ''))
    return float(matched.group(1)) if matched else None


def get_tenant_requirements(detail_dict):
    tenants = service_text(detail_dict, '身份要求')
    if tenants is None:
        return None

    return [token.strip() for token in tenants.split(VALUE_SEPARATOR) if token.strip()]


def get_tag_fields(detail_dict):
    tags = detail_dict.get('tags')
    if not isinstance(tags, (list, tuple)):
        return {'tags': None, **{field: None for field in TAG_FIELDS}}

    tags = [str(tag) for tag in tags]
    return {
        'tags': tags,
        **{field: tag in tags for field, tag in TAG_FIELDS.items()}
    }


def get_contact_verified(detail_dict):
    '''
    certificateStatus of the nuxt init script: '2' where 591 shows a verified
    agency, '0' where it shows none. Anything else is left undecided.
    '''
    status = detail_dict.get('certificate_status')
    if status is None:
        return None

    return {'2': True, '0': False}.get(str(status))


def get_photo_count(detail_dict):
    '''
    How many photos the house has. Only a dict of 2.6.0 or later knows: the
    album of an older one stops at the five photos 591 puts in the strip, and
    a count which is capped at five would pass for a real one.
    '''
    count = detail_dict.get('photo_count')
    return count if isinstance(count, int) and not isinstance(count, bool) else None


def as_taipei(moment):
    if moment is None:
        return datetime.now(TAIPEI)
    if isinstance(moment, datetime):
        if moment.tzinfo is None:
            return moment.replace(tzinfo=TAIPEI)
        return moment.astimezone(TAIPEI)
    if isinstance(moment, date):
        # only the day is known, end of that day keeps N小時前 on the same day
        return datetime(moment.year, moment.month, moment.day, 23, 59, tzinfo=TAIPEI)
    raise TypeError(f'crawled_at should be a date or a datetime, got {moment!r}')


def get_posted_at(detail_dict, crawled_at=None):
    '''
    The day 591 claims the house was posted at, as a date.

    591 shows 「此房屋在11月18日發佈」 without a year, and 「5天前發佈」 for a
    recent one, so the answer depends on when the page was crawled:
    the year is the latest one which keeps the day from being in the future.
    '''
    info = detail_dict.get('publish_info')
    if not info:
        return None

    text = ' '.join(info) if isinstance(info, (list, tuple)) else str(info)
    crawled_at = as_taipei(crawled_at)
    crawled_on = crawled_at.date()

    matched = POSTED_ON.search(text)
    if matched:
        month, day = int(matched.group(1)), int(matched.group(2))
        for year in (crawled_on.year, crawled_on.year - 1):
            try:
                posted = date(year, month, day)
            except ValueError:
                # 2月29日 in a year which has none
                continue
            if posted <= crawled_on:
                return posted
        return None

    matched = POSTED_AGO.search(text)
    if matched:
        amount, unit = int(matched.group(1)), matched.group(2)
        delta = {
            '天': timedelta(days=amount),
            '小時': timedelta(hours=amount),
            '分鐘': timedelta(minutes=amount),
        }[unit]
        return (crawled_at - delta).date()

    return None


def derive_detail_fields(detail_dict, crawled_at=None):
    '''
    detail_dict: what `get_detail_raw_attrs` gave, of this release or an
        older one
    crawled_at: date or datetime the page was crawled at, default to now. Only
        `vendor_posted_at` depends on it.
    '''
    detail_dict = detail_dict or {}

    return {
        **get_tag_fields(detail_dict),
        'vendor_posted_at': get_posted_at(detail_dict, crawled_at),
        **get_utility_fee(detail_dict),
        **get_agent_fee(detail_dict),
        'min_lease_months': parse_lease_months(service_text(detail_dict, '最短租期')),
        'tenant_requirements': get_tenant_requirements(detail_dict),
        'legal_use': get_legal_use(detail_dict),
        'decoration_level': get_decoration_level(detail_dict),
        'floor_ping_building': get_building_ping(detail_dict),
        'contact_verified': get_contact_verified(detail_dict),
        'n_imgs': get_photo_count(detail_dict),
    }
