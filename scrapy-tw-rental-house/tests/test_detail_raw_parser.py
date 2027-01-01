'''HTML -> raw dict, on the template 591 serves today.

One test per thing the parser has to get right, and the fixtures between them
cover the branches which behave differently: 車位 against every other property
type, an owner against an agency against a 代理人, a rooftop and a basement
floor, a whole building and a range of floors, a house 591 publishes no
coordinate for.
'''
import pytest
from scrapy.http import HtmlResponse

from scrapy_twrh.spiders.rental591 import detail_raw_parser as parser

from .conftest import load_fixture

WHOLE_FLOOR = '20260820-detail-whole-floor.html'
SUITE_ROOFTOP = '20260820-detail-suite-rooftop.html'
SHARED_SUITE_OWNER = '20260820-detail-shared-suite-owner.html'
ROOM_BASEMENT = '20260820-detail-room-basement.html'
ROOM_FEMALE_ONLY = '20260820-detail-room-female-only.html'
PLAIN_BALCONY = '20260820-detail-room-plain-balcony.html'
PARKING = '20260820-detail-parking.html'

EVERY_HOUSE = [
    WHOLE_FLOOR, SUITE_ROOFTOP, SHARED_SUITE_OWNER,
    ROOM_BASEMENT, ROOM_FEMALE_ONLY, PLAIN_BALCONY,
]

# gathered 2026-12-31. By then 591 words the deposit 二個月租金 instead of
# 二個月, and the parser reads the album, so these stay out of the tests which
# pin down what the 2026-08-20 pages say about either.
SUITE_AGENT = '20261231-detail-suite-agent.html'
WHOLE_BUILDING = '20261231-detail-whole-building.html'
FLOOR_RANGE = '20261231-detail-floor-range.html'

HOUSES_202612 = [SUITE_AGENT, WHOLE_BUILDING, FLOOR_RANGE]


def parse(fixture):
    response = HtmlResponse(
        url='https://rent.591.com.tw/10000001',
        body=load_fixture(fixture).encode('utf-8'),
        encoding='utf-8'
    )
    return parser.get_detail_raw_attrs(response)


@pytest.mark.parametrize('fixture', EVERY_HOUSE + HOUSES_202612 + [PARKING])
def test_read_the_breadcrumb(fixture):
    top_region, sub_region, property_type = parse(fixture)['breadcrumb']

    assert top_region.endswith(('市', '縣'))
    assert sub_region.endswith(('區', '鄉', '鎮', '市'))
    assert property_type


def test_read_a_whole_floor():
    house = parse(WHOLE_FLOOR)

    assert house['breadcrumb'] == ['台北市', '中山區', '整層住家']
    # 整層住家 shows the room pattern where other types show their own name
    assert house['property_type'] == '1房1廳1衛'
    assert house['floor_ping'] == '15.19坪'
    assert house['floor'] == '11F/14F'
    assert house['building_type'] == '電梯大樓'
    assert house['price'] == '33,999'
    assert house['deposit'] == '二個月'
    assert house['deal_time'] == []


def test_read_a_rooftop_suite():
    house = parse(SUITE_ROOFTOP)

    assert house['property_type'] == '獨立套房'
    assert house['floor'] == '頂層加蓋/4F'
    assert house['building_type'] == '公寓'


def test_read_a_basement_room():
    house = parse(ROOM_BASEMENT)

    assert house['property_type'] == '雅房'
    assert house['floor'] == 'B1/36F'


def test_read_a_whole_building():
    '''a house rent out as a whole says 整棟 where the others say which floor'''
    house = parse(WHOLE_BUILDING)

    assert house['breadcrumb'] == ['台中市', '西區', '整層住家']
    assert house['property_type'] == '3房2廳3衛'
    assert house['floor_ping'] == '64坪'
    assert house['floor'] == '整棟/3F'
    assert house['building_type'] == '透天厝'


def test_read_a_range_of_floors():
    house = parse(FLOOR_RANGE)

    assert house['property_type'] == '4房2廳3衛'
    assert house['floor_ping'] == '43.5坪'
    assert house['floor'] == '1F~3F/3F'
    assert house['building_type'] == '透天厝'


def test_read_one_price_for_a_house_tagged_social_housing():
    '''
    591 used to give 社會住宅 a price range. This one, gathered 2026-12-31, is
    tagged 社會住宅 and shows a single price like any other house.
    '''
    house = parse(FLOOR_RANGE)

    assert '社會住宅' in house['tags']
    assert house['price'] == '27,500'
    assert house['misc']['租金'] == ['27,500元/月 (可申請租金補貼)']


def test_read_the_deposit_as_591_words_it_in_december_2026():
    house = parse(WHOLE_BUILDING)

    assert house['deposit'] == '押金二個月租金'
    assert house['misc']['押金'] == ['二個月租金']


def test_read_a_parking_lot():
    '''
    591 gives a parking lot neither 房屋詳情 nor 租住與設備, and its .pattern
    starts with the area instead of the property type
    '''
    parking = parse(PARKING)

    assert parking['property_type'] == '車位'
    assert parking['price'] == '2,600'
    assert 'floor' not in parking
    assert 'floor_ping' not in parking
    assert parking['misc'] == {}
    assert parking['service'] == {}
    assert parking['supported_facility'] == []


@pytest.mark.parametrize('fixture', EVERY_HOUSE)
def test_read_the_basic_and_price_rows(fixture):
    misc = parse(fixture)['misc']

    assert misc['產權登記'] == ['房屋已辦產權登記']
    assert misc['押金'] == ['二個月']
    assert misc['租金'][0].endswith('元/月') or '元/月' in misc['租金'][0]


def test_split_a_comma_joined_row():
    '''591 joins 租金含 with a full width comma, one entry per value'''
    misc = parse(SUITE_ROOFTOP)['misc']

    assert misc['租金含'] == ['水費', '網路', '瓦斯費', '清潔費']
    assert misc['管理費'] == ['501元/月']


def test_read_the_parking_fee_under_its_new_label():
    misc = parse(SHARED_SUITE_OWNER)['misc']

    assert misc['車位租金'] == ['費用另計']
    assert misc['車位'] == ['平面式']


def test_skip_the_tooltip_next_to_a_value():
    '''
    法定用途 and 建物面積 carry a tooltip icon inside .value, which must not
    end up in the value
    '''
    misc = parse(WHOLE_FLOOR)['misc']

    assert misc['法定用途'] == ['商業用']
    assert misc['建物面積'] == ['7.66坪 (不含公設)']


def test_read_the_house_rules():
    service = parse(SHARED_SUITE_OWNER)['service']

    assert service['養寵物'] == '不可養寵物'
    assert service['開伙'] == '不可開伙'
    assert service['性別'] == '此房屋男女皆可租住'
    assert service['身份要求'] == '學生、上班族'


def test_read_a_gender_restriction():
    assert parse(ROOM_FEMALE_ONLY)['service']['性別'] == '此房屋限女生租住'


def test_read_a_balcony_591_gives_no_count():
    '''most houses get 1陽台, some just 陽台'''
    assert '陽台' in parse(PLAIN_BALCONY)['supported_facility']
    assert '1陽台' in parse(WHOLE_FLOOR)['supported_facility']


def test_tell_crossed_out_facility_from_provided_one():
    house = parse(WHOLE_FLOOR)

    assert '冰箱' in house['supported_facility']
    assert '1陽台' in house['supported_facility']
    assert '第四台' in house['unsupported_facility']
    assert '車位' in house['unsupported_facility']
    assert not set(house['supported_facility']) & set(house['unsupported_facility'])


@pytest.mark.parametrize('fixture', EVERY_HOUSE + [PARKING])
def test_read_the_contact(fixture):
    house = parse(fixture)

    role, _, name = house['author_name'].partition(': ')
    assert role in ['屋主', '仲介', '代理人']
    assert name
    assert house['author_phone'].startswith('0900-000-')


@pytest.mark.parametrize('fixture', HOUSES_202612)
def test_read_the_contact_of_the_december_2026_page(fixture):
    house = parse(fixture)

    role, _, name = house['author_name'].partition(': ')
    assert role in ['屋主', '仲介', '代理人']
    assert name
    assert house['author_phone'].startswith('0900-000-')


def test_read_an_agent_who_is_neither_owner_nor_agency():
    '''代理人 rents out for the owner, 591 shows no 經紀業 row for one'''
    house = parse(SUITE_AGENT)

    assert house['author_name'] == '代理人: 範例小姐'
    assert house['agent_org'] == []
    assert house['author_phone'] == '0900-000-011'
    assert parse(WHOLE_BUILDING)['author_name'] == '仲介: 範例先生'


def test_read_the_phone_of_the_december_2026_button():
    # 591 reworked the phone button around 2026-12-15, and the parser read no
    # phone for four nights, which leaves contact / author / agent_org empty
    response = HtmlResponse(
        url='https://rent.591.com.tw/1',
        encoding='utf-8',
        body='''
        <section class="contact-card"><section class="contact">
          <div class="contact-info"><p class="base-info">
            <span class="name">仲介: 王先生</span></p>
            <div class="company-info">
              <span class="econ-name">經紀業: 測試不動產</span></div></div>
        </section><div class="button-group">
          <a class="contact-action" title="撥打電話"><div class="button-item phone-button">
            <div class="main-text"><i class="ic-house"></i><span>0900-000-001</span></div></div></a>
          <div class="contact-action-lg"><div class="button-item phone-button">
            <div class="main-text"><i class="ic-house"></i><span>0900-000-001</span></div>
          </div><span></span></div>
          <div class="broker-phone"><i class="ic-house"></i><span>固話</span></div>
        </div></section>'''
    )

    contact = parser.get_contact(response)

    assert contact['author_name'] == '仲介: 王先生'
    assert contact['agent_org'] == '經紀業: 測試不動產'
    assert contact['author_phone'] == '0900-000-001'


