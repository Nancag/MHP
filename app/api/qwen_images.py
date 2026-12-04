'''Router factory; authentication and the lazy service are injected.'''
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from app.services.qwen_image_job_store import StoreBusy, StoreError
from app.services.qwen_image_service import WorkflowError


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    asset_id: str
    prompt: str = Field(min_length=1, max_length=2000)


def create_router(service, user_dependency, *, service_dependency=None):
    router = APIRouter(prefix='/api/qwen/images', tags=['qwen-images'])

    def owner(user=Depends(user_dependency)):
        if not isinstance(user, dict) or not isinstance(user.get('user_id'), str) or not user['user_id']:
            raise HTTPException(401, detail={'code': 'UNAUTHENTICATED'})
        return user['user_id']

    def fixed_service():
        return service

    dependency = service_dependency if service_dependency is not None else fixed_service

    def active_service(user_id=Depends(owner), current=Depends(dependency)):
        return current

    def call(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except WorkflowError as exc:
            raise HTTPException(exc.status, detail={'code': exc.code}) from exc
        except StoreBusy as exc:
            raise HTTPException(503, detail={'code': 'STORE_BUSY'}) from exc
        except (StoreError, OSError, ValueError, KeyError, TypeError) as exc:
            raise HTTPException(503, detail={'code': 'PERSISTENCE_OR_RESULT_ERROR'}) from exc

    @router.post('')
    def submit(body: GenerateRequest, response: Response, user_id=Depends(owner),
               current=Depends(active_service)):
        result, created = call(current.submit, user_id, body.model_dump())
        response.status_code = 200 if result['status'] == 'completed' else 202
        response.headers['Cache-Control'] = 'no-store'
        return result

    @router.get('/{job_id}')
    def query(job_id: str, user_id=Depends(owner), current=Depends(active_service)):
        return call(current.query, user_id, job_id)

    @router.post('/{job_id}/retry-download')
    def retry(job_id: str, user_id=Depends(owner), current=Depends(active_service)):
        return call(current.query, user_id, job_id, retry_download=True)

    @router.get('/{job_id}/preview')
    def preview(job_id: str, user_id=Depends(owner), current=Depends(active_service)):
        return Response(content=call(current.image, user_id, job_id), media_type='image/png',
                        headers={'Cache-Control': 'private, no-store'})

    @router.get('/{job_id}/download')
    def download(job_id: str, user_id=Depends(owner), current=Depends(active_service)):
        data = call(current.image, user_id, job_id)
        return Response(content=data, media_type='image/png', headers={
            'Content-Disposition': 'attachment; filename=qwen-' + job_id + '.png',
            'Cache-Control': 'private, no-store',
        })

    return router
