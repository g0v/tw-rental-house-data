'''raw dict -> the schema 1.0 fields.

These run on plain dicts, the way twrh-dataset runs them over dicts it stored
months ago. The wording below is 591's own, taken from what its listers
actually type in - which is why the electricity fee has this many cases.
'''
from datetime import date, datetime, timedelta, timezone

import pytest
from scrapy.http import HtmlResponse

from scrapy_twrh.items import GenericHouseItem
from scrapy_twrh.spiders import enums
from scrapy_twrh.spiders.rental591 import detail_raw_parser as parser
from scrapy_twrh.spiders.rental591 import detail_derived as derived

TAIPEI = timezone(timedelta(hours=8))
WHOLE_FLOOR = '20260820-detail-whole-floor.html'


def derive(crawled_at=None, **detail_dict):
    return derived.derive_detail_fields(detail_dict, crawled_at)


def test_a_dict_which_says_nothing_gives_no_guess():
    ret = derive()

    assert ret['electricity_fee_type'] == enums.ElectricityFeeType.未填
    assert ret['water_fee_type'] == enums.WaterFeeType.未填
    assert ret['legal_use'] == enums.LegalUseType.未填
    assert ret['decoration_level'] == enums.DecorationLevel.未填
    for field in [
            'tags', 'tax_deductible', 'vendor_posted_at', 'charges_agent_fee',
            'agent_fee_months', 'electricity_fee_per_kwh', 'min_lease_months',
            'tenant_requirements', 'floor_ping_building', 'contact_verified',
            'n_imgs']:
        assert ret[field] is None


def test_every_derived_field_is_an_item_field():
    assert set(derive()) <= set(GenericHouseItem.fields)


@pytest.mark.parametrize('text, price', [
    ('平均5元/度', 5),
    ('平均5.5元/度', 5.5),
    ('一度5元', 5),
    ('1度5元', 5),
    ('1度5塊', 5),
    ('5.5/度', 5.5),
    ('6元／度', 6),
    ('每度6元含網路第四台', 6),
    ('一度五元', 5),
    ('電一度5', 5),
    ('1度/5元', 5),
    ('$4/度', 4),
    ('不分冬夏每度5元', 5),
    # no unit, or a unit which is not 度: not a guess we make
    ('5', None),
    ('5.5', None),
    ('5元/月', None),
    ('500元/月', None),
    ('電5', None),
    # more than one price
    ('夏季6元/度；非夏5', None),
    ('5元/度夏季6元/度', None),
    ('一度4元夏季5元', None),
    # not a price per kWh
    ('平均150元/度', None),
    ('另計', None),
    ('獨立電表', None),
])
def test_read_the_price_per_kwh(text, price):
    ret = derive(misc={'電費': [text]})

    assert ret['electricity_fee_type'] == enums.ElectricityFeeType.刊登者自訂
    assert ret['electricity_fee_per_kwh'] == price


def test_read_the_fixed_options_of_utility_fee():
    ret = derive(misc={'電費': ['臺電繳費'], '水費': ['平分賬單']})

    assert ret['electricity_fee_type'] == enums.ElectricityFeeType.依台電帳單
    assert ret['electricity_fee_per_kwh'] is None
    assert ret['water_fee_type'] == enums.WaterFeeType.平分帳單

    ret = derive(misc={'電費': ['平分賬單'], '水費': ['臺水繳費']})
    assert ret['electricity_fee_type'] == enums.ElectricityFeeType.平分帳單
    assert ret['water_fee_type'] == enums.WaterFeeType.依台水帳單

    assert derive(misc={'水費': ['100元/月']})['water_fee_type'] \
        == enums.WaterFeeType.刊登者自訂


@pytest.mark.parametrize('text, charges, months', [
    ('不收服務費', False, None),
    ('收取服務費', True, None),
    ('半個月租金', True, 0.5),
    ('1個月租金', True, 1),
    ('9,500元', True, None),
])
def test_read_the_agent_fee(text, charges, months):
    ret = derive(misc={'服務費': [text]})

    assert ret['charges_agent_fee'] is charges
    assert ret['agent_fee_months'] == months


@pytest.mark.parametrize('text, months', [
    ('一年', 12), ('半年', 6), ('兩年', 24), ('三個月', 3), ('1個月', 1),
    ('3年', 36), ('18個月', 18), ('30天', 1), ('14天', 0.5),
    ('0', None), ('面議', None),
])
def test_read_the_shortest_lease(text, months):
    assert derive(service={'最短租期': text})['min_lease_months'] == months


@pytest.mark.parametrize('text, use', [
    ('住家用', enums.LegalUseType.住家用),
    ('見使照', enums.LegalUseType.見使用執照),
    ('見使用執照', enums.LegalUseType.見使用執照),
    ('見其他登記事項', enums.LegalUseType.見其他登記事項),
    ('列管標準廠房', enums.LegalUseType.列管標準廠房),
    # how a 使用執照 words it, not a value of the land registry
    ('集合住宅', enums.LegalUseType.其他),
])
def test_read_the_legal_use(text, use):
    assert derive(misc={'法定用途': [text]})['legal_use'] == use


def test_legal_use_follows_the_official_letter_codes():
    codes = enums.LEGAL_USE_OFFICIAL_CODE

    assert len(codes) == 16
    assert codes[enums.LegalUseType.住家用] == 'A'
    assert codes[enums.LegalUseType.停車空間] == 'P'
    assert codes[enums.LegalUseType.其他] == 'T'
    assert codes[enums.LegalUseType.見使用執照] == 'Y'
    assert codes[enums.LegalUseType.見其他登記事項] == 'Z'


