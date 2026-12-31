import asyncio
import json
import re
import sys
import time
from pathlib import Path
import translation

origin = None
from typing import Literal

import numpy as np
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from faster_whisper import WhisperModel

app = FastAPI()
local_model = Path(__file__).resolve().parent / "model"
model = WhisperModel(str(local_model) if local_model.is_dir() else "base", device="cpu", compute_type="int8")


def recognize(audio, language):
    samples = np.frombuffer(audio, dtype="<i2").astype(np.float32) / 32768
    segments, _ = model.transcribe(
        samples, language=language, beam_size=1, vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 300},
        condition_on_previous_text=False,
    )
    parts = []
    previous = None
    for segment in segments:
        identity = (segment.start, segment.end, segment.text)
        if identity != previous:
            parts.append(segment.text)
        previous = identity
    return "".join(parts).strip()


SOUND_LABEL = re.compile(
    r"[\[（(【]\s*(?:music|bgm|applause|laughter|silence|noise|inaudible|"
    r"音楽|音樂|音乐|拍手|掌声|掌聲|笑い|笑声|笑聲|음악|박수|웃음)\s*[\]）)】]",
    re.IGNORECASE,
)


def clean_speech(text):
    text = SOUND_LABEL.sub(" ", text).strip(" ♫♪♬")
    return " ".join(text.split()) if any(c.isalnum() for c in text) else ""


SUMMARY_SECONDS = 180
SUMMARY_RETRY_DELAYS = (5, 15, 30)


async def summarize_with_retry(transcript, language, context):
    # The transcript and video context stay fixed across all retries for this window.
    for attempt, delay in enumerate((0, *SUMMARY_RETRY_DELAYS)):
        if attempt:
            retry_at = context.status.get("retryAt", 0) / 1000
            await asyncio.sleep(max(delay, retry_at - time.time()))
        try:
            result, warning = await translation.caption(
                transcript, language, context, summary=True
            )
        except Exception as exc:
            print("Summary failed:", type(exc).__name__, file=sys.stderr)
            continue
        if not warning and result and result.strip():
            return result.strip()
        if warning == translation.MISSING:
            return translation.MISSING
        if context.status.get("errorCode") in (400, 401, 403):
            return f"Không thể tóm tắt. API trả về lỗi HTTP {context.status['errorCode']}."
    return f"Không thể tóm tắt khoảng này sau {len(SUMMARY_RETRY_DELAYS)} lần thử lại."


async def summarize_segments(lines, language, context, send):
    # Keep the next window collecting while an API request is in flight.
    start = int(time.time() * 1000)
    deadline = time.monotonic()
    summary_context = translation.TranslationContext()
    summary_context.cooldowns = context.cooldowns
    summary_context.usage = context.usage
    while True:
        deadline += SUMMARY_SECONDS
        await asyncio.sleep(max(0, deadline - time.monotonic()))
        end = start + round(SUMMARY_SECONDS * 1000)
        transcript = "\n".join(lines)
        lines.clear()
        result = "Không có lời thoại được nhận diện."
        if transcript:
            summary_context.video = context.video
            try:
                # Finish before the next cut so a slow provider cannot merge windows.
                remaining = deadline + SUMMARY_SECONDS - time.monotonic()
                result = await asyncio.wait_for(
                    summarize_with_retry(transcript, language, summary_context), remaining
                )
            except asyncio.TimeoutError:
                result = "Chưa nhận được bản tóm tắt trước khi hết thời gian chờ."
        await send({"summary": {"start": start, "end": end, "text": result}})
        start = end


# PCM arrives in 100 ms frames. Look back far enough for Silero to identify
# speech even when a chunk begins in the middle of a word.
FRAME_BYTES = 3200
PAUSE = 5
LONG_PAUSE = 10
BATCH_PAUSE = 30  # 100 ms frames, independent of sentence segmentation
BATCH_WAIT = 7.0
MAX_FRAMES = 70


def has_speech(window):
    from faster_whisper.vad import get_speech_timestamps

    samples = np.frombuffer(window, dtype="<i2").astype(np.float32) / 32768
    spans = get_speech_timestamps(samples, min_silence_duration_ms=64, speech_pad_ms=0)
    return bool(spans and spans[-1]["end"] > len(samples) - 1600)


