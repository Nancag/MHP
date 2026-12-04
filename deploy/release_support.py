"""Checked code/image release and rollback; never backs up or restores user data.

The shell bootstrap loads this module from the checksum-verified release archive.
Tests inject a command runner and temporary paths; the production entry point
accepts only /opt/mhp. Database recovery, deadlines and revision checks are
deliberately outside phase A.
"""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from uuid import uuid4

TREES = ("app", "extensions", "deploy", "frontend")
FILES = ("requirements-cloud.txt", "requirements-cloud.lock", ".dockerignore")
INPUTS = TREES + FILES
SHA_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
IMAGE_PATTERN = re.compile(r"sha256:[0-9a-f]{64}\Z")


class ReleaseError(Exception):
    def __init__(self, step):
        self.step = step
        super().__init__(step)


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def atomic_write(path, content):
    """Do not follow an existing destination symlink or leave partial status."""
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix=".mhp-status-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def unpack_release(archive, stage, expected_sha):
    if not SHA_PATTERN.fullmatch(expected_sha) or digest(archive) != expected_sha:
        raise ReleaseError("archive_checksum")
    stage = Path(stage).resolve()
    with tarfile.open(archive, "r:gz") as stream:
        members = stream.getmembers()
        names = set()
        for member in members:
            relative = PurePosixPath(member.name)
            if (not member.isfile() or "\\" in member.name or relative.is_absolute()
                    or ".." in relative.parts or relative.as_posix() != member.name
                    or member.name in names
                    or not (relative.parts[0] in TREES
                            or member.name in FILES + ("release-manifest.json",))):
                raise ReleaseError("unsafe_archive")
            names.add(member.name)
        if "release-manifest.json" not in names:
            raise ReleaseError("missing_manifest")
        manifest = json.load(stream.extractfile("release-manifest.json"))
        if (not isinstance(manifest, dict)
                or set(manifest) != names - {"release-manifest.json"}
                or any(not isinstance(value, str) or not SHA_PATTERN.fullmatch(value)
                       for value in manifest.values())):
            raise ReleaseError("invalid_manifest")
        for member in members:
            destination = stage / member.name
            destination.parent.mkdir(parents=True, exist_ok=True)
            # The private stage is newly created; never extract symlinks or links.
            if destination.exists() or destination.is_symlink():
                raise ReleaseError("stage_collision")
            with stream.extractfile(member) as source, destination.open("xb") as target:
                shutil.copyfileobj(source, target)
            os.chmod(destination, (member.mode & 0o755) | 0o600)
            if member.name != "release-manifest.json" and digest(destination) != manifest[member.name]:
                raise ReleaseError("manifest_checksum")
    if not (stage / "frontend/dist/index.html").is_file():
        raise ReleaseError("missing_built_frontend")
    for name in INPUTS:
        path = stage / name
        if not (path.is_dir() if name in TREES else path.is_file()):
            raise ReleaseError("missing_release_input")


def command(args):
    # Do not echo command output: Compose/build errors can contain configuration.
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, check=False)
    if result.returncode:
        raise ReleaseError("command_failed")
    return result.stdout.strip()


