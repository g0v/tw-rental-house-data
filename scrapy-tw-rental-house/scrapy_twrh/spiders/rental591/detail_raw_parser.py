'''
Detail page parser for the 591 HTML served since the 2026 redesign, read from
the plain HTTP response.

591 renders the detail page on the server, so everything below is already in
the plain HTML. Two things are not in the DOM the way they used to be:

- the coordinate now only reaches `.google-maps-link` after the map is loaded
  by JS, so we read it out of the nuxt init script instead
- price / floor / area are plain text again, the `<wc-obfuscate-c-*>` images
  are gone, so no OCR here. Should 591 bring them back, this parser loses
  those fields quietly - the obfuscate-rate sentinel of the nightly probe is
  what is meant to catch that.

This module tracks the template 591 serves *today*, and only that one. When
591 redesigns again, this parser is edited in place - the parser for a past
template lives in git history and in released packages, not in the tree. The
structured data every crawl stores (`detail_dict`) is what historical rework
runs on; re-parsing archived raw HTML is the rare exception, and for that you
check out or `pip install` the release which was current when the page was
crawled. Pages from before the 2026 redesign are detected below and refused
loudly, so a rerun over a mixed-era archive fails per page instead of parsing
empty fields silently.
'''
import re
import urllib.parse as urlparse
from urllib.parse import parse_qs

from .util import SimpleNuxtInitParser, css

# 台澎金馬 rough bounded box - [21.811027, 118.350467] - [26.443459, 122.289387]
COORDINATE_PATTERN = r'(2\d\.\d+),(1[12]\d\.\d+)'

# 591 joins list-ish values with a full width comma, say 租金含 or 其他特色.
# The old template put each of them in its own <span>, keep that shape.
VALUE_SEPARATOR = '、'

# Containers only the pre-2026 template has: the 租金含 / 產權登記 blocks,
# 提供設備, 房屋守則, and the obfuscated price / floor / area images.
LEGACY_MARKERS = ', '.join([
    '.house-detail .content.left',
    '.house-detail .content.right',
    '.service .service-cate',
    '.service .service-facility',
    'wc-obfuscate-c-price',
    'wc-obfuscate-c-floor',
    'wc-obfuscate-c-area',
])


class LegacyTemplateError(ValueError):
    '''
    The page at hand is in a 591 template this parser no longer supports.

    Raised instead of returning a half-empty dict, so that a rerun over
    archived raw HTML fails per page instead of silently storing empty
    fields. To re-parse such a page, use the scrapy-tw-rental-house release
    that was current when the page was crawled (git history / PyPI).
    '''


def is_legacy_template(response):
    '''
    True when the page shows containers only the pre-2026 template has.
    '''
    return bool(response.css(LEGACY_MARKERS))


def get_detail_raw_attrs(response):
    '''
    parse detail page HTML and find all fields in best effort
    keep original text, without any processing, so that we can re-parse it later
    '''
    if is_legacy_template(response):
        raise LegacyTemplateError(
            f'{response.url} is in the pre-2026 591 template, which this '
            'version no longer parses. Re-parse it with the release that was '
            'current when the page was crawled (git history / PyPI).'
        )

    return {
        **get_title(response),
        **get_house_pattern(response),
        **get_house_price(response),
        **get_house_address(response),
        **get_service(response),
        **get_promotion(response),
        **get_description(response),
        **get_misc_info(response),
        **get_contact(response),
        **get_album(response),
        **get_publish_info(response)
    }

def get_publish_info(response):
    '''
    .publish-info 此房屋在11月18日發佈 (4小時內更新) / 此房屋在5天前發佈

    Kept as 591 words it, one entry per span. There is no year in it and a
    recent house only gets a relative time, turning it into a date takes the
    day of the crawl - see detail_derived.get_posted_at. Key absent when the
    page has no such block.
    '''
    info = [
        text.strip()
        for text in response.css('.publish-info span::text').getall()
        if text.strip()
    ]
    return {'publish_info': info} if info else {}

