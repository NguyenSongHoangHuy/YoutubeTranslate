import asyncio
import sys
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


async def process_audio(ws, chunks, language, translate):
    while True:
        chunk = await chunks.get()
        try:
            text = await asyncio.to_thread(recognize, chunk, language)
        except Exception as exc:
            print("Whisper segment failed:", type(exc).__name__, file=sys.stderr)
            continue
        if not text:
            continue
        if not translate:
            await ws.send_text(text)
            continue
        try:
            result, warning = await translation.caption(text, language)
        except Exception as exc:
            print("Translation failed:", type(exc).__name__, file=sys.stderr)
            result, warning = text, "Lỗi dịch tạm thời. Đang hiện lời gốc."
        await ws.send_json({"text": result, "warning": warning})

@app.websocket("/listen/{language}")
async def listen(ws: WebSocket, language: Literal["en", "ja", "ko"]):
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
    worker = asyncio.create_task(process_audio(ws, chunks, language, translate))
    pending = bytearray()
    quiet = 0
    try:
        while True:
            data = await ws.receive_bytes()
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
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8765)

