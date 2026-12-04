'''Lazy application adapter. No DB, .env, filesystem or network on import.'''
from pathlib import Path
from threading import Lock

from app.services.qwen_image_config import QwenConfigurationError, QwenSettings
from app.services.qwen_image_job_store import JobStore, safe_path
from app.services.qwen_image_provider import MockProvider
from app.services.qwen_image_service import AssetReference, QwenImageService

_RUNTIME_LOCK = Lock()


def resolve_product_asset(owner, asset_id, *, lookup=None, upload_root=None):
    if lookup is None:
        from app.repositories.ownership import owned_record
        lookup = owned_record
    if upload_root is None:
        from app.services.storage_service import UPLOAD_DIR
        upload_root = UPLOAD_DIR
    record = lookup('asset', asset_id, owner)
    if (not record or record.get('user_id') != owner or record.get('asset_id') != asset_id
            or record.get('deleted_at') is not None or record.get('role') != 'product'):
        return None
    filename = record.get('filename')
    if not isinstance(filename, str) or not filename or Path(filename).is_absolute():
        return None
    root = safe_path(Path(upload_root).absolute())
    path = safe_path(root / filename)
    if path == root or not path.is_relative_to(root):
        return None
    return AssetReference(owner, asset_id, root, path, role='original')


def build_service(root, *, environment=None, resolver=resolve_product_asset, transport=None):
    settings = QwenSettings.from_environment(environment)
    if settings.enabled:
        from app.services.qwen_dashscope_provider import DashScopeProvider
        provider = DashScopeProvider(settings.base_url, model=settings.model,
                                    environment=environment, transport=transport)
    else:
        provider = MockProvider()
    return QwenImageService(JobStore(root), provider, resolver)


def install_qwen_routes(application, require_user, *, root=None):
    from fastapi import Request, HTTPException
    from app.api.qwen_images import create_router
    path = root if root is not None else Path(__file__).resolve().parents[2] / 'data' / 'qwen_images'
    state_key = '_mhp_qwen_image_service'

    def service(request: Request):
        # Auth runs before lazy initialization. Never cache users or asset ownership.
        with _RUNTIME_LOCK:
            current = getattr(request.app.state, state_key, None)
            if current is None:
                try:
                    current = build_service(path)
                except QwenConfigurationError as exc:
                    raise HTTPException(503, detail={'code': str(exc)}) from None
                setattr(request.app.state, state_key, current)
        return current

    application.include_router(create_router(None, require_user, service_dependency=service))
