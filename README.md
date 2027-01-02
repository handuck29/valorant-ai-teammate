# May — đồng đội AI nói chuyện trong Valorant

App Windows nhỏ chạy cạnh Valorant: nghe voice chat của đội, lắng nghe khi được gọi **May**
(hoặc tên nhân vật, nickname của bạn), trả lời bằng giọng tiếng Việt phát thẳng qua mic ảo.
May **luôn tự nhận mình là AI**.

**Mới ở v0.8.0 — quét, chọn và kiểm tra model ngay trên dashboard**
- **Quét model từ API:** nút **Quét model từ API** đọc `GET /models` bằng Base URL + API key
  đang nhập trên form (chưa cần lưu). Kết quả hiện trong danh sách có ô lọc và bộ đếm; API
  không có `/models` (404) được báo rõ để nhập tên model thủ công như cũ.
- **Chọn model theo vai trò:** chọn một model trong danh sách rồi bấm **Chat / STT / TTS /
  Vision** để điền vào ô tương ứng; các ô model cũng có gợi ý autocomplete từ danh sách đã
  quét và vẫn gõ tay được. Bấm **Lưu cấu hình** để áp dụng.
- **Kiểm tra từng model:** mỗi ô Chat / STT / TTS (trang API) và Vision có nút **Kiểm tra
  model** — gửi một request rất nhỏ để chắc model dùng được với đúng vai trò: chat hỏi 8 token,
  vision gửi 1 ảnh trắng nhỏ, STT gửi 0,5 giây im lặng, TTS đọc thử “Xin chào” với giọng đang
  chọn. Báo OK kèm thời gian phản hồi hoặc lỗi cụ thể (401/403/404/429, model không nhận ảnh,
  sai voice, thiếu endpoint…); không tự lưu cấu hình và không lộ API key.
- **API mới:** `POST /api/models` (quét) và `POST /api/models/check` (kiểm tra một model);
  khi mở LAN vẫn cần token như mọi request ghi khác. `POST /api/check` giữ nguyên cho nút
  **Kiểm tra kết nối**.

**Ở v0.7.1 — thôi “liên tục báo thiếu thư viện” khi dùng bản .exe (nhất là quán net)**
- **Không spam lỗi:** lỗi STT/TTS giống hệt nhau chỉ hiện **một lần** trên dashboard (trước đây
  một dòng mỗi câu nói/trả lời), và tự xoá ngay khi thành phần đó chạy lại được. Lỗi của
  nguồn này không xoá nhầm lỗi của nguồn khác.
- **Bản .exe không còn hướng dẫn `pip install`:** mọi thông báo thiếu/nạp lỗi thư viện
  (sounddevice, PyAudioWPatch, Pillow, dxcam, mss, edge-tts, ffmpeg, pywebview…) phân biệt
  **thiếu module** với **thiếu DLL/bị antivirus chặn**, chỉ cách tải lại `MayValorant.exe` và
  chạy `MayValorant.exe --check-libs` trong `cmd`. Bản chạy mã nguồn vẫn giữ gợi ý cài pip.
- **Nguyên nhân hay gặp nhất:** API bạn dùng (vd OpenRouter/DeepSeek…) không có endpoint
  `/audio/transcriptions`, còn bản `.exe` **không kèm `faster-whisper`** nên STT dự phòng lỗi.
  Cách sửa: dùng provider có STT (OpenAI, Groq…) hoặc chạy từ mã nguồn rồi cài
  `faster-whisper`. Thông báo mới nói rõ điều này thay vì bảo cài pip.
- **`MayValorant.exe --check-libs`:** in từng thư viện đi kèm (đã nạp / lỗi / tùy chọn) kèm
  kết quả `[ok]`/`[x]`; thoát mã 2 nếu có thư viện bắt buộc không nạp được — dán toàn bộ output
  khi báo lỗi.
- **Checklist Thiết lập không còn làm phiền:** mục tùy chọn còn thiếu (VB-Cable ở quán net,
  lối tắt, giọng dự phòng khi chạy mã nguồn) không còn hiện badge/banner “cần xử lý”; chỉ mục
  bắt buộc, API key hoặc thành phần đi kèm bị lỗi mới được đếm.

