# Hướng dẫn dùng May (bản .exe)

May là đồng đội AI nói tiếng Việt trong Valorant. May nghe voice chat của đội,
chỉ trả lời khi bạn gọi tên, và **luôn tự nhận mình là AI**.

---

## 1. Cài trước (5 phút)

1. **VB-Audio Virtual Cable** — miễn phí, tạo "mic ảo" cho May nói:
   https://vb-audio.com/Cable/ → tải về → giải nén → chuột phải `VBCABLE_Setup_x64.exe`
   → **Run as administrator** → **Install Driver** → **khởi động lại máy**.
2. Tải `MayValorant.exe` ở mục **Releases** của repo.
3. Tạo một thư mục riêng, ví dụ `D:\May`, rồi **chép file exe vào đó**.
   > Đừng chạy exe từ trong file ZIP hay thư mục Downloads. May sẽ tạo
   > `config.toml`, `persona.md` và `logs\` **ngay cạnh file exe**.

## 2. Chỉnh âm thanh trong Windows (1 lần)

1. Chuột phải loa ở khay hệ thống → **Sounds** → tab **Playback**.
2. Chọn `CABLE Input` → **Properties** → tab **Advanced** → đặt **48000 Hz**.
   (May tự lùi về 44100 Hz nếu cable của bạn để vậy, nhưng 48 kHz là chuẩn.)
3. Mở **Valorant** → **Settings → Audio → Voice Chat**:
   - **Input Device**: `CABLE Output (VB-Audio Virtual Cable)`
   - **Output Device**: tai nghe/loa thật của bạn (đừng chọn CABLE).

> Không cài được VB-Cable (quán net)? Xem **mục 9** — vẫn chạy được ở chế độ tai nghe.

## 3. Chạy May

1. Nhấp đúp `MayValorant.exe`. Một cửa sổ đen hiện ra, giữ nguyên nó.
2. Mở trình duyệt: **http://127.0.0.1:8787**
3. Trong dashboard, điền:
   - **Base URL**: ví dụ `https://api.openai.com/v1`, `https://api.groq.com/openai/v1`,
     `https://openrouter.ai/api/v1`… (bất kỳ API tương thích OpenAI)
   - **API key**: dán key của bạn
   - **Model chat / STT / TTS**: tên model nhà cung cấp của bạn hỗ trợ
   - **Giọng nói**: nữ `vi-VN-HoaiMyNeural` (mặc định) hoặc nam `vi-VN-NamMinhNeural`
4. Bấm **Kiểm tra kết nối** → thấy OK thì bấm **Lưu cấu hình**.
5. Điền **tên nhân vật** đang chơi (vd `Jett`), **nickname** của bạn, **tên đồng đội**
   (mỗi dòng một tên) để May gọi đúng tên.
6. Bấm **Bắt đầu trận** — May sẽ chào và tự giới thiệu là AI.

Từ giờ chỉ cần gọi **"ê May …"** trong voice chat.

## 4. Dùng hằng ngày

| Việc | Cách làm |
|---|---|
| May trả lời | Gọi tên: "ê May vào A đi", "May ơi xin chào" |
| May ngừng nói ngay | Nói chen vào (barge-in) hoặc bấm **Tắt tiếng May** |
| Mic bạn bị lỗi / muốn tắt May tạm | Bấm **Bypass mic** — mic đi thẳng, không qua May |
| Sang round mới | Bấm **Round mới** (reset hạn mức nói) |
| Muốn May nói một câu | Ô **Ép May nói** → nhập chủ đề → **Nói** |
| Xem May nghe được gì | Danh sách transcript bên phải |
| Đổi giọng nam/nữ | Đổi **Giọng nói** → **Lưu cấu hình** (không cần khởi động lại) |
| Muốn May nói vào tai nghe thay vì voice chat | Mục **May nói ra đâu** → `Chỉ tai nghe/loa` → **Lưu** → khởi động lại app |

## 5. Giới hạn chi phí

