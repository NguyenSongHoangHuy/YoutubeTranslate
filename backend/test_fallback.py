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
        settings = patch.multiple(tr, KEY="mock", GROQ_KEY="", CF_TOKEN="", CF_ACCOUNT="", MODEL="primary",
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
        self.assertEqual([p["source"] for p in self.ctx.history], ["next", "last"])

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

    @patch.multiple(tr, CF_ACCOUNT="a" * 32, CF_TOKEN="cf-test", GROQ_KEY="groq-test")
    async def test_cloudflare_then_groq_and_recovery(self):
        cf = io.BytesIO(b'{"success":true,"result":{"choices":[{"message":{"content":"cf"}}]}}')
        groq = io.BytesIO(b'{"choices":[{"message":{"content":"groq"}}]}')
        self.http.side_effect = [error(429), error(429), error(429), cf, error(429), groq, success()]
        self.assertEqual(await self.translate(), ("cf", ""))
        self.assertEqual(self.ctx.status["model"], tr.CF_MODEL)
        self.assertEqual(await self.translate("next"), ("groq", ""))
        calls = self.http.call_args_list
        self.assertEqual(calls[3].args[0].host, "api.cloudflare.com")
        self.assertEqual(calls[3].args[0].headers["Authorization"], "Bearer cf-test")
        self.assertNotIn("X-goog-api-key", calls[3].args[0].headers)
        self.assertEqual(calls[5].args[0].headers["Authorization"], "Bearer groq-test")
        self.ctx.cooldowns["primary"] = (0, 429)
        self.assertEqual(await self.translate("last"), ("translated", ""))

    @patch.multiple(tr, KEY="", CF_ACCOUNT="a" * 32, CF_TOKEN="cf-test")
    async def test_cloudflare_summary_without_gemini(self):
        self.http.return_value = io.BytesIO(b'{"success":true,"result":{"response":"summary"}}')
        result = await tr.caption("speech", "en", self.ctx, summary=True)
        self.assertEqual(result, ("summary", ""))
        body = json.loads(self.http.call_args.args[0].data)
        self.assertEqual(json.loads(body["messages"][1]["content"])["transcript"], "speech")
        self.assertFalse(self.ctx.history)

    @patch.multiple(tr, CF_ACCOUNT="a" * 32, CF_TOKEN="cf-test", GROQ_KEY="groq-test")
    async def test_quota_metrics(self):
        quota = {"error": {"message": "limit: 500, requests per day exceeded"}}
        limited = HTTPError("mock", 429, "quota", {}, io.BytesIO(json.dumps(quota).encode()))
        cf = {"success": True, "result": {"response": "ok", "usage": {
            "prompt_tokens": 200, "completion_tokens": 30}}}
        groq = io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')
        groq.headers = {"x-ratelimit-limit-requests": "100", "x-ratelimit-remaining-requests": "72"}
        self.http.side_effect = [limited, error(429), error(503), io.BytesIO(json.dumps(cf).encode()),
                                 error(429), groq]
        await self.translate()
        await self.translate("next")
        events = self.ctx.usage
        self.assertEqual(len(events), 6)
        self.assertTrue(events[0]["daily"])
        self.assertEqual(events[0]["limit"], 500)
        self.assertNotIn("daily", events[1])
        self.assertAlmostEqual(events[3]["neurons"], 2.63639)
        self.assertEqual(events[5]["remaining"], 72)
        self.assertEqual(events[5]["limit"], 100)
        self.assertNotIn("cf-test", json.dumps(events))

    async def test_cache_isolated_and_bounded(self):
        self.http.side_effect = [success(), success(), success(), success(), success()]
        for _ in range(2):
            await self.translate("Good morning!")
        self.assertEqual(self.http.call_count, 1)
        self.ctx.update({"type": "context", "video": "other"})
        await self.translate("Good morning!")
        await tr.caption("Good morning!", "ja", self.ctx)
        for _ in range(2):
            await self.translate("Look at it!")
        self.assertEqual(self.http.call_count, 5)
        self.assertEqual(len(self.ctx.history), 2)
        self.assertEqual(tr.CACHE_SIZE, 1000)
        with patch.object(tr, "CACHE_SIZE", 2):
            ctx = tr.TranslationContext()
            ctx.remember("Hey", "en", "a")
            ctx.remember("Hi", "en", "b")
            ctx.cached("Hey", "en")
            ctx.remember("Bye", "en", "c")
            self.assertIsNone(ctx.cached("Hi", "en"))
            self.assertEqual(ctx.cached("Hey", "en"), "a")

    async def test_one_request_for_three_separate_lines(self):
        def response(keys):
            return io.BytesIO(json.dumps({"candidates": [{"content": {
                "parts": [{"text": json.dumps(keys)}]}}]}).encode())
        self.http.side_effect = [response({"3":"c", "1":"a", "2":"b"}), response({"2":"e","1":"d"})]
        lines = ["Hello!", "Goodbye!", "Welcome!"]
        result, warning = await self.translate(lines)
        self.assertFalse(warning)
        self.assertEqual(result, ["a", "b", "c"])
        self.assertEqual(self.http.call_count, 1)
        result, _ = await self.translate(["Next!", "Goodbye!", "Done!"])
        self.assertEqual(result, ["d", "b", "e"])
        data = json.loads(self.http.call_args.args[0].data)
        payload = json.loads(data["contents"][0]["parts"][0]["text"])
        self.assertEqual(payload["current"], {"1":"Next!", "2":"Done!"})
        self.assertEqual(len(payload["previous"]), 1)
        self.assertEqual(len(self.ctx.usage), 2)
        self.assertEqual([r["vietnamese"] for r in self.ctx.history], ["b", "e"])

    def test_wrapped_numbered_batch(self):
        self.assertEqual(tr.unpack_batch('{"current":{"2":"B","1":"A"}}', 2), ["A", "B"])

    def test_reject_invalid_batch(self):
        for raw in ('{"1":"ok"}', '{"1":"A","1":"B"}', '{"1":"ok","2":""}', 'not JSON'):
            with self.assertRaises(tr.InvalidBatch):
                tr.unpack_batch(raw, 2)

    async def test_invalid_key_does_not_retry(self):
        self.http.side_effect = error(403)
        self.assertIn("403", (await self.translate())[1])
        self.assertEqual(self.models(), ["primary"])


if __name__ == "__main__":
    unittest.main()
