'''Image orchestration. Imports no MHP config, database or finance.'''
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import hashlib
import json
import logging
import re
import time
import uuid

from PIL import Image
from app.services.qwen_image_job_store import JobStore, StoreError, safe_path
from app.services.qwen_image_provider import ImageRequest, ImageProvider, ProviderFailure

LOG = logging.getLogger(__name__)
MODEL = 'qwen-image-3.0'


class WorkflowError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class AssetReference:
    owner: str
    asset_id: str
    root: Path
    path: Path
    deleted: bool = False
    role: str = 'original'


def validate_png(data):
    if not isinstance(data, bytes) or len(data) > 20 * 1024 * 1024:
        raise StoreError('Invalid result size')
    with Image.open(BytesIO(data)) as image:
        if image.format != 'PNG' or image.size != (1024, 1024):
            raise StoreError('Invalid result image')
        image.verify()
    with Image.open(BytesIO(data)) as image:
        image.load()


class QwenImageService:
    '''Persist intent before one submission; queries poll/download known tasks.

    No submission retry, no finance, and no background Worker. A persisted
    result receipt is checked before any timeout or new download.
    '''
    def __init__(self, store: JobStore, provider: ImageProvider, asset_resolver,
                 *, clock=time.time):
        if provider.name != 'mock':
            from app.services.qwen_dashscope_provider import DashScopeProvider
            if not isinstance(provider, DashScopeProvider):
                raise ValueError('Unsupported image provider')
        self.store = store
        self.provider = provider
        self.resolve_asset = asset_resolver
        self.clock = clock

    def _stamp(self):
        return datetime.fromtimestamp(self.clock(), timezone.utc).isoformat()

    def _payload(self, payload):
        if not isinstance(payload, dict) or set(payload) != {'request_id', 'asset_id', 'prompt'}:
            raise WorkflowError(422, 'INVALID_FIELDS')
        if not all(isinstance(v, str) for v in payload.values()):
            raise WorkflowError(422, 'INVALID_TYPES')
        try:
            parsed = uuid.UUID(payload['request_id'])
        except ValueError as exc:
            raise WorkflowError(422, 'INVALID_REQUEST_ID') from exc
        if str(parsed) != payload['request_id']:
            raise WorkflowError(422, 'INVALID_REQUEST_ID')
        if re.fullmatch('[0-9a-f]{32}', payload['asset_id']) is None:
            raise WorkflowError(422, 'INVALID_ASSET_ID')
        if not payload['prompt'].strip() or len(payload['prompt']) > 2000:
            raise WorkflowError(422, 'INVALID_PROMPT')
        canonical = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
        return parsed.hex, hashlib.sha256(canonical.encode('utf-8')).hexdigest()

    def _request(self, owner, task):
        asset_id = task['payload']['asset_id']
        asset = self.resolve_asset(owner, asset_id)
        if (not isinstance(asset, AssetReference) or asset.owner != owner
                or asset.asset_id != asset_id or asset.deleted or asset.role != 'original'):
            raise WorkflowError(404, 'ASSET_NOT_FOUND')
        try:
            root = safe_path(Path(asset.root))
            path = safe_path(Path(asset.path))
            if path == root or not path.is_relative_to(root):
                raise StoreError('Asset outside approved root')
            with path.open('rb') as stream:
                data = stream.read(10 * 1024 * 1024 + 1)
            if len(data) > 10 * 1024 * 1024:
                raise StoreError('Oversized asset')
            with Image.open(BytesIO(data)) as image:
                if image.width * image.height > 20_000_000:
                    raise StoreError('Oversized dimensions')
                image.verify()
        except (OSError, ValueError, StoreError) as exc:
            raise WorkflowError(422, 'INVALID_ASSET') from exc
        return ImageRequest(task['job_id'], asset_id, task['payload']['prompt'], data)

    def _save(self, directory, task):
        task['updated_at'] = self._stamp()
        self.store.save(directory, task)
        LOG.info('qwen_image job=%s provider=%s status=%s',
                 task['job_id'], task['provider'], task['status'])

    def _error(self, task, code, *, status='review', stage=None):
        task['status'] = status
        if stage:
            task['stage'] = stage
        task['error'] = {'code': code, 'stage': task['stage']}

    def _load(self, directory, owner, job_id):
        try:
            task = self.store.read(directory)
        except FileNotFoundError as exc:
            raise WorkflowError(404, 'TASK_NOT_FOUND') from exc
        if (task.get('format') != 1 or task.get('owner') != owner
                or task.get('job_id') != job_id or task.get('provider') not in {'mock', 'dashscope'}):
            raise StoreError('Task identity/schema mismatch')
        parsed_id, digest = self._payload(task['payload'])
        if parsed_id != job_id or digest != task['request_digest']:
            raise StoreError('Task request mismatch')
        if task['status'] not in {
            'submitting', 'queued', 'generating', 'saving', 'completed', 'failed', 'review'
        }:
            raise StoreError('Unknown task status')
        return task

    def _public(self, task):
        done = task['status'] == 'completed'
        prefix = '/api/qwen/images/' + task['job_id']
        return {
            'job_id': task['job_id'], 'request_id': task['payload']['request_id'],
            'provider': task['provider'], 'model': task['model'], 'requested_images': 1,
            'status': task['status'], 'stage': task['stage'],
            'created_at': task['created_at'], 'updated_at': task['updated_at'],
            'upstream_task_id': task['upstream_task_id'],
            'upstream_request_id': task['upstream_request_id'],
            'result': ({'preview_url': prefix + '/preview',
                        'download_url': prefix + '/download',
                        'width': 1024, 'height': 1024} if done else None),
            'error': task['error'],
            'poll_after_ms': (3000 if task['status'] in {'queued', 'generating', 'saving'} else None),
            'actions': {'can_resubmit': False, 'can_retry_download': (
                task['stage'] in {'download', 'persistence'} and not done
                and task['upstream_task_id'] is not None)},
        }

    def submit(self, owner, payload):
        job_id, digest = self._payload(payload)
        directory = self.store.directory(owner, job_id, create=True)
        with self.store.lock(directory):
            if (directory / 'task.json').exists():
                task = self._load(directory, owner, job_id)
                if task['request_digest'] != digest:
                    raise WorkflowError(409, 'IDEMPOTENCY_CONFLICT')
                return self._public(task), False
            task = {
                'format': 1, 'provider': self.provider.name, 'job_id': job_id, 'owner': owner,
                'provider_context': getattr(self.provider, 'persistence_context', None),
                'poll_failures': 0,
                'payload': dict(payload), 'request_digest': digest,
                'model': MODEL, 'n': 1, 'size': '1024*1024',
                'status': 'submitting', 'stage': 'submission',
                'created_at': self._stamp(), 'updated_at': self._stamp(),
                'deadline': self.clock() + 600, 'next_poll': 0,
                'upstream_task_id': None, 'upstream_request_id': None,
                'download_attempts': 0, 'error': None,
            }
            request = self._request(owner, task)
            self.store.save(directory, task, initial=True)
            try:
                submitted = self.provider.submit(request)
                if (not isinstance(submitted.task_id, str) or not submitted.task_id
                        or (submitted.request_id is not None and not isinstance(submitted.request_id, str))):
                    raise ProviderFailure()
                task['upstream_task_id'] = submitted.task_id
                task['upstream_request_id'] = submitted.request_id
                task['status'], task['stage'] = 'queued', 'upstream'
            except ProviderFailure as exc:
                task['upstream_request_id'] = exc.request_id
                self._error(task, exc.code if exc.code != 'PROVIDER_ERROR' else (
                    'SUBMISSION_REJECTED' if exc.definite else 'SUBMISSION_UNKNOWN'),
                    status='failed' if exc.definite else 'review')
            except Exception:
                self._error(task, 'SUBMISSION_UNKNOWN')
            # If this write fails, the saved submitting intent prevents a resubmit.
            self._save(directory, task)
            return self._public(task), True

    def _recover_result(self, directory, task):
        if not ((directory / 'result.png').exists() or (directory / 'result.json').exists()):
            return False
        try:
            data = self.store.result_bytes(directory, task)
            validate_png(data)
        except (OSError, ValueError, StoreError):
            self._error(task, 'RESULT_REQUIRES_REVIEW', stage='persistence')
        else:
            task['status'], task['stage'], task['error'] = 'completed', 'done', None
        self._save(directory, task)
        return True

    def query(self, owner, job_id, *, retry_download=False):
        directory = self.store.directory(owner, job_id)
        if not directory.is_dir():
            raise WorkflowError(404, 'TASK_NOT_FOUND')
        with self.store.lock(directory):
            task = self._load(directory, owner, job_id)
            if task['status'] == 'completed':
                # A damaged completed result is not silently served or overwritten.
                validate_png(self.store.result_bytes(directory, task))
                return self._public(task)
            if self._recover_result(directory, task):
                return self._public(task)
            if task['status'] == 'failed':
                return self._public(task)
            if not task['upstream_task_id']:
                self._error(task, 'SUBMISSION_UNKNOWN')
                self._save(directory, task)
                return self._public(task)
            if (task['provider'] != self.provider.name or task.get('provider_context') !=
                    getattr(self.provider, 'persistence_context', None)):
                raise WorkflowError(409, 'PROVIDER_CONTEXT_MISMATCH')
            if retry_download:
                if task['stage'] not in {'download', 'persistence'}:
                    raise WorkflowError(409, 'RETRY_NOT_AVAILABLE')
                task['download_attempts'] = 0
                task['deadline'] = self.clock() + 600
                task['next_poll'] = 0
                task['status'] = 'saving'
                self._save(directory, task)
            elif task['status'] == 'review':
                return self._public(task)
            if self.clock() > task['deadline']:
                self._error(task, 'TASK_TIMEOUT')
                self._save(directory, task)
                return self._public(task)
            if self.clock() < task['next_poll']:
                return self._public(task)
            task['next_poll'] = self.clock() + 3
            self._save(directory, task)
            try:
                status = self.provider.poll(task['upstream_task_id'])
                task['poll_failures'] = 0
                if status.request_id:
                    task['last_upstream_request_id'] = status.request_id
                if status.state in {'queued', 'generating'}:
                    task['status'], task['stage'] = status.state, 'upstream'
                elif status.state == 'failed':
                    self._error(task, status.error_code or 'UPSTREAM_FAILED', status='failed', stage='upstream')
                elif status.state == 'succeeded' and status.result_reference:
                    task['status'], task['stage'] = 'saving', 'download'
                    if task['download_attempts'] >= 3:
                        self._error(task, 'DOWNLOAD_RETRY_LIMIT')
                    else:
                        task['download_attempts'] += 1
                        self._save(directory, task)
                        request = (self._request(owner, task) if getattr(
                            self.provider, 'needs_reference_for_download', True) else ImageRequest(
                                task['job_id'], task['payload']['asset_id'], task['payload']['prompt'], b''))
                        data = self.provider.download(status.result_reference, request)
                        validate_png(data)
                        self.store.publish(directory, task, data)
                        task['status'], task['stage'], task['error'] = 'completed', 'done', None
                else:
                    self._error(task, 'UPSTREAM_STATE_UNKNOWN', stage='upstream')
            except ProviderFailure as exc:
                if exc.request_id:
                    task['last_upstream_request_id'] = exc.request_id
                if task['stage'] == 'download':
                    self._error(task, exc.code, status=(
                        'review' if task['download_attempts'] >= 3 else 'saving'))
                else:
                    task['poll_failures'] = task.get('poll_failures', 0) + 1
                    self._error(task, exc.code, status=(
                        'review' if exc.definite or task['poll_failures'] >= 5 else task['status']),
                        stage='upstream')
                    task['next_poll'] = self.clock() + min(30, 3 * 2 ** min(task['poll_failures'], 4))
            except Exception:
                if task['stage'] == 'download':
                    self._error(task, 'DOWNLOAD_FAILED',
                                status='review' if task['download_attempts'] >= 3 else 'saving')
                else:
                    self._error(task, 'UPSTREAM_QUERY_FAILED', stage='upstream')
            self._save(directory, task)
            return self._public(task)

    def image(self, owner, job_id):
        # Do not poll or download as a side effect of image retrieval.
        directory = self.store.directory(owner, job_id)
        if not directory.is_dir():
            raise WorkflowError(404, 'TASK_NOT_FOUND')
        with self.store.lock(directory):
            task = self._load(directory, owner, job_id)
            if task['status'] != 'completed':
                raise WorkflowError(409, 'RESULT_NOT_READY')
            data = self.store.result_bytes(directory, task)
            validate_png(data)
            return data