- Mục **Gate** có **Hạn mức chi phí API (USD)** và **Giá vào/ra** (USD mỗi 1M token).
- Nhập giá theo bảng giá nhà cung cấp → dashboard hiện chi phí ước tính.
- Chạm hạn mức: May **ngừng trả lời** (mic bạn vẫn đi bình thường).
  Nâng hạn mức rồi **Lưu** là May nói tiếp ngay, không cần khởi động lại.
- Để `0` = không giới hạn.

## 6. Khi có sự cố

| Hiện tượng | Xử lý |
|---|---|
| "Không tìm thấy VB-Audio Virtual Cable" | Chưa cài VB-Cable. Để `Tự động`/`Chỉ tai nghe` vẫn chạy được; muốn nói vào voice chat thì cài VB-Cable |
| Chế độ tai nghe: đồng đội không nghe May | Đúng thiết kế — quán net không có VB-Cable. May nói vào tai bạn, bạn nhắc lại; hoặc cài VB-Cable (cần admin) |
| "Chưa có API key" | Nhập key trong dashboard → **Lưu cấu hình** |
| "Mất CABLE Input — mic hiện không tới đồng đội" | VB-Cable bị treo: tắt May, khởi động lại máy, chạy lại |
| May không nghe thấy gì | Valorant phải phát ra loa mặc định; kiểm tra **Output Device** trong game |
| May nghe nhưng không trả lời | Câu nói phải có tên May (hoặc tên nhân vật/nickname của bạn) |
| Giọng đọc bị rè/nhanh | Trong Windows, đặt `CABLE Input` về 48000 Hz (mục 2) |
| Muốn xem log | Thư mục `logs\` cạnh file exe |
| Overlay không hiện | Đặt game **Borderless/Windowed Fullscreen**; chạy `MayValorant.exe --check-overlay`; kiểm tra pill **Vẽ** trên dashboard |

Cửa sổ đen phải luôn mở trong lúc chơi. Đóng nó = tắt May.

## 7. An toàn & rủi ro — đọc kỹ

- **Riot không chính thức cho phép** phần mềm bên thứ ba can thiệp vào game. May
  **không** đọc bộ nhớ game, không auto-aim, mặc định không overlay, nhưng việc bơm tiếng
  vào mic ảo vẫn có thể bị xem là can thiệp. **Chỉ dùng với bạn bè, tự chịu rủi ro tài khoản.**
- **Overlay vẽ chữ/đồng hồ (mục 8) là rủi ro cao hơn**: nó là cửa sổ bên thứ ba nổi trên game.
  Mặc định tắt; bật là bạn tự chịu rủi ro, đừng dùng ở tài khoản chính.
- May **luôn nói mình là AI**. Không có chế độ giả làm người.
- Tiếng súng/tiếng game có thể lẫn vào và làm May nghe nhầm — đây là giới hạn của
  cách Valorant trộn voice, không phải lỗi cài đặt.
- API key chỉ nằm trong `config.toml` trên máy bạn và **không** hiện lại trên dashboard.
  Ở máy lạ/quán net: key nằm dạng chữ thường trong file — dùng key hạn mức nhỏ, xoá
  `config.toml` sau khi chơi xong, đừng dùng key chính.

## 8. Vẽ chữ / đồng hồ lên màn hình (thử nghiệm)

Ví dụ: đồng đội nói tiếng Anh → May dịch ra chữ trên màn hình; gọi "May ơi bom 40 giây"
→ hiện đồng hồ đếm ngược 40 giây.

1. Trong dashboard, mục **Vẽ lên màn hình**, tích **Bật overlay chữ / đồng hồ bom** → **Lưu cấu hình**.
2. Đặt Valorant ở **Borderless / Windowed Fullscreen** (Fullscreen độc quyền che mất overlay).
   Overlay nằm gần mép trên, giữa màn hình, **xuyên click** (không chặn chuột bàn phím).
3. Nói trong voice chat:
   - "May ơi bom 40 giây" → vẽ `⏱ Bom 0:40` rồi tự đếm ngược, hết giờ tự biến mất.
   - "May ơi dịch: one enemy A short" → vẽ bản dịch (May nghe câu tiếng Anh rồi dịch).
   - "May ơi xoá chữ" → xoá hết; hoặc bấm **Xoá chữ trên màn hình** trong dashboard.
4. May **không đọc được** chữ trên màn hình, không đọc màn hình, không biết đồng hồ bom thật:
   bạn phải **nói con số** ("bom 40 giây") hoặc để nó dịch lời đồng đội nói.
5. Tắt: bỏ tích → **Lưu cấu hình** (có hiệu lực ngay). Cỡ chữ cần khởi động lại app.
   Kiểm tra riêng overlay (không cần API/âm thanh): mở Command Prompt cạnh file exe và chạy
   `MayValorant.exe --check-overlay`. Máy không mở được cửa sổ: dashboard hiện lỗi ở pill
   **Vẽ**; khi đó tắt đi.

> Overlay do Tkinter vẽ, không đọc/ghi tiến trình Valorant, nhưng Vanguard có thể coi
> cửa sổ nổi là can thiệp. Rủi ro khoá tài khoản là của bạn.

## 9. Dùng ở quán net (CSM, FNet…)

Nói thẳng: **quán net thường không cho quyền admin để cài VB-Cable**, và mỗi lần reboot
có thể xoá sạch cài đặt. Vì vậy có 2 kiểu dùng:

**A. Không cài gì (chắc chắn chạy được) — chế độ tai nghe**
- Trong dashboard, **May nói ra đâu** chọn `Chỉ tai nghe/loa` hoặc để `Tự động` (không có
  VB-Cable nó tự chuyển chế độ này) → **Lưu** → khởi động lại app.
- May nghe đồng đội và nghe bạn, **nói vào tai nghe của bạn**. Đồng đội **không nghe** May.
- Bạn cần **tai nghe** (đừng dùng loa ngoài kẻo May nghe chính giọng mình); bạn nhắc lại
  ý May cho đội.
- Chạy: chép `MayValorant.exe` + `config.toml` vào USB (cùng thư mục). Nhấp đúp exe.
  Dashboard `http://127.0.0.1:8787` để nhập key mới nếu cần.
