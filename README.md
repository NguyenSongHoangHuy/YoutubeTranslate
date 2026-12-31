# YouTube AI Translator · Nhận diện lời thoại

1. Whisper tự chạy qua Chrome Native Messaging. Không cần mở Start-Whisper.cmd.
2. Tải lại tiện ích tại chrome://extensions và tải lại trang YouTube hoặc Instagram.
3. Bật âm thanh video, chọn tiếng Anh, tiếng Nhật, tiếng Hàn hoặc tiếng Trung, phát video và nhấn Bắt đầu thu âm.
4. Chữ gốc xuất hiện gần đáy video sau khoảng nghỉ hoặc mỗi 4 giây cộng thời gian xử lý.
   Dừng thu trước khi đổi ngôn ngữ.

Âm thanh mono PCM 16 kHz đi qua WebSocket đến backend/listen.py trên máy.
Không cần Gemini. Đóng popup vẫn tiếp tục thu. Nhấn Dừng thu âm để ngắt.
Nếu cài trên máy mới, từ thư mục dự án chạy trong PowerShell với Python 3.12

    py -3.12 -m venv backend/.venv
    backend\.venv\Scripts\python.exe -m pip install faster-whisper fastapi "uvicorn[standard]"
    backend\.venv\Scripts\python.exe backend/listen.py

Lần đầu lệnh cuối tải Whisper Base. Sau khi tải xong, nhấn Ctrl+C.
Trên máy mới hoặc khi di chuyển dự án, cài tiện ích rồi chạy lệnh sau với ID từ chrome://extensions

    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Install-Whisper.ps1 -ExtensionId ID_CUA_BAN

Script đăng ký local.youtube_translate.whisper trong HKCU cho một ID.
Khi nhận diện, Chrome mở backend/native.cmd và kết nối qua cổng localhost tạm thời.
Dừng thu, đóng tab đang thu hoặc thoát Chrome sẽ giải phóng phiên Whisper.

<details>
<summary>Tài liệu các giai đoạn trước</summary>
# YouTube AI Translator · Giai đoạn 1

Dùng Chrome 116 trở lên. Tại chrome://extensions bật chế độ nhà phát triển,
tải thư mục chứa manifest.json hoặc nhấn Tải lại nếu đã cài.
Phát video YouTube, mở tiện ích và chọn **Bắt đầu thu âm**.
Tạm dừng video để kiểm tra mức tín hiệu trở về 0%, rồi phát tiếp.
Mở lại tiện ích và chọn **Dừng thu âm** để ngắt kết nối.

Mức tín hiệu biểu diễn RMS từ -60 đến 0 dBFS, không phải mức âm lượng
của trình phát. Tiện ích đo toàn bộ âm thanh tab, không lưu hay gửi dữ liệu.
Phiên bản này dùng monitor.js, không chạy backend hoặc hiển thị phụ đề.

<details>
<summary>Tài liệu phiên bản dịch cũ (đã tắt trong giai đoạn 1)</summary>
# YouTube AI Translator

A personal-use Chrome extension that captures audio from the active YouTube tab,
transcribes it locally with Faster-Whisper, and translates short transcript
segments into Vietnamese with Gemini. The extension shows translated captions
as an overlay on the video.

The local Python service requires internet access for Gemini and downloads the
selected Whisper model the first time it starts. Audio is sent from the
extension to `127.0.0.1`; transcript text is sent to Gemini. No audio files are
saved by this MVP.

## Requirements

- Google Chrome 116 or newer.
- Python 3.10 or newer.
- A Gemini API key.
- Internet for Gemini and the first Faster-Whisper model download.

## Start the local service (Windows PowerShell)

```powershell
cd backend
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
```

Put your Gemini API key in `backend/.env`, then run:

```powershell
uvicorn app:app --host 127.0.0.1 --port 8765
```

The initial start downloads the Whisper model. `base` is the default CPU model;
set `WHISPER_MODEL=small` in `.env` for improved recognition at the cost of
more memory and processing time. A compatible CUDA setup can use
`WHISPER_DEVICE=cuda` and an appropriate `WHISPER_COMPUTE_TYPE`.

Check that `http://127.0.0.1:8765/health` returns `{"ok":true}`.

## Load the Chrome extension

1. Open `chrome://extensions`.
2. Enable **Developer mode**.
3. Select **Load unpacked** and choose this project folder.
4. Open a YouTube video and start playback.
5. Click the extension icon, then **Bắt đầu dịch**. Click again to stop.

Capturing a tab temporarily reroutes its audio through the extension so it can
continue playing. The backend processes overlapping five-second audio windows;
translation therefore appears with a delay that depends on the computer and
network connection.

## Current MVP limits

- Captions are approximate and may repeat or omit words at audio-window
  boundaries.
- This version displays translated text; it does not generate dubbed speech.
- Keep the local service running while using the extension.
- The default Gemini model can be changed with `GEMINI_MODEL` in `.env`.

</details>

</details>



Groq dự phòng (tùy chọn) — Điền khóa từ https://console.groq.com/keys vào GROQ_API_KEY trong backend\.env rồi bắt đầu phiên thu mới. Khi mọi model Gemini đang chờ, Groq (openai/gpt-oss-20b) sẽ nhận văn bản lời thoại, bối cảnh và tối đa 3 cặp câu trước nếu có. Âm thanh vẫn được xử lý trên máy. Để trống khóa để tắt Groq.