def test_read_the_rest_of_house_detail():
    ret = derive(
        misc={'裝潢程度': ['高檔裝潢'], '建物坪數': ['13.60坪 (不含公設)']},
        service={'身份要求': '學生、上班族'},
    )

    assert ret['decoration_level'] == enums.DecorationLevel.高檔裝潢
    assert ret['floor_ping_building'] == 13.6
    assert ret['tenant_requirements'] == ['學生', '上班族']

    assert derive(misc={'建物坪數': ['見使照']})['floor_ping_building'] is None
    # the label 591 used until 2026-11
    assert derive(misc={'建物面積': ['26.44坪 (不含公設)']})['floor_ping_building'] == 26.44


def test_photo_count_is_only_known_to_a_dict_which_has_it():
    assert derive(images=['a', 'b', 'c', 'd', 'e'], photo_count=12)['n_imgs'] == 12
    # 2.5.0 and before: the album stops at five, no count is better than 5
    assert derive(images=['a', 'b', 'c', 'd', 'e'])['n_imgs'] is None


def test_read_the_policy_tags():
    ret = derive(tags=['可報稅', '租金補貼', '近捷運'])

    assert ret['tags'] == ['可報稅', '租金補貼', '近捷運']
    assert ret['tax_deductible'] is True
    assert ret['accepts_rent_subsidy'] is True
    assert ret['household_registration_ok'] is False
    assert ret['is_social_housing'] is False


@pytest.mark.parametrize('info, crawled_at, posted', [
    (['此房屋在11月18日發佈', '(4小時內更新)'], date(2026, 12, 17), date(2026, 11, 18)),
    # no year on the page: the latest one which is not in the future
    (['此房屋在12月30日發佈'], date(2027, 1, 2), date(2026, 12, 30)),
    (['此房屋在1月2日發佈'], date(2027, 1, 2), date(2027, 1, 2)),
    (['此房屋在5天前發佈'], date(2026, 12, 17), date(2026, 12, 12)),
    (['此房屋在5小時前發佈'],
     datetime(2026, 12, 17, 3, 0, tzinfo=TAIPEI), date(2026, 12, 16)),
    (['此房屋在5小時前發佈'],
     datetime(2026, 12, 17, 9, 0, tzinfo=TAIPEI), date(2026, 12, 17)),
    # a crawl time in UTC is read in Taipei time
    (['此房屋在3天前發佈'],
     datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc), date(2026, 12, 14)),
    (['新發佈'], date(2026, 12, 17), None),
])
def test_read_the_day_591_says_it_was_posted(info, crawled_at, posted):
    assert derive(crawled_at, publish_info=info)['vendor_posted_at'] == posted


def test_read_whether_the_contact_is_verified():
    assert derive(certificate_status='2')['contact_verified'] is True
    assert derive(certificate_status='0')['contact_verified'] is False
    assert derive(certificate_status='1')['contact_verified'] is None


# -- the two raw fields added for the above. The frozen fixtures were pruned
# before these selectors existed, so the block is written by hand in the shape
# 591 serves (2026-12).

PUBLISH_BLOCK = (
    '<html><body><div class="contact-tip"><div class="publish-info">'
    '<span class="new icon"></span><span>此房屋在11月18日發佈</span>'
    '<span> (4小時內更新)</span></div></div>'
    '<script>window.__NUXT__=(function(a,b,c){return {linkInfo:{name:b,'
    'role:c,certificateStatus:a,certificateTxt:b,line:b}}}("2","王小明",1))'
    '</script></body></html>'
)


ALBUM = (
    '<html><body><section class="album"><img data-src="https://img.example/1.jpg">'
    '<img data-src="https://img.example/2.jpg"><div class="more-btn">'
    '<i class="ic-house house-more"></i>{more}</div></section></body></html>'
)


def response_of(body):
    return HtmlResponse(
        url='https://rent.591.com.tw/10000001',
        body=body.encode('utf-8'),
        encoding='utf-8'
    )


def test_raw_parser_keeps_the_publish_info_as_served():
    assert parser.get_publish_info(response_of(PUBLISH_BLOCK)) == {
        'publish_info': ['此房屋在11月18日發佈', '(4小時內更新)']
    }


def test_raw_parser_reads_the_certificate_status():
    assert parser.get_certificate(response_of(PUBLISH_BLOCK)) == {
        'certificate_status': '2'
    }


def test_raw_parser_leaves_both_out_when_the_page_has_none():
    response = response_of('<html><body><p>nothing</p></body></html>')

    assert parser.get_publish_info(response) == {}
    assert parser.get_certificate(response) == {}


def test_the_spider_yields_the_derived_fields(spider, detail_response):
    items = list(spider.default_parse_detail(detail_response(WHOLE_FLOOR)))
    house = [item for item in items if isinstance(item, GenericHouseItem)][0]

    assert isinstance(house['tags'], list)
    assert house['legal_use'] in list(enums.LegalUseType)
    assert house['charges_agent_fee'] in (True, False, None)


def test_raw_parser_reads_the_photo_count_off_the_button():
    album = parser.get_album(response_of(ALBUM.format(more='查看全部10張照片 ')))

    assert len(album['images']) == 2
    assert album['photo_count'] == 10


def test_raw_parser_counts_the_strip_when_591_shows_no_button():
    assert parser.get_album(response_of(ALBUM.format(more='')))['photo_count'] == 2