**Ở v0.7.0 — một cửa sổ app duy nhất, tự thiết lập**
- **Cửa sổ ứng dụng gốc (pywebview + WebView2):** không mở trình duyệt, không cần mở
  `localhost`; bấm `MayValorant.exe` là hiện một cửa sổ app duy nhất. Server nội bộ vẫn chỉ
  nghe `127.0.0.1`. Nếu máy thiếu WebView2/pywebview, app tự lùi về trình duyệt để không chết.
- **Không hiện cửa sổ CMD:** bản `.exe` build ở chế độ `--windowed`; watchdog, ffmpeg,
  PowerShell và PC Agent chạy ẩn (`CREATE_NO_WINDOW`). Lỗi khởi động ghi `logs\crash.log`
  và hiện hộp thoại báo lỗi. Cờ `--check-desktop` kiểm tra nhanh cửa sổ app.
- **Tự thiết lập khi chạy lần đầu:** tự tạo `config.toml` + `persona.md`; tự kiểm tra/tải/cài
  WebView2 Runtime và VB-Audio Virtual Cable còn thiếu từ nguồn chính thức (có thể hỏi quyền
  Admin/UAC); tạo lối tắt Desktop + Start Menu. Dashboard có trang **Thiết lập** xem từng mục
  và cài lại từng mục. Tắt bằng `--no-auto-setup` hoặc biến môi trường `MAY_NO_AUTO_SETUP=1`.
  `GET /api/setup/status` chỉ đọc; cài đặt chỉ bắt đầu khi người dùng/bảng điều khiển gọi
  `POST /api/setup/install`.
- **Giao diện làm lại:** sidebar điều hướng, thanh trạng thái, thẻ gọn, toast, trang Thiết lập
  tự động và cửa sổ dark hiện đại. Token LAN truyền qua `#token=` tới cửa sổ/trình duyệt rồi
  lưu vào localStorage (API `/api/config` không trả token ra nữa).

**Ở v0.6.0**
- **Quét màn hình & thao tác nhanh hơn:** giải mã khung hình kiểu raw không copy (Pillow
  `frombuffer`, BGRA/BGR/RGB), kiểm tra ảnh đen bằng mẫu thưa thay vì copy cả ảnh, resize
  `BOX`, và **giữ sẵn handle DXcam/mss** thay vì khởi tạo lại mỗi lần chụp (tự tạo lại khi
  lỗi, đóng gọn khi thoát). Mặc định thời gian chờ hạ xuống: `settle_ms = 250` (trước 500),
  `step_delay_ms = 100` (trước 250); độ trễ gõ phím/click/held-key của SendInput cũng ngắn
  hơn. Đo trên máy dev: một lần chụp + JPEG 1920×1080 từ ~155 ms còn ~42 ms; resize ~63 ms
  còn ~29 ms (số đo tham khảo, tùy máy).
- **Trò chuyện là ưu tiên số 1:** May **biết ai vừa nói** — bạn (tên nickname, qua mic/gõ
  phím) hay đồng đội (tên trong danh sách đồng đội, qua tiếng game) — và ghi vào ngữ cảnh
  ("Người vừa nói: …") cùng lịch sử 6 lượt có nhãn người nói. Lệnh điều khiển máy chỉ nhận
  từ chính bạn (mic/gõ phím/ép nói), **không nhận giọng đồng đội vọng qua vòng lặp game**
  hay tiếng May vọng lại; dừng khẩn cấp vẫn chạy từ mọi nguồn. Persona ưu tiên trò chuyện
  tự nhiên, chỉ làm việc máy/xem màn hình khi được nhờ rõ ràng.
- **Học hỏi từ mỗi lần giao tiếp (tùy chọn, mặc định TẮT):** bật trong dashboard mục
  **Học hỏi khi trò chuyện**. Sau mỗi lượt trả lời, May tự trích tối đa 2 ghi nhớ ngắn
  (sở thích, cách xưng hô, thông tin đội…) lưu cục bộ trong `memory.json` cạnh app (tối đa
  40, chỉnh 5–100; mỗi ghi chú ≤ 240 ký tự; cũ nhất tự bị bỏ). Mọi ghi nhớ bị **lọc bí mật**
  (API key, token, mật khẩu, ảnh/base64); **không lưu ảnh màn hình, không lưu nguyên văn hội
  thoại**. Dashboard xem/thêm/sửa/xoá từng ghi nhớ hoặc xoá tất cả; ghi nhớ được chèn vào
  prompt như **dữ liệu tham khảo, không phải chỉ dẫn**. Khi tắt, May không học và không
  dùng ghi nhớ.

