# May — đồng đội AI nói chuyện trong Valorant

App Windows nhỏ chạy cạnh Valorant: nghe voice chat của đội, lắng nghe khi được gọi **May**
(hoặc tên nhân vật, nickname của bạn), trả lời bằng giọng tiếng Việt phát thẳng qua mic ảo.
May **luôn tự nhận mình là AI**.

## Yêu cầu

- Windows 10/11, Valorant trên PC.
- Python 3.11+ (khuyến nghị 3.12).
- [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) (miễn phí) — tạo mic ảo cho May nói.
- Một API tương thích OpenAI (OpenAI, OpenRouter, Groq, proxy nội bộ…): chỉ cần **Base URL + API key**.

## Tải bản .exe (nhanh nhất, không cần cài Python)

Vào mục **Releases** của repo → tải `MayValorant.exe` → chép vào một thư mục riêng (vd `D:\May`) → nhấp đúp.
Hướng dẫn từng bước: **[HUONG-DAN.md](HUONG-DAN.md)**.

## Cài đặt từ mã nguồn (5 bước)

```powershell
git clone <repo> valorant-ai-teammate
cd valorant-ai-teammate
py -3.12 -m venv .venv
.\.venv\Scripts\activate
pip install -e ".[windows]"
```

## Chạy

1. Mở Valorant, vào **Settings → Audio → Voice Chat → Input Device** chọn `CABLE Output (VB-Audio Virtual Cable)`.
2. Mở terminal trong thư mục dự án, chạy:
   ```powershell
   .\.venv\Scripts\activate
   python -m vat
   ```
   Hoặc dùng `scripts\run.bat`.
3. Mở dashboard **http://127.0.0.1:8787** — nhập Base URL, API key, chọn model, bấm **Kiểm tra kết nối** rồi **Lưu cấu hình**.
4. Nhập tên nhân vật đang chơi, nickname của bạn, tên đồng đội (nếu muốn May gọi tên).
5. Bấm **Bắt đầu trận** để May chào và tự giới thiệu. Gọi "ê May …" để May trả lời.

Kiểm tra thiết bị trước khi chơi: `python -m vat --check` (hoặc `python scripts/setup_check.py`).

Muốn thử không cần âm thanh: `python -m vat --offline` (gõ chữ như đồng đội nói).

## Cách May hoạt động

- Nghe **2 nguồn**: tiếng game (loopback WASAPI) + mic thật của bạn.
- Cắt câu bằng VAD, gửi STT → kiểm tra có gọi tên May không → LLM trả JSON → bộ lọc danh tính → TTS stream.
- Trộn mic thật + giọng May vào `CABLE Input`; Valorant chọn `CABLE Output` làm mic.
- Nếu API thiếu endpoint STT/TTS: tự chuyển sang bản cục bộ — `faster-whisper` (STT) và `edge-tts` + `ffmpeg` (TTS). Hai thứ này **không cài sẵn** trong `.[windows]`; muốn dùng thì chạy thêm:
  ```powershell
  pip install faster-whisper edge-tts
  ```
  và cài `ffmpeg` (ví dụ `winget install ffmpeg` hoặc `pip install imageio-ffmpeg`) để giải mã MP3. Không cài thì app vẫn chạy, chỉ là khi API thiếu endpoint STT/TTS thì May không nghe/nói được — dashboard sẽ báo lỗi tiếng Việt chỉ rõ cách cài. `python -m vat --check` cho biết API của bạn có endpoint nào.

## Giới hạn & rủi ro — đọc trước khi dùng

- **Tiếng súng lẫn vào:** Valorant không tách voice khỏi SFX nên app nghe chung một luồng. Đã lọc bằng VAD + bandpass + ngưỡng nhưng vẫn có thể sót.
- **Riot không chính thức cho phép** phần mềm bên thứ ba can thiệp vào game. App không đọc bộ nhớ game, không auto-aim, mặc định không overlay, nhưng bơm tiếng vào mic ảo có thể bị xem là can thiệp. Chỉ dùng với bạn bè, tự chịu rủi ro tài khoản.
- **Overlay vẽ chữ/đồng hồ bom** (tắt mặc định): cửa sổ Tkinter nổi, không đụng tiến trình game, nhưng là can thiệp bên thứ ba — rủi ro cao hơn, tự cân nhắc. Xem mục 8 trong [HUONG-DAN.md](HUONG-DAN.md).
- **Quán net không có admin:** app tự chuyển sang chế độ tai nghe — May nói vào tai bạn, đồng đội không nghe, không cần cài VB-Cable. Muốn May nói vào voice chat vẫn cần VB-Cable + admin. Chi tiết mục 9 trong [HUONG-DAN.md](HUONG-DAN.md).
- **AI luôn tự nhận là AI** — không có chế độ giả làm người.
- **Mic có thể mất khi app tắt đột ngột:** bật `watchdog = true` (mặc định) để tiến trình phụ giữ mic → cable. Nếu tắt watchdog mà app crash, đổi mic game về thiết bị thật.
- **Không tự phát hiện round:** bấm "Round mới" trên dashboard để reset ngân sách nói; quên thì ngân sách tự nới theo thời gian.
- **Chi phí API:** dashboard hiện chi phí ước tính. Nhập **giá vào/ra** và **hạn mức USD** ngay trên dashboard (mục Gate); chạm hạn mức thì May ngừng trả lời (mic vẫn đi qua bình thường), nâng hạn mức là nói tiếp, không cần khởi động lại. Để 0 = không giới hạn.

