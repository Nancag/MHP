'''DashScope async image-generation protocol. No requests occur on import/init.

Transport is injectable for offline tests. No POST retries, no redirects, no
proxy environment inheritance, and no Authorization on image downloads.
'''
import base64
from dataclasses import dataclass
from io import BytesIO
import http.client
import json
import os
import re
import ssl
import time
from urllib.parse import urlsplit
import uuid

from PIL import Image
from app.services.qwen_image_config import QwenConfigurationError, normalize_base_url
from app.services.qwen_image_provider import ProviderFailure, ProviderStatus, Submission

SUBMIT_PATH = '/services/aigc/image-generation/generation'
MAX_JSON = 1024 * 1024
MAX_IMAGE = 20 * 1024 * 1024


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes


class HttpsTransport:
    def request(self, method, url, *, headers, body=None, timeout=20, limit=MAX_JSON):
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port:
            raise ProviderFailure(code='UNSAFE_REMOTE_URL')
        # Hostnames have already been allowlisted by the provider.
        connection = http.client.HTTPSConnection(
            parsed.hostname, timeout=timeout, context=ssl.create_default_context())
        try:
            path = parsed.path or '/'
            if parsed.query:
                path += '?' + parsed.query
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            chunks, count = [], 0
            deadline = time.monotonic() + timeout
            while True:
                if time.monotonic() > deadline:
                    raise TimeoutError()
                part = response.read(min(65536, limit + 1 - count))
                if not part:
                    break
                chunks.append(part)
                count += len(part)
                if count > limit:
                    raise ProviderFailure(code='RESPONSE_TOO_LARGE')
            return HttpResponse(response.status, b''.join(chunks))
        finally:
            connection.close()


def safe_id(value):
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def result_url(value):
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != 'https' or parsed.username or parsed.password
                or parsed.port is not None or parsed.fragment or not re.fullmatch(
                    r'dashscope-result-[a-z0-9-]+\.oss-[a-z0-9-]+\.aliyuncs\.com',
                    parsed.hostname or '') or not parsed.path.endswith('.png')):
            raise ValueError()
    except (ValueError, TypeError):
        raise ProviderFailure(code='UNSAFE_RESULT_URL') from None
    return value