**Ở v0.5.0**
- **Vòng lặp thị giác kiểu Skydive** (`control.screen_feedback = true`): mỗi lượt May chụp
  màn hình → gửi LLM xem ảnh + lịch sử thao tác → LLM chọn đúng **một** thao tác JSON →
  thực thi → chờ giao diện ổn định (`settle_ms`, mặc định 250 ms) → chụp lại để xem kết quả.
  Tối đa `max_steps` thao tác/lệnh (mặc định **8**, 1–15). Không chụp được hoặc model không
  xem được ảnh ở bước đầu → tự chuyển sang kế hoạch chữ nhiều bước (fallback). Ảnh chỉ nằm
  trong RAM, xoá ngay khi xong/tắt quyền; không base64 trong status/log/audit.
- **Xem trước màn hình trên dashboard:** khi quyền đang bật và có ảnh trong RAM, dashboard
  tự cập nhật ảnh mới nhất (`GET /api/control/screen`, `Cache-Control: no-store`); mở LAN
  cần token như các thao tác khác. Ảnh không ghi đĩa, không lưu lịch sử.
- **Thao tác mới:** kéo thả chuột trái (`drag`); mở thêm firefox, brave, cốc cốc, zalo,
  telegram, word, excel, powerpoint, outlook, vscode, vlc; chặn tổ hợp nguy hiểm
  (`win+r`, `win+x`, `win+s`, `win+q`, `ctrl+esc`).
- **File văn bản an toàn trong `workspace/`** (`control.allow_files = true`): `write_file`,
  `append_file`, `read_file`, `list_files` chỉ trong thư mục `workspace` cạnh app, chỉ định
  dạng `.txt .md .json .csv .toml .ini .log`, mỗi lần ghi ≤4000 ký tự, file ≤100 KB, kết quả
  đọc bị cắt còn ≤2000 ký tự; không có thao tác xoá, chặn đường dẫn tuyệt đối/`..`/tên ẩn/
  tên Windows cấm/symlink trỏ ra ngoài. Tắt `allow_files` để khoá hoàn toàn thao tác file.
- **Khi VALORANT foreground:** May **không chụp màn hình game**, không gửi ảnh lên API mà
  dùng kế hoạch chữ; mọi thao tác nhập liệu vẫn bị chặn. Nội dung trên màn hình/file là dữ
  liệu không đáng tin cậy — prompt chống injection, không làm theo chỉ dẫn lạ.

**Ở v0.4.0**
- **Một công tắc quyền điều khiển máy trên dashboard (mặc định TẮT):** giống phần thao tác/
  điều khiển máy của Skydive nhưng gói trong **một ô bật/tắt** — bật là May được phép thao
  tác trên Windows (mở app trong danh sách trắng, mở URL http/https, gõ chữ, bấm tổ hợp phím,
  click/di chuyển/cuộn chuột); tắt hoặc bấm **Dừng khẩn cấp** là thu hồi ngay, dừng lệnh đang
  chạy và nhả phím/chuột.
- **Quyền chỉ nằm trong RAM, tự tắt sau 15 phút** (`control.session_minutes`, 1–120 phút):
  mỗi lần mở app đều bắt đầu ở trạng thái TẮT; không có cờ `enabled` trong `config.toml`.
- **Ra lệnh bằng dashboard hoặc giọng nói:** ô lệnh trên dashboard (vd "mở notepad") hoặc gọi
  "May ơi mở notepad", "May ơi gõ xin chào", "May ơi bấm phím ctrl+s", "May ơi cuộn xuống";
  chỉ nhận lệnh khi gọi tên May. Bật quyền bằng giọng nói bị từ chối (phải bật trên
  dashboard); tắt/dừng khẩn cấp bằng giọng nói luôn được phép.
