'''Explicitly configured, independent JSON persistence. No SQLite or app config.'''
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import os
import re
import stat
import threading
import time
import uuid

_LIMIT = 2 * 1024 * 1024
_MUTEXES = {}
_MUTEX_GUARD = threading.Lock()


class StoreError(Exception):
    pass


class StoreBusy(StoreError):
    pass


def safe_path(path: Path) -> Path:
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise StoreError('Absolute non-traversing path required')
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise StoreError('Reparse point rejected')
        if not stat.S_ISDIR(info.st_mode) and info.st_nlink != 1:
            raise StoreError('Hard-linked file rejected')
    # Windows non-strict realpath can produce a transient fallback while a
    # cooperating process creates missing parents. Resolve strictly instead:
    # existing target first, otherwise the nearest existing ancestor.
    for candidate in (path, *path.parents):
        try:
            resolved = candidate.resolve(strict=True)
        except FileNotFoundError:
            continue
        if resolved != candidate:
            raise StoreError('Path identity mismatch')
        break
    else:
        raise StoreError('No existing path anchor')
    return path


def _unique_pairs(items):
    out = {}
    for key, value in items:
        if key in out:
            raise StoreError('Duplicate JSON key')
        out[key] = value
    return out


def read_json(path):
    safe_path(path)
    with path.open('rb') as stream:
        raw = stream.read(_LIMIT + 1)
    if len(raw) > _LIMIT:
        raise StoreError('Oversized metadata')
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_pairs)
    except (ValueError, UnicodeError) as exc:
        raise StoreError('Invalid metadata') from exc


def _encode(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')


def exclusive_bytes(path, value):
    safe_path(path)
    with path.open('xb') as stream:
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())


class JobStore:
    '''Use only a dedicated empty directory or a directory owned by this format.

    Locks coordinate cooperating processes. They are not a security boundary
    against malicious same-user processes. Never deletes result images.
    '''
    def __init__(self, root):
        self.root = safe_path(Path(root))
        try:
            self.root.mkdir()
        except FileExistsError:
            if not self.root.is_dir():
                raise StoreError('Root is not a directory')
        marker = self.root / 'namespace.json'
        if not marker.exists():
            if any(self.root.iterdir()):
                raise StoreError('Refusing to claim a nonempty root')
            exclusive_bytes(marker, _encode({'format': 'mhp-offline-images-v1'}))
        if read_json(marker) != {'format': 'mhp-offline-images-v1'}:
            raise StoreError('Wrong namespace')

    def directory(self, owner, job_id, create=False):
        if not isinstance(owner, str) or not owner or len(owner) > 200:
            raise StoreError('Invalid owner')
        if not isinstance(job_id, str) or re.fullmatch('[0-9a-f]{32}', job_id) is None:
            raise StoreError('Invalid job id')
        actor = hashlib.sha256(owner.encode('utf-8')).hexdigest()
        directory = safe_path(self.root / actor / job_id)
        if create:
            for p in (directory.parent, directory):
                try:
                    p.mkdir()
                except FileExistsError:
                    if not p.is_dir():
                        raise StoreError('Not a directory')
                safe_path(p)
        return directory

    @contextmanager
    def lock(self, directory):
        safe_path(directory)
        if not directory.is_dir():
            raise FileNotFoundError(directory)
        key = str(directory)
        with _MUTEX_GUARD:
            mutex = _MUTEXES.setdefault(key, threading.Lock())
        if not mutex.acquire(timeout=2):
            raise StoreBusy('Local lock timeout')
        stream = None
        locked = False
        try:
            lock_path = directory / 'task.lock'
            try:
                exclusive_bytes(lock_path, b'0')
            except FileExistsError:
                pass
            safe_path(lock_path)
            stream = lock_path.open('r+b')
            deadline = time.monotonic() + 2
            while True:
                try:
                    stream.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise StoreBusy('Process lock timeout') from exc
                    time.sleep(0.02)
            yield
        finally:
            if stream is not None:
                try:
                    if locked:
                        stream.seek(0)
                        if os.name == 'nt':
                            import msvcrt
                            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
                finally:
                    stream.close()
            mutex.release()

    def read(self, directory):
        return read_json(directory / 'task.json')

    def save(self, directory, task, *, initial=False):
        path = directory / 'task.json'
        if initial:
            exclusive_bytes(path, _encode(task))
            return
        # Replace only this namespace task manifest, never a user/source image.
        safe_path(path)
        old = read_json(path)
        if (old.get('owner'), old.get('job_id')) != (task['owner'], task['job_id']):
            raise StoreError('Task identity mismatch')
        temp = directory / ('manifest-' + uuid.uuid4().hex + '.tmp')
        exclusive_bytes(temp, _encode(task))
        safe_path(directory)
        os.replace(temp, path)

    def publish(self, directory, task, image):
        picture = directory / 'result.png'
        receipt = directory / 'result.json'
        if picture.exists() or receipt.exists():
            raise StoreError('Result already exists; recovery required')
        exclusive_bytes(picture, image)
        exclusive_bytes(receipt, _encode({
            'job_id': task['job_id'], 'owner': task['owner'],
            'upstream_task_id': task['upstream_task_id'],
            'sha256': hashlib.sha256(image).hexdigest(), 'bytes': len(image),
            'filename': 'result.png', 'width': 1024, 'height': 1024,
        }))

    def result_bytes(self, directory, task):
        receipt = read_json(directory / 'result.json')
        if (receipt.get('job_id'), receipt.get('owner'),
            receipt.get('upstream_task_id'), receipt.get('filename')) != (
                task['job_id'], task['owner'], task['upstream_task_id'], 'result.png'):
            raise StoreError('Result identity mismatch')
        picture = safe_path(directory / 'result.png')
        with picture.open('rb') as stream:
            image = stream.read(20 * 1024 * 1024 + 1)
        if (len(image) > 20 * 1024 * 1024 or len(image) != receipt.get('bytes')
                or hashlib.sha256(image).hexdigest() != receipt.get('sha256')):
            raise StoreError('Result digest mismatch')
        return image
