'''一則貼文內各出租單位的編號（2026-12-26 拍板）。

物件編號＝`<貼文編號>-<貼文內編號>`。貼文內編號取貼文寫的房號；沒寫房號時用單位在貼文裡出現的
順序（`#1`、`#2`…）。不以租金排序：業者會改價、也會刪掉已租出的房間，房號才認得出是同一間。
沒有房號的編號只代表貼文裡的一個價位，貼文被編輯後可能錯位。'''
import re
import unicodedata

_SPACE = re.compile(r'\s+')


def normalize_label(label):
    if not label:
        return None
    text = _SPACE.sub('', unicodedata.normalize('NFKC', str(label)))
    return text or None


def unit_keys(units):
    '''units（抽取結果，依貼文內出現順序）→ 等長的貼文內編號清單，同一則貼文內不重複。'''
    keys = []
    used = set()
    for position, unit in enumerate(units, start=1):
        base = normalize_label(unit.get('unit_label')) or '#{}'.format(position)
        key = base
        n = 1
        while key in used:      # 房號重複（「2樓」兩間）：第二個起加序號
            n += 1
            key = '{}~{}'.format(base, n)
        used.add(key)
        keys.append(key)
    return keys


def house_id(post_id, unit_key):
    return '{}-{}'.format(post_id, unit_key)
