'''Lambda 進入點（function URL／API Gateway v2 的事件格式）。

環境變數：
- ASK_TWRH_ROOT：資料位置（s3://<工作 bucket>，或本機鏡像目錄）
- ASK_TWRH_CODES_DIR：編碼表目錄（image 裡帶一份）
- ASK_TWRH_TOKEN：呼叫端要帶的密鑰（Authorization: Bearer …）。沒設就一律拒絕。
'''
import base64
import hmac
import json
import os

from . import mcp
from .engine import Engine

_engine = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = Engine(
            os.environ['ASK_TWRH_ROOT'],
            os.environ.get('ASK_TWRH_CODES_DIR', os.path.join(os.path.dirname(__file__), 'codes')),
            s3_region=os.environ.get('ASK_TWRH_S3_REGION') or None,
            timeout=int(os.environ.get('ASK_TWRH_QUERY_TIMEOUT', '60')),
            memory_limit=os.environ.get('ASK_TWRH_MEMORY_LIMIT', '2GB'),
        ).open()
    return _engine


def _response(status, body=None, headers=None):
    out = {'statusCode': status, 'headers': {'content-type': 'application/json', **(headers or {})}}
    if body is not None:
        out['body'] = json.dumps(body, ensure_ascii=False)
    return out


def authorized(headers):
    expected = os.environ.get('ASK_TWRH_TOKEN')
    if not expected:
        return False
    given = headers.get('authorization', '')
    if not given.lower().startswith('bearer '):
        return False
    return hmac.compare_digest(given[7:].strip().encode(), expected.encode())


def handler(event, context=None, engine=None):
    headers = {k.lower(): v for k, v in (event.get('headers') or {}).items()}
    method = (event.get('requestContext', {}).get('http', {}).get('method')
              or event.get('httpMethod') or '').upper()
    if not authorized(headers):
        return _response(401, {'error': 'unauthorized'}, {'www-authenticate': 'Bearer'})
    if method != 'POST':
        return _response(405, {'error': 'POST only'}, {'allow': 'POST'})
    body = event.get('body') or ''
    if event.get('isBase64Encoded'):
        body = base64.b64decode(body).decode('utf-8', 'replace')
    try:
        message = json.loads(body)
    except ValueError:
        return _response(400, {'jsonrpc': '2.0', 'id': None,
                               'error': {'code': -32700, 'message': 'Parse error'}})
    if isinstance(message, list):
        return _response(400, {'jsonrpc': '2.0', 'id': None,
                               'error': {'code': -32600, 'message': 'Batch not supported'}})
    reply = mcp.handle(message, engine or get_engine())
    if reply is None:
        return _response(202)
    return _response(200, reply)
