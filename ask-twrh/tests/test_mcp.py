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
        self.assertEqual([t['name'] for t in tools], ['describe', 'query', 'photos'])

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


def png_bytes(size=(1600, 1200)):
    import io
    from PIL import Image
    out = io.BytesIO()
    Image.new('RGB', size, (200, 30, 30)).save(out, format='PNG')
    return out.getvalue()


class PhotosTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.engine = Engine(cls.tmp.name, fixtures.build(cls.tmp.name)).open()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_only_591_image_hosts_are_fetched(self):
        from dataquery import photos
        asked = []

        def fetcher(url):
            asked.append(url)
            return png_bytes()

        blocks, is_error = photos.content(self.engine, 'h1', fetcher=fetcher)
        self.assertFalse(is_error)
        self.assertEqual(asked, ['https://img1.591.com.tw/house/a.jpg!1000x.water2.jpg',
                                 'https://img2.591.com.tw/house/b.jpg'])
        images = [b for b in blocks if b['type'] == 'image']
        self.assertEqual(len(images), 2)
        self.assertIn('共 8 張', blocks[0]['text'])

    def test_images_are_shrunk_and_reencoded(self):
        import base64
        import io
        from PIL import Image
        from dataquery import photos
        blocks, _ = photos.content(self.engine, 'h1', limit=1, fetcher=lambda url: png_bytes())
        images = [b for b in blocks if b['type'] == 'image']
        self.assertEqual(len(images), 1)
        image = Image.open(io.BytesIO(base64.b64decode(images[0]['data'])))
        self.assertEqual((image.format, max(image.size)), ('JPEG', photos.LONG_EDGE))

    def test_limit_is_capped(self):
        from dataquery import photos
        self.assertEqual(photos.MAX_PER_CALL, 6)
        blocks, _ = photos.content(self.engine, 'h1', limit=99, fetcher=lambda url: png_bytes((10, 10)))
        self.assertEqual(len([b for b in blocks if b['type'] == 'image']), 2)

    def test_failures(self):
        from dataquery import photos

        def broken(url):
            raise OSError('boom')

        blocks, is_error = photos.content(self.engine, 'h1', fetcher=broken)
        self.assertTrue(is_error)
        self.assertIn('抓不到', blocks[0]['text'])
        blocks, is_error = photos.content(self.engine, 'h1', fetcher=lambda url: b'not an image')
        self.assertTrue(is_error)
        blocks, is_error = photos.content(self.engine, 'nope', fetcher=broken)
        self.assertTrue(is_error)
        # 沒有照片不是錯誤
        blocks, is_error = photos.content(self.engine, 'h2', fetcher=broken)
        self.assertFalse(is_error)
        # 被排除的物件查不到
        blocks, is_error = photos.content(self.engine, 'h5', fetcher=broken)
        self.assertTrue(is_error)

    def test_via_mcp(self):
        with mock.patch('dataquery.photos.fetch', lambda url: png_bytes((10, 10))):
            out = mcp.handle(rpc('tools/call', {'name': 'photos', 'arguments': {'house_id': 'h1'}}),
                             self.engine)['result']
        self.assertFalse(out['isError'])
        self.assertEqual([b['type'] for b in out['content']], ['text', 'text', 'image', 'text', 'image'])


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
        self.assertEqual(len(json.loads(out['body'])['result']['tools']), 3)

    def test_auth(self):
        self.assertEqual(self.run_handler(self.event(rpc('ping'), token='wrong'))['statusCode'], 401)
        self.assertEqual(self.run_handler(self.event(rpc('ping'), token=None))['statusCode'], 401)
        # 伺服端沒設密鑰＝一律拒絕，不是一律放行
        self.assertEqual(self.run_handler(self.event(rpc('ping'), token=''), env_token=None)['statusCode'], 401)
        self.assertEqual(self.run_handler(self.event(rpc('ping')), env_token=None)['statusCode'], 401)

    def test_placeholder_token_from_parameter_store_rejects_everyone(self):
        with mock.patch.dict(os.environ, {'ASK_TWRH_TOKEN_PARAM': '/x'}, clear=False), \
                mock.patch.object(handler, '_token', 'CHANGEME'):
            os.environ.pop('ASK_TWRH_TOKEN', None)
            out = handler.handler(self.event(rpc('ping'), token='CHANGEME'), engine=self.engine)
            self.assertEqual(out['statusCode'], 401)
        with mock.patch.dict(os.environ, {'ASK_TWRH_TOKEN_PARAM': '/x'}, clear=False), \
                mock.patch.object(handler, '_token', 'real-one'):
            os.environ.pop('ASK_TWRH_TOKEN', None)
            out = handler.handler(self.event(rpc('ping'), token='real-one'), engine=self.engine)
            self.assertEqual(out['statusCode'], 200)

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


class ReviewEntryTest(unittest.TestCase):
    def test_path_picks_profile(self):
        self.assertEqual(handler.profile_for({'rawPath': '/review'}), 'review')
        self.assertEqual(handler.profile_for({'rawPath': '/review/'}), 'review')
        self.assertEqual(handler.profile_for({'rawPath': '/'}), 'analyst')
        self.assertEqual(handler.profile_for({}), 'analyst')
        self.assertEqual(handler.profile_for({'rawPath': '/reviewer'}), 'analyst')

    def test_review_has_no_photos_tool(self):
        class Fake:
            profile = 'review'
        names = [t['name'] for t in mcp.handle(rpc('tools/list'), Fake())['result']['tools']]
        self.assertEqual(names, ['describe', 'query'])
        reply = mcp.handle(rpc('tools/call', {'name': 'photos', 'arguments': {'house_id': '1'}}), Fake())
        self.assertIn('error', reply)