def get_album(response):
    '''
    section.album — the photo strip is server-rendered since the 2026
    redesign (the pre-2026 gallery was filled in by JS, hence never parsed).
    Real URLs live in data-src; src holds an inline SVG placeholder.
    Order kept, duplicates dropped; key absent when the page has no album.

    The strip only carries the first five photos. How many there are is on
    the 「查看全部10張照片」 button, which 591 leaves out when the strip already
    shows them all - `photo_count` is that number, or the length of the strip.
    '''
    urls = []
    for url in response.css('section.album img::attr(data-src)').getall():
        url = (url or '').strip()
        if url and not url.startswith('data:') and url not in urls:
            urls.append(url)

    if not urls:
        return {}

    photo_count = len(urls)
    for text in response.css('section.album ::text').getall():
        matched = re.search(r'查看全部\s*(\d+)\s*張照片', text)
        if matched:
            photo_count = int(matched.group(1))
            break

    return {'images': urls, 'photo_count': photo_count}


def get_title(response):
    '''
    .title
    '''
    title = response.css('.title h1::text').get()

    return {
        'title': title,
        'deal_time': css(response, '.title .tag-deal', self_text=True),
        'breadcrumb': css(response, '.crumbs a.t5-link', self_text=True)
    }

def get_house_pattern(response):
    '''
    .house-label 新上架、可開伙、有陽台
    .pattern 物件類型、坪數、樓層/總樓層、建物類型
    '''
    tag_list = css(response, '.house-label > span', self_text=True)
    item_list = css(response, '.pattern > span:not(.line)', self_text=True)

    breadcrumb = css(response, '.crumbs a.t5-link', self_text=True)
    real_property_type = None
    if len(breadcrumb) >= 3:
        real_property_type = breadcrumb[2]

    if real_property_type == '車位':
        # 車位 - floor_ping, 戶外廣場, 平面式, 最短租期
        items = {'property_type': '車位'}
    else:
        items = read_pattern_items(item_list)

    return {
        'tags': tag_list,
        **items
    }

PATTERN_PING = re.compile(r'^[\d.,]+坪$')
# 11F/14F、B1/36F、頂層加蓋/4F、整棟/2F、1F~3F/3F
PATTERN_FLOOR = re.compile(r'^(.+/\d+F|B?\d+F(~\d+F)?)$')

def read_pattern_items(item_list):
    '''
    .pattern 通常是「格局或物件類型、坪數、樓層/總樓層、建物類型」四項，但屋主沒填的
    項目 591 直接不顯示（例如只有「37坪、10F/10F」），所以坪數與樓層看內容認，
    不看位置；剩下的，出現在坪數／樓層之前的是格局或物件類型，之後的是建物類型。
    '''
    items = {}
    seen_measure = False
    for item in item_list:
        if PATTERN_PING.match(item):
            items.setdefault('floor_ping', item)
            seen_measure = True
        elif PATTERN_FLOOR.match(item):
            items.setdefault('floor', item)
            seen_measure = True
        elif not seen_measure and 'property_type' not in items:
            items['property_type'] = item
        else:
            items.setdefault('building_type', item)
    return items

def get_house_price(response):
    '''
    .house-price 租金、押金
    押金 can be 押金*個月、押金面議，還可填其他（數值，不確定如何呈現）
    '''
    price_str = css(response, '.house-price .c-price .inline-flex-row', self_text=True)
    deposit_str = css(response, '.house-price', self_text=True)

    ret = {}

    if price_str:
        ret['price'] = price_str[0]
    if deposit_str:
        ret['deposit'] = deposit_str[0]

    return ret

def get_coordinate_from_nuxt(response):
    '''
    .google-maps-link only shows up after the map is loaded by JS, while the
    same coordinate is served in the nuxt init script of the plain HTML:
        positionRound: {..., address: cy, lat: cz, lng: cA, ...}
    '''
    for script in response.css('script::text').getall():
        if 'positionRound' not in script:
            continue

        positions = SimpleNuxtInitParser(script).get_component_arg_list(
            ['address', 'lat', 'lng']
        )

        for position in positions or []:
            lat = position.get('lat')
            lng = position.get('lng')
            if not lat or not lng:
                continue
            if re.fullmatch(COORDINATE_PATTERN, f'{lat},{lng}'):
                return f'{lat},{lng}'

    return None

