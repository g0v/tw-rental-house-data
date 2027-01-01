import json
import os
import tempfile
import unittest
from unittest import mock

from dataquery import handler, mcp
from dataquery.engine import Engine
from tests import fixtures


def rpc(method, params=None, id_=1):
    msg = {'jsonrpc': '2.0', 'method': method}
    if id_ is not None:
        msg['id'] = id_
    if params is not None:
        msg['params'] = params
    return msg


class McpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.engine = Engine(cls.tmp.name, fixtures.build(cls.tmp.name)).open()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def call(self, name, args):
        out = mcp.handle(rpc('tools/call', {'name': name, 'arguments': args}), self.engine)['result']
        return out['isError'], out['content'][0]['text']

    def test_initialize(self):
        out = mcp.handle(rpc('initialize', {'protocolVersion': '2025-03-26'}), self.engine)['result']
        self.assertEqual(out['protocolVersion'], '2025-03-26')
        self.assertIn('tools', out['capabilities'])
        out = mcp.handle(rpc('initialize', {'protocolVersion': '1999-01-01'}), self.engine)['result']
        self.assertEqual(out['protocolVersion'], mcp.PROTOCOL_VERSIONS[0])

    def test_notification_gets_no_reply(self):
        self.assertIsNone(mcp.handle(rpc('notifications/initialized', id_=None), self.engine))

    def test_tools_list(self):
        tools = mcp.handle(rpc('tools/list'), self.engine)['result']['tools']
        self.assertEqual([t['name'] for t in tools], ['describe', 'query'])

    def test_query(self):
        is_error, text = self.call('query', {'sql': 'select count(*) n from houses'})
        self.assertFalse(is_error)
        self.assertEqual(json.loads(text)['rows'], [[3]])

    def test_query_error_is_tool_error_not_protocol_error(self):
        is_error, text = self.call('query', {'sql': 'drop view houses'})
        self.assertTrue(is_error)
        self.assertIn('SELECT', text)
        is_error, _ = self.call('query', {})
        self.assertTrue(is_error)

    def test_describe(self):
        is_error, text = self.call('describe', {})
        self.assertFalse(is_error)
        self.assertIn('snapshot', text)
        is_error, _ = self.call('describe', {'table': 'nope'})
        self.assertTrue(is_error)

    def test_unknown(self):
        self.assertEqual(mcp.handle(rpc('tools/call', {'name': 'rm'}), self.engine)['error']['code'], -32602)
        self.assertEqual(mcp.handle(rpc('resources/list'), self.engine)['error']['code'], -32601)
        self.assertEqual(mcp.handle('hi', self.engine)['error']['code'], -32600)


class HandlerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.engine = Engine(cls.tmp.name, fixtures.build(cls.tmp.name)).open()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def event(self, body, token='s3cret', method='POST'):
        headers = {'Content-Type': 'application/json'}
        if token is not None:
            headers['Authorization'] = f'Bearer {token}'
        return {'headers': headers, 'requestContext': {'http': {'method': method}},
                'body': json.dumps(body)}

    def run_handler(self, event, env_token='s3cret'):
        env = {'ASK_TWRH_TOKEN': env_token} if env_token is not None else {}
        with mock.patch.dict(os.environ, env, clear=False):
            if env_token is None:
                os.environ.pop('ASK_TWRH_TOKEN', None)
            return handler.handler(event, engine=self.engine)

    def test_ok(self):
        out = self.run_handler(self.event(rpc('tools/list')))
        self.assertEqual(out['statusCode'], 200)
        self.assertEqual(len(json.loads(out['body'])['result']['tools']), 2)

    def test_auth(self):
        self.assertEqual(self.run_handler(self.event(rpc('ping'), token='wrong'))['statusCode'], 401)
        self.assertEqual(self.run_handler(self.event(rpc('ping'), token=None))['statusCode'], 401)
        # 伺服端沒設密鑰＝一律拒絕，不是一律放行
        self.assertEqual(self.run_handler(self.event(rpc('ping'), token=''), env_token=None)['statusCode'], 401)
        self.assertEqual(self.run_handler(self.event(rpc('ping')), env_token=None)['statusCode'], 401)

    def test_method_and_body(self):
        self.assertEqual(self.run_handler(self.event(rpc('ping'), method='GET'))['statusCode'], 405)
        bad = self.event(rpc('ping'))
        bad['body'] = '{not json'
        self.assertEqual(self.run_handler(bad)['statusCode'], 400)
        self.assertEqual(self.run_handler(self.event([rpc('ping')]))['statusCode'], 400)

    def test_notification_is_202(self):
        out = self.run_handler(self.event(rpc('notifications/initialized', id_=None)))
        self.assertEqual(out['statusCode'], 202)
        self.assertNotIn('body', out)


if __name__ == '__main__':
    unittest.main()
