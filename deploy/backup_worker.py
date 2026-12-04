"""Root-owned host worker. UI can request only fixed backup/restore operations."""
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import stat
import sqlite3
import subprocess
import tarfile
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path, PurePosixPath
from uuid import uuid4

SITE=Path('/opt/mhp')
STORE=Path('/opt/mhp-backups/automatic')
OPS=Path('/opt/mhp-operations')
COMPOSE=['docker','compose','--project-name','mhp','-f',str(SITE/'compose.json')]
INCLUDE=('app','frontend','deploy','extensions','compose.json','.env','.dockerignore','requirements-cloud.txt','requirements-cloud.lock','data')
AI_SECRET_ASSIGNMENT=re.compile(r'^\s*(?:export\s+)?(?:MHP_TEXT_API_KEY|MHP_IMAGE_API_KEY)\s*=')


def sanitized_env(content):
    """Keep other settings verbatim; omit all assignments of the two new AI keys.

    MHP's environment loader supports single-line values. No secret-bearing
    temporary file is created while building the backup.
    """
    text=content.decode('utf-8-sig')
    return ''.join(line for line in text.splitlines(keepends=True)
                   if not AI_SECRET_ASSIGNMENT.match(line)).encode('utf-8')

def run(args):
    return subprocess.run(args,cwd=SITE,check=True,capture_output=True,text=True).stdout.strip()

def write(path,value):
    path=checked_path(path)
    checked_path(path.parent,kind="directory")
    mode=0o600 if path.is_relative_to(Path(STORE)) else 0o644
    fd,temporary=tempfile.mkstemp(prefix=".mhp-metadata-",dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as stream:
            os.chmod(temporary,mode)
            json.dump(value,stream,ensure_ascii=False)
            stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        if os.path.exists(temporary):os.unlink(temporary)


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(4*1024**2),b''):h.update(chunk)
    return h.hexdigest()

def metadata(bid):
    if not re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}',bid):
        raise BackupError("invalid_backup_id")
    path=checked_path(STORE/(bid+".json"),STORE,"file")
    try:
        value=json.loads(path.read_text(encoding="utf-8"))
        if (value["backup_id"]!=bid or not HEX_SHA.fullmatch(value["sha256"])
                or not isinstance(value["bytes"],int) or value["bytes"]<0
                or value.get("format_version",1) not in (1,FORMAT_VERSION)
                or set(value["images"])!={"api","web"}
                or any(not re.fullmatch(r"sha256:[0-9a-f]{64}",image) for image in value["images"].values())):
            raise BackupError("invalid_backup_metadata")
        return value
    except (OSError,ValueError,KeyError,TypeError):
        raise BackupError("invalid_backup_metadata") from None


def index():
    values=[]
    for path in sorted(STORE.glob("*.json"),reverse=True):
        try:
            value=metadata(path.stem)
            values.append({key:value[key] for key in ("backup_id","created_at","bytes","sha256","kind")})
        except (OSError,ValueError,KeyError,BackupError):
            continue
    write(OPS/"index.json",values)


def ready():
    for _ in range(80):
        try:
            if run(['docker','inspect','--format','{{.State.Health.Status}}','mhp-api-1'])=='healthy':return
        except subprocess.CalledProcessError:pass
        time.sleep(3)
    raise RuntimeError('API did not become healthy')


# New archives have an internal manifest. Legacy archives remain read-only inputs.
FORMAT_VERSION = 2
MANIFEST = "backup-manifest.json"
DATA_EXCLUDED = {".cache", ".numba-cache", "models", "operations", "backups"}
DB_SIDECARS = {"mhp.db-wal", "mhp.db-shm", "mhp.db-journal"}
HEX_SHA = re.compile(r"[0-9a-f]{64}\Z")


class BackupError(RuntimeError):
    """Stable error codes only: never include config values or tool output."""