class SpeechChunks:
    def __init__(self):
        self.window = bytearray()
        self.audio = bytearray()
        self.tick = 0
        self.quiet = LONG_PAUSE
        self.deadline = None

    def feed(self, data):
        self.tick += 1
        self.window.extend(data)
        del self.window[:-8 * FRAME_BYTES]
        speaking = has_speech(self.window)
        if speaking:
            if not self.audio and self.quiet >= PAUSE:
                # Recover the onset before the detector crossed its threshold.
                self.audio.extend(self.window[-3 * FRAME_BYTES:-FRAME_BYTES])
            self.quiet = 0
        else:
            self.quiet += 1
        if speaking or self.audio:
            self.audio.extend(data)
        forced = self.deadline is not None and self.tick >= self.deadline
        frames = len(self.audio) // FRAME_BYTES
        # Prefer a short break over cutting mid-word near the 2.3 s boundary.
        near_deadline = self.deadline is not None and self.deadline - self.tick <= 4
        chunk_ready = frames >= 23 and not near_deadline
        if (forced or self.quiet in (PAUSE, LONG_PAUSE) or chunk_ready
                or (frames >= 20 and self.quiet >= 2)):
            chunk = bytes(self.audio)
            self.audio.clear()
            if forced:
                self.deadline = None
            return chunk, self.quiet, self.tick, forced
        return None


UNFINISHED = {
    "en": r"\b(?:a|an|the|and|but|or|because|if|when|although|that|which|to|of|for|with|my|your|his|her|their|i|he|she|we|they|is|are|was|were)$",
    "ja": r"(?:ので|けれど|けど|ながら|そして|しかし|例えば|について|を|が|に|は|と)$",
    "ko": r"(?:그래서|그리고|하지만|때문에|는데|지만|하면|면서|거나|을|를|은|는)$",
    "zh": r"(?:因为|因為|所以|但是|虽然|雖然|如果|然后|然後|而且|为了|為了|这个|這個|的|和|在)$",
}


def short_sentence(text, language):
    # Whisper may already have returned two sentences in the same chunk.
    if re.search(r"[.!?。！？]+[”’」』）)]*\s*[^\W_]", text):
        return False
    if language == "en":
        return len(re.findall(r"[^\W_]+(?:['’-][^\W_]+)*", text)) <= 2
    return sum(char.isalnum() for char in text) <= 4


def sentence_complete(text, language, quiet):
    phrase = text.rstrip(' ”’"」』）)]')
    stem = phrase.rstrip(".!?。！？…").rstrip()
    if not stem:
        return False
    if phrase.endswith(("...", "…", ",", "，", "、", ":", "：", "-", "—")):
        return False
    if phrase.endswith(("!", "?", "！", "？")):
        return True
    if re.search(UNFINISHED[language], stem, re.IGNORECASE) and stem != "こんにちは":
        return False
    if phrase.endswith((".", "。")):
        return True
    if language == "ja" and stem.endswith(("です", "ます", "でした", "ました", "ません")):
        return True
    if language == "ko" and stem.endswith(("니다", "세요", "어요", "아요", "해요")):
        return True
    return quiet >= PAUSE


async def process_audio(ws, chunks, language, jobs, send, lines=None, detector=None):
    preview = jobs is not None and ws.query_params.get("original") == "1"
    sequence = 0
    pending = ""
    first = ""
    limit = 0
    separator = "" if language in ("ja", "zh") else " "
    while True:
        chunk, quiet, tick, forced = await chunks.get()
        text = ""
        if chunk:
            try:
                text = clean_speech(await asyncio.to_thread(recognize, chunk, language))
            except Exception as exc:
                print("Whisper segment failed:", type(exc).__name__, file=sys.stderr)
        if text and lines is not None:
            lines.append(text)
        if jobs is None:
            if text and lines is None:
                await ws.send_text(text)
            continue
        if text:
            if not pending:
                sequence += 1
                started = int(time.time() * 1000)
                limit = tick - len(chunk) // FRAME_BYTES + MAX_FRAMES
                detector.deadline = limit
            pending = pending + separator + text if pending else text
            if preview:
                await send({"id": sequence, "original": pending, "started": started})
        if not pending:
            continue
        if not (forced or tick >= limit or quiet >= LONG_PAUSE):
            if pending == first or not sentence_complete(pending, language, quiet):
                continue
            if not first and short_sentence(pending, language):
                first = pending
                continue
        detector.deadline = None
        await jobs.put((sequence, pending))
        pending = first = ""


async def collect_jobs(jobs, language, context):
    first = await jobs.get()
    batch = [first]
    immediate = context.first_batch
    context.first_batch = False
    if context.cached(first[1], language) is not None:
        return batch
    deadline = time.monotonic() + BATCH_WAIT
    while len(batch) < 3:
        if not jobs.empty():
            batch.append(jobs.get_nowait())
            continue
        remaining = deadline - time.monotonic()
        if immediate or remaining <= 0 or context.silence.is_set():
            break
        next_job = asyncio.create_task(jobs.get())
        pause = asyncio.create_task(context.silence.wait())
        try:
            done, _ = await asyncio.wait((next_job, pause), timeout=remaining,
                                         return_when=asyncio.FIRST_COMPLETED)
            if next_job in done:
                batch.append(next_job.result())
            if pause in done or not done:
                break
        finally:
            next_job.cancel()
            pause.cancel()
            await asyncio.gather(next_job, pause, return_exceptions=True)
    return batch