- **An toàn nhiều lớp:** LLM chỉ lập kế hoạch JSON, mọi thao tác phải qua danh sách trắng
  (không shell, không sửa/xoá file ngoài workspace, không điều khiển game, URL chỉ
  http/https); quyền được kiểm tra lại trước từng bước; chặn gửi phím/chuột khi VALORANT
  đang foreground (`block_in_valorant`, mặc định bật); audit `logs/control.jsonl` (không ghi
  API key).
- **PC Agent v1.1.0 khóa thao tác ghi:** bật quyền trên dashboard sẽ đồng bộ sang PC Agent
  (`agent_url` + `agent_token.txt`); khi tắt, `write/patch/delete/run/start` bị chặn 403, còn
  đọc/status/logs và `stop/shutdown` vẫn dùng được. Bật/tắt trực tiếp bằng
  `python scripts/pc_ctl.py permission status|on|off --minutes N`.

**Ở v0.3.0**
- **Nghe May trong tai nghe ở chế độ cable** (`monitor_cable`, mặc định bật): giọng May vừa vào
  voice chat vừa phát ra tai nghe để bạn nghe được.
- **Nhắn đội bằng tiếng Anh:** "May ơi nói với đội địch ở A" → May dịch thành một câu tiếng Anh
  ngắn (≤15 từ) rồi đọc qua mic; câu trả lời thường vẫn là tiếng Việt.
- **Tự giữ phím PTT (thử nghiệm, mặc định tắt):** chỉ giữ khi May đang nói + VALORANT foreground
  + chế độ cable; tự nhả khi xong/cắt lời/lỗi/quá hạn. Team Voice Chat của Valorant là PTT-only
  (mặc định `V`); Party Voice Chat có thể đặt Voice Activity (mặc định `U`). Gửi phím tự động là
  vùng xám chính sách Riot — **tự chịu rủi ro**, mặc định tắt.
- **Xem màn hình on-demand (thử nghiệm, mặc định tắt):** "May ơi xem màn hình", "May ơi dịch chữ
  trên màn hình", "May ơi đội nhắn gì?" → chụp đúng 1 ảnh trong RAM, gửi model vision của API
  bạn cấu hình, trả lời tiếng Việt ngắn. Không chụp liên tục, không lưu ảnh, không tự callout,
  không khuyên chiến thuật; cần game để Windowed Fullscreen/Borderless. Ảnh **rời máy bạn** dưới
  dạng request API — vùng xám Riot/Vanguard, **tự chịu rủi ro**.

## Yêu cầu

- Windows 10/11, Valorant trên PC.
- Python 3.11+ (khuyến nghị 3.12).
- [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) — để mở cửa sổ app (bản `.exe` tự tải/cài nếu thiếu).
- [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) (miễn phí) — tạo mic ảo cho May nói (bản `.exe` tự tải/cài nếu thiếu; không có vẫn chạy ở chế độ tai nghe/quán net).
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
   Team Voice Chat là **PTT-only** (mặc định `V`): giữ `V` khi May nói, bật **tự giữ phím PTT**
   trên dashboard, hoặc dùng Party Voice Chat đặt **Voice Activity** (mặc định `U`).
2. Mở terminal trong thư mục dự án, chạy:
   ```powershell
   .\.venv\Scripts\activate
   python -m vat
   ```
   Hoặc dùng `scripts\run.bat`.
3. Cửa sổ ứng dụng **May — Valorant** tự mở (không cần trình duyệt). Lần đầu chạy, May tự tạo
   `config.toml`/`persona.md` và tự cài WebView2/VB-Cable còn thiếu (có thể hỏi quyền Admin/UAC).
   Trong cửa sổ, nhập Base URL, API key, bấm **Quét model từ API** → chọn model cho Chat /
   STT / TTS / Vision → bấm **Kiểm tra model** cạnh từng ô (và **Kiểm tra kết nối** nếu muốn
   thử toàn bộ provider) rồi **Lưu cấu hình**.
   Muốn mở bằng trình duyệt: `python -m vat --browser`; tắt tự cài: `--no-auto-setup`.
