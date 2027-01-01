'''押金三欄的訂正（2026-11-17 事件）。

套件 2.7.0 之前有兩段錯：定額押金（「20,000元」）自 2026 年版式起一直被歸成「其他」；591 在
2026-11-17 把押金一律寫成帶「押金」前綴（「押金面議」「押金20,000元」）之後，面議也被歸成「其他」。
兩種的月數與金額都留空。頁面原文還在
`vendor_extra`，這裡從原文算回來。「免押金」在資料集 1.1 起另有編碼 4，1.0 以前仍是「其他」。

用在兩處：匯出時訂正 2.7.0 之前解析的列（twrhctl/export）、重出已發布月包（tools/fix_deposit_packs.py）。
不 import Django、不 import 套件。
'''
import re

FIXED_IN = (2, 7, 0)          # 這版起套件自己讀得對
MONTH, FIXED, NEGOTIABLE, OTHER, FREE = 0, 1, 2, 3, 4
_AMOUNT = re.compile(r'(?:押金)?([0-9][0-9,]*)元')


def needs_fix(deposit_type, parser_version):
    '''這一列要不要看原文：被歸成「其他」、而且是舊版套件解析的。'''
    if deposit_type != OTHER:
        return False
    try:
        version = tuple(int(part) for part in str(parser_version).split('.')[:3])
    except ValueError:
        return True
    return version < FIXED_IN


def correct(text, monthly_price, allow_free=False):
    '''頁面上的押金原文 → (押金類型, 押金月數, 押金金額)；不是這次事件的寫法回 None（維持原值）。'''
    text = (text or '').strip()
    if text in ('押金面議', '面議'):
        return NEGOTIABLE, None, None
    amount = _AMOUNT.fullmatch(text)
    if amount:
        value = int(amount.group(1).replace(',', ''))
        months = value / monthly_price if monthly_price else None
        return FIXED, months, value
    if text == '免押金' and allow_free:
        return FREE, 0.0, 0
    return None
