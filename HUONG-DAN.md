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

## 5. Giới hạn chi phí

- Mục **Gate** có **Hạn mức chi phí API (USD)** và **Giá vào/ra** (USD mỗi 1M token).
- Nhập giá theo bảng giá nhà cung cấp → dashboard hiện chi phí ước tính.
- Chạm hạn mức: May **ngừng trả lời** (mic bạn vẫn đi bình thường).
  Nâng hạn mức rồi **Lưu** là May nói tiếp ngay, không cần khởi động lại.
- Để `0` = không giới hạn.

## 6. Khi có sự cố

| Hiện tượng | Xử lý |
|---|---|
| "Không tìm thấy VB-Audio Virtual Cable" | Chưa cài VB-Cable hoặc chưa khởi động lại máy |
| "Chưa có API key" | Nhập key trong dashboard → **Lưu cấu hình** |
| "Mất CABLE Input — mic hiện không tới đồng đội" | VB-Cable bị treo: tắt May, khởi động lại máy, chạy lại |
| May không nghe thấy gì | Valorant phải phát ra loa mặc định; kiểm tra **Output Device** trong game |
| May nghe nhưng không trả lời | Câu nói phải có tên May (hoặc tên nhân vật/nickname của bạn) |
| Giọng đọc bị rè/nhanh | Trong Windows, đặt `CABLE Input` về 48000 Hz (mục 2) |
| Muốn xem log | Thư mục `logs\` cạnh file exe |

Cửa sổ đen phải luôn mở trong lúc chơi. Đóng nó = tắt May.

## 7. An toàn & rủi ro — đọc kỹ

- **Riot không chính thức cho phép** phần mềm bên thứ ba can thiệp vào game. May
  **không** đọc bộ nhớ game, không overlay, không auto-aim, nhưng việc bơm tiếng
  vào mic ảo vẫn có thể bị xem là can thiệp. **Chỉ dùng với bạn bè, tự chịu rủi ro tài khoản.**
- May **luôn nói mình là AI**. Không có chế độ giả làm người.
- Tiếng súng/tiếng game có thể lẫn vào và làm May nghe nhầm — đây là giới hạn của
  cách Valorant trộn voice, không phải lỗi cài đặt.
- API key chỉ nằm trong `config.toml` trên máy bạn và **không** hiện lại trên dashboard.

## 8. Bản chạy từ mã nguồn (nếu bạn muốn sửa code)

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