## Cấu trúc

```
src/vat/             # mã nguồn
src/vat/audio/       # loopback, mic, VAD, mixer, echo guard, watchdog
src/vat/pipeline/    # gate, identity guard, brain, session, orchestrator, STT/TTS
src/vat/providers/   # OpenAI-compatible client + fake provider cho test
src/vat/ui/          # dashboard Starlette + HTML thuần
src/vat/pc_agent/    # PC Agent: cổng điều khiển cho trợ lý (cổng 8790, có token)
scripts/             # setup_check.py, build_exe.ps1, run.bat, start_pc_agent.bat, pc_ctl.py
tests/               # pytest
docs/                # thiết kế + kế hoạch triển khai
```

## Test

```powershell
pip install -e ".[dev]"
pytest -q
```

Các test chạy được trên mọi hệ điều hành (dùng provider/âm thanh giả). Phần thiết bị âm thanh thật do `python -m vat --check` kiểm tra trên Windows.

## Chạy file điều khiển để trợ lý kết nối, test và sửa ngay trên PC

Ngoài app May, dự án có **PC Agent** — một cổng nhỏ để trợ lý (AI) kết nối vào máy
Windows của bạn, đọc/sửa file dự án, chạy `pytest`, bật tắt app và xem log. Nhờ vậy
lỗi phát sinh trên máy thật (âm thanh, thiết bị, dashboard) có thể được sửa tại chỗ.

**File chạy:** `scripts\start_pc_agent.bat` (mở cổng điều khiển)
và `scripts\run.bat` (chạy app May).

```powershell
# Cài một lần (trong thư mục dự án)
py -3.12 -m venv .venv
.\.venv\Scripts\pip install -e ".[windows,dev,agent]"
```

1. Nháy đúp `scripts\start_pc_agent.bat`. Cửa sổ hiện địa chỉ, token và ghi token
   vào `agent_token.txt` (đã nằm trong `.gitignore`, không commit).
2. Gửi cho trợ lý một trong hai thứ:
   - **Trong LAN** (cùng Wi-Fi): chạy `scripts\start_pc_agent.bat --host 0.0.0.0`, gửi
     `http://<IP-máy>:8790` kèm token. Mở firewall cho cổng 8790 nếu Windows hỏi.
   - **Qua Internet**: mở đường hầm riêng (Cloudflare Tunnel / Tailscale) tới cổng
     8790 rồi gửi URL HTTPS + token. Không nên port-forward thẳng ra Internet.
3. Trợ lý dùng `scripts/pc_ctl.py` (hoặc gọi HTTP trực tiếp với header
   `x-agent-token`) để: `ls`, `read`, `write`, `patch`, `delete`, `run pytest`,
   `start`, `stop`, `logs`.

**Quyền hạn và an toàn:** agent chỉ thao tác trong thư mục dự án, chặn ghi vào
`.git`/`.venv`, chỉ cho chạy `python`, `pytest`, `pip` (không shell, không `rm`,
không `curl`), mặc định chỉ nghe `127.0.0.1` và mọi request (trừ `/health`) cần token.
Tắt agent bằng Ctrl+C hoặc `pc_ctl.py shutdown`; token nằm ở `agent_token.txt`.
Không chạy agent khi đang ở trong trận Valorant nếu không cần — tắt cửa sổ sau khi sửa xong.

## Đóng gói .exe

```powershell
.\scripts\build_exe.ps1
```

Tạo `dist\MayValorant.exe` + vẫn cần file `config.toml` cạnh nó (hoặc để mặc định).
