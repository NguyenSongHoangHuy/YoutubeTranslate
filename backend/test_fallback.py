"""Offline checks for model selection and cooldowns."""
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import translation as tr


def error(code, delay=None, headers=None):
    details = [{"retryDelay": delay}] if delay else []
    body = json.dumps({"error": {"details": details}}).encode()
    return HTTPError("mock", code, "mock", headers or {}, io.BytesIO(body))


def success():
    return io.BytesIO(b'{"candidates":[{"content":{"parts":[{"text":"translated"}]}}]}')


class FallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ctx = tr.TranslationContext()
        self.ctx.update({"type": "context", "video": "stream"})
        settings = patch.multiple(tr, KEY="mock", GROQ_KEY="", MODEL="primary",
                                  MODELS=("primary", "second", "third"))
        settings.start()
        self.addCleanup(settings.stop)
        http = patch.object(tr, "urlopen")
        self.http = http.start()
        self.addCleanup(http.stop)

    async def translate(self, text="hello"):
        return await tr.caption(text, "en", self.ctx)

    def models(self):
        return [call.args[0].full_url.split("/")[-1].split(":")[0]
                for call in self.http.call_args_list]

    async def test_retry_same_sentence_and_restore_priority(self):
        self.http.side_effect = [error(429, "30s"), error(503), success(), success(), success()]
        self.assertEqual(await self.translate(), ("translated", ""))
        self.assertTrue(self.ctx.status["fallback"])
        self.assertEqual(len(self.ctx.history), 1)
        self.assertEqual(len({call.args[0].data for call in self.http.call_args_list}), 1)
        await self.translate("next")
        self.ctx.cooldowns["primary"] = (0, 429)
        await self.translate("last")
        self.assertEqual(self.models(), ["primary", "second", "third", "third", "primary"])
        self.assertFalse(self.ctx.status["fallback"])
        self.assertEqual([p["source"] for p in self.ctx.history], ["hello", "next", "last"])

    async def test_all_waiting_no_extra_requests(self):
        self.http.side_effect = [error(429, "25s"), error(503, headers={"Retry-After": "12"}), error(404)]
        for text in ("hello", "next"):
            result, warning = await self.translate(text)
            self.assertEqual(result, text)
            self.assertTrue(warning)
        self.assertEqual(self.http.call_count, 3)
        self.assertEqual(self.ctx.status["code"], 503)
        self.assertAlmostEqual(self.ctx.status["retryAt"]/1000 - tr.time.time(), 12, delta=2)
        self.assertFalse(self.ctx.history)

    async def test_quota_warning_only_when_all_models_are_limited(self):
        self.http.side_effect = [error(429, "10s"), error(503), error(429)]
        await self.translate()
        self.assertNotEqual(self.ctx.status["code"], 429)
        self.ctx.cooldowns.clear()
        self.http.side_effect = [error(429) for _ in range(3)]
        await self.translate()
        self.assertEqual(self.ctx.status["code"], 429)

    @patch.object(tr, "GROQ_KEY", "groq-test")
    async def test_groq_only_during_gemini_cooldown(self):
        def groq():
            return io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')

        self.http.side_effect = [error(429), error(503), error(429), groq(), groq(), success()]
        self.assertEqual(await self.translate(), ("ok", ""))
        self.assertEqual(await self.translate("next"), ("ok", ""))
        calls = self.http.call_args_list
        self.assertEqual(len(calls), 5)
        for call in calls[:3]:
            self.assertNotIn("Authorization", call.args[0].headers)
        request = calls[4].args[0]
        self.assertEqual(request.host, "api.groq.com")
        self.assertEqual(request.headers["Authorization"], "Bearer groq-test")
        self.assertNotIn("X-goog-api-key", request.headers)
        body = json.loads(request.data)
        self.assertEqual(body["model"], tr.GROQ_MODEL)
        data = json.loads(body["messages"][1]["content"])
        self.assertEqual(data["video"], "stream")
        self.assertEqual(data["previous"], [{"source": "hello", "vietnamese": "ok"}])
        self.ctx.cooldowns["primary"] = (0, 429)
        self.assertEqual(await self.translate("last"), ("translated", ""))
        self.assertEqual(self.models()[-1], "primary")

    async def test_invalid_key_does_not_retry(self):
        self.http.side_effect = error(403)
        self.assertIn("403", (await self.translate())[1])
        self.assertEqual(self.models(), ["primary"])


if __name__ == "__main__":
    unittest.main()
