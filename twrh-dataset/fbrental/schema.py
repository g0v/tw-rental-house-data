'''抽取輸出的格式：模型回位置陣列（不寫欄位名，省輸出 token），這裡驗型別後還原成 dict。

欄位順序與 prompts/extract_v10.md 的輸出格式一節一一對應，改一邊要改另一邊。'''
POST_FIELDS = ['n', 'post_kind', 'region_city', 'region_district', 'region_basis', 'total_floor',
               'deposit_months', 'poster_type', 'electricity_type', 'electricity_per_kwh',
               'closed_at_post', 'more_units_unlisted', 'flat_n_bedroom', 'flat_n_living_room',
               'flat_n_bathroom', 'road_name', 'place_name', 'units']
UNIT_FIELDS = ['unit_label', 'property_type', 'private_bathroom', 'monthly_price_twd', 'floor_ping',
               'floor', 'n_bedroom', 'n_living_room', 'n_bathroom']

_SCALAR = {'anyOf': [{'type': 'string'}, {'type': 'number'}, {'type': 'boolean'}, {'type': 'null'}]}
OUTPUT_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['p'],
    'properties': {'p': {'type': 'array', 'items': {'type': 'array', 'items': {'anyOf': [
        {'type': 'string'}, {'type': 'number'}, {'type': 'boolean'}, {'type': 'null'},
        {'type': 'array', 'items': {'type': 'array', 'items': _SCALAR}}]}}}}}

_STR, _INT, _NUM, _BOOL = (str, type(None)), (int, type(None)), (int, float, type(None)), (bool, type(None))


def _enum(*values):
    return set(values) | {None}


POST_TYPES = {
    'post_kind': {'出租', '求租', '售屋', '其他'},
    'region_city': _STR, 'region_district': _STR, 'region_basis': _enum('明寫', '推定'),
    'total_floor': _INT, 'deposit_months': _NUM, 'poster_type': _enum('仲介業者', '屋主', '房客'),
    'electricity_type': _enum('台電', '非台電定額', '依帳單分攤', '含電', '另計未具名', '未提'),
    'electricity_per_kwh': _NUM, 'closed_at_post': (bool,), 'more_units_unlisted': (bool,),
    'flat_n_bedroom': _NUM, 'flat_n_living_room': _NUM, 'flat_n_bathroom': _NUM,
    'road_name': _STR, 'place_name': _STR}
UNIT_TYPES = {
    'unit_label': _STR,
    'property_type': _enum('整層住家', '獨立套房', '分租套房', '套房', '雅房', '車位', '店面', '辦公', '其他'),
    'private_bathroom': _BOOL, 'monthly_price_twd': _INT, 'floor_ping': _NUM, 'floor': _INT,
    'n_bedroom': _NUM, 'n_living_room': _NUM, 'n_bathroom': _NUM}


def _check(record, types):
    for key, expected in types.items():
        value = record[key]
        if isinstance(value, float) and value.is_integer() and expected is _INT:
            record[key] = value = int(value)
        if isinstance(expected, set):
            if value not in expected:
                raise ValueError('{}={!r}'.format(key, value))
        elif not isinstance(value, expected) or (isinstance(value, bool) and bool not in expected):
            raise ValueError('{}={!r}'.format(key, value))


def decode(row):
    '''模型回的一列位置陣列 → dict（含 n 與 units）；格式不對丟 ValueError。'''
    if len(row) != len(POST_FIELDS):
        raise ValueError('post len {}'.format(len(row)))
    post = dict(zip(POST_FIELDS, row))
    _check(post, POST_TYPES)
    units = []
    for unit_row in post['units']:
        if len(unit_row) != len(UNIT_FIELDS):
            raise ValueError('unit len {}'.format(len(unit_row)))
        unit = dict(zip(UNIT_FIELDS, unit_row))
        _check(unit, UNIT_TYPES)
        units.append(unit)
    post['units'] = units
    return post
