'''Offline protocol/integration tests. No real credentials, app startup or DB.'''
import ast
import asyncio
from io import BytesIO
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
import uuid

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / 'tests'))
import test_qwen_image_workflow as support
from fastapi import FastAPI, HTTPException, Request
from PIL import Image
from app.api.qwen_images import create_router
from app.services.qwen_dashscope_provider import (
    DashScopeProvider, HttpResponse, HttpsTransport, SUBMIT_PATH, result_url,
)
from app.services.qwen_image_config import QwenConfigurationError, QwenSettings
from app.services.qwen_image_job_store import JobStore, StoreError
from app.services.qwen_image_provider import ImageRequest, MockProvider, ProviderFailure
from app.services.qwen_image_runtime import build_service, install_qwen_routes, resolve_product_asset
from app.services.qwen_image_service import AssetReference, QwenImageService, WorkflowError

BASE = 'https://ws-unit.cn-beijing.maas.aliyuncs.com'
TASK = '10000000-0000-0000-0000-000000000001'
RID = '20000000-0000-0000-0000-000000000002'
IMAGE_URL = 'https://dashscope-result-bj.oss-cn-beijing.aliyuncs.com/unit.png?Expires=123'
ENV = {'MHP_QWEN_ENABLED': '1', 'MHP_QWEN_BASE_URL': BASE,
       'DASHSCOPE_API_KEY': 'unit-test-placeholder-not-a-key'}


def response(output, status=200, **extra):
    return HttpResponse(status, json.dumps(
        {'request_id': RID, 'output': output, **extra}).encode('utf-8'))


def accepted():
    return response({'task_id': TASK, 'task_status': 'PENDING'})


def polled(state='SUCCEEDED'):
    output = {'task_id': TASK, 'task_status': state}
    if state == 'SUCCEEDED':
        output['choices'] = [{'message': {'role': 'assistant', 'content': [{'image': IMAGE_URL}]}}]
    return response(output)


class FakeHttp:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if not self.responses:
            raise AssertionError('Unexpected extra HTTP operation')
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


