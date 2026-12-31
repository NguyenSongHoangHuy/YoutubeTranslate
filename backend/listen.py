import asyncio
import json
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
    return "".join(s.text for s in segments).strip()


async def process_audio(ws, chunks, language, jobs, send):
    preview = jobs is not None and ws.query_params.get("original") == "1"
    sequence = 0
    while True:
        chunk = await chunks.get()
        try:
            text = await asyncio.to_thread(recognize, chunk, language)
        except Exception as exc:
            print("Whisper segment failed:", type(exc).__name__, file=sys.stderr)
            continue
        if not text:
            continue
        if jobs is None:
            await ws.send_text(text)
            continue
        sequence += 1
        if preview:
            await send({"id": sequence, "original": text, "started": int(time.time() * 1000)})
        await jobs.put((sequence, text))


async def translate_segments(jobs, language, send, context):
    # One consumer keeps translations in speech order while Whisper runs ahead.
    while True:
        sequence, text = await jobs.get()
        try:
            result, warning = await translation.caption(text, language, context)
        except Exception as exc:
            print("Translation failed:", type(exc).__name__, file=sys.stderr)
            result, warning = text, "Lỗi dịch tạm thời. Đang hiện lời gốc."
        await send({"id": sequence, "text": result, "warning": warning,
                    "modelStatus": context.status if translation.configured() else None})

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
    if translate and not translation.configured():
        await ws.send_json({"warning": translation.MISSING})
    # Drain audio continuously so slow inference cannot stall WebSocket heartbeats.
    chunks = asyncio.Queue(maxsize=2)
    jobs = asyncio.Queue(maxsize=4) if translate else None
    lock = asyncio.Lock()

    async def send(message):
        async with lock:
            await ws.send_json(message)

    workers = [asyncio.create_task(process_audio(ws, chunks, language, jobs, send))]
    if translate:
        context = translation.TranslationContext()
        if translation.configured():
            await send({"modelStatus": context.status})
        workers.append(asyncio.create_task(translate_segments(jobs, language, send, context)))
    pending = bytearray()
    quiet = 0
    try:
        while True:
            frame = await ws.receive()
            if frame["type"] == "websocket.disconnect":
                return
            if frame.get("text") is not None:
                if translate:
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
            if len(data) != 3200:
                await ws.close(code=1003)
                return
            loud = np.max(np.abs(np.frombuffer(data, dtype="<i2").astype(np.int32))) > 200
            if not pending and not loud:
                continue
            pending.extend(data)
            quiet = 0 if loud else quiet + 1
            if len(pending) >= 32000 * 4 or (quiet >= 4 and len(pending) >= 32000):
                if chunks.full():
                    chunks.get_nowait()
                chunks.put_nowait(bytes(pending))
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

