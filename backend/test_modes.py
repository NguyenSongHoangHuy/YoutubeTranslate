"""Offline integration tests with a fake microphone, clock interval and AI."""
import asyncio
import io
import json
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch, Mock

import translation

with patch.dict(sys.modules, {"faster_whisper": types.SimpleNamespace(WhisperModel=Mock())}):
    import listen


class Socket:
    headers = {"origin": "chrome-extension://test"}

    def __init__(self, live, summary):
        self.query_params = {"vi": str(int(live)), "summary": str(int(summary))}
        self.messages = asyncio.Queue()
        self.frames = asyncio.Queue()

    async def accept(self):
        pass

    async def receive(self):
        return await self.frames.get()

    async def send_json(self, message):
        await self.messages.put(message)

    async def send_text(self, text):
        await self.messages.put(text)

    async def next(self):
        return await asyncio.wait_for(self.messages.get(), 2)


class ModeTests(unittest.IsolatedAsyncioTestCase):
    async def test_original_without_api(self):
        await self.check_mode(False, False)

    async def check_mode(self, live, summary):
        ws = Socket(live, summary)
        ws.frames.put_nowait(dict(type="websocket.receive", text=json.dumps(
            dict(type="context", video="stream"))))
        for sample in [1000]*6 + [0]*10:
            ws.frames.put_nowait(dict(type="websocket.receive",
                                      bytes=sample.to_bytes(2, "little")*1600))
        def respond(request, timeout):
            data = json.loads(request.data)
            payload = json.loads(data["contents"][0]["parts"][0]["text"])
            self.assertEqual(payload["video"], "stream")
            is_summary = "transcript" in payload
            self.assertEqual(payload["transcript" if is_summary else "current"], "hello")
            text = "summary" if is_summary else "translated"
            return io.BytesIO(json.dumps(dict(candidates=[dict(content=dict(parts=[dict(text=text)]))])).encode())

        self.assertEqual(listen.SUMMARY_SECONDS, 180)
        with patch.multiple(listen, origin=ws.headers["origin"], SUMMARY_SECONDS=.25,
                            has_speech=lambda window: any(window[-3200:]),
                            recognize=lambda *_: "hello"), patch.multiple(
                                translation, KEY="dummy", GROQ_KEY="", CF_TOKEN="", urlopen=Mock(side_effect=respond)):
            worker = asyncio.create_task(listen.listen(ws, "en"))
            try:
                if live:
                    self.assertEqual((await ws.next())["text"], "translated")
                elif not summary:
                    self.assertEqual(await ws.next(), "hello")
                if summary:
                    first = (await ws.next())["summary"]
                    self.assertEqual(first["text"], "summary")
                    self.assertEqual(first["end"]-first["start"], 250)
                    silent = (await ws.next())["summary"]
                    self.assertEqual(first["end"], silent["start"])
                    self.assertNotEqual(first["text"], silent["text"])
                else:
                    await asyncio.sleep(.35)
                    self.assertTrue(ws.messages.empty())
                self.assertEqual(translation.urlopen.call_count, int(summary)+int(live))
            finally:
                ws.frames.put_nowait(dict(type="websocket.disconnect"))
                await worker

    async def test_summary_retries_same_window_once_per_failure(self):
        lines = ["first"]
        context = translation.TranslationContext()
        context.video = "original"
        sent = asyncio.Queue()
        calls = []

        async def respond(text, language, snapshot, *, summary):
            calls.append((text, snapshot.video, summary))
            if len(calls) == 1:
                context.video = "changed"
                lines.append("second")
                raise TimeoutError()
            if len(calls) == 2:
                return text, "temporary failure"
            return "summary of " + text, ""

        with patch.multiple(listen, SUMMARY_SECONDS=.1, SUMMARY_RETRY_DELAYS=(.001, .001)), \
                patch.object(translation, "caption", respond):
            worker = asyncio.create_task(listen.summarize_segments(lines, "en", context, sent.put))
            try:
                first = (await asyncio.wait_for(sent.get(), 1))["summary"]
                second = (await asyncio.wait_for(sent.get(), 1))["summary"]
                self.assertEqual(first["text"], "summary of first")
                self.assertEqual(second["text"], "summary of second")
                self.assertEqual(first["end"], second["start"])
                self.assertEqual(calls, [("first", "original", True)] * 3 +
                                 [("second", "changed", True)])
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    async def test_summary_retry_limit_and_cooldown(self):
        ctx = translation.TranslationContext()
        ctx.status = {"retryAt": (listen.time.time() + 20) * 1000}
        with patch.object(translation, "caption", new=AsyncMock(return_value=("raw", "error"))) as call, \
                patch.object(listen.asyncio, "sleep", new=AsyncMock()) as sleep:
            result = await listen.summarize_with_retry("raw", "en", ctx)
            self.assertEqual(call.await_count, 4)
            self.assertEqual(sleep.await_count, 3)
            self.assertGreater(sleep.await_args_list[0].args[0], 19)
            self.assertEqual(sleep.await_args_list[-1].args[0], 30)
            self.assertNotIn("raw", result)

    def test_sentence_endings(self):
        for lang, fragment, complete in [
            ("en", "She left because", "She left because it was late."),
            ("ja", "雨が降ったので", "雨が降ったので帰りました。"),
            ("ko", "비가 오는데", "집에 갑니다"),
            ("zh", "因为", "因为下雨，所以我回家了。"),
        ]:
            with self.subTest(lang=lang):
                self.assertFalse(listen.sentence_complete(fragment, lang, 5))
                self.assertTrue(listen.sentence_complete(complete, lang, 0))
        self.assertFalse(listen.sentence_complete("When we arrived,", "en", 5))
        self.assertTrue(listen.sentence_complete("We are ready", "en", 5))
        self.assertFalse(listen.sentence_complete("We are ready", "en", 0))

    async def test_original_grows_without_duplicate_translation(self):
        for language, words, expected in [
            ("en", ["I left because", "it was late."], "I left because it was late."),
            ("ja", ["雨が降ったので", "帰りました。"], "雨が降ったので帰りました。"),
            ("zh", ["因为", "下雨了。"], "因为下雨了。"),
            ("ko", ["비가 오는데", "집에 갑니다."], "비가 오는데 집에 갑니다."),
        ]:
            ws = Socket(True, True)
            ws.query_params["original"] = "1"
            jobs, chunks, lines = asyncio.Queue(), asyncio.Queue(), []
            detector = listen.SpeechChunks()
            with patch.object(listen, "recognize", side_effect=words):
                worker = asyncio.create_task(listen.process_audio(
                    ws, chunks, language, jobs, ws.send_json, lines, detector))
                try:
                    chunks.put_nowait((bytes(32000), 5, 10, False))
                    first = await ws.next()
                    self.assertTrue(jobs.empty())
                    chunks.put_nowait((bytes(32000), 0, 20, False))
                    second = await ws.next()
                    self.assertEqual(first["id"], second["id"])
                    self.assertEqual(first["started"], second["started"])
                    self.assertEqual(second["original"], expected)
                    chunks.put_nowait((b"", 10, 30, False))
                    self.assertEqual(await asyncio.wait_for(jobs.get(), 1), (1, expected))
                    self.assertTrue(jobs.empty())
                    self.assertEqual(lines, words)
                finally:
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)

    async def test_merge_two_short_sentences(self):
        for lang, words, expected in [
            ("en", ["Yes.", "Why?"], "Yes. Why?"),
            ("ja", ["はい。", "何？"], "はい。何？"),
            ("ko", ["네.", "왜요?"], "네. 왜요?"),
            ("zh", ["好。", "走吧！"], "好。走吧！"),
            ("en", ["Oh wow", "I really like this."], "Oh wow I really like this."),
        ]:
            ws = Socket(True, False)
            ws.query_params["original"] = "1"
            jobs, chunks = asyncio.Queue(), asyncio.Queue()
            with patch.object(listen, "recognize", side_effect=words):
                worker = asyncio.create_task(listen.process_audio(
                    ws, chunks, lang, jobs, ws.send_json, detector=listen.SpeechChunks()))
                try:
                    chunks.put_nowait((bytes(32000), 5, 10, False))
                    first = await ws.next()
                    self.assertTrue(jobs.empty())
                    chunks.put_nowait((b"", 5, 11, False))
                    chunks.put_nowait((bytes(32000), 0, 21, False))
                    second = await ws.next()
                    self.assertEqual(first["id"], second["id"])
                    self.assertEqual(await asyncio.wait_for(jobs.get(), 1), (1, expected))
                    self.assertTrue(jobs.empty())
                finally:
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)

    def test_merge_threshold(self):
        for lang, short, longer in [
            ("en", "All right!", "I am ready."),
            ("ja", "そうです。", "そうですね。"),
            ("ko", "안녕 친구!", "안녕하세요!"),
            ("zh", "你好，世界！", "大家早上好！"),
        ]:
            self.assertTrue(listen.short_sentence(short, lang))
            self.assertFalse(listen.short_sentence(longer, lang))

    def test_already_paired_sentences(self):
        for lang, text in [("en", "Yes. No!"), ("zh", "好。走！"),
                           ("ja", "はい。何？"), ("ko", "네. 왜요?")]:
            self.assertFalse(listen.short_sentence(text, lang))

    def test_speech_limit_and_pause_events(self):
        detector = listen.SpeechChunks()
        with patch.object(listen, "has_speech", return_value=True):
            events = []
            for _ in range(70):
                event = detector.feed(bytes(3200))
                if event:
                    events.append(event)
                    if len(events) == 1:
                        detector.deadline = 70
            self.assertEqual([event[2] for event in events], [23, 46, 70])
            self.assertTrue(events[-1][3])
        with patch.object(listen, "has_speech", return_value=False):
            events = [detector.feed(bytes([125])*3200) for _ in range(12)]
            self.assertEqual([e[1] for e in events if e], [5, 10])

    async def test_failed_translation_merges_until_success(self):
        for lang, words, sep in [
            ("en", ["One.", "Two.", "Three.", "Four."], " "),
            ("ko", ["하나.", "둘.", "셋.", "넷."], " "),
            ("zh", ["一。", "二。", "三。", "四。"], ""),
            ("ja", ["一。", "二。", "三。", "四。"], ""),
        ]:
            jobs, sent = asyncio.Queue(), asyncio.Queue()
            replies = [(words[0], "quota"), TimeoutError(), ("combined", ""), ("next", "")]
            with patch.object(listen, "BATCH_WAIT", 0), patch.object(translation, "caption", AsyncMock(side_effect=replies)) as call:
                worker = asyncio.create_task(listen.translate_segments(
                    jobs, lang, sent.put, translation.TranslationContext()))
                try:
                    messages = []
                    for sequence, word in enumerate(words, 1):
                        jobs.put_nowait((sequence, word))
                        messages.append(await asyncio.wait_for(sent.get(), 1))
                    self.assertEqual([m["id"] for m in messages], [1, 2, 3, 4])
                    self.assertEqual(messages[2]["translatedCount"], 3)
                    for message in messages[:2]:
                        self.assertTrue(message["deferred"])
                        self.assertNotIn("text", message)
                    self.assertEqual([m["text"] for m in messages[2:]], ["combined", "next"])
                    self.assertEqual([c.args[0] for c in call.await_args_list],
                                     [words[0], sep.join(words[:2]), sep.join(words[:3]), words[3]])
                finally:
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)

    def test_noise_and_duplicate_filter(self):
        for noise in ("[Music]", "(applause)", "【掌声】", "[音楽]", "[박수]", "♪ ... ♫"):
            self.assertEqual(listen.clean_speech(noise), "")
        self.assertEqual(listen.clean_speech("[Music] Oh! [Applause]"), "Oh!")
        segment = types.SimpleNamespace(start=0, end=1, text=" Hey!")
        repeated = types.SimpleNamespace(start=1, end=2, text=" Hey!")
        with patch.object(listen.model, "transcribe", return_value=([segment, segment, repeated], None)):
            self.assertEqual(listen.recognize(bytes(3200), "en"), "Hey! Hey!")

    async def test_batch_waits_for_three_or_silence(self):
        jobs, ctx = asyncio.Queue(), translation.TranslationContext()
        jobs.put_nowait((1, "first"))
        self.assertEqual(await asyncio.wait_for(listen.collect_jobs(jobs, "en", ctx), .3), [(1, "first")])
        self.assertEqual((listen.BATCH_WAIT, listen.BATCH_PAUSE), (7, 30))
        jobs.put_nowait((2, "two"))
        task = asyncio.create_task(listen.collect_jobs(jobs, "en", ctx))
        await asyncio.sleep(.02)
        self.assertFalse(task.done())
        jobs.put_nowait((3, "three"))
        await asyncio.sleep(.02)
        self.assertFalse(task.done())
        jobs.put_nowait((4, "four"))
        self.assertEqual(len(await asyncio.wait_for(task, .3)), 3)
        jobs.put_nowait((4, "four"))
        task = asyncio.create_task(listen.collect_jobs(jobs, "en", ctx))
        await asyncio.sleep(.02)
        ctx.silence.set()
        self.assertEqual(await asyncio.wait_for(task, .3), [(4, "four")])
        for i in range(5, 9):
            jobs.put_nowait((i, str(i)))
        self.assertEqual(len(await listen.collect_jobs(jobs, "en", ctx)), 3)
        self.assertEqual(jobs.get_nowait()[0], 8)

    async def test_batch_timeout(self):
        jobs, ctx = asyncio.Queue(), translation.TranslationContext()
        ctx.first_batch = False
        jobs.put_nowait((2, "two"))
        jobs.put_nowait((3, "three"))
        with patch.object(listen, "BATCH_WAIT", .05):
            task = asyncio.create_task(listen.collect_jobs(jobs, "en", ctx))
            await asyncio.sleep(.01)
            self.assertFalse(task.done())
            self.assertEqual(len(await asyncio.wait_for(task, .3)), 2)

    async def test_bad_json_retries_once_as_group(self):
        jobs, sent = asyncio.Queue(), asyncio.Queue()
        for i in range(3):
            jobs.put_nowait((i, "word" + str(i)))
        replies = [('{"1":"A"}', ""), ('{"1":"A","2":"B","3":"C"}', "")]
        with patch.object(translation, "generate", AsyncMock(side_effect=replies)) as generate:
            task = asyncio.create_task(listen.translate_segments(
                jobs, "en", sent.put, translation.TranslationContext()))
            try:
                results = [await asyncio.wait_for(sent.get(), 1) for _ in range(3)]
                self.assertEqual(generate.await_count, 2)
                self.assertEqual([(r["id"], r["text"]) for r in results],
                                 [(0, "A"), (1, "B"), (2, "C")])
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_invalid_twice_carries_to_next(self):
        jobs, sent = asyncio.Queue(), asyncio.Queue()
        for i in range(4):
            jobs.put_nowait((i, str(i)))
        replies = [translation.InvalidBatch(), translation.InvalidBatch(), ("combined", "")]
        with patch.object(translation, "caption", AsyncMock(side_effect=replies)) as call:
            ctx = translation.TranslationContext()
            ctx.silence.set()
            task = asyncio.create_task(listen.translate_segments(jobs, "en", sent.put, ctx))
            try:
                results = [await asyncio.wait_for(sent.get(), 1) for _ in range(4)]
                self.assertEqual(call.await_count, 3)
                self.assertEqual(call.await_args.args[0], "0 1 2 3")
                self.assertEqual(results[-1]["translatedCount"], 4)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_live(self):
        await self.check_mode(True, False)

    async def test_summary(self):
        await self.check_mode(False, True)

    async def test_both(self):
        await self.check_mode(True, True)


if __name__ == "__main__":
    unittest.main()
