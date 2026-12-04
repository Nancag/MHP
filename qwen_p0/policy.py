from dataclasses import dataclass
import math
from pathlib import Path
import stat
import tempfile

from .domain import PolicyPending, Rejected


WORKSPACE = Path("D:/MHP")
PREFIX = "mhp-qwen-p0-"


def instant(value):
    if (
        type(value) not in (int, float)
        or not math.isfinite(value)
        or value < 0
    ):
        raise Rejected("Invalid explicit time")
    return float(value)


def reject_links(path):
    path = Path(path)
    if not path.is_absolute():
        raise Rejected("Absolute path required")
    for item in (path, *path.parents):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        flags = getattr(info, "st_file_attributes", 0)
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if stat.S_ISLNK(info.st_mode) or flags & reparse:
            raise Rejected("Links and reparse points forbidden")


def temporary_base():
    base = Path(tempfile.gettempdir())
    reject_links(base)
    base = base.resolve(strict=True)
    project = WORKSPACE.resolve()
    if base == project or base.is_relative_to(project):
        raise Rejected("Temporary base must be outside MHP")
    return base


def validate_root(root):
    root = Path(root)
    reject_links(root)
    if not root.is_dir():
        raise Rejected("Workspace missing")
    root = root.resolve(strict=True)
    if root.parent != temporary_base() or not root.name.startswith(PREFIX):
        raise Rejected("Unapproved temporary location")
    return root


@dataclass(frozen=True)
class PrototypePolicy:
    review_after: int
    consume_verified_result: bool
    refund_definite_failure: bool

    def validate(self):
        if type(self.review_after) is not int or self.review_after <= 0:
            raise Rejected("Explicit review interval required")
        if type(self.consume_verified_result) is not bool:
            raise Rejected("Explicit prototype policy required")
        if type(self.refund_definite_failure) is not bool:
            raise Rejected("Explicit prototype policy required")

    def require(self, outcome):
        permitted = (
            self.consume_verified_result if outcome == "consumed"
            else self.refund_definite_failure if outcome == "refunded"
            else False
        )
        if not permitted:
            raise PolicyPending("Settlement policy not approved")
