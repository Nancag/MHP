import copy
import json
import unittest
from app.services.qwen_payload import encode_payload, decode_payload

class QwenPayloadTests(unittest.TestCase):
    def payload(self):
        return {
            "request_id": "offline-request-1",
            "mode": "text",
            "prompt": "生成白色背景商品图",
            "model": "qwen-image-3.0",
            "parameters": {
                "n": 1, "size": "1024*1024", "prompt_extend": True
            },
            "asset_ids": []
        }

    def test_text_round_trip(self):
        value = self.payload()
        self.assertEqual(decode_payload(encode_payload(value)), value)

    def test_image_and_edit_store_only_asset_ids(self):
        for mode in ("image", "edit"):
            value = self.payload()
            value.update(mode=mode, asset_ids=["a"*32, "b"*32, "c"*32])
            self.assertEqual(decode_payload(encode_payload(value)), value)

    def test_transport_fields_rejected(self):
        for field in ("api_key", "Authorization", "headers", "image",
                      "base64", "result_url", "password", "secret"):
            value = self.payload()
            value[field] = "offline-placeholder"
            with self.assertRaises(ValueError):
                encode_payload(value)

    def test_sensitive_text_rejected_without_echo(self):
        for text in ("data:image/png;base64,AAAA",
                     "Bearer offline-placeholder",
                     "https://example.invalid/a?Signature=offline",
                     "API_KEY=offline-placeholder"):
            value = self.payload()
            value["prompt"] = text
            with self.assertRaises(ValueError) as caught:
                encode_payload(value)
            self.assertNotIn(text, str(caught.exception))

    def test_nested_fields_and_binary_rejected(self):
        value = self.payload()
        value["parameters"]["headers"] = {"Authorization": "offline"}
        with self.assertRaises(ValueError):
            encode_payload(value)
        value = self.payload()
        value["asset_ids"] = [b"binary"]
        with self.assertRaises(ValueError):
            encode_payload(value)