'''Provider contract and deterministic offline implementation.'''
from dataclasses import dataclass
from io import BytesIO
from typing import Protocol
import hashlib
from PIL import Image, ImageDraw


@dataclass(frozen=True)
class ImageRequest:
    job_id: str
    asset_id: str
    prompt: str
    image_bytes: bytes
    model: str = 'qwen-image-3.0'
    n: int = 1
    size: str = '1024*1024'


@dataclass(frozen=True)
class Submission:
    task_id: str
    request_id: str | None


@dataclass(frozen=True)
class ProviderStatus:
    state: str
    result_reference: str | None = None
    request_id: str | None = None
    error_code: str | None = None


class ProviderFailure(Exception):
    '''Only definite rejection permits failure; uncertain submission needs review.'''

    def __init__(self, *, definite: bool = False, code='PROVIDER_ERROR', request_id=None):
        super().__init__('Provider operation failed')
        self.definite = definite
        self.code = code
        self.request_id = request_id


class ImageProvider(Protocol):
    name: str

    def submit(self, request: ImageRequest) -> Submission: ...
    def poll(self, task_id: str) -> ProviderStatus: ...
    def download(self, reference: str, request: ImageRequest) -> bytes: ...


class MockProvider:
    '''Deterministic synthetic output, explicitly marked MOCK. Never calls Qwen.'''
    name = 'mock'

    def __init__(self):
        self.submit_count = 0
        self.download_count = 0

    def submit(self, request: ImageRequest) -> Submission:
        self.submit_count += 1
        token = hashlib.sha256(request.job_id.encode('ascii')).hexdigest()
        return Submission('mock-' + token, 'mock-request-' + token)

    def poll(self, task_id: str) -> ProviderStatus:
        if not task_id.startswith('mock-'):
            raise ProviderFailure(definite=True)
        return ProviderStatus('succeeded', 'mock://' + task_id)

    def download(self, reference: str, request: ImageRequest) -> bytes:
        if not reference.startswith('mock://mock-'):
            raise ProviderFailure(definite=True)
        self.download_count += 1
        with Image.open(BytesIO(request.image_bytes)) as source:
            source.load()
            product = source.convert('RGB')
            product.thumbnail((800, 800))
        canvas = Image.new('RGB', (1024, 1024), '#eeeeee')
        canvas.paste(product, ((1024-product.width)//2, (1024-product.height)//2))
        ImageDraw.Draw(canvas).text((24, 24), 'MOCK / OFFLINE - NOT AI GENERATED', fill='black')
        output = BytesIO()
        canvas.save(output, format='PNG')
        return output.getvalue()