def checked_path(path, root=None, kind=None):
    path = Path(os.path.abspath(path))
    if path.is_symlink() or path.resolve() != path:
        raise BackupError("unsafe_path")
    if root is not None and not path.is_relative_to(Path(root)):
        raise BackupError("path_outside_root")
    if kind:
        try:
            mode = path.stat().st_mode
        except OSError:
            raise BackupError("missing_or_inaccessible_input") from None
        if not (stat.S_ISREG(mode) if kind == "file" else stat.S_ISDIR(mode)):
            raise BackupError("invalid_input_type")
    return path


def private_store():
    root = checked_path(STORE)
    if root.is_relative_to(checked_path(SITE)):
        raise BackupError("backup_store_inside_project")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    return root


def check_database(path):
    path = checked_path(path, kind="file")
    try:
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=10)) as db:
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise BackupError("database_integrity")
    except sqlite3.Error:
        raise BackupError("database_integrity") from None


def snapshot_database(source, destination, timeout=120):
    """SQLite Backup API, including committed WAL pages; never creates a source."""
    source = checked_path(source, kind="file")
    destination = checked_path(destination)
    checked_path(destination.parent, kind="directory")
    if destination.exists():
        raise BackupError("snapshot_destination_exists")
    deadline = time.monotonic()+timeout

    def progress(status, remaining, total):
        if time.monotonic() >= deadline:
            raise BackupError("database_backup_timeout")

    try:
        # A live source must not use immutable=1: that could ignore its WAL.
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro", uri=True, timeout=10)) as src:
            with closing(sqlite3.connect(destination, timeout=10)) as dst:
                src.backup(dst, pages=128, progress=progress, sleep=0.05)
                dst.commit()
                # Normalize ONLY the destination into a standalone database file.
                if dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
                    raise BackupError("snapshot_journal")
        destination.chmod(0o600)
        check_database(destination)
    except (OSError, sqlite3.Error):
        raise BackupError("database_backup_failed") from None


def member_name(name):
    path = PurePosixPath(name.rstrip("/"))
    if (not path.parts or path.is_absolute() or "\\" in name or ":" in name
            or ".." in path.parts or path.as_posix() != name.rstrip("/")):
        raise BackupError("unsafe_archive_member")
    return path


def excluded(relative):
    parts = PurePosixPath(relative).parts
    return ("__pycache__" in parts
            or (len(parts) > 1 and parts[0] == "data"
                and (parts[1] in DATA_EXCLUDED or parts[1] in DB_SIDECARS)))


def input_files(root):
    """Inventory without following links or silently skipping unreadable data."""
    root = checked_path(root, kind="directory")
    result = []
    for name in INCLUDE:
        entry = root/name
        if not entry.exists() and not entry.is_symlink():
            if name == "data":
                raise BackupError("missing_data")
            continue
        pending = [entry]
        while pending:
            path = pending.pop()
            relative = path.relative_to(root).as_posix()
            if excluded(relative):
                continue
            checked_path(path, root)
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                if path != entry and os.path.ismount(path):
                    raise BackupError("nested_mount")
                result.append((relative, path, True))
                pending.extend(sorted(path.iterdir(), reverse=True))
            elif stat.S_ISREG(mode):
                result.append((relative, path, False))
            else:
                raise BackupError("unsupported_input")
    if not any(name == "data/mhp.db" and not directory for name, _, directory in result):
        raise BackupError("missing_database")
    return result


def check_asset_files(database, available):
    """Check recorded uploaded/trashed assets, without logging names or row data."""
    try:
        with closing(sqlite3.connect(Path(database).as_uri()+"?mode=ro", uri=True)) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(assets)")}
            if "filename" not in columns:
                return  # Legacy databases can predate the asset table.
            deleted = "deleted_at" if "deleted_at" in columns else "NULL"
            for filename, deleted_at in db.execute("SELECT filename, "+deleted+" FROM assets"):
                if not isinstance(filename, str):
                    raise BackupError("invalid_asset_reference")
                relative = member_name(filename).as_posix()
                expected = "data/"+("trash/" if deleted_at is not None else "uploads/")+relative
                if expected not in available:
                    raise BackupError("missing_asset_file")
    except sqlite3.Error:
        raise BackupError("invalid_asset_database") from None


class HashReader:
    def __init__(self, stream):
        self.stream = stream
        self.hash = hashlib.sha256()

    def read(self, size=-1):
        value = self.stream.read(size)
        self.hash.update(value)
        return value


def add_file(archive, name, path, manifest):
    checked_path(path, kind="file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as source:
            before = os.fstat(source.fileno())
            current = path.lstat()
            if (not stat.S_ISREG(before.st_mode)
                    or (before.st_dev, before.st_ino) != (current.st_dev, current.st_ino)):
                raise BackupError("input_changed")
            info = tarfile.TarInfo(name)
            info.mode = 0o600 if name == ".env" else (stat.S_IMODE(before.st_mode) & 0o755) | 0o600
            info.mtime = int(before.st_mtime)
            if name == ".env":
                data = sanitized_env(source.read())
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
                value = hashlib.sha256(data).hexdigest()
            else:
                info.size = before.st_size
                reader = HashReader(source)
                archive.addfile(info, reader)
                value = reader.hash.hexdigest()
            after = os.fstat(source.fileno())
            now = path.lstat()
            signature = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
            if signature(before) != signature(after) or signature(after) != signature(now):
                raise BackupError("input_changed")
            manifest[name] = {"sha256": value, "bytes": info.size}
    except OSError:
        raise BackupError("input_unreadable") from None


def extract_verified(archive_path, destination, record):
    """Extract into a NEW private directory; no writes to SITE or a live DB."""
    archive_path = checked_path(archive_path, kind="file")
    destination = checked_path(destination, kind="directory")
    if any(destination.iterdir()):
        raise BackupError("extraction_destination_not_empty")
    if not HEX_SHA.fullmatch(str(record.get("sha256", ""))) or digest(archive_path) != record["sha256"]:
        raise BackupError("backup_checksum")
    if "bytes" in record and archive_path.stat().st_size != record["bytes"]:
        raise BackupError("backup_size")
    version = record.get("format_version", 1)
    if version not in (1, FORMAT_VERSION):
        raise BackupError("unsupported_backup_version")
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            members = archive.getmembers()
            names = set()
            files = {}
            for item in members:
                relative = member_name(item.name)
                name = relative.as_posix()
                if (name in names or (relative.parts[0] not in INCLUDE and name != MANIFEST)
                        or not (item.isfile() or item.isdir())):
                    raise BackupError("unsafe_archive_member")
                names.add(name)
                if item.isfile():
                    files[name] = item
            if "data/mhp.db" not in files:
                raise BackupError("missing_database")
            manifest = None
            if version == FORMAT_VERSION:
                if MANIFEST not in files:
                    raise BackupError("missing_manifest")
                manifest = json.load(archive.extractfile(files[MANIFEST]))
                if (manifest.get("format_version") != FORMAT_VERSION
                        or not isinstance(manifest.get("files"), dict)
                        or set(manifest["files"]) != set(files)-{MANIFEST}):
                    raise BackupError("invalid_manifest")
            elif MANIFEST in names:
                raise BackupError("backup_version_mismatch")
            if sum(item.size for item in files.values()) > shutil.disk_usage(destination).free:
                raise BackupError("insufficient_space")
            # Validate the complete namespace before creating any extracted file.
            for name in names:
                for parent in PurePosixPath(name).parents:
                    if parent.as_posix() in files:
                        raise BackupError("archive_path_collision")
            for item in members:
                name = member_name(item.name).as_posix()
                target = destination/name
                if item.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(item) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
                target.chmod(0o600 if name == ".env" else (item.mode & 0o755) | 0o600)
                if manifest is not None and name != MANIFEST:
                    entry = manifest["files"][name]
                    if (not isinstance(entry, dict) or entry.get("bytes") != target.stat().st_size
                            or entry.get("sha256") != digest(target)):
                        raise BackupError("backup_file_checksum")
    except (OSError, tarfile.TarError, ValueError, KeyError, TypeError, AttributeError):
        raise BackupError("invalid_backup_archive") from None
    check_database(destination/"data/mhp.db")
    check_asset_files(destination/"data/mhp.db", set(files))
    return {"format_version": version, "files": set(files)}


def service_states():
    """Inspect only approved state/identity fields, never Config.Env."""
    query=COMPOSE+["ps","--all","--quiet"]
    try:
        identifiers=run(query).split()
        if (len(identifiers)!=2 or len(set(identifiers))!=2
                or any(not re.fullmatch(r"[0-9a-f]{12,64}",cid) for cid in identifiers)):
            raise BackupError("service_inventory_invalid")
        template=(
            '{"id":{{json .Id}},"image":{{json .Image}},'
            '"status":{{json .State.Status}},"running":{{json .State.Running}},'
            '"paused":{{json .State.Paused}},"restarting":{{json .State.Restarting}},'
            '"pid":{{json .State.Pid}},'
            '"project":{{json (index .Config.Labels "com.docker.compose.project")}},'
            '"service":{{json (index .Config.Labels "com.docker.compose.service")}}}'
        )
        states={}
        for cid in identifiers:
            value=json.loads(run(["docker","inspect","--format",template,cid]))
            if (not isinstance(value,dict)
                    or not isinstance(value.get("id"),str)
                    or not re.fullmatch(r"[0-9a-f]{64}",value["id"])
                    or not value["id"].startswith(cid)
                    or not isinstance(value.get("image"),str)
                    or not re.fullmatch(r"sha256:[0-9a-f]{64}",value["image"])
                    or value.get("project")!="mhp"
                    or value.get("service") not in ("api","web")
                    or value["service"] in states):
                raise BackupError("container_ownership")
            if (any(type(value.get(key)) is not bool for key in ("running","paused","restarting"))
                    or type(value.get("pid")) is not int
                    or value["paused"] or value["restarting"]
                    or value.get("status") not in ("running","exited")
                    or (value["status"]=="running"
                        and (not value["running"] or value["pid"]<=0))
                    or (value["status"]=="exited"
                        and (value["running"] or value["pid"]!=0))):
                raise BackupError("service_state_unsafe")
            states[value["service"]]=value
        # Reject replacement/extra containers while the inspection was in flight.
        if set(run(query).split())!=set(identifiers) or set(states)!={"api","web"}:
            raise BackupError("service_inventory_changed")
        return states
    except BackupError:
        raise
    except Exception:
        raise BackupError("service_state_query_failed") from None


def check_service_identity(expected, actual):
    if expected is not None and any(
            actual[name]["id"]!=expected[name]["id"]
            or actual[name]["image"]!=expected[name]["image"] for name in ("api","web")):
        raise BackupError("service_identity_changed")


def running_services():
    return {name for name,value in service_states().items() if value["running"]}


def assert_stopped(expected=None):
    states=service_states()
    check_service_identity(expected,states)
    if any(value["status"]!="exited" for value in states.values()):
        raise BackupError("services_must_be_stopped")
    return states


def stop_services(initial, expected=None):
    states=service_states()
    check_service_identity(expected,states)
    if set(initial)!={name for name,value in states.items() if value["running"]}:
        raise BackupError("service_state_changed")
    if initial:
        try:
            run(COMPOSE+["stop",*sorted(initial)])
        except Exception:
            raise BackupError("service_stop_failed") from None
    return assert_stopped(states)


def start_services(initial, expected=None):
    states=assert_stopped(expected)
    if not set(initial).issubset(states):
        raise BackupError("invalid_service_selection")
    if initial:
        try:
            run(COMPOSE+["start",*sorted(initial)])
        except Exception:
            raise BackupError("service_start_failed_manual_review") from None
        after=service_states()
        check_service_identity(states,after)
        if {name for name,value in after.items() if value["running"]}!=set(initial):
            raise BackupError("service_start_unconfirmed_manual_review")


def service_images(states=None):
    if states is None:
        states=service_states()
    return {name:value["image"] for name,value in states.items()}


def backup_stopped(kind, images, expected=None):
    """Caller holds the operations lock and has stopped all MHP writers."""
    checked_path(SITE, kind="directory")
    stopped=assert_stopped(expected)
    store = private_store()
    bid = time.strftime("%Y%m%dT%H%M%SZ",time.gmtime())+"-"+uuid4().hex[:8]
    path = store/(bid+".tar.gz")
    partial = store/(bid+".partial")
    if any(p.exists() or p.is_symlink() for p in (path, partial, store/(bid+".json"))):
        raise BackupError("backup_id_collision")
    created_partial = False
    try:
        with tempfile.TemporaryDirectory(prefix=".mhp-snapshot-", dir=store) as folder:
            staging = Path(folder)
            snapshot_database(SITE/"data/mhp.db", staging/"mhp.db")
            inventory = input_files(SITE)
            check_asset_files(staging/"mhp.db", {name for name, _, directory in inventory if not directory})
            size = sum(p.stat().st_size for _, p, directory in inventory if not directory)
            if size > shutil.disk_usage(store).free:
                raise BackupError("insufficient_space")
            descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            created_partial = True
            with os.fdopen(descriptor, "wb") as output:
                with tarfile.open(fileobj=output, mode="w:gz", compresslevel=3) as archive:
                    manifest = {}
                    for name, source, directory in inventory:
                        if directory:
                            item = tarfile.TarInfo(name)
                            item.type = tarfile.DIRTYPE
                            item.mode = source.stat().st_mode & 0o755
                            archive.addfile(item)
                        else:
                            add_file(archive, name, staging/"mhp.db" if name == "data/mhp.db" else source, manifest)
                    data = json.dumps({"format_version":FORMAT_VERSION,"files":manifest},sort_keys=True).encode()
                    item = tarfile.TarInfo(MANIFEST)
                    item.size = len(data); item.mode = 0o600
                    archive.addfile(item, io.BytesIO(data))
                output.flush(); os.fsync(output.fileno())
            record = {"backup_id":bid,"created_at":int(time.time()),"bytes":partial.stat().st_size,
                      "sha256":digest(partial),"kind":kind,"images":images,"format_version":FORMAT_VERSION}
            # Read back the whole archive, per-file hashes and database BEFORE publication.
            with tempfile.TemporaryDirectory(prefix=".mhp-verify-", dir=store) as verify:
                extract_verified(partial, Path(verify), record)
            assert_stopped(stopped)
            for service,image in images.items():
                run(["docker","tag",image,f"mhp-backup-{service}:{bid.lower()}"])
            partial.replace(path); path.chmod(0o600)
            write(store/(bid+".json"),record)
        return bid
    finally:
        if created_partial:
            partial.unlink(missing_ok=True)


def prune_backups():
    ordinary = []
    for path in sorted(STORE.glob("*.json"), reverse=True):
        try:
            value = metadata(path.stem)
        except (OSError, ValueError, KeyError, BackupError):
            continue
        if value.get("format_version", 1) == FORMAT_VERSION and value.get("kind") not in ("pre-restore", "pre-release"):
            ordinary.append((path, value))
    for path, value in ordinary[7:]:
        checked_path(STORE/(value["backup_id"]+".tar.gz"), STORE, "file").unlink()
        path.unlink()
        for service in ("api","web"):
            try:
                run(["docker","image","rm",f"mhp-backup-{service}:{value['backup_id'].lower()}"])
            except subprocess.CalledProcessError:
                pass  # An in-use image does not invalidate the completed backup.


def set_data_owner(path):
    checked_path(path, SITE/"data")
    os.chown(path,10001,10001)
    if path.is_dir():
        for child in path.iterdir():
            set_data_owner(child)


def restore_entries(stage, recovery, journal, expected=None):
    """Keep the mounted data root inode; quarantine replaced paths, never delete."""
    data = checked_path(SITE/"data", SITE, "directory")
    targets = [(name, stage/name, SITE/name) for name in INCLUDE if name != "data" and (stage/name).exists()]
    incoming = stage/"data"
    names = {p.name for p in data.iterdir()} | {p.name for p in incoming.iterdir()}
    names -= DATA_EXCLUDED
    targets += [("data/"+name, incoming/name, data/name) for name in sorted(names)]
    for name, source, target in targets:
        assert_stopped(expected)
        checked_path(target, SITE)
        if target.exists():
            if target.is_dir():
                for child in target.rglob("*"):
                    checked_path(child, target)
                    if os.path.ismount(child):
                        raise BackupError("nested_mount")
            old = recovery/name
            old.parent.mkdir(parents=True, exist_ok=True)
            journal.append((target, old))
            write(recovery/"journal.json", {"moves":[[str(a),str(b)] for a,b in journal]})
            target.rename(old)
        if source.exists():
            journal.append((source, target))
            write(recovery/"journal.json", {"moves":[[str(a),str(b)] for a,b in journal]})
            source.rename(target)
            if name.startswith("data/"):
                set_data_owner(target)


def undo_restore(journal, expected=None):
    # Never undo a database change while a possibly restarted API is running.
    assert_stopped(expected)
    for source, target in reversed(journal):
        if target.exists() and not source.exists():
            target.rename(source)
        elif target.exists() or not source.exists():
            raise BackupError("restore_rollback_conflict")
def backup(kind='manual'):
    checked_path(SITE, kind="directory")
    states=service_states()
    images=service_images(states)
    initial={name for name,value in states.items() if value["running"]}
    stopped=None
    try:
        stopped=stop_services(initial,expected=states)
        bid=backup_stopped(kind,images,expected=stopped)
    finally:
        # An unsuccessful/uncertain stop must never trigger an automatic start.
        if stopped is not None:
            start_services(initial,expected=stopped)
    prune_backups()
    index()
    return bid


def restore(bid,safety=True):
    """Explicit offline restore only; never called by backup or release scripts."""
    checked_path(SITE, kind="directory")
    store=private_store()
    record=metadata(bid)
    for image in record["images"].values():
        run(["docker","image","inspect",image])
    with tempfile.TemporaryDirectory(prefix=".mhp-restore-stage-",dir=store) as folder:
        stage=Path(folder)
        extract_verified(store/(bid+".tar.gz"),stage,record)
        # Normalize legacy WAL backups in the PRIVATE stage, not at SITE.
        normalized=stage/"normalized.db"
        snapshot_database(stage/"data/mhp.db",normalized)
        for name in DB_SIDECARS:
            (stage/"data"/name).unlink(missing_ok=True)
        normalized.replace(stage/"data/mhp.db")
        with closing(sqlite3.connect(stage/"data/mhp.db")) as db, db:
            tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ("auth_sessions","auth_codes"):
                if table in tables:
                    db.execute("DELETE FROM "+table)
        check_database(stage/"data/mhp.db")
        states=service_states()
        initial={name for name,value in states.items() if value["running"]}
        current_images=service_images(states)
        recovery=store/("restore-recovery-"+uuid4().hex)
        recovery.mkdir(mode=0o700)
        journal=[]
        changed=False
        restart_attempted=False
        stopped=None
        try:
            stopped=stop_services(initial,expected=states)
            if safety:
                backup_stopped("pre-restore",current_images,expected=stopped)
            # A failure after this point must not restart a mixed data tree.
            changed=True
            restore_entries(stage,recovery,journal,expected=stopped)
            if (SITE/".env").exists():
                (SITE/".env").chmod(0o600)
            for service,image in record["images"].items():
                run(["docker","tag",image,f"mhp-{service}:latest"])
            if initial:
                # Once startup is attempted, new writes may have occurred.
                restart_attempted=True
                run(COMPOSE+["up","-d","--no-build","--force-recreate",*sorted(initial)])
                ready()
        except Exception:
            if restart_attempted:
                try:
                    stop_services(running_services())
                except Exception:
                    raise BackupError("restore_running_state_unknown_manual_recovery_required") from None
                # Preserve restored data and original quarantined files. Never
                # undo data automatically after it may have accepted new writes.
                raise BackupError("restore_restart_failed_manual_recovery_required") from None
            if changed:
                try:
                    # If startup partly succeeded, stop it before any undo.
                    stop_services(running_services(),expected=stopped)
                    undo_restore(journal,expected=stopped)
                    for service,image in current_images.items():
                        run(["docker","tag",image,f"mhp-{service}:latest"])
                except Exception:
                    raise BackupError("restore_failed_manual_recovery_required") from None
                # Keep services stopped for explicit operator review; no recursive
                # automatic full-database restore and no deletion of recovery data.
                raise BackupError("restore_failed_original_files_reinstated_services_stopped") from None
            if stopped is not None:
                start_services(initial,expected=stopped)
            raise
    index()
    return bid


@contextmanager
def operation_lock(path):
    """Share the existing lock inode without truncation or following links."""
    import fcntl
    path=checked_path(path)
    flags=os.O_RDWR|os.O_CREAT|getattr(os,"O_NOFOLLOW",0)
    descriptor=os.open(path,flags,0o600)
    with os.fdopen(descriptor,"r+") as lock:
        opened=os.fstat(lock.fileno());named=path.lstat()
        if (not stat.S_ISREG(opened.st_mode)
                or (opened.st_dev,opened.st_ino)!=(named.st_dev,named.st_ino)):
            raise BackupError("unsafe_lock")
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--scheduled',action='store_true');args=parser.parse_args()
    if os.geteuid()!=0:raise RuntimeError('Host worker requires root')
    private_store()
    checked_path(OPS).mkdir(parents=True,exist_ok=True)
    for name in ('requests','results','active'):checked_path(OPS/name,OPS).mkdir(exist_ok=True)
    with operation_lock(Path('/run/lock/mhp-backup.lock')) as acquired:
        if not acquired:raise BackupError("operation_busy")
        (OPS/'heartbeat').touch()
        if args.scheduled:backup('scheduled');return
        index()
        for request in sorted((OPS/'requests').glob('*.json'))[:1]:
            if request.is_symlink() or request.stat().st_size>8192:request.unlink();continue
            active=OPS/'active'/request.name;request.replace(active)
            value={}
            try:
                value=json.loads(active.read_text())
                oid=value['operation_id']
                if not re.fullmatch('[0-9a-f]{32}',oid) or request.stem!=oid:raise ValueError('Invalid operation')
                value['state']='running';write(OPS/'results'/request.name,value)
                if value['action']=='backup':bid=backup()
                elif value['action']=='restore' and value.get('confirmation')=='恢复整站':bid=restore(value['backup_id'])
                else:raise ValueError('Unsupported operation')
                value.update(state='completed',message='操作成功',backup_id=bid)
            except Exception as e:
                value.update(state='failed',message='操作失败：'+type(e).__name__+'；请管理员检查主机日志')
                print("BACKUP_OPERATION_FAILED",type(e).__name__,flush=True)
            finally:
                value['finished_at']=int(time.time());write(OPS/'results'/request.name,value);active.unlink(missing_ok=True)
                (OPS/'heartbeat').touch()

if __name__=='__main__':main()