class DashScopeProvider:
    name = 'dashscope'
    needs_reference_for_download = False

    def __init__(self, base_url, *, model='qwen-image-3.0', transport=None, environment=None):
        if model != 'qwen-image-3.0':
            raise QwenConfigurationError('UNSUPPORTED_QWEN_MODEL')
        self.base_url = normalize_base_url(base_url)
        self.model = model
        self.transport = transport if transport is not None else HttpsTransport()
        env = os.environ if environment is None else environment
        key = env.get('DASHSCOPE_API_KEY', '')
        if not isinstance(key, str) or not key.strip():
            raise QwenConfigurationError('MISSING_DASHSCOPE_API_KEY')
        if any(ord(char) < 33 or ord(char) > 126 for char in key):
            raise QwenConfigurationError('INVALID_DASHSCOPE_API_KEY')
        self._key = key

    @property
    def persistence_context(self):
        return self.base_url

    def _json_request(self, method, path, payload=None):
        headers = {'Authorization': 'Bearer ' + self._key, 'Accept': 'application/json'}
        body = None
        if payload is not None:
            headers.update({'Content-Type': 'application/json', 'X-DashScope-Async': 'enable'})
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8')
        try:
            response = self.transport.request(
                method, self.base_url + path, headers=headers, body=body,
                timeout=20, limit=MAX_JSON)
        except ProviderFailure:
            raise
        except TimeoutError:
            raise ProviderFailure(code='API_TIMEOUT') from None
        except Exception:
            raise ProviderFailure(code='API_NETWORK_ERROR') from None
        try:
            data = json.loads(response.body.decode('utf-8'))
            if not isinstance(data, dict):
                raise ValueError()
        except (UnicodeError, ValueError):
            data = {}
        request_id = safe_id(data.get('request_id'))
        if not 200 <= response.status < 300 or data.get('code'):
            code = {
                400: 'API_BAD_REQUEST', 401: 'API_AUTH_FAILED', 403: 'API_FORBIDDEN',
                404: 'API_NOT_FOUND', 429: 'API_RATE_LIMITED',
            }.get(response.status, 'API_SERVER_ERROR' if response.status >= 500 else 'API_REJECTED')
            # Never trust raw error messages or include auth/payload/URL in errors.
            definite = response.status in {400, 401, 403, 404, 422, 429}
            raise ProviderFailure(definite=definite, code=code, request_id=request_id)
        if not data or not isinstance(data.get('output'), dict):
            raise ProviderFailure(code='API_INVALID_RESPONSE', request_id=request_id)
        return data, request_id

    def submit(self, request):
        if (request.model != self.model or request.n != 1 or request.size != '1024*1024'
                or not isinstance(request.prompt, str) or not request.prompt.strip()):
            raise ProviderFailure(definite=True, code='INVALID_GENERATION_PARAMETERS')
        try:
            if not request.image_bytes or len(request.image_bytes) > 10 * 1024 * 1024:
                raise ValueError()
            with Image.open(BytesIO(request.image_bytes)) as image:
                if (image.format not in {'JPEG', 'PNG'} or max(image.size) > 8000
                        or max(image.size) / min(image.size) > 10):
                    raise ValueError()
                mime = 'image/jpeg' if image.format == 'JPEG' else 'image/png'
                image.verify()
            with Image.open(BytesIO(request.image_bytes)) as image:
                image.load()
        except (OSError, ValueError, SyntaxError):
            raise ProviderFailure(definite=True, code='INVALID_REFERENCE_IMAGE') from None
        encoded = base64.b64encode(request.image_bytes).decode('ascii')
        payload = {
            'model': self.model,
            'input': {'messages': [{'role': 'user', 'content': [
                {'image': 'data:' + mime + ';base64,' + encoded}, {'text': request.prompt},
            ]}]},
            'parameters': {'n': 1, 'size': '1024*1024', 'prompt_extend': True},
        }
        data, request_id = self._json_request('POST', SUBMIT_PATH, payload)
        output = data['output']
        task_id = safe_id(output.get('task_id'))
        if not task_id:
            raise ProviderFailure(code='SUBMISSION_UNKNOWN', request_id=request_id)
        # A returned task ID is retained even if the initial state is unexpected.
        return Submission(task_id, request_id)

    def poll(self, task_id):
        checked = safe_id(task_id)
        if checked is None or checked != task_id:
            raise ProviderFailure(code='INVALID_UPSTREAM_TASK_ID')
        data, request_id = self._json_request('GET', '/tasks/' + checked)
        output = data['output']
        if output.get('task_id') != checked:
            raise ProviderFailure(code='UPSTREAM_TASK_MISMATCH', request_id=request_id)
        state = output.get('task_status')
        mapped = {'PENDING': 'queued', 'RUNNING': 'generating', 'SUCCEEDED': 'succeeded',
                  'FAILED': 'failed', 'CANCELED': 'failed', 'UNKNOWN': 'unknown'}.get(state, 'unknown')
        reference = None
        if mapped == 'succeeded':
            try:
                choices = output['choices']
                if len(choices) != 1:
                    raise ValueError()
                message = choices[0]['message']
                images = [item['image'] for item in message['content'] if 'image' in item]
                if message['role'] != 'assistant' or len(images) != 1:
                    raise ValueError()
                reference = result_url(images[0])
            except (KeyError, TypeError, ValueError):
                raise ProviderFailure(code='INVALID_RESULT_RESPONSE', request_id=request_id) from None
        return ProviderStatus(mapped, reference, request_id,
                              'UPSTREAM_CANCELED' if state == 'CANCELED' else 'UPSTREAM_FAILED')

    def download(self, reference, request):
        url = result_url(reference)
        try:
            response = self.transport.request(
                'GET', url, headers={'Accept': 'image/png'}, timeout=30, limit=MAX_IMAGE)
            if response.status != 200:
                raise ProviderFailure(code='IMAGE_HTTP_ERROR')
            from app.services.qwen_image_service import validate_png
            validate_png(response.body)
            return response.body
        except ProviderFailure:
            raise
        except TimeoutError:
            raise ProviderFailure(code='IMAGE_TIMEOUT') from None
        except Exception:
            raise ProviderFailure(code='IMAGE_DOWNLOAD_ERROR') from None
