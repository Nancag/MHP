"""Whitelist for persisted Qwen request metadata; never store transport data."""
import json
import re

FIELDS = {"request_id", "mode", "prompt", "model", "parameters", "asset_ids"}
MODES = {"text", "image", "edit"}
SIZES = {"1024*1024", "1536*2048", "2048*1536"}
FORBIDDEN = re.compile(
    r"(?i)data:|base64|https?://|authorization|bearer\s+|"
    r"api[_-]?key|access[_-]?key|secret|password|"
    r"\bsk-[a-z0-9_-]+|-----BEGIN [A-Z ]*PRIVATE KEY"
)

def encode_payload(value):
    def reject():
        raise ValueError("请求元数据包含不允许的字段或内容")
    if type(value) is not dict or set(value) != FIELDS:
        reject()
    for name in ("request_id", "mode", "prompt", "model"):
        if type(value[name]) is not str or FORBIDDEN.search(value[name]):
            reject()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value["request_id"]):
        reject()
    if value["mode"] not in MODES or value["model"] != "qwen-image-3.0":
        reject()
    if not value["prompt"].strip() or len(value["prompt"]) > 8000:
        reject()
    ids = value["asset_ids"]
    if type(ids) is not list or len(ids) > 3:
        reject()
    if any(type(x) is not str or not re.fullmatch(r"[0-9a-f]{32}", x)
           for x in ids) or len(set(ids)) != len(ids):
        reject()
    if (value["mode"] == "text") != (len(ids) == 0):
        reject()
    params = value["parameters"]
    if type(params) is not dict or set(params) != {"n", "size", "prompt_extend"}:
        reject()
    if type(params["n"]) is not int or params["n"] != 1:
        reject()
    if type(params["size"]) is not str or params["size"] not in SIZES:
        reject()
    if type(params["prompt_extend"]) is not bool:
        reject()
    return json.dumps(value, ensure_ascii=False, sort_keys=True)

def decode_payload(text):
    return json.loads(encode_payload(json.loads(text)))