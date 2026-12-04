'''Qwen-only process environment configuration; never opens .env files.'''
from dataclasses import dataclass
import os
import re
from urllib.parse import urlsplit


class QwenConfigurationError(ValueError):
    pass


def normalize_base_url(value):
    try:
        url = urlsplit(value)
        host = url.hostname or ''
        allowed = (host in {'dashscope.aliyuncs.com', 'dashscope-intl.aliyuncs.com',
                            'dashscope-us.aliyuncs.com'} or re.fullmatch(
            r'ws-[a-z0-9]+\.[a-z0-9-]+\.maas\.aliyuncs\.com', host))
        if (url.scheme != 'https' or not allowed or url.username or url.password
                or url.port is not None or url.query or url.fragment
                or url.path not in {'', '/', '/api/v1', '/api/v1/'}):
            raise ValueError()
    except (TypeError, ValueError):
        raise QwenConfigurationError('INVALID_QWEN_BASE_URL') from None
    return 'https://' + host + '/api/v1'


@dataclass(frozen=True)
class QwenSettings:
    enabled: bool = False
    base_url: str = ''
    model: str = 'qwen-image-3.0'

    @classmethod
    def from_environment(cls, environment=None):
        env = os.environ if environment is None else environment
        enabled = env.get('MHP_QWEN_ENABLED', '0').strip().lower()
        if enabled not in {'0', '1', 'false', 'true'}:
            raise QwenConfigurationError('INVALID_QWEN_ENABLED')
        model = env.get('MHP_QWEN_MODEL', 'qwen-image-3.0')
        if model != 'qwen-image-3.0':
            raise QwenConfigurationError('UNSUPPORTED_QWEN_MODEL')
        real = enabled in {'1', 'true'}
        base = normalize_base_url(env.get('MHP_QWEN_BASE_URL', '')) if real else ''
        return cls(real, base, model)
