'''陽台數與格局編碼的訂正（2026-12-28 事件）。

591 在 2026-12-28 把陽台從物件頁的設備清單拿掉（那個位置改成桌椅）。套件 2.7.1 之前只看設備清單，
之後每一戶的陽台數都是 0，整層住家的格局編碼（陽台／衛浴／房／廳各兩碼）前兩碼跟著變成 00，
沒有任何錯誤訊息。頁面的「房屋資訊」表一直有同樣的寫法（「2陽台」），整份留在 `vendor_extra`，
這裡從它算回來。

用在三處：snapshot fold 讀 detail 列時（所以重摺受影響的日子就會修好）、匯出、重出已發布的包
（tools/fix_balcony_packs.py）。不 import Django、不 import 套件。
'''
import json
import re

FIXED_IN = (2, 7, 1)          # 這版起套件自己讀得對
_COUNT = re.compile(r'(\d*)陽台')


def _before_fix(parser_version):
    try:
        return tuple(int(part) for part in str(parser_version).split('.')[:3]) < FIXED_IN
    except ValueError:
        return True


def count(vendor_extra):
    '''vendor_extra（JSON 字串或 dict）→ 房屋資訊表寫的陽台數；表上沒有這一項回 None。'''
    if not vendor_extra:
        return None
    if isinstance(vendor_extra, str):
        if '陽台' not in vendor_extra:
            return None
        try:
            vendor_extra = json.loads(vendor_extra)
        except ValueError:
            return None
    names = (vendor_extra.get('misc') or {}).get('陽台') if isinstance(vendor_extra, dict) else None
    for name in names or []:
        found = _COUNT.fullmatch(name.strip()) if isinstance(name, str) else None
        if found:
            return int(found.group(1) or 1)   # 只寫「陽台」＝一個
    return None


def code_with(apt_feature_code, n_balcony):
    '''格局編碼換掉陽台那兩碼；沒有編碼（不是整層住家）照舊。'''
    if not apt_feature_code or len(apt_feature_code) != 8:
        return apt_feature_code
    return '{:02d}'.format(min(n_balcony, 99)) + apt_feature_code[2:]


def candidate(row):
    '''這一列要不要看原文：舊版套件解析、陽台數是 0（或空）。'''
    return not row.get('n_balcony') and _before_fix(row.get('parser_version'))


def correct(row):
    '''一列 detail（parsed 或 snapshot 列）→ 要改的欄 {n_balcony, apt_feature_code}；不用改回 {}。

    只動舊版套件解析、陽台數是 0、而房屋資訊表寫了陽台的列。
    '''
    if not candidate(row):
        return {}
    n = count(row.get('vendor_extra'))
    if not n:
        return {}
    return {'n_balcony': n, 'apt_feature_code': code_with(row.get('apt_feature_code'), n)}
