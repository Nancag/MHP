from dataclasses import dataclass
import hashlib
import json
import re


class Rejected(Exception):
    pass


class Conflict(Rejected):
    pass


class PolicyPending(Rejected):
    pass


class OutcomeUnknown(Rejected):
    pass


STATES = frozenset({
    "queued", "submitting", "generating", "downloading", "review",
    "completed", "failed", "cancelled",
})
TERMINAL = frozenset({"completed", "failed", "cancelled"})
MOVES = {
    "queued": {"submitting", "failed", "cancelled"},
    "submitting": {"generating", "failed", "review"},
    "generating": {"generating", "downloading", "failed", "review"},
    "downloading": {"downloading", "completed", "review"},
    "review": {"generating", "downloading", "completed", "failed"},
    "completed": set(),
    "failed": set(),
    "cancelled": set(),
}


def identifier(value):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) is not None
    )


def transition_allowed(source, target):
    if source not in STATES or target not in STATES:
        raise Rejected("Unknown state")
    if target not in MOVES[source]:
        raise Conflict("Illegal state transition")


@dataclass(frozen=True)
class ResultEvidence:
    workspace_id: str
    database_id: str
    job_id: str
    attempt_id: str
    upstream_id: str
    sha256: str
    size_bytes: int
    width: int
    height: int
    image_stamp: tuple
    receipt_stamp: tuple


@dataclass(frozen=True)
class FailureProof:
    kind: str
    reference: str
    upstream_id: str | None = None

    def validate(self):
        if self.kind not in {"LOCAL_NOT_SENT", "REJECTED", "FAILED"}:
            raise Rejected("Definite failure evidence required")
        if not identifier(self.reference):
            raise Rejected("Invalid evidence reference")
        if self.kind == "FAILED" and not identifier(self.upstream_id):
            raise Rejected("Upstream identity required")


FIELDS = {
    "version", "request_id", "mode", "prompt",
    "model", "parameters", "asset_ids",
}
SIZES = {"1024*1024", "1536*2048", "2048*1536"}
FORBIDDEN = re.compile(
    r"(?i)data:|base64|https?://|authorization|bearer\s+|"
    r"api[_-]?key|access[_-]?key|secret|password|\btoken\b|"
    r"\bsk-[a-z0-9_-]+|-----BEGIN [A-Z ]*PRIVATE KEY"
)
LONG_ENCODED = re.compile(r"[A-Za-z0-9+/]{80,}={0,2}")


def invalid_payload():
    raise Rejected("Invalid or unsafe request metadata")


def encode_payload(value):
    if type(value) is not dict or set(value) != FIELDS:
        invalid_payload()
    if type(value["version"]) is not int or value["version"] != 1:
        invalid_payload()
    for name in ("request_id", "mode", "prompt", "model"):
        text = value[name]
        if (
            type(text) is not str
            or FORBIDDEN.search(text)
            or LONG_ENCODED.search(text)
            or any(ord(c) < 32 for c in text if c not in "\n\t")
        ):
            invalid_payload()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value["request_id"]):
        invalid_payload()
    if value["model"] != "qwen-image-3.0":
        invalid_payload()
    if value["mode"] not in {"text", "image", "edit"}:
        invalid_payload()
    if not value["prompt"].strip() or len(value["prompt"]) > 8000:
        invalid_payload()
    ids = value["asset_ids"]
    if type(ids) is not list or len(ids) > 3:
        invalid_payload()
    if any(
        type(item) is not str
        or not re.fullmatch(r"[0-9a-f]{32}", item)
        for item in ids
    ):
        invalid_payload()
    if len(ids) != len(set(ids)):
        invalid_payload()
    if (value["mode"] == "text") != (len(ids) == 0):
        invalid_payload()
    params = value["parameters"]
    if type(params) is not dict:
        invalid_payload()
    if set(params) != {"n", "size", "prompt_extend"}:
        invalid_payload()
    if type(params["n"]) is not int or params["n"] != 1:
        invalid_payload()
    if type(params["size"]) is not str or params["size"] not in SIZES:
        invalid_payload()
    if type(params["prompt_extend"]) is not bool:
        invalid_payload()
    try:
        text = json.dumps(
            value, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        )
        text.encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        invalid_payload()
    return text


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            invalid_payload()
        result[key] = value
    return result


def decode_payload(text):
    if type(text) is not str or len(text) > 65536:
        invalid_payload()
    try:
        value = json.loads(
            text, object_pairs_hook=unique_object,
            parse_constant=lambda _: invalid_payload(),
        )
    except (ValueError, TypeError):
        invalid_payload()
    return json.loads(encode_payload(value))


def payload_hash(text):
    canonical = encode_payload(decode_payload(text))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
