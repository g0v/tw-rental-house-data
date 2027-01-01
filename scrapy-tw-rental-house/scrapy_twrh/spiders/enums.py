from enum import IntEnum
from os import path
import json


class DealStatusType(IntEnum):
    OPENED = 0
    NOT_FOUND = 1
    DEAL = 2

UNKNOWN_ENUM = 0xffff

BuildingType = IntEnum('BuildingType', [
    ('公寓', 0),
    ('透天', 1),
    ('電梯大樓', 2),
    ('華廈', 3),
    ('辦公商業大樓', 4),
    ('倉庫', 5),
    ('店面（店鋪）', 6),
    ('廠辦', 7),
    ('工廠', 8),
    ('農舍', 9)
])

class PropertyType(IntEnum):
    整層住家 = 0
    獨立套房 = 1
    分租套房 = 2
    雅房 = 3
    車位 = 4
    其他 = 5
    倉庫 = 6
    場地 = 7
    攤位 = 8
    套房 = 9     # 只寫「套房」、沒說獨立或分租（臉書租屋社團，2027-01）


class ContactType(IntEnum):
    屋主 = 0
    代理人 = 1
    房仲 = 2
    房客 = 3     # 原房客找人接手或分租（臉書租屋社團，2027-01）


class DepositType(IntEnum):
    月 = 0
    定額 = 1
    面議 = 2
    其他 = 3
    免押金 = 4   # 刊登寫明不收押金（2027-01，資料集 1.1 起；之前歸在其他）


class GenderType(IntEnum):
    不限 = 0
    女 = 1
    男 = 2
    其他 = 3


# --- schema 1.0 (package 2.6.0). Values appear in published datasets: append
# new members, never renumber.

class ElectricityFeeType(IntEnum):
    # 591 offers two fixed options, anything else is typed in by the lister
    未填 = 0
    依台電帳單 = 1
    平分帳單 = 2
    刊登者自訂 = 3


class WaterFeeType(IntEnum):
    未填 = 0
    依台水帳單 = 1
    平分帳單 = 2
    刊登者自訂 = 3


class LegalUseType(IntEnum):
    # 建物登記謄本「主要用途」, the 16 values of 內政部地政司 建物主要用途代碼
    # (https://data.gov.tw/dataset/102817), in the order of its letter codes;
    # see LEGAL_USE_OFFICIAL_CODE for the letters
    未填 = 0
    住家用 = 1
    商業用 = 2
    工業用 = 3
    農業用 = 4
    農舍 = 5
    住商用 = 6
    住工用 = 7
    工商用 = 8
    共有部分 = 9
    列管標準廠房 = 10
    國民住宅 = 11
    市場攤位 = 12
    停車空間 = 13
    其他 = 14
    見使用執照 = 15
    見其他登記事項 = 16


LEGAL_USE_OFFICIAL_CODE = dict(zip(
    [member for member in LegalUseType if member is not LegalUseType.未填],
    'ABCDEFGHJKLMPTYZ'
))


class DecorationLevel(IntEnum):
    未填 = 0
    尚未裝潢 = 1
    簡易裝潢 = 2
    中檔裝潢 = 3
    高檔裝潢 = 4


tw_regions_path = '{}/tw_regions.json'.format(
    path.dirname(path.realpath(__file__)))

with open(tw_regions_path) as regions_file:
    tw_regions = json.load(regions_file)

TopRegionType = IntEnum('TopRegionType', tw_regions['top_region'])

SubRegionType = IntEnum('SubRegionType', tw_regions['sub_region'])
