'''Lambda 進入點（function URL／API Gateway v2 的事件格式）。

環境變數：
- ASK_TWRH_ROOT：資料位置（s3://<工作 bucket>，或本機鏡像目錄）
- ASK_TWRH_CODES_DIR：編碼表目錄（image 裡帶一份）
- ASK_TWRH_TOKEN：呼叫端要帶的密鑰（Authorization: Bearer …）。沒設就一律拒絕。
- ASK_TWRH_TOKEN_PARAM：改從 SSM Parameter Store 讀密鑰（雲上用這個；值由維護者填）。
  還是佔位值 CHANGEME＝當成沒設，一律拒絕。
'''
import base64
import hmac
import json
import os
import time

from . import mcp
from .engine import Engine

_engines = {}
MAX_ENGINE_AGE = 900   # 秒


def profile_for(event):
    '''網址路徑 /review＝盲點檢查員的入口（看不到自由文字）；其他＝分析員。'''
    path = event.get('rawPath') or event.get('path') or '/'
    return 'review' if path.rstrip('/') == '/review' else 'analyst'


def get_engine(profile='analyst'):
    # houses 綁的是開機當下最新的總表檔；暖機的容器活得久，過一陣子就重開一次才接得到新的一天
    engine = _engines.get(profile)
    if engine is not None and time.monotonic() - engine.opened_at > MAX_ENGINE_AGE:
        engine = None
    if engine is None:
        engine = _engines[profile] = Engine(
            os.environ['ASK_TWRH_ROOT'],
            os.environ.get('ASK_TWRH_CODES_DIR', os.path.join(os.path.dirname(__file__), 'codes')),
            s3_region=os.environ.get('ASK_TWRH_S3_REGION') or None,
            timeout=int(os.environ.get('ASK_TWRH_QUERY_TIMEOUT', '60')),
            memory_limit=os.environ.get('ASK_TWRH_MEMORY_LIMIT', '2GB'),
            extension_dir=os.environ.get('ASK_TWRH_EXTENSION_DIR') or None,
            scratch_dir=os.environ.get('ASK_TWRH_SCRATCH_DIR') or None,
            profile=profile,
        ).open()
    return engine


def _response(status, body=None, headers=None):
    out = {'statusCode': status, 'headers': {'content-type': 'application/json', **(headers or {})}}
    if body is not None:
        out['body'] = json.dumps(body, ensure_ascii=False)
    return out


_token = None


def expected_token():
    global _token
    if os.environ.get('ASK_TWRH_TOKEN'):
        return os.environ['ASK_TWRH_TOKEN']
    name = os.environ.get('ASK_TWRH_TOKEN_PARAM')
    if not name:
        return None
    if _token is None:
        import boto3
        value = boto3.client('ssm').get_parameter(Name=name, WithDecryption=True)['Parameter']['Value']
        _token = value.strip()
    return None if _token in ('', 'CHANGEME') else _token


def authorized(headers):
    expected = expected_token()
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
    reply = mcp.handle(message, engine or get_engine(profile_for(event)))
    if reply is None:
        return _response(202)
    return _response(200, reply)
