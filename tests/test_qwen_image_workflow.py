'''Standalone offline tests. Synthetic assets and a dedicated temporary root only.'''
import asyncio
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from fastapi import FastAPI, HTTPException, Request
from PIL import Image
from app.api.qwen_images import create_router
from app.services.qwen_image_job_store import JobStore, StoreError
from app.services.qwen_image_provider import MockProvider, ProviderFailure, ProviderStatus
from app.services.qwen_image_service import AssetReference, QwenImageService, WorkflowError


class Clock:
    def __init__(self):
        self.now = 1700000000.0

    def __call__(self):
        return self.now

    def tick(self, seconds=4):
        self.now += seconds


class FailingDownload(MockProvider):
    def download(self, reference, request):
        self.download_count += 1
        raise TimeoutError('not exposed to callers')


class UnknownSubmit(MockProvider):
    def submit(self, request):
        self.submit_count += 1
        raise TimeoutError('sensitive upstream exception must not leak')


class RejectedSubmit(MockProvider):
    def submit(self, request):
        self.submit_count += 1
        raise ProviderFailure(definite=True)


class QueueProvider(MockProvider):
    def poll(self, task_id):
        return ProviderStatus('generating')


async def asgi(app, method, path, payload=None, owner='alice'):
    body = b'' if payload is None else json.dumps(payload).encode('utf-8')
    messages = []
    headers = [(b'content-type', b'application/json')]
    if owner is not None:
        headers.append((b'x-offline-owner', owner.encode('ascii')))
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {'type': 'http.request', 'body': body, 'more_body': False}
        return {'type': 'http.disconnect'}

    async def send(message):
        messages.append(message)

    await app({
        'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
        'method': method, 'scheme': 'http', 'path': path,
        'raw_path': path.encode('ascii'), 'query_string': b'', 'root_path': '',
        'headers': headers, 'server': ('offline', 80), 'client': ('127.0.0.1', 1),
    }, receive, send)
    start = next(m for m in messages if m['type'] == 'http.response.start')
    data = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
    return start['status'], dict(start['headers']), data