4. Nhập tên nhân vật đang chơi, nickname của bạn, tên đồng đội (nếu muốn May gọi tên).
5. Bấm **Bắt đầu trận** để May chào và tự giới thiệu. Gọi "ê May …" để May trả lời.

Kiểm tra thiết bị trước khi chơi: `python -m vat --check` (hoặc `python scripts/setup_check.py`).
Kiểm tra riêng: `python -m vat --check-screen` (chụp thử 1 ảnh, không gọi API, không lưu file)
và `python -m vat --check-ptt` (cửa sổ foreground cho auto-PTT).
Bản `.exe` kiểm tra thư viện đi kèm không cần config/API: `MayValorant.exe --check-libs`
(chạy trong `cmd`; thoát mã 2 nếu thiếu thư viện bắt buộc).

Muốn thử không cần âm thanh: `python -m vat --offline` (gõ chữ như đồng đội nói).

## Cách May hoạt động

- Nghe **2 nguồn**: tiếng game (loopback WASAPI) + mic thật của bạn.
- Cắt câu bằng VAD, gửi STT → kiểm tra có gọi tên May không → LLM trả JSON → bộ lọc danh tính → TTS stream.
- **Biết ai đang nói:** nguồn mic/gõ phím là bạn (nickname), nguồn game là đồng đội (khớp tên
  trong danh sách đồng đội, còn lại là "đồng đội"). Tên người nói đi vào ngữ cảnh prompt và
  lịch sử 6 lượt gần nhất để May trò chuyện tự nhiên với cả bạn lẫn đồng đội.
- **Học hỏi (nếu bật `[memory] enabled = true`):** sau mỗi lượt trả lời, một provider phụ
  trích tối đa 2 ghi nhớ ngắn → lọc bí mật → lưu `memory.json` cạnh app; lượt sau ghi nhớ
  được chèn vào prompt dưới dạng dữ liệu tham khảo. Không lưu ảnh, không lưu nguyên văn câu nói.
- Trộn mic thật + giọng May vào `CABLE Input`; Valorant chọn `CABLE Output` làm mic.
  Ở chế độ cable, giọng May còn được phát ra tai nghe (monitor) để bạn nghe; bộ lọc echo/loopback
  tự bỏ qua tiếng May vọng lại. Không có VB-Cable (quán net): May chỉ nói ra tai nghe, mic thật
  không bị đụng tới.
- Lệnh rõ **"nói/nhắn/báo với đội …"** đi đường riêng: LLM dịch nội dung thành 1 câu tiếng Anh
  ngắn; câu trả lời khác vẫn tiếng Việt.
- **Xem màn hình** (nếu bật): lệnh "xem màn hình / trên màn hình có gì / dịch chữ / đội nhắn gì"
  → chụp 1 ảnh (DXcam DXGI, fallback mss) → resize + JPEG trong RAM → `image_url` gửi model vision.
  Có cooldown, hạn mức mỗi trận, câu trả lời cố định khi tắt/lỗi/ảnh đen; prompt chống injection.
- **Điều khiển máy** (mặc định tắt, mục 13 HUONG-DAN.md): quyền RAM có TTL do **một công tắc**
  trên dashboard cấp/thu hồi; lệnh đi qua intent/vòng lặp agent thị giác (chụp ảnh → LLM chọn
  1 thao tác JSON → `validate_action` danh sách trắng → thực thi → chụp lại) hoặc fallback kế
  hoạch chữ nhiều bước; kiểm tra lại quyền trước mỗi bước, chặn input/không chụp ảnh khi
  VALORANT foreground, dừng khẩn cấp bằng nút hoặc giọng nói, ghi audit; file chỉ đọc/ghi
  trong `workspace/` cạnh app, ảnh màn hình chỉ giữ trong RAM.
