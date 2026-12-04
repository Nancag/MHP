"""Qwen Image 3.0 DashScope async protocol; one POST, no fallback or redirect."""
import base64
import http.client
import io
import json
import os
import re
import ssl
import time
from pathlib import Path
from urllib.parse import urlsplit
from PIL import Image
from app.services.qwen_payload import encode_payload

MODEL = "qwen-image-3.0"
BASE = "https://ws-9ahwtqehgv0c51df.cn-beijing.maas.aliyuncs.com"
SUBMIT = "/api/v1/services/aigc/image-generation/generation"
CATEGORIES = {"authentication", "rate_limit", "server", "rejected", "missing_task",
              "network", "invalid_response", "input_image", "configuration",
              "uncertain", "invalid_result", "download"}

class ProviderError(Exception):
    def __init__(self, category, request_id=None):
        self.category = category if category in CATEGORIES else "invalid_response"
        self.request_id = identifier(request_id)
        super().__init__(self.category)

def identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) else None

def enabled():
    # Explicit opt-in. Never load a .env file here.
    return os.environ.get("MHP_QWEN_ENABLED", "0") == "1"

def configured_base():
    value = os.environ.get("MHP_QWEN_BASE_URL", BASE).rstrip("/")
    if value != BASE:
        raise ProviderError("configuration")
    return value

def image_input(path):
    path = Path(path)
    if path.stat().st_size > 10 * 1024 * 1024:
        raise ProviderError("input_image")
    raw = path.read_bytes()
    with Image.open(io.BytesIO(raw)) as image:
        w, h = image.size
        if (image.format not in ("PNG", "JPEG") or getattr(image, "n_frames", 1) != 1
                or min(w,h) < 1 or max(w,h) > 8000 or max(w,h)/min(w,h) > 10
                or w*h > 20_000_000):
            raise ProviderError("input_image")
        mime = "image/png" if image.format == "PNG" else "image/jpeg"
        image.verify()
    return "data:" + mime + ";base64," + base64.b64encode(raw).decode("ascii")

def request(method, base, path, key, body=None):
    if base != BASE or not key:
        raise ProviderError("configuration")
    if not ((method == "POST" and path == SUBMIT) or
            (method == "GET" and re.fullmatch(r"/api/v1/tasks/[A-Za-z0-9_-]{1,128}", path))):
        raise ProviderError("configuration")
    deadline = time.monotonic() + 40
    headers = {"Accept":"application/json", "Authorization":"Bearer " + key}
    if method == "POST":
        headers.update({"Content-Type":"application/json", "X-DashScope-Async":"enable"})
    con = http.client.HTTPSConnection(urlsplit(base).hostname, timeout=10,
                                      context=ssl.create_default_context())
    try:
        con.connect()
        con.sock.settimeout(max(.01, deadline-time.monotonic()))
        con.request(method, path, body=json.dumps(body).encode() if body is not None else None,
                    headers=headers)
        con.sock.settimeout(max(.01, deadline-time.monotonic()))
        response = con.getresponse()
        data = bytearray()
        while True:
            remaining = deadline-time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            if con.sock:
                con.sock.settimeout(remaining)
            chunk = response.read1(min(65536, 1024*1024+1-len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > 1024*1024:
                raise ProviderError("invalid_response")
        try:
            result = json.loads(data)
        except Exception:
            result = {}
        rid = identifier(result.get("request_id")) if isinstance(result, dict) else None
        if response.status >= 300:
            category = ("authentication" if response.status in (401,403) else
                        "rate_limit" if response.status == 429 else
                        "server" if response.status >= 500 else
                        "missing_task" if response.status == 404 else "rejected")
            raise ProviderError(category, rid)
        if not isinstance(result, dict) or not isinstance(result.get("output"), dict):
            raise ProviderError("invalid_response", rid)
        return result
    except ProviderError:
        raise
    except Exception:
        raise ProviderError("network") from None
    finally:
        con.close()

def valid_result_url(value):
    try:
        p = urlsplit(value)
        ok = (isinstance(value, str) and len(value) <= 4096 and p.scheme == "https"
              and p.hostname and p.hostname.endswith(".aliyuncs.com")
              and not p.username and not p.password and p.port in (None,443)
              and not p.fragment and not any(ord(c) < 32 for c in value))
    except Exception:
        ok = False
    if not ok:
        raise ProviderError("invalid_result")
    return value

class QwenProvider:
    def __init__(self, key, base=BASE):
        if base != BASE or not isinstance(key, str) or not key.strip():
            raise ProviderError("configuration")
        self._key, self.base = key.strip(), base

    @classmethod
    def from_environment(cls):
        if not enabled():
            raise ProviderError("configuration")
        return cls(os.environ.get("DASHSCOPE_API_KEY", ""), configured_base())

    def submit(self, payload, paths):
        encode_payload(payload)
        if len(paths) != len(payload["asset_ids"]):
            raise ProviderError("input_image")
        content = [{"image":image_input(path)} for path in paths]
        content.append({"text":payload["prompt"]})
        body = {"model":MODEL, "input":{"messages":[{"role":"user","content":content}]},
                "parameters":payload["parameters"]}
        result = request("POST", self.base, SUBMIT, self._key, body)
        rid = identifier(result.get("request_id"))
        tid = identifier(result["output"].get("task_id"))
        if not tid:
            raise ProviderError("uncertain", rid)
        return tid, rid

    def poll(self, task_id):
        if not identifier(task_id):
            raise ProviderError("invalid_response")
        data = request("GET", self.base, "/api/v1/tasks/" + task_id, self._key)
        output = data["output"]
        rid = identifier(data.get("request_id"))
        status = output.get("task_status")
        if status == "SUCCEEDED":
            try:
                urls = [part["image"] for choice in output["choices"]
                        for part in choice["message"]["content"] if "image" in part]
                if len(urls) != 1:
                    raise ValueError()
                url = valid_result_url(urls[0])
            except Exception:
                raise ProviderError("invalid_result", rid) from None
            return status, url, rid
        if status not in ("PENDING","RUNNING","FAILED","CANCELED","UNKNOWN"):
            raise ProviderError("invalid_response", rid)
        return status, None, rid

    def download(self, url, destination):
        # Existing pinned-DNS fetcher rejects private addresses. No auth sent to images.
        from app.services.public_web import fetch_public
        from app.services.generation_service import save_png
        valid_result_url(url)
        try:
            raw, _, final = fetch_public(url, limit=30*1024*1024,
                                         deadline=time.monotonic()+60)
            valid_result_url(final)
            with Image.open(io.BytesIO(raw)) as image:
                if image.width*image.height > 20_000_000 or getattr(image,"n_frames",1) != 1:
                    raise ValueError()
                image.load()
                converted = image.convert("RGBA" if "A" in image.getbands() else "RGB")
                return save_png(converted, destination)
        except Exception:
            raise ProviderError("download") from None
