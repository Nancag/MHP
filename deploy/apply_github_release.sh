#!/usr/bin/env bash
# Phase A: checked code/image release. Never restores .env, databases or uploads.
set -euo pipefail

# The runner uploads this script and the archive, not a separately installed
# helper. Bootstrap only the helper whose hash is covered by the archive SHA
# and manifest; it will validate/extract the complete release before changes.
exec python3 -B - <<'PY'
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import sys
import tarfile
import tempfile

sha = os.environ.get("MHP_RELEASE_SHA", "")
if not re.fullmatch(r"[0-9a-f]{64}", sha):
    print("RELEASE_FAILED=invalid_release_sha", file=sys.stderr)
    raise SystemExit(1)

site = Path(os.environ.get("MHP_DEPLOY_PATH", "/opt/mhp"))
archive = Path("/tmp") / ("mhp-release-" + sha + ".tar.gz")
status = Path("/tmp") / ("mhp-release-" + sha + ".status")
stage = None
helper_started = False
owns_lock = False
lock = None
code = 1


def write_atomic(path, text):
    fd, temporary = tempfile.mkstemp(prefix=".mhp-status-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


try:
    # Serialize with the existing backup worker before touching shared status.
    lock = open("/run/lock/mhp-backup.lock", "a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    owns_lock = True
    write_atomic(status, "running\n")
    write_atomic(Path(str(status) + ".json"),
                 json.dumps({"schema": 1, "release_sha256": sha, "phase": "bootstrap"}) + "\n")
    if site != Path("/opt/mhp") or site.is_symlink():
        raise ValueError("production_path")
    digest = hashlib.sha256()
    with archive.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != sha:
        raise ValueError("archive_checksum")
    helper_name = "deploy/release_support.py"
    with tarfile.open(archive, "r:gz") as stream:
        for name in ("release-manifest.json", helper_name):
            matches = [item for item in stream.getmembers() if item.name == name]
            if len(matches) != 1 or not matches[0].isfile() or matches[0].size > 8 * 1024 * 1024:
                raise ValueError("bootstrap_member")
        manifest = json.load(stream.extractfile("release-manifest.json"))
        source = stream.extractfile(helper_name).read()
        if hashlib.sha256(source).hexdigest() != manifest.get(helper_name):
            raise ValueError("helper_checksum")
    stage = Path(tempfile.mkdtemp(prefix="mhp-release.", dir="/opt"))
    helper = stage / "_bootstrap_support.py"
    helper.write_bytes(source)
    namespace = runpy.run_path(str(helper))
    helper_started = True
    code = namespace["run_release"](site, sha, stage, archive, status)
except BlockingIOError:
    print("RELEASE_FAILED=operation_busy", file=sys.stderr)
except Exception:
    # Do not print exception details: tools may include production settings.
    # Preserve detailed rollback outcomes when the helper already recorded one.
    terminal = False
    if helper_started:
        try:
            current = json.loads(Path(str(status) + ".json").read_text())
            terminal = current.get("phase") in (
                "failed_rolled_back", "manual_intervention_required", "failed_before_switch")
        except Exception:
            pass
    if owns_lock and not terminal:
        write_atomic(Path(str(status) + ".json"),
                     json.dumps({"schema": 1, "release_sha256": sha,
                                 "phase": "failed_bootstrap_or_state_write",
                                 "manual_check_required": helper_started}) + "\n")
    if owns_lock:
        write_atomic(status, "failed\n")
    print("RELEASE_FAILED=see_status_json", file=sys.stderr)
finally:
    # Delete only this invocation's private stage. Failure evidence and source
    # backups remain; no application/data directory is removed here.
    if stage is not None:
        try:
            shutil.rmtree(stage)
        except OSError:
            print("RELEASE_WARNING=stage_cleanup_failed", file=sys.stderr)
    if code == 0:
        try:
            archive.unlink()
        except OSError:
            print("RELEASE_WARNING=archive_cleanup_failed", file=sys.stderr)
    if lock is not None:
        lock.close()
raise SystemExit(code)
PY