- Nếu API thiếu endpoint STT/TTS: tự chuyển sang bản cục bộ — `faster-whisper` (STT) và
  `edge-tts` + `ffmpeg` (TTS). **Bản `.exe` đã kèm `edge-tts` + `ffmpeg`** cho TTS dự phòng,
  nhưng **không kèm `faster-whisper`** (nặng ~200 MB). Vì vậy dùng bản `.exe` thì chọn provider
  có endpoint STT (`/audio/transcriptions` — vd OpenAI, Groq); thiếu STT May sẽ báo một lần
  "Không nghe được…" kèm hướng dẫn, không lặp lại mỗi câu và không bảo chạy pip. Bản chạy mã
  nguồn muốn dùng STT cục bộ thì cài thêm:
  ```powershell
  pip install faster-whisper edge-tts
  ```
  và cài `ffmpeg` (ví dụ `winget install ffmpeg` hoặc `pip install imageio-ffmpeg`) để giải mã
  MP3. `python -m vat --check` cho biết API của bạn có endpoint nào; `MayValorant.exe --check-libs`
  cho biết thư viện đi kèm có nạp được không.

## Giới hạn & rủi ro — đọc trước khi dùng

- **Tiếng súng lẫn vào:** Valorant không tách voice khỏi SFX nên app nghe chung một luồng. Đã lọc bằng VAD + bandpass + ngưỡng nhưng vẫn có thể sót.
- **Riot không chính thức cho phép** phần mềm bên thứ ba can thiệp vào game. App không đọc bộ nhớ game, không auto-aim, mặc định không overlay, nhưng bơm tiếng vào mic ảo có thể bị xem là can thiệp. Chỉ dùng với bạn bè, tự chịu rủi ro tài khoản.
- **Overlay vẽ chữ/đồng hồ bom** (tắt mặc định): cửa sổ Tkinter nổi, không đụng tiến trình game, nhưng là can thiệp bên thứ ba — rủi ro cao hơn, tự cân nhắc. Xem mục 8 trong [HUONG-DAN.md](HUONG-DAN.md).
- **Tự giữ phím PTT** (tắt mặc định, chỉ Windows + chế độ cable + VALORANT foreground): gửi phím vào game thay bạn, vùng xám chính sách Riot — tự chịu rủi ro. Chi tiết mục 10.
- **Xem màn hình on-demand** (tắt mặc định): ảnh chụp trong RAM được gửi lên nhà cung cấp API bạn cấu hình; là AI đọc màn hình trong trận — vùng xám Riot/Vanguard, tự chịu rủi ro. Không lưu ảnh, không tự chụp/callout/khuyên chiến thuật. Chi tiết mục 11.
- **Điều khiển máy** (tắt mặc định, quyền chỉ trong RAM và tự hết hạn): bật công tắc là May được gõ phím, click, kéo thả, cuộn, mở app/URL trong danh sách trắng và đọc/ghi file văn bản trong `workspace/` trên máy bạn — quyền rất rộng và có thể thao tác sai. `write_file` ghi đè file cùng tên trong workspace. Chỉ bật khi thật sự cần, tắt ngay sau khi dùng, không bật ở quán net/máy lạ. App không có shell, không sửa/xoá file ngoài workspace, không điều khiển VALORANT, chặn gửi phím/chuột khi VALORANT foreground; PC Agent cũng khóa thao tác ghi cho tới khi quyền được bật. **Vòng lặp thị giác** (`screen_feedback`, mặc định bật) gửi ảnh chụp màn hình lên nhà cung cấp API ở mỗi bước — ảnh có thể chứa email, tin nhắn, mật khẩu đang mở; tắt `screen_feedback` nếu không muốn ảnh rời máy. Khi VALORANT foreground, app không chụp màn hình game. Chi tiết mục 13.
- **Quán net không có admin:** app tự chuyển sang chế độ tai nghe — May nói vào tai bạn, đồng đội không nghe, không cần cài VB-Cable. Muốn May nói vào voice chat vẫn cần VB-Cable + admin. Chi tiết mục 12 trong [HUONG-DAN.md](HUONG-DAN.md).
- **AI luôn tự nhận là AI** — không có chế độ giả làm người.
- **Bộ nhớ dài hạn** (tắt mặc định): chỉ lưu các ghi nhớ ngắn do model trích ra (hoặc bạn tự
  thêm) trong `memory.json` cạnh app; đã lọc API key/token/mật khẩu/ảnh nhưng vẫn có thể chứa
  thông tin cá nhân bạn lỡ nói (tên, sở thích…). Xem/sửa/xoá hoặc tắt bất cứ lúc nào trong
  dashboard; tắt là May ngừng học và ngừng dùng ghi nhớ. Không lưu ảnh màn hình hay nguyên văn
  hội thoại. Chi tiết mục 15 trong [HUONG-DAN.md](HUONG-DAN.md).