- Không cần admin, không đụng driver, không đụng mic thật.

**B. Muốn May nói thẳng vào voice chat (cần VB-Cable)**
- Cần quyền admin cài VB-Cable trên đúng máy đó, và máy không bị đóng băng/khôi phục sau reboot.
- Hỏi nhân viên quán; nếu được thì làm mục 1–2 như bình thường. Nếu không → dùng cách A.
- Không có cách "portable" nào bơm giọng vào mic mà không cần driver ảo; đừng tin phần
  mềm quảng cáo làm được điều đó.

**Lưu ý chung ở quán net**
- Máy lạ: dùng API key phụ, hạn mức nhỏ (`budget_usd`), xoá `config.toml` khi về.
- Máy quán net có thể chặn file `.exe` lạ/USB (chính sách phòng máy); khi đó phải hỏi quán.
- CSM/FNet có thể có phần mềm quản lý máy chặn overlay — lỗi mở overlay sẽ hiện ở pill **Vẽ**.
- Tài khoản Riot ở máy lạ càng nên tránh bật overlay; dùng chế độ tai nghe (A) là ít rủi ro nhất
  trong các cách, nhưng vẫn là dùng công cụ bên thứ ba cạnh game — tự chịu rủi ro.

## 10. Bản chạy từ mã nguồn (nếu bạn muốn sửa code)

```powershell
git clone https://github.com/handuck29/valorant-ai-teammate
cd valorant-ai-teammate
py -3.12 -m venv .venv
.\.venv\Scripts\activate
pip install -e ".[windows,dev]"
python -m vat --check      # kiểm tra thiết bị + API
python -m vat              # chạy thật
python -m vat --offline    # gõ chữ, không cần âm thanh
pytest -q
```