class OfflineWorkflowTests(unittest.TestCase):
    cleaned_roots = []

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mhp-qwen-images-')
        self.root = Path(self.temp.name).resolve()
        # Never place test DBs, images or records anywhere inside the project.
        if self.root == PROJECT or self.root.is_relative_to(PROJECT):
            self.temp.cleanup()
            raise RuntimeError('Temporary workspace overlaps project')
        self.addCleanup(self.cleanup_workspace)
        self.network = patch.object(socket, 'create_connection',
                                    side_effect=AssertionError('NETWORK FORBIDDEN'))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.dns = patch.object(socket, 'getaddrinfo', side_effect=AssertionError('DNS FORBIDDEN'))
        self.dns.start()
        self.addCleanup(self.dns.stop)
        self.assets = self.root / 'synthetic-assets'
        self.assets.mkdir()
        self.asset_id = 'a' * 32
        self.source = self.assets / 'product.png'
        Image.new('RGB', (32, 48), 'red').save(self.source)
        self.source_bytes = self.source.read_bytes()
        self.clock = Clock()
        self.provider = MockProvider()
        self.store = JobStore(self.root / 'independent-jobs')
        self.service = QwenImageService(self.store, self.provider, self.resolve, clock=self.clock)
        self.payload = {'request_id': str(uuid.uuid4()), 'asset_id': self.asset_id,
                        'prompt': 'Offline product promotion'}
        self.job_id = uuid.UUID(self.payload['request_id']).hex
        self.app = FastAPI()

        async def user(request: Request):
            owner = request.headers.get('x-offline-owner')
            if owner is None:
                raise HTTPException(401)
            return {'user_id': owner}

        self.app.include_router(create_router(self.service, user))

    def cleanup_workspace(self):
        path = self.root
        self.temp.cleanup()
        if path.exists():
            raise AssertionError('Temporary resources not cleaned: ' + str(path))
        self.cleaned_roots.append(str(path))

    def resolve(self, owner, asset_id):
        if owner != 'alice' or asset_id != self.asset_id:
            return None
        return AssetReference(owner, asset_id, self.assets, self.source)

    def submit(self):
        return self.service.submit('alice', self.payload)[0]

    def complete(self):
        self.submit()
        return self.service.query('alice', self.job_id)

    def api(self, method, path, payload=None, owner='alice'):
        return asyncio.run(asgi(self.app, method, path, payload, owner))

    def directory(self):
        return self.store.directory('alice', self.job_id)

    def test_submit_and_query_complete(self):
        self.assertEqual(self.submit()['status'], 'queued')
        task = self.service.query('alice', self.job_id)
        self.assertEqual(task['status'], 'completed')
        self.assertEqual(task['provider'], 'mock')
        self.assertEqual(task['requested_images'], 1)
        self.assertTrue(self.service.image('alice', self.job_id).startswith(b'\x89PNG'))
        self.assertEqual(self.source.read_bytes(), self.source_bytes)

    def test_api_submit_query_preview_download(self):
        status, _, raw = self.api('POST', '/api/qwen/images', self.payload)
        self.assertEqual(status, 202)
        job = json.loads(raw)['job_id']
        status, _, raw = self.api('GET', '/api/qwen/images/' + job)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['status'], 'completed')
        status, headers, preview = self.api('GET', '/api/qwen/images/' + job + '/preview')
        self.assertEqual(status, 200)
        self.assertEqual(headers[b'content-type'], b'image/png')
        status, headers, download = self.api('GET', '/api/qwen/images/' + job + '/download')
        self.assertEqual(status, 200)
        self.assertIn(b'attachment', headers[b'content-disposition'])
        self.assertEqual(download, preview)

    def test_auth_and_owner_isolation(self):
        self.submit()
        self.assertEqual(self.api('GET', '/api/qwen/images/' + self.job_id, owner=None)[0], 401)
        self.assertEqual(self.api('GET', '/api/qwen/images/' + self.job_id, owner='bob')[0], 404)
        self.assertEqual(self.api('GET', '/api/qwen/images/' + self.job_id + '/download', owner='bob')[0], 404)

    def test_extra_fields_rejected(self):
        payload = dict(self.payload, api_key='not-a-key')
        self.assertEqual(self.api('POST', '/api/qwen/images', payload)[0], 422)
        self.assertEqual(self.provider.submit_count, 0)

    def test_invalid_identifiers(self):
        for field, value in [('request_id', '../bad'), ('asset_id', '../bad'), ('prompt', ' ')]:
            with self.subTest(field=field):
                payload = dict(self.payload)
                payload[field] = value
                with self.assertRaises(WorkflowError):
                    self.service.submit('alice', payload)
        with self.assertRaises(StoreError):
            self.store.directory('alice', '../bad')

    def test_duplicate_submission(self):
        first = self.submit()
        again, created = self.service.submit('alice', self.payload)
        self.assertFalse(created)
        self.assertEqual(first['job_id'], again['job_id'])
        self.assertEqual(self.provider.submit_count, 1)

    def test_conflicting_duplicate(self):
        self.submit()
        with self.assertRaises(WorkflowError) as error:
            self.service.submit('alice', dict(self.payload, prompt='different'))
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.provider.submit_count, 1)

    def test_threaded_duplicate_submission(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = list(pool.map(lambda _: self.service.submit('alice', self.payload), range(8)))
        self.assertEqual(sum(created for _, created in jobs), 1)
        self.assertEqual(self.provider.submit_count, 1)

    def test_restart_with_known_task(self):
        self.submit()
        provider = MockProvider()
        service = QwenImageService(JobStore(self.store.root), provider, self.resolve, clock=self.clock)
        self.assertEqual(service.query('alice', self.job_id)['status'], 'completed')
        self.assertEqual(provider.submit_count, 0)

    def test_unknown_submit_never_resubmitted(self):
        provider = UnknownSubmit()
        service = QwenImageService(self.store, provider, self.resolve, clock=self.clock)
        result, _ = service.submit('alice', self.payload)
        self.assertEqual(result['status'], 'review')
        self.assertNotIn('sensitive', json.dumps(result))
        service.submit('alice', self.payload)
        self.assertEqual(service.query('alice', self.job_id)['status'], 'review')
        self.assertEqual(provider.submit_count, 1)

    def test_confirmed_rejection(self):
        service = QwenImageService(self.store, RejectedSubmit(), self.resolve, clock=self.clock)
        result, _ = service.submit('alice', self.payload)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error']['stage'], 'submission')

    def test_persist_intent_before_submit(self):
        with patch.object(self.store, 'save', side_effect=OSError('disk')):
            with self.assertRaises(OSError):
                self.submit()
        self.assertEqual(self.provider.submit_count, 0)

    def test_submission_response_save_failure_no_resubmit(self):
        original = self.store.save

        def save(directory, task, *, initial=False):
            if not initial:
                raise OSError('simulated persistence failure')
            original(directory, task, initial=True)

        with patch.object(self.store, 'save', side_effect=save):
            with self.assertRaises(OSError):
                self.submit()
        task, _ = self.service.submit('alice', self.payload)
        self.assertEqual(task['status'], 'submitting')
        self.assertEqual(self.service.query('alice', self.job_id)['status'], 'review')
        self.assertEqual(self.provider.submit_count, 1)

    def test_download_retries_bounded_and_manual_retry(self):
        provider = FailingDownload()
        service = QwenImageService(self.store, provider, self.resolve, clock=self.clock)
        service.submit('alice', self.payload)
        for _ in range(5):
            result = service.query('alice', self.job_id)
            self.clock.tick()
        self.assertEqual(provider.download_count, 3)
        self.assertEqual(result['status'], 'review')
        service.provider = self.provider
        result = service.query('alice', self.job_id, retry_download=True)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(provider.submit_count, 1)
        self.assertEqual(self.provider.submit_count, 0)

    def test_result_receipt_recovers_after_final_commit_failure(self):
        self.submit()
        original = self.store.save

        def save(directory, task, *, initial=False):
            if task['status'] == 'completed':
                raise OSError('after receipt')
            original(directory, task, initial=initial)

        with patch.object(self.store, 'save', side_effect=save):
            with self.assertRaises(OSError):
                self.service.query('alice', self.job_id)
        image = (self.directory() / 'result.png').read_bytes()
        result = self.service.query('alice', self.job_id)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual((self.directory() / 'result.png').read_bytes(), image)
        self.assertEqual(self.provider.download_count, 1)

    def test_orphan_image_retained_for_review(self):
        self.submit()
        picture = self.directory() / 'result.png'
        picture.write_bytes(b'orphan-synthetic-image')
        result = self.service.query('alice', self.job_id)
        self.assertEqual(result['status'], 'review')
        self.assertEqual(picture.read_bytes(), b'orphan-synthetic-image')
        self.assertEqual(self.provider.download_count, 0)

    def test_completed_result_digest_rechecked(self):
        self.complete()
        (self.directory() / 'result.png').write_bytes(b'corruption')
        with self.assertRaises(StoreError):
            self.service.image('alice', self.job_id)

    def test_no_result_before_completed(self):
        self.submit()
        with self.assertRaises(WorkflowError) as error:
            self.service.image('alice', self.job_id)
        self.assertEqual(error.exception.status, 409)

    def test_foreign_directory_rejected(self):
        root = self.root / 'foreign'
        root.mkdir()
        (root / 'unknown.txt').write_text('do not touch', encoding='utf-8')
        with self.assertRaises(StoreError):
            JobStore(root)
        self.assertEqual((root / 'unknown.txt').read_text(encoding='utf-8'), 'do not touch')

    def test_deleted_or_foreign_asset_rejected(self):
        for asset in [
            AssetReference('bob', self.asset_id, self.assets, self.source),
            AssetReference('alice', self.asset_id, self.assets, self.source, deleted=True),
            AssetReference('alice', self.asset_id, self.assets, self.source, role='generated'),
        ]:
            with self.subTest(asset=asset):
                service = QwenImageService(self.store, self.provider, lambda *_: asset)
                with self.assertRaises(WorkflowError):
                    service.submit('alice', self.payload)
        self.assertEqual(self.provider.submit_count, 0)

    def test_asset_path_escape_rejected(self):
        asset = AssetReference('alice', self.asset_id, self.root / 'wrong-root', self.source)
        service = QwenImageService(self.store, self.provider, lambda *_: asset)
        with self.assertRaises(WorkflowError):
            service.submit('alice', self.payload)
        self.assertEqual(self.provider.submit_count, 0)

    def test_unknown_provider_rejected(self):
        provider = MockProvider()
        provider.name = 'dashscope'
        with self.assertRaises(ValueError):
            QwenImageService(self.store, provider, self.resolve)

    def test_poll_interval_and_deadline(self):
        provider = QueueProvider()
        service = QwenImageService(self.store, provider, self.resolve, clock=self.clock)
        service.submit('alice', self.payload)
        with patch.object(provider, 'poll', wraps=provider.poll) as poll:
            service.query('alice', self.job_id)
            service.query('alice', self.job_id)
            self.assertEqual(poll.call_count, 1)
        self.clock.tick(601)
        result = service.query('alice', self.job_id)
        self.assertEqual(result['status'], 'review')
        self.assertEqual(result['error']['code'], 'TASK_TIMEOUT')

    def test_metadata_no_image_or_temporary_url(self):
        self.complete()
        raw = (self.directory() / 'task.json').read_text(encoding='utf-8')
        for forbidden in ['base64', 'Authorization', 'api_key', 'mock://', 'image_bytes']:
            self.assertNotIn(forbidden, raw)
        self.assertEqual(json.loads(raw)['payload'], self.payload)
        self.assertFalse(list(self.root.rglob('*.db')))

    def test_no_real_application_imports(self):
        forbidden = ['app.main', 'app.config', 'app.models.db',
                     'app.services.auth_service', 'app.repositories.qwen_repo',
                     'app.services.qwen_provider']
        probe = ('import runpy,sys; runpy.run_path(sys.argv[1], run_name="qwen_import_probe"); '
                 'sys.exit(1 if any(name in sys.modules for name in sys.argv[2:]) else 0)')
        result = subprocess.run([sys.executable, '-c', probe, __file__, *forbidden],
                                cwd=PROJECT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    try:
        unittest.main(verbosity=2)
    finally:
        print('Temporary workspaces cleaned:', len(OfflineWorkflowTests.cleaned_roots))
        for root in OfflineWorkflowTests.cleaned_roots:
            print('CLEANED:', root)