def get_coordinate_from_gmap_link(response):
    '''
    .google-maps-link shows up once the map is loaded, say
    https://www.google.com/maps?f=q&hl=zh-TW&q=23.0413176,120.2412309&z=16
    '''
    gmap_url = response.css('.google-maps-link::attr("href")').get()

    if not gmap_url:
        return None

    query_params = parse_qs(urlparse.urlparse(gmap_url).query)

    for param in ['q', 'll']:
        if param not in query_params:
            continue

        coord_match = re.search(COORDINATE_PATTERN, query_params[param][0])
        if coord_match:
            return '{},{}'.format(coord_match.group(1), coord_match.group(2))

    return None

def get_house_address(response):
    '''
    約略經緯度、約略地址
    '''
    # TODO: support address, .address .load-map holds 中山區農安街

    # prefer the nuxt init script, as plain HTTP always carries it, while
    # .google-maps-link needs a rendered page. both give the same coordinate.
    rough_coordinate = get_coordinate_from_nuxt(response) \
        or get_coordinate_from_gmap_link(response)

    return {
        'rough_coordinate': rough_coordinate,
    }

def get_service(response):
    '''
    .service .desc-item 最短租期、身份要求、性別、可遷入日、養寵物、開伙
    .service .facility 提供設備/家具，dl.del is the one 591 crosses out

    591 used to group these under .service-cate titles, say 房屋守則, which is
    why the values live under a `service` key instead of the top level.
    '''
    service = {}
    for item in response.css('.service .desc-item'):
        label = css(item, '.desc-label', self_text=True)
        value = css(item, '.desc-value', self_text=True)
        if label and value:
            service[label[0]] = value[0]

    return {
        'service': service,
        'supported_facility': css(
            response, '.service .facility dl:not(.del) dd', self_text=True),
        'unsupported_facility': css(
            response, '.service .facility dl.del dd', self_text=True)
    }

def get_promotion(response):
    '''
    .preference-item 屋主直租、產權保障、etc..
    '''
    item_list = css(response, '.preference-item p:first-child', self_text=True)
    return {
        'promotion': item_list
    }

def get_description(response):
    '''
    .house-condition .house-condition-content .article 說明全文
    '''
    description = css(
        response,
        '.house-condition .house-condition-content .article',
        deep_text=True
    )

    return {
        'description': description
    }

def split_value(value):
    '''
    '水費、網路、第四台' -> ['水費', '網路', '第四台']
    '''
    return [token.strip() for token in value.split(VALUE_SEPARATOR) if token.strip()]

def get_misc_info(response):
    '''
    .house-detail-content 基礎資料（產權登記、法定用途、坪數、車位…）
                          與房屋價格（租金、押金、服務費、管理費、租金含…）

    Beware, .house-detail alone also matches a paragraph in the site footer,
    and each .value wraps its text in a span, next to icon spans which hold no
    text of their own.
    '''
    misc = {}
    for item in response.css('.house-detail-content .detail-section .item'):
        label = css(item, '.label', self_text=True)
        value = css(item, '.value span', self_text=True)
        if label and value:
            misc[label[0]] = split_value(value[0])

    return {
        'misc': misc
    }

def get_contact(response):
    '''
    .contact-card .contact 聯絡人
    .contact-card .button-group .phone-button 電話

    591 reworked the phone button around 2026-12-15, .phone > button became
    .button-group > .phone-button. Without a phone the author is not updated
    at all, so the old selector stays as a fallback for day packs before that.
    '''
    contact_card = response.css('.contact-card')
    author_name = css(contact_card, '.name', self_text=True)
    agent_org = css(contact_card, '.econ-name', self_text=True)
    phone = css(contact_card, '.contact-action-lg .phone-button .main-text > span', self_text=True)
    if not phone:
        phone = css(contact_card, '.phone .contact-action-lg button span > span', self_text=True)

    if author_name:
        author_name = author_name[0]

    if agent_org:
        agent_org = agent_org[0]

    if phone:
        phone = phone[0]

    return {
        'author_name': author_name,
        'agent_org': agent_org,
        'author_phone': phone
    }
