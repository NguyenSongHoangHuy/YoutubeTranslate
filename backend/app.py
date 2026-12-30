import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager

import numpy as np
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from faster_whisper import WhisperModel
from google import genai

load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("youtube-ai-translator")

WINDOW_SECONDS = 5
HOP_SECONDS = 4
SAMPLE_RATE = 16000
MODEL = None
GEMINI = None
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global MODEL, GEMINI
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is missing. Set it in backend/.env before starting the service."
        )

    model_name = os.getenv("WHISPER_MODEL", "base")
    device = os.getenv("WHISPER_DEVICE", "cpu")
    compute_type = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
    logger.info("Loading Faster-Whisper model '%s' on %s.", model_name, device)
    MODEL = WhisperModel(model_name, device=device, compute_type=compute_type)
    GEMINI = genai.Client(api_key=api_key)
    yield


app = FastAPI(title="YouTube AI Translator local service", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"ok": MODEL is not None and GEMINI is not None}


def transcribe_audio(audio: np.ndarray):
    segments, info = MODEL.transcribe(
        audio,
        language=None,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    return [
        {
            "start": float(segment.start),
            "end": float(segment.end),
            "source": segment.text.strip(),
        }
        for segment in segments
        if segment.text.strip()
    ], info.language


def translate_batch(pieces):
    numbered_text = "\n".join(
        f"{index}\t{piece['source']}" for index, piece in enumerate(pieces, start=1)
    )
    prompt = (
        "Translate each numbered speech transcript into natural Vietnamese. "
        "Keep names and meaning accurate. Return exactly one line per input in the "
        "format NUMBER<TAB>TRANSLATION, with no introduction or extra lines.\n\n"
        f"{numbered_text}"
    )
    response = GEMINI.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
    )
    if not response.text:
        raise RuntimeError("Gemini returned an empty translation.")

    translations = {}
    for line in response.text.splitlines():
        match = re.match(r"^\s*(\d+)\s*[\t.)-]\s*(.*?)\s*$", line)
        if match and match.group(2):
            translations[int(match.group(1))] = match.group(2)

    output = []
    for index, piece in enumerate(pieces, start=1):
        translation = translations.get(index)
        if not translation:
            raise RuntimeError(f"Gemini omitted translation for transcript item {index}.")
        output.append({**piece, "translation": translation})
    return output


async def process_window(websocket: WebSocket, raw_audio: bytes, time_offset: float):
    pcm = np.frombuffer(raw_audio, dtype="<i2").astype(np.float32) / 32768.0
    pieces, language = await asyncio.to_thread(transcribe_audio, pcm)
    pieces = [
        {
            **piece,
            "start": round(time_offset + piece["start"], 2),
            "end": round(time_offset + piece["end"], 2),
        }
        for piece in pieces
        if piece["start"] >= 0.85
    ]
    if not pieces:
        return

    translated = await asyncio.to_thread(translate_batch, pieces)
    for caption in translated:
        caption["language"] = language
        await websocket.send_json({"type": "caption", "caption": caption})


@app.websocket("/ws")
async def audio_stream(websocket: WebSocket):
    await websocket.accept()
    pending = bytearray()
    window_bytes = WINDOW_SECONDS * SAMPLE_RATE * 2
    hop_bytes = HOP_SECONDS * SAMPLE_RATE * 2
    time_offset = 0.0

    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                return

            if message.get("bytes") is not None:
                pending.extend(message["bytes"])
                while len(pending) >= window_bytes:
                    chunk = bytes(pending[:window_bytes])
                    del pending[:hop_bytes]
                    await process_window(websocket, chunk, time_offset)
                    time_offset += HOP_SECONDS
            elif message.get("text") == '{"type":"stop"}':
                minimum_bytes = int(SAMPLE_RATE * 0.5) * 2
                if len(pending) >= minimum_bytes:
                    await process_window(websocket, bytes(pending), time_offset)
                await websocket.send_json({"type": "stopped"})
                return
    except WebSocketDisconnect:
        return
    except Exception as error:
        logger.exception("Audio transcription/translation failed.")
        try:
            await websocket.send_json({"type": "error", "message": str(error)})
        except WebSocketDisconnect:
            pass