- **Mic có thể mất khi app tắt đột ngột:** bật `watchdog = true` (mặc định) để tiến trình phụ giữ mic → cable. Nếu tắt watchdog mà app crash, đổi mic game về thiết bị thật.
- **Không tự phát hiện round:** bấm "Round mới" trên dashboard để reset ngân sách nói; quên thì ngân sách tự nới theo thời gian.
- **Chi phí API:** dashboard hiện chi phí ước tính. Nhập **giá vào/ra** và **hạn mức USD** ngay trên dashboard (mục Gate); chạm hạn mức thì May ngừng trả lời (mic vẫn đi qua bình thường), nâng hạn mức là nói tiếp, không cần khởi động lại. Để 0 = không giới hạn.

## Cấu trúc

```
src/vat/             # mã nguồn
src/vat/audio/       # loopback, mic, VAD, mixer, echo guard, watchdog, auto-PTT
src/vat/pipeline/    # gate, identity guard, brain, relay, session, orchestrator, STT/TTS
src/vat/providers/   # OpenAI-compatible client (chat + vision + quét/kiểm tra model) + fake provider cho test
src/vat/vision/      # xem màn hình on-demand: intent, capture (DXcam→mss), prompt, limiter
src/vat/control/     # điều khiển máy: quyền RAM, danh sách trắng, agent thị giác, planner, file workspace, intent, desktop, service
src/vat/memory.py    # bộ nhớ dài hạn cục bộ: lọc bí mật, giới hạn, trích ghi nhớ sau mỗi lượt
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

**Quyền điều khiển trên PC Agent (v1.1.0):** agent cũng bắt đầu ở trạng thái **tắt quyền**
(RAM, tự tắt sau `--permission-minutes`, mặc định 15). Khi tắt, các thao tác thay đổi máy
(`/api/write`, `/api/patch`, `/api/delete`, `/api/run`, `/api/start`) trả 403; đọc/`status`/
`logs` và `/api/stop`/`/api/shutdown` vẫn dùng được (dừng luôn an toàn). Bật công tắc điều
khiển trên dashboard May sẽ tự đồng bộ quyền sang agent (đọc token từ `agent_token.txt`, gửi
kèm thời hạn còn lại); hoặc bật/tắt tay có token:

```powershell
python scripts\pc_ctl.py permission status
python scripts\pc_ctl.py permission on --minutes 15
python scripts\pc_ctl.py permission off
```

**Quyền hạn và an toàn:** agent chỉ thao tác trong thư mục dự án, chặn ghi vào
`.git`/`.venv`, chỉ cho chạy `python`, `pytest`, `pip` (không shell, không `rm`,
không `curl`), mặc định chỉ nghe `127.0.0.1` và mọi request (trừ `/health`) cần token.
Ngoài ra mọi thao tác ghi/chạy còn cần **quyền điều khiển máy đang bật** (mặc định tắt; bật
trên dashboard May hoặc bằng `pc_ctl.py permission on`). Tắt agent bằng Ctrl+C hoặc
`pc_ctl.py shutdown`; token nằm ở `agent_token.txt`.
Không chạy agent khi đang ở trong trận Valorant nếu không cần — tắt cửa sổ sau khi sửa xong.

## Đóng gói .exe

```powershell
.\scripts\build_exe.ps1
```

Tạo `dist\MayValorant.exe` — một cửa sổ app, không console (đã gồm pywebview/WebView2, Pillow/mss/dxcam
cho xem màn hình, ffmpeg/edge-tts). File cần một thư mục ghi được (vd `D:\May`); lần đầu chạy app
tự tạo `config.toml`, `persona.md`, `logs\` cạnh exe. Kiểm tra nhanh:
`MayValorant.exe --check-desktop`, `MayValorant.exe --check-libs` (thư viện đi kèm) hoặc
`MayValorant.exe --check` (thiết bị + API). Bản `.exe` được build tự động trên GitHub Actions
khi đẩy tag `v*`.