def test_read_the_agency_only_when_there_is_one():
    assert parse(WHOLE_FLOOR)['agent_org'] == '經紀業: 範例不動產有限公司'
    # 591 shows no 經紀業 row for a house the owner rents out
    assert parse(SHARED_SUITE_OWNER)['agent_org'] == []


@pytest.mark.parametrize('fixture', EVERY_HOUSE + HOUSES_202612 + [PARKING])
def test_read_the_description_across_nested_tags(fixture):
    description = parse(fixture)['description']

    assert len(description) == 1
    # 屋況介紹 is rich text, deep_text has to walk into <strong> and past <br>
    assert '合成的屋況介紹' in description[0]
    assert description[0].endswith('。')


def test_read_the_promotion():
    assert parse(WHOLE_FLOOR)['promotion'] == ['產權有保障', '拎包入住', '7日上新']
    # 591 gives no 優選理由 to every house
    assert parse(ROOM_BASEMENT)['promotion'] == []


def test_read_the_tags():
    assert parse(SHARED_SUITE_OWNER)['tags'] == [
        '屋主直租', '近捷運', '新上架', '拎包入住', '隨時可遷入'
    ]


def test_parse_a_page_which_is_not_a_detail_page():
    '''nothing found is fine, detail_mixin decides what to do with that'''
    house = parse('20260820-detail-not-found.html')

    assert house['title'] is None
    assert house['breadcrumb'] == []
    assert house['misc'] == {}


ALBUM_PAGE = """
<html><head>
<meta property="og:image" content="https://img2.example.test/house/a.jpg!730x460.water2.jpg">
</head><body>
<section class="album"><ul data-count="3">
  <li class="album-pc-item"><img src="data:image/svg+xml,placeholder"
      data-src="https://img2.example.test/house/a.jpg!1000x.water2.jpg"></li>
  <li class="album-pc-item"><img src="data:image/svg+xml,placeholder"
      data-src="https://img1.example.test/house/b.jpg!1000x.water2.jpg"></li>
  <li class="album-pc-item"><img src="data:image/svg+xml,placeholder"
      data-src="https://img2.example.test/house/a.jpg!1000x.water2.jpg"></li>
</ul></section>
</body></html>
"""


def test_read_the_photo_list_from_the_album():
    response = HtmlResponse(
        url='https://rent.591.com.tw/10000001',
        body=ALBUM_PAGE.encode('utf-8'), encoding='utf-8')
    assert parser.get_album(response) == {'images': [
        'https://img2.example.test/house/a.jpg!1000x.water2.jpg',
        'https://img1.example.test/house/b.jpg!1000x.water2.jpg',
    ], 'photo_count': 2}


def test_read_the_photo_list_of_a_whole_page():
    '''the strip holds five photos, the button says how many there are'''
    house = parse(SUITE_AGENT)

    assert len(house['images']) == 5
    assert house['images'][0] == (
        'https://img2.example.test/house/2026/12/31/000000000001.jpg!1000x.water2.jpg'
    )
    assert house['photo_count'] == 9
    assert house['publish_info'] == ['此房屋在8月1日發佈', '(3小時內更新)']


@pytest.mark.parametrize('fixture', EVERY_HOUSE + [PARKING])
def test_no_album_means_no_images_key(fixture):
    # the scrubbed fixtures carry no album; the key must stay absent, not empty
    assert 'images' not in parse(fixture)


@pytest.mark.parametrize('item_list, expected', [
    (
        ['1房1廳1衛', '15.19坪', '11F/14F', '電梯大樓'],
        {'property_type': '1房1廳1衛', 'floor_ping': '15.19坪',
         'floor': '11F/14F', 'building_type': '電梯大樓'},
    ),
    # 591 leaves out what the owner didn't fill: no room pattern, no building type
    (['37坪', '10F/10F'], {'floor_ping': '37坪', 'floor': '10F/10F'}),
    (
        ['37坪', '10F/10F', '電梯大樓'],
        {'floor_ping': '37坪', 'floor': '10F/10F', 'building_type': '電梯大樓'},
    ),
    (
        ['獨立套房', '8坪', '頂層加蓋/4F'],
        {'property_type': '獨立套房', 'floor_ping': '8坪', 'floor': '頂層加蓋/4F'},
    ),
    (
        ['雅房', '1,200坪', 'B1/36F', '公寓'],
        {'property_type': '雅房', 'floor_ping': '1,200坪',
         'floor': 'B1/36F', 'building_type': '公寓'},
    ),
    (['雅房', '公寓'], {'property_type': '雅房', 'building_type': '公寓'}),
    (
        ['3房2廳3衛', '64坪', '整棟/3F', '透天厝'],
        {'property_type': '3房2廳3衛', 'floor_ping': '64坪',
         'floor': '整棟/3F', 'building_type': '透天厝'},
    ),
    (
        ['43.5坪', '1F~3F/3F', '透天厝'],
        {'floor_ping': '43.5坪', 'floor': '1F~3F/3F', 'building_type': '透天厝'},
    ),
    ([], {}),
])
def test_read_pattern_items_by_content_not_position(item_list, expected):
    assert parser.read_pattern_items(item_list) == expected