class Release:
    """All mutable paths and subprocesses are explicit for isolated tests."""

    def __init__(self, site, stage, backup, status, sha, runner=command, sleeper=time.sleep):
        self.site = Path(site)
        self.stage = Path(stage)
        self.backup = Path(backup)
        self.status = Path(status)
        self.sha = sha
        self.runner = runner
        self.sleep = sleeper
        self.phase = "preflight"
        self.image_touched = False
        self.source_touched = False
        self.runtime_touched = False
        self.old_images = {}
        self.state = {
            "schema": 1, "release_sha256": sha, "phase": self.phase,
            "backup": str(self.backup), "rollback": "not_needed",
            "user_data_restored": False,
        }

    def record(self, phase, **fields):
        self.phase = phase
        self.state.update(fields, phase=phase, updated_at=int(time.time()))
        atomic_write(str(self.status) + ".json",
                     json.dumps(self.state, sort_keys=True) + "\n")

    def execute(self, step, args):
        try:
            return self.runner(args)
        except Exception:
            raise ReleaseError(step) from None

    def compose(self, root, *args):
        return ["docker", "compose", "--project-name", "mhp",
                "--project-directory", str(root), "-f", str(root / "compose.json"), *args]

    def preflight(self):
        if self.site.is_symlink() or self.site.resolve() != self.site:
            raise ReleaseError("site_path")
        for name in INPUTS + ("compose.json", ".env", "data"):
            path = self.site / name
            directory = name in TREES or name == "data"
            if path.is_symlink() or not (path.is_dir() if directory else path.is_file()):
                raise ReleaseError("site_input")
        # Moving source trees must never move a mounted data tree or follow links.
        for name in TREES:
            root = self.site / name
            if os.path.ismount(root) or any(p.is_symlink() or os.path.ismount(p)
                                         for p in root.rglob("*")):
                raise ReleaseError("source_link_or_mount")
        for name in INPUTS:
            path = self.stage / name
            if path.is_symlink() or not (path.is_dir() if name in TREES else path.is_file()):
                raise ReleaseError("stage_input")
        self.execute("compose_validation", self.compose(self.site, "config", "--quiet"))
        images = self.execute("compose_images", self.compose(self.site, "config", "--images"))
        if {value.removesuffix(":latest") for value in images.splitlines()} != {"mhp-api", "mhp-web"}:
            raise ReleaseError("unsupported_image_names")
        for service in ("api", "web"):
            container = self.execute("running_container_" + service,
                                     self.compose(self.site, "ps", "--quiet", service))
            if not re.fullmatch(r"[0-9a-f]{12,64}", container):
                raise ReleaseError("running_container_" + service)
            value = self.execute("running_image_" + service,
                                 ["docker", "inspect", "--format",
                                  "{{.Image}} {{.State.Running}}", container])
            parts = value.split()
            if len(parts) != 2 or not IMAGE_PATTERN.fullmatch(parts[0]) or parts[1] != "true":
                raise ReleaseError("running_image_" + service)
            self.old_images[service] = parts[0]
        self.record("preflight", old_images=self.old_images)

    def prepare(self):
        if self.backup.parent.is_symlink() or self.backup.parent.resolve() != self.backup.parent:
            raise ReleaseError("backup_path")
        self.backup.mkdir(mode=0o700, parents=True, exist_ok=False)
        if (self.backup.is_symlink()
                or self.backup.stat().st_dev != self.site.stat().st_dev
                or self.stage.stat().st_dev != self.site.stat().st_dev):
            raise ReleaseError("source_filesystem")
        self.record("backup")
        snapshot = self.backup / "source.tar.gz"
        with tarfile.open(snapshot, "w:gz") as stream:
            for name in INPUTS:
                stream.add(self.site / name, arcname=name, recursive=True)
        shutil.copy2(self.site / "compose.json", self.backup / "compose.json")
        self.record("backup_complete", source_sha256=digest(snapshot))
        # Preserve installed client downloads as part of the staged frontend.
        downloads = self.site / "frontend/dist/downloads"
        if downloads.exists():
            shutil.copytree(downloads, self.stage / "frontend/dist/downloads", dirs_exist_ok=True)
        shutil.copy2(self.site / "compose.json", self.stage / "compose.json")
        # Compose validates env_file during build. No secret is copied or printed.
        (self.stage / ".env").symlink_to(self.site / ".env")
        for service, image in self.old_images.items():
            self.execute("pin_old_image_" + service,
                         ["docker", "tag", image, "mhp-" + service + ":rollback-" + self.backup.name])
        self.image_touched = True  # A failed multi-service build can update one tag.
        self.record("building")
        self.execute("build", self.compose(self.stage, "build", "api", "web"))
        self.record("built")

    def switch(self):
        originals = self.backup / "originals"
        originals.mkdir()
        self.source_touched = True
        self.record("switching")
        for name in INPUTS:
            # Journal before moving: rollback reconciles originals on disk even
            # when failure occurs between the two renames.
            self.record("switching", switching=name)
            os.replace(self.site / name, originals / name)
            os.replace(self.stage / name, self.site / name)
        self.runtime_touched = True
        self.record("starting")
        self.execute("start", self.compose(self.site, "up", "-d", "--no-build", "api", "web"))
        self.record("verifying")
        self.wait_healthy()
        self.record("success", rollback="not_needed")

    def wait_healthy(self):
        for attempt in range(60):
            try:
                self.execute("health", ["curl", "--fail", "--silent", "--show-error",
                                      "http://127.0.0.1:8080/api/health"])
                return
            except ReleaseError:
                if attempt != 59:
                    self.sleep(3)
        raise ReleaseError("health")

    def rollback(self):
        self.record("rolling_back", rollback="running")
        if self.runtime_touched:
            # Never replace source while an unconfirmed new process is running.
            self.execute("rollback_stop", self.compose(self.site, "stop", "api", "web"))
        if self.source_touched:
            originals = self.backup / "originals"
            failed = self.backup / "failed-source"
            failed.mkdir(exist_ok=True)
            for name in reversed(INPUTS):
                original = originals / name
                if original.exists():
                    self.record("rolling_back", restoring=name)
                    live = self.site / name
                    if live.exists() or live.is_symlink():
                        os.replace(live, failed / name)
                    os.replace(original, live)
        for service, image in self.old_images.items():
            self.execute("rollback_image_" + service,
                         ["docker", "tag", image, "mhp-" + service + ":latest"])
        if self.runtime_touched:
            self.execute("rollback_start", self.compose(
                self.site, "up", "-d", "--no-build", "--force-recreate", "api", "web"))
            self.wait_healthy()
            # Check actual running image IDs, rather than trusting tag restoration.
            for service, expected in self.old_images.items():
                container = self.execute("rollback_container_" + service,
                                         self.compose(self.site, "ps", "--quiet", service))
                actual = self.execute("rollback_verify_" + service,
                                      ["docker", "inspect", "--format",
                                       "{{.Image}} {{.State.Running}}", container])
                if actual != expected + " true":
                    raise ReleaseError("rollback_verify_" + service)
        self.record("failed_rolled_back", rollback="completed")

    def run(self):
        try:
            self.record("preflight")
            self.preflight()
            self.prepare()
            self.switch()
            atomic_write(self.status, "success\n")
        except Exception as error:
            step = error.step if isinstance(error, ReleaseError) else self.phase
            self.state["failure_step"] = step
            try:
                if self.image_touched or self.source_touched or self.runtime_touched:
                    self.rollback()
                else:
                    self.record("failed_before_switch", rollback="not_needed")
            except Exception as rollback_error:
                self.record("manual_intervention_required", rollback="failed",
                            rollback_failure_step=(rollback_error.step
                                if isinstance(rollback_error, ReleaseError) else self.phase))
                atomic_write(self.status, "failed\n")
                return 2
            atomic_write(self.status, "failed\n")
            return 1
        return 0


def run_release(site, sha, stage, archive, status):
    # No environment switch or CLI option can redirect production operations.
    if Path(site) != Path("/opt/mhp") or not SHA_PATTERN.fullmatch(sha):
        raise ReleaseError("production_arguments")
    # The shell bootstrap holds the existing backup-worker lock for this call.
    unpack_release(archive, stage, sha)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    backup = Path("/opt/mhp-backups") / ("github-release-" + stamp + "-" + uuid4().hex[:8])
    return Release(site, stage, backup, status, sha).run()