async def translate_segments(jobs, language, send, context):
    carry = ""
    carried = 0
    separator = "" if language in ("ja", "zh") else " "
    while True:
        group = await collect_jobs(jobs, language, context)
        sources = [text for _, text in group]
        if carry:
            sources[0] = carry + separator + sources[0]
        single = len(group) == 1
        for attempt in range(2):
            try:
                result, warning = await translation.caption(
                    sources[0] if single else sources, language, context
                )
            except translation.InvalidBatch:
                # Retry the whole batch once, never fan out into individual calls.
                if attempt == 0:
                    continue
                result, warning = "", "Bản dịch nhóm không đúng định dạng."
            except Exception as exc:
                print("Translation failed:", type(exc).__name__, file=sys.stderr)
                result, warning = "", "Lỗi dịch tạm thời."
            if warning or not result:
                carry = separator.join(sources)
                carried += len(group)
                for sequence, _ in group:
                    await send({"id": sequence, "deferred": True, "warning": warning,
                                "modelStatus": context.status})
                break
            carry = ""
            for (sequence, _), value in zip(group, [result] if single else result):
                await send({"id": sequence, "text": value, "translatedCount": 1 + carried, "warning": "",
                            "modelStatus": context.status})
                carried = 0
            break


@app.websocket("/listen/{language}")
async def listen(ws: WebSocket, language: Literal["en", "ja", "ko", "zh"]):
    if not ws.headers.get("origin", "").startswith("chrome-extension://"):
        await ws.close()
        return
    if origin and ws.headers.get("origin", "").rstrip("/") != origin:
        await ws.close()
        return
    await ws.accept()
    translate = ws.query_params.get("vi") == "1" and bool(origin)
    summarize = ws.query_params.get("summary") == "1" and bool(origin)
    if (summarize or translate) and not translation.configured():
        await ws.send_json({"warning": translation.MISSING})
    # Drain audio continuously so slow inference cannot stall WebSocket heartbeats.
    chunks = asyncio.Queue(maxsize=8)
    detector = SpeechChunks() if translate else None
    jobs = asyncio.Queue(maxsize=4) if translate else None
    lock = asyncio.Lock()

    context = translation.TranslationContext()
    if ws.query_params.get("quota") == "1" and origin:
        await ws.send_json({"models": translation.available_models()})

    async def send(message):
        async with lock:
            if context.usage:
                message["usage"] = context.usage.copy()
                context.usage.clear()
            await ws.send_json(message)

    lines = [] if summarize else None
    workers = [asyncio.create_task(process_audio(ws, chunks, language, jobs, send, lines, detector))]
    if summarize:
        workers.append(asyncio.create_task(summarize_segments(lines, language, context, send)))
    if translate:
        workers.append(asyncio.create_task(translate_segments(jobs, language, send, context)))
    pending = bytearray()
    quiet = 0
    try:
        while True:
            frame = await ws.receive()
            if frame["type"] == "websocket.disconnect":
                return
            if frame.get("text") is not None:
                if translate or summarize:
                    try:
                        context.update(json.loads(frame["text"]))
                    except json.JSONDecodeError:
                        pass
                continue
            data = frame["bytes"]
            for worker in workers:
                if worker.done():
                    await worker
                    return
            if len(data) != FRAME_BYTES:
                await ws.close(code=1003)
                return
            if detector is not None:
                event = detector.feed(data)
                if detector.quiet >= BATCH_PAUSE:
                    context.silence.set()
                else:
                    context.silence.clear()
                if event is not None:
                    if chunks.full():
                        chunks.get_nowait()
                    chunks.put_nowait(event)
                continue
            loud = np.max(np.abs(np.frombuffer(data, dtype="<i2").astype(np.int32))) > 200
            if not pending and not loud:
                continue
            pending.extend(data)
            quiet = 0 if loud else quiet + 1
            if len(pending) >= 32000 * 4 or (quiet >= 4 and len(pending) >= 32000):
                if chunks.full():
                    chunks.get_nowait()
                chunks.put_nowait((bytes(pending), quiet, 0, False))
                pending.clear()
                quiet = 0
    except WebSocketDisconnect:
        return
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8765)