class DashScopeTests(unittest.TestCase):
    cleaned = []

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mhp-dashscope-offline-')
        self.root = Path(self.temp.name).resolve()
        if self.root == PROJECT or self.root.is_relative_to(PROJECT):
            self.temp.cleanup()
            raise RuntimeError('Temporary path overlaps project')
        self.addCleanup(self.cleanup)
        for target in ['socket.create_connection', 'socket.getaddrinfo',
                       'http.client.HTTPSConnection.connect']:
            guard = patch(target, side_effect=AssertionError('REAL NETWORK FORBIDDEN'))
            guard.start()
            self.addCleanup(guard.stop)
        self.assets = self.root / 'synthetic-assets'
        self.assets.mkdir()
        self.path = self.assets / 'product.png'
        Image.new('RGB', (512, 512), 'blue').save(self.path)
        self.original = self.path.read_bytes()
        out = BytesIO()
        Image.new('RGB', (1024, 1024), 'green').save(out, format='PNG')
        self.png = out.getvalue()
        self.asset_id = 'b' * 32
        self.payload = {'request_id': str(uuid.uuid4()), 'asset_id': self.asset_id, 'prompt': '商品广告图'}
        self.job_id = uuid.UUID(self.payload['request_id']).hex
        self.request = ImageRequest(self.job_id, self.asset_id, self.payload['prompt'], self.original)
        self.clock = support.Clock()
        self.http = FakeHttp(accepted(), polled(), HttpResponse(200, self.png))
        self.provider = DashScopeProvider(BASE, environment=ENV, transport=self.http)
        self.store = JobStore(self.root / 'jobs')
        self.service = QwenImageService(self.store, self.provider, self.resolve, clock=self.clock)

    def cleanup(self):
        self.temp.cleanup()
        self.assertFalse(self.root.exists())
        self.cleaned.append(str(self.root))

    def resolve(self, owner, asset_id):
        if owner != 'alice' or asset_id != self.asset_id:
            return None
        return AssetReference(owner, asset_id, self.assets, self.path)

    def test_official_async_payload_and_base64(self):
        import base64
        result = self.provider.submit(self.request)
        self.assertEqual(result.task_id, TASK)
        self.assertEqual(result.request_id, RID)
        method, url, kwargs = self.http.calls[0]
        self.assertEqual(method, 'POST')
        self.assertEqual(url, BASE + '/api/v1' + SUBMIT_PATH)
        self.assertEqual(kwargs['headers']['X-DashScope-Async'], 'enable')
        self.assertEqual(kwargs['headers']['Content-Type'], 'application/json')
        body = json.loads(kwargs['body'])
        self.assertEqual(body['model'], 'qwen-image-3.0')
        self.assertEqual(body['parameters'], {'n': 1, 'size': '1024*1024', 'prompt_extend': True})
        message, = body['input']['messages']
        self.assertEqual(message['role'], 'user')
        self.assertEqual(message['content'][1], {'text': self.payload['prompt']})
        prefix, encoded = message['content'][0]['image'].split(',', 1)
        self.assertEqual(prefix, 'data:image/png;base64')
        self.assertEqual(base64.b64decode(encoded, validate=True), self.original)

    def test_jpeg_mime_uses_actual_image_format(self):
        out = BytesIO()
        Image.new('RGB', (512, 512)).save(out, format='JPEG')
        self.provider.submit(ImageRequest(self.job_id, self.asset_id, 'prompt', out.getvalue()))
        image = json.loads(self.http.calls[0][2]['body'])['input']['messages'][0]['content'][0]['image']
        self.assertTrue(image.startswith('data:image/jpeg;base64,'))

    def test_missing_key_and_invalid_config(self):
        with self.assertRaisesRegex(QwenConfigurationError, 'MISSING_DASHSCOPE_API_KEY'):
            DashScopeProvider(BASE, environment={})
        for key, value in [('MHP_QWEN_MODEL', 'other-model'), ('MHP_QWEN_ENABLED', 'maybe'),
                           ('MHP_QWEN_BASE_URL', 'https://evil.invalid')]:
            with self.subTest(key=key):
                with self.assertRaises(QwenConfigurationError):
                    QwenSettings.from_environment(dict(ENV, **{key: value}))
        self.assertFalse(self.http.calls)

    def test_different_workspace_region_and_api_prefix(self):
        for region in ['cn-beijing', 'ap-southeast-1', 'us-east-1', 'eu-central-1']:
            value = 'https://ws-unit.' + region + '.maas.aliyuncs.com/api/v1'
            provider = DashScopeProvider(value, environment=ENV, transport=self.http)
            self.assertEqual(provider.base_url, value)

    def test_sync_endpoint_credentials_and_redirect_hosts_rejected(self):
        for value in [BASE + '/api/v1/services/aigc/multimodal-generation/generation',
                      BASE + '?token=bad', 'https://user:pass@ws-unit.cn-beijing.maas.aliyuncs.com',
                      'http://dashscope.aliyuncs.com', 'https://localhost', BASE + ':443']:
            with self.subTest(value=value):
                with self.assertRaises(QwenConfigurationError):
                    DashScopeProvider(value, environment=ENV)
        for url in ['http://localhost/a.png', 'https://127.0.0.1/a.png',
                    'https://evil.aliyuncs.com/a.png', IMAGE_URL + '#fragment']:
            with self.assertRaises(ProviderFailure):
                result_url(url)

    def test_poll_state_mapping(self):
        for upstream, expected in [('PENDING', 'queued'), ('RUNNING', 'generating'),
                                   ('SUCCEEDED', 'succeeded'), ('FAILED', 'failed'),
                                   ('CANCELED', 'failed'), ('UNKNOWN', 'unknown'),
                                   ('FUTURE_STATE', 'unknown')]:
            with self.subTest(upstream=upstream):
                provider = DashScopeProvider(BASE, environment=ENV, transport=FakeHttp(polled(upstream)))
                result = provider.poll(TASK)
                self.assertEqual(result.state, expected)
                self.assertEqual(result.request_id, RID)

    def test_success_png_persistence_and_no_sensitive_metadata(self):
        submitted, _ = self.service.submit('alice', self.payload)
        self.assertEqual(submitted['provider'], 'dashscope')
        result = self.service.query('alice', self.job_id)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(self.service.image('alice', self.job_id), self.png)
        self.assertEqual(self.path.read_bytes(), self.original)
        download = self.http.calls[-1]
        self.assertNotIn('Authorization', download[2]['headers'])
        directory = self.store.directory('alice', self.job_id)
        metadata = (directory / 'task.json').read_text(encoding='utf-8')
        for forbidden in [ENV['DASHSCOPE_API_KEY'], 'base64', 'Authorization', IMAGE_URL, 'Expires=']:
            self.assertNotIn(forbidden, metadata)
        self.assertEqual(json.loads(metadata)['upstream_task_id'], TASK)
        self.assertEqual(json.loads(metadata)['last_upstream_request_id'], RID)
        self.assertFalse(list(self.root.rglob('*.db')))

    def test_known_task_restart_polls_without_resubmitting(self):
        self.service.submit('alice', self.payload)
        http = FakeHttp(polled(), HttpResponse(200, self.png))
        provider = DashScopeProvider(BASE, environment=ENV, transport=http)
        service = QwenImageService(JobStore(self.store.root), provider, self.resolve, clock=self.clock)
        self.assertEqual(service.query('alice', self.job_id)['status'], 'completed')
        self.assertTrue(all(method == 'GET' for method, _, _ in http.calls))

    def test_provider_switch_never_submits_again_or_queries_wrong_workspace(self):
        self.service.submit('alice', self.payload)
        other = DashScopeProvider('https://ws-other.cn-beijing.maas.aliyuncs.com',
                                  environment=ENV, transport=self.http)
        service = QwenImageService(self.store, other, self.resolve, clock=self.clock)
        service.submit('alice', self.payload)
        with self.assertRaisesRegex(WorkflowError, 'PROVIDER_CONTEXT_MISMATCH'):
            service.query('alice', self.job_id)
        self.assertEqual(len(self.http.calls), 1)

    def test_submission_timeout_unknown_and_no_post_retry(self):
        http = FakeHttp(TimeoutError())
        service = QwenImageService(self.store, DashScopeProvider(
            BASE, environment=ENV, transport=http), self.resolve, clock=self.clock)
        result, _ = service.submit('alice', self.payload)
        self.assertEqual(result['status'], 'review')
        self.assertEqual(result['error']['code'], 'API_TIMEOUT')
        service.submit('alice', self.payload)
        service.query('alice', self.job_id)
        self.assertEqual(len(http.calls), 1)

    def test_http_error_classification(self):
        for status, code, definite in [
            (400, 'API_BAD_REQUEST', True), (401, 'API_AUTH_FAILED', True),
            (403, 'API_FORBIDDEN', True), (429, 'API_RATE_LIMITED', True),
            (500, 'API_SERVER_ERROR', False), (302, 'API_REJECTED', False),
        ]:
            with self.subTest(status=status):
                http = FakeHttp(HttpResponse(status, json.dumps({
                    'request_id': RID, 'code': 'ignored', 'message': 'never expose raw text',
                }).encode('utf-8')))
                provider = DashScopeProvider(BASE, environment=ENV, transport=http)
                with self.assertRaises(ProviderFailure) as caught:
                    provider.submit(self.request)
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(caught.exception.definite, definite)
                self.assertEqual(caught.exception.request_id, RID)
                self.assertNotIn('raw text', str(caught.exception))
                self.assertEqual(len(http.calls), 1)

    def test_failed_and_unknown_task_service_states(self):
        for state, expected in [('FAILED', 'failed'), ('CANCELED', 'failed'), ('UNKNOWN', 'review')]:
            with self.subTest(state=state):
                payload = dict(self.payload, request_id=str(uuid.uuid4()))
                job = uuid.UUID(payload['request_id']).hex
                service = QwenImageService(self.store, DashScopeProvider(
                    BASE, environment=ENV, transport=FakeHttp(accepted(), polled(state))),
                    self.resolve, clock=self.clock)
                service.submit('alice', payload)
                self.assertEqual(service.query('alice', job)['status'], expected)

    def test_poll_network_failures_bounded(self):
        http = FakeHttp(accepted(), *(TimeoutError() for _ in range(6)))
        service = QwenImageService(self.store, DashScopeProvider(
            BASE, environment=ENV, transport=http), self.resolve, clock=self.clock)
        service.submit('alice', self.payload)
        for _ in range(7):
            result = service.query('alice', self.job_id)
            self.clock.tick(31)
        self.assertEqual(result['status'], 'review')
        self.assertEqual(len(http.calls), 6)

    def test_invalid_png_or_redirect_never_completes(self):
        for status, data in [(200, b'not PNG'), (302, self.png)]:
            with self.subTest(status=status):
                provider = DashScopeProvider(BASE, environment=ENV,
                                            transport=FakeHttp(HttpResponse(status, data)))
                with self.assertRaises(ProviderFailure):
                    provider.download(IMAGE_URL, self.request)

    def test_mismatched_task_and_missing_result_rejected(self):
        for output in [{'task_id': str(uuid.uuid4()), 'task_status': 'SUCCEEDED'},
                       {'task_id': TASK, 'task_status': 'SUCCEEDED', 'choices': []}]:
            with self.assertRaises(ProviderFailure):
                DashScopeProvider(BASE, environment=ENV, transport=FakeHttp(
                    response(output))).poll(TASK)

    def test_product_asset_bridge_owner_role_deleted_and_path_checks(self):
        record = {'user_id': 'alice', 'asset_id': self.asset_id, 'deleted_at': None,
                  'role': 'product', 'filename': 'product.png'}
        def lookup(kind, asset, owner):
            self.assertEqual((kind, asset, owner), ('asset', self.asset_id, 'alice'))
            return record
        self.assertEqual(resolve_product_asset('alice', self.asset_id, lookup=lookup,
                                              upload_root=self.assets).role, 'original')
        for field, bad in [('user_id', 'bob'), ('role', 'reference'), ('deleted_at', 1)]:
            original = record[field]
            record[field] = bad
            self.assertIsNone(resolve_product_asset('alice', self.asset_id,
                                                   lookup=lookup, upload_root=self.assets))
            record[field] = original
        record['filename'] = '../escape.png'
        with self.assertRaises(StoreError):
            resolve_product_asset('alice', self.asset_id, lookup=lookup, upload_root=self.assets)

    def test_deleted_source_does_not_block_real_result_download(self):
        self.service.submit('alice', self.payload)
        self.service.resolve_asset = lambda *_: None
        self.assertEqual(self.service.query('alice', self.job_id)['status'], 'completed')

    def test_lazy_registration_no_startup_side_effects_and_auth_first(self):
        app = FastAPI()
        async def deny():
            raise HTTPException(401)
        root = self.root / 'never-created'
        with patch('app.services.qwen_image_runtime.build_service') as build:
            install_qwen_routes(app, deny, root=root)
            self.assertFalse(build.called)
            status, _, _ = asyncio.run(support.asgi(app, 'POST', '/api/qwen/images', self.payload))
            self.assertEqual(status, 401)
            self.assertFalse(build.called)
            self.assertFalse(root.exists())

    def test_installed_routes_full_authenticated_flow(self):
        # Execute only the existing require_user/check_origin definitions,
        # with a simulated session backend. Never import app.api.auth/config.
        tree = ast.parse((PROJECT / 'app/api/auth.py').read_text(encoding='utf-8'))
        selected = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                    and n.name in {'require_user', 'check_origin'}]
        fake_auth = types.SimpleNamespace(
            COOKIE_NAME='offline-session', ALLOWED_ORIGINS={'https://mhp.test'},
            session_user=lambda token: {'user_id': 'alice'} if token == 'offline-ok' else None)
        scope = {'Request': Request, 'HTTPException': HTTPException,
                 'auth': fake_auth, 'os': types.SimpleNamespace(environ={})}
        exec(compile(ast.Module(body=selected, type_ignores=[]), 'auth-reviewed-functions', 'exec'), scope)
        require_user = scope['require_user']
        for method, headers, succeeds in [
            ('GET', [], False),
            ('GET', [(b'cookie', b'offline-session=offline-ok')], True),
            ('POST', [(b'cookie', b'offline-session=offline-ok'),
                      (b'origin', b'https://evil.test')], False),
        ]:
            request = Request({'type': 'http', 'method': method, 'headers': headers})
            if succeeds:
                self.assertEqual(require_user(request)['user_id'], 'alice')
            else:
                with self.assertRaises(HTTPException):
                    require_user(request)
        app = FastAPI()
        # Real auth function; only the cookie/session backend is simulated.
        async def cookie_app(scope, receive, send):
            if (b'x-offline-owner', b'alice') in scope['headers']:
                scope = dict(scope)
                scope['headers'] = list(scope['headers']) + [(b'cookie', b'offline-session=offline-ok')]
            await app(scope, receive, send)
        with patch('app.services.qwen_image_runtime.build_service', return_value=self.service):
            install_qwen_routes(app, require_user, root=self.store.root)
            status, _, raw = asyncio.run(support.asgi(cookie_app, 'POST', '/api/qwen/images', self.payload))
            self.assertEqual(status, 202)
            status, _, raw = asyncio.run(support.asgi(cookie_app, 'GET', '/api/qwen/images/' + self.job_id))
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw)['status'], 'completed')
            status, _, image = asyncio.run(support.asgi(
                cookie_app, 'GET', '/api/qwen/images/' + self.job_id + '/download'))
            self.assertEqual(status, 200)
            self.assertEqual(image, self.png)
            status, _, _ = asyncio.run(support.asgi(
                cookie_app, 'GET', '/api/qwen/images/' + self.job_id, owner='bob'))
            self.assertEqual(status, 401)

    def test_api_owner_isolation_and_main_registration(self):
        app = FastAPI()
        async def user(request: Request):
            return {'user_id': request.headers.get('x-offline-owner')}
        app.include_router(create_router(self.service, user))
        self.service.submit('alice', self.payload)
        status, _, _ = asyncio.run(support.asgi(
            app, 'GET', '/api/qwen/images/' + self.job_id, owner='bob'))
        self.assertEqual(status, 404)
        tree = ast.parse((PROJECT / 'app/main.py').read_text(encoding='utf-8'))
        installs = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Name) and n.func.id == 'install_qwen_routes']
        self.assertEqual(len(installs), 1)
        self.assertEqual([n.id for n in installs[0].args], ['app', 'require_user'])

    def test_config_switch_and_missing_key_no_storage_created(self):
        service = build_service(self.root / 'mock-jobs', environment={}, resolver=self.resolve)
        self.assertIsInstance(service.provider, MockProvider)
        root = self.root / 'missing-key'
        with self.assertRaises(QwenConfigurationError):
            build_service(root, environment={k: v for k, v in ENV.items()
                                            if k != 'DASHSCOPE_API_KEY'}, resolver=self.resolve)
        self.assertFalse(root.exists())

    def test_transport_uses_tls_limits_closes_and_no_redirects(self):
        class Connection:
            def __init__(self, *args, **kwargs):
                self.closed = False
                self.status = 302
                self.parts = [b'too much data', b'']
            def request(self, *args, **kwargs):
                pass
            def getresponse(self):
                return self
            def read(self, size):
                return self.parts.pop(0)
            def close(self):
                self.closed = True
        connection = Connection()
        with patch('http.client.HTTPSConnection', return_value=connection):
            with self.assertRaises(ProviderFailure):
                HttpsTransport().request('GET', IMAGE_URL, headers={}, limit=2)
        self.assertTrue(connection.closed)


    def test_missing_path_uses_strict_existing_ancestor(self):
        from app.services.qwen_image_job_store import safe_path
        original = Path.resolve
        calls = []
        def resolving(path, strict=False):
            calls.append(strict)
            if not strict:
                raise AssertionError('Non-strict resolution must not be used')
            return original(path, strict=True)
        target = self.root / 'not-created-parent' / 'not-created-file.png'
        with patch.object(Path, 'resolve', resolving):
            self.assertEqual(safe_path(target), target)
        self.assertTrue(calls)
        self.assertTrue(all(calls))

    def test_concurrent_directory_creation_repeated(self):
        import concurrent.futures
        import threading
        for index in range(32):
            gate = threading.Barrier(4)
            job_id = format(index, '032x')
            def create(_):
                gate.wait()
                return self.store.directory('alice', job_id, create=True)
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                paths = list(pool.map(create, range(4)))
            self.assertEqual(len(set(paths)), 1)

    def test_no_existing_business_modules_loaded(self):
        forbidden = ['app.main', 'app.config', 'app.api.auth', 'app.models.db',
                     'app.repositories.ownership', 'app.services.auth_service',
                     'app.repositories.qwen_repo']
        probe = ('import runpy,sys; runpy.run_path(sys.argv[1], run_name="qwen_import_probe"); '
                 'sys.exit(1 if any(name in sys.modules for name in sys.argv[2:]) else 0)')
        result = subprocess.run([sys.executable, '-c', probe, __file__, *forbidden],
                                cwd=PROJECT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    try:
        unittest.main(verbosity=2)
    finally:
        print('Temporary workspaces cleaned:', len(DashScopeTests.cleaned))
        for root in DashScopeTests.cleaned:
            print('CLEANED:', root)
