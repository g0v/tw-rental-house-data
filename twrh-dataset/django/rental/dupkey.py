'''重複物件群組鍵（schema 1.0 §2.5）：vendor 中立的硬體與位置欄位組成的顯式鍵，取代 0.3
Deduplicated「全欄相同」的隱式判準。量測版在 tools/dup_key_survey.py（2026-09），這裡是
出貨用的同一份實作。

空值規則（#238 採納）：`rough_lat`、`rough_lng`、`floor_ping` 任一為 None 就不產生鍵（回 None）；
其餘組件為 None 以空字串序列化；組件依 KEY_COLS 順序以 `|` 串接後取 sha1 前 16 碼。
組件與序列化方式出現在已發布資料集，只能另立新鍵、不能改這一把。

不 import Django。
'''
import hashlib

KEY_COLS = ('top_region', 'sub_region', 'property_type', 'building_type', 'floor',
            'total_floor', 'floor_ping', 'apt_feature_code', 'rough_lat', 'rough_lng')
REQUIRED = ('rough_lat', 'rough_lng', 'floor_ping')


def dup_key(row):
    if any(row.get(name) is None for name in REQUIRED):
        return None
    parts = []
    for name in KEY_COLS:
        v = row.get(name)
        if v is None:
            parts.append('')
        elif name == 'floor_ping':
            parts.append('{:.1f}'.format(v))
        elif name in ('rough_lat', 'rough_lng'):
            parts.append('{:.4f}'.format(v))
        else:
            parts.append(str(v))
    return hashlib.sha1('|'.join(parts).encode()).hexdigest()[:16]
