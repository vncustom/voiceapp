# Lồng Tiếng

Ứng dụng chạy trên máy cá nhân (Windows), giao diện web có **thanh bên trái** với năm chức năng:

| Chức năng | Làm gì |
|---|---|
| **Lồng tiếng** | Video → nghe lời nói → dịch bằng AI → đọc lại bằng giọng đã chọn (tiếng Việt, Anh, Pháp, Trung) → ghép vào video kèm phụ đề `.srt` |
| **Text to Speech** | Gõ, dán hoặc tải file văn bản (.txt, .md, .docx, .srt, .vtt) → chọn ngôn ngữ, giọng, tốc độ, cao độ → file âm thanh `.mp3` |
| **Speech to Text** | File âm thanh/video (MP3, WAV, M4A, MP4, MOV…) hoặc link → chép thành văn bản có mốc thời gian (`.txt`, `.srt`); tuỳ chọn dịch sang ngôn ngữ khác |
| **Clone giọng** | Tải lên hoặc ghi âm 10 – 20 giây giọng nói → tạo giọng mới đọc tiếng Việt, dùng được ở Text to Speech và Lồng tiếng. Chạy trên máy bằng VieNeu |
| **Phối giọng** | Chọn một giọng có sẵn → đổi cao độ, âm sắc, nhịp nói, độ ấm, độ run, pha với giọng khác (gợi ý nhanh, mô tả bằng chữ qua AI, hoặc thanh trượt) → nghe thử, lưu thành giọng mới |
| **OmniVoice clone** (tuỳ chọn) | 3 – 10 giây giọng mẫu → tạo giọng mới bằng mô hình OmniVoice của k2-fsa, lưu vào *Giọng của tôi* để đọc ở Text to Speech (Việt, Anh, Pháp, Trung; tối đa 5.000 ký tự mỗi lần). Giống giọng mẫu hơn nhưng chạy CPU rất chậm, không dùng để lồng tiếng; mô hình chỉ dùng phi thương mại |

- Giao diện web chạy tại `http://127.0.0.1:7861`, chỉ nhận kết nối từ chính máy bạn.
- Đầu vào lồng tiếng: kéo thả file video (MP4, MKV, MOV, AVI, WEBM…) hoặc dán link (YouTube, Facebook, Bilibili, TikTok, link mp4 trực tiếp…).
- Đầu ra nằm trong `long-tieng/ket-qua/`: video lồng tiếng ở thư mục gốc, âm thanh ở `text-to-speech/`, văn bản chép được ở `speech-to-text/`.

Xem thêm cách hoạt động bên trong ở [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md).

## Tính năng

| Phần | Công nghệ | Ghi chú |
|---|---|---|
| Nghe lời nói | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Chạy cục bộ, 4 mức chính xác (small → large-v3); tự dùng card NVIDIA nếu có |
| Dịch | Gemini, Claude hoặc ChatGPT | Dùng API key của bạn. Gemini có gói miễn phí |
| Giọng đọc | Microsoft (`edge-tts`) và VieNeu | Microsoft cần mạng; VieNeu chạy ngay trên máy (CPU) |
| Tải link | [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Tự cập nhật bản mới |
| Ghép video | ffmpeg | Đi kèm trong thư mục `ffmpeg/` (xem mục Cài đặt) |

Dịch nhiều lượt để bám ngữ cảnh: đọc cả video trước, dịch từng lô, soát lại; câu quá dài được nhờ AI nói gọn lại để khớp thời gian, âm gốc tự nhỏ lại khi có lời đọc, âm lượng chuẩn hoá về −14 LUFS.

## Yêu cầu

- Windows 10/11 64-bit
- Python 3.10 – 3.13 (tải tại <https://www.python.org/downloads/>, nhớ tích **Add python.exe to PATH**)
- Kết nối mạng (tải mô hình lần đầu, gọi API dịch, giọng Microsoft)
- Khoảng 3 GB ổ đĩa trống cho thư viện và mô hình
- API key của một trong ba dịch vụ: [Gemini](https://aistudio.google.com/apikey) (miễn phí), Claude, OpenAI

## Cài đặt

1. **Lấy mã nguồn** (clone hoặc giải nén).
2. **Chuẩn bị ffmpeg:** tải bản "essentials" của [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) và đặt `ffmpeg.exe` vào thư mục `ffmpeg/`. File này nặng ~105 MB nên **không nằm trong git** (đã bỏ trong `.gitignore`). Nếu máy đã cài ffmpeg trong PATH thì có thể bỏ qua.
3. **Cài thư viện:** bấm đúp [`cai-dat.bat`](cai-dat.bat). Hoặc gõ tay:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe -m pip install --no-deps "vieneu==3.8.3"
   ```

   Dòng cuối cài giọng VieNeu. Dùng `--no-deps` để không kéo theo PyTorch, gradio… (app chỉ cần bản chạy CPU). Bỏ dòng này thì chỉ mất nhóm giọng VieNeu.
4. **Tuỳ chọn, OmniVoice clone:** bấm đúp [`cai-omnivoice.bat`](cai-omnivoice.bat). OmniVoice cần PyTorch nên được cài vào môi trường riêng `.venv-omnivoice` (khoảng 1 GB), không đụng tới `.venv`. Hoặc gõ tay:

   ```powershell
   python -m venv .venv-omnivoice
   .\.venv-omnivoice\Scripts\python.exe -m pip install torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cpu
   .\.venv-omnivoice\Scripts\python.exe -m pip install omnivoice soundfile
   ```

   Muốn dùng Python ở chỗ khác thì đặt biến môi trường `LONGTIENG_OMNI_PY` trỏ tới `python.exe` đó.

## Chạy app

Bấm đúp [`chay-app.bat`](chay-app.bat), hoặc:

```powershell
cd long-tieng
..\.venv\Scripts\python.exe app.py
```

Trình duyệt tự mở `http://127.0.0.1:7861`. Đóng cửa sổ dòng lệnh là tắt app.

Thêm tham số `--khong-mo-trinh-duyet` nếu không muốn tự mở trình duyệt.

## Cách dùng

### Lồng tiếng
1. Mục **Dịch bằng AI**: chọn dịch vụ và model, dán API key (key được kiểm tra rồi lưu vào `long-tieng/cau-hinh.json`, chỉ nằm trên máy bạn).
2. Chọn **tiếng đầu ra** và **giọng đọc** (bấm *Nghe thử* để so sánh).
3. Dán link hoặc kéo thả video, bấm **Lồng tiếng**.
4. Chờ xong: xem trước ngay trên trang, tải video hoặc phụ đề, hoặc mở thư mục kết quả.

### Text to Speech
1. Gõ hoặc dán văn bản, hoặc bấm *Tải file văn bản* (.txt, .md, .docx, .srt, .vtt; kéo thả vào ô văn bản cũng được). File phụ đề được bỏ số thứ tự và mốc thời gian, chỉ đọc lời.
2. Chọn **ngôn ngữ** rồi **giọng đọc**.
3. Chỉnh **tốc độ** (0,5 – 2 lần) và **cao độ** (±10 nấc) bên phải, bấm **Đọc văn bản**.
4. Nghe ngay trên trang, tải file `.mp3` và phụ đề `.srt` đi kèm (mốc thời gian tính theo độ dài thật của từng đoạn đọc). Văn bản tối đa 60.000 ký tự; văn bản dài được chia thành các đoạn nhỏ rồi ghép lại.

Giọng Microsoft chỉnh tốc độ và cao độ ngay lúc đọc (tự nhiên hơn); giọng VieNeu được chỉnh sau bằng ffmpeg. Không cần API key.

### Speech to Text
1. Kéo thả file âm thanh hoặc video (MP3, WAV, M4A, MP4, MOV, MKV…), hoặc dán link vào ô bên dưới rồi bấm **Chép lời**.
2. Bên phải chọn **độ chính xác khi nghe** và **ngôn ngữ trong file** (mặc định *Tự nhận diện*).
3. Muốn dịch: bật **Dịch sang ngôn ngữ khác**, chọn ngôn ngữ đích (15 ngôn ngữ), dịch vụ AI, model và API key (dùng chung với trang Lồng tiếng).
4. Kết quả hiện ngay trên trang (xem bản gốc, bản dịch hoặc song song; bật tắt mốc thời gian; sao chép văn bản) và tải được dạng `.txt`, `.srt`, kèm bản dịch riêng nếu có.

### Clone giọng
1. Kéo thả file giọng nói (MP3, WAV, M4A, cả video MP4) hoặc bấm **Ghi âm bằng micro**. Nghe lại đoạn mẫu; nếu đầu file có nhạc hay tiếng người khác, chọn **Lấy từ giây thứ** (hoặc tua tới chỗ đẹp rồi bấm *Lấy từ chỗ đang nghe*).
2. Đặt tên, chọn giới tính và vùng miền (để lọc giọng), tick xác nhận được phép dùng giọng, bấm **Tạo giọng**.
3. Khoảng 10 – 30 giây sau có câu đọc thử. Giọng nằm ở nhóm **Giọng của tôi** trong danh sách giọng tiếng Việt; xoá ở cột *Giọng của tôi* bên phải.

Mẫu tốt nhất: một người nói, rõ, không nhạc nền, không vang. App bỏ các quãng lặng dài và dùng khoảng 8 giây lời nói đầu tiên. Giọng lưu ở `long-tieng/giong-cua-toi/` (không vào git).

### Phối giọng
1. Chọn **giọng gốc**: giọng clone cho kết quả tốt nhất; giọng có sẵn (VieNeu hoặc Microsoft) được đọc một đoạn mẫu trước rồi mới phối.
2. Bấm một **gợi ý nhanh** (Phiên bản nữ, Già và mệt…), hoặc gõ mô tả rồi bấm **Gợi ý bằng AI** (dùng dịch vụ và API key của trang Lồng tiếng), hoặc kéo thẳng các thanh trượt bên phải.
3. Tuỳ chọn **Pha thêm chất giọng** với một giọng VieNeu hoặc giọng của tôi (0 – 75%). Pha hai giọng cùng giới tính cho giọng lai mượt nhất.
4. Bấm **Tạo bản phối** (khoảng 10 – 25 giây), nghe thử, ưng thì đặt tên và **Lưu vào Giọng của tôi**. Bản chưa lưu sẽ mất khi tắt app.

Mô hình đọc lại giọng đã biến đổi nên kết quả tự nhiên hơn chỉnh âm thanh thuần, nhưng cũng kéo giọng về gần bình thường một phần: chỉnh cao độ −5 nửa cung thường nghe như khoảng −3. Không đổi được giọng vùng miền hay cảm xúc cụ thể.

### OmniVoice clone
Cần cài trước bằng `cai-omnivoice.bat` (xem phần Cài đặt).
1. **Lấy giọng từ**: file mới hoặc ghi âm (nên 6 – 10 giây, một người nói, không nhạc nền), hoặc đoạn mẫu của một giọng đã clone bằng VieNeu.
2. **Lời nói trong đoạn mẫu**: gõ đúng lời thì giọng giống và rõ hơn; để trống thì app tự nghe bằng Whisper. Chọn tiếng nói trong đoạn mẫu.
3. Đặt **tên giọng**, giới tính, vùng miền (để lọc giọng) và **chất lượng khi đọc** (8 / 16 / 32 bước). Tick xác nhận quyền dùng giọng, bấm **Tạo giọng**.
4. Khoảng 1 phút sau có câu đọc thử. Giọng nằm ở nhóm **Giọng của tôi** trong danh sách giọng của **Text to Speech** (mọi tiếng); bấm *Dùng để đọc văn bản* để chuyển sang đó. Xoá ở cột *Giọng OmniVoice của tôi*.

OmniVoice là mô hình khuếch tán 0,6 tỷ tham số, chạy bằng PyTorch trên CPU nên **rất chậm**: trên Core i5 đời 11, mỗi giây âm thanh mất khoảng 5,5 giây (8 bước), 9,5 giây (16 bước) hoặc 26 giây (32 bước), cộng khoảng 20 giây nạp mô hình mỗi lần đọc. Vì vậy giọng OmniVoice đọc tối đa 5.000 ký tự mỗi lần ở Text to Speech (trang báo trước thời gian chờ), không có trong danh sách giọng Lồng tiếng và Phối giọng, và chạy chung hàng đợi với Lồng tiếng và Speech to Text. **Trọng số mô hình theo giấy phép CC-BY-NC: chỉ dùng phi thương mại.** Giọng lưu ở `long-tieng/giong-cua-toi/omni-*`.

Lần đầu dùng mỗi thành phần, app tự tải mô hình về:

| Mô hình | Dung lượng | Khi nào tải |
|---|---|---|
| Whisper (mặc định `large-v3-turbo`) | ~1,5 GB | Lần đầu lồng tiếng. Muốn nhanh gọn chọn "Nhẹ máy" (~480 MB) |
| VieNeu | ~520 MB | Lần đầu chọn giọng VieNeu |
| Bộ clone giọng của VieNeu | ~110 MB | Lần đầu bấm *Tạo giọng* hoặc *Tạo bản phối* |
| OmniVoice (`k2-fsa/OmniVoice`, lưu ở `%USERPROFILE%\.cache\huggingface`) | ~3 GB | Lần đầu bấm *Tạo giọng* ở trang OmniVoice clone |

Chạy bằng CPU sẽ chậm hơn nhiều so với card NVIDIA; nếu có card, app có nút tải bộ tăng tốc (cuBLAS, cuDNN).

## Cấu trúc thư mục

```text
voiceapp/
├── long-tieng/            # mã nguồn app
│   ├── app.py             # máy chủ Flask, hàng đợi việc, API
│   ├── dubber.py          # quy trình lồng tiếng, giọng đọc, trộn âm, ghép video
│   ├── translator.py      # dịch bằng Gemini / Claude / ChatGPT
│   ├── downloader.py      # tải video từ link (yt-dlp)
│   ├── addons.py          # tải thêm: thư viện card NVIDIA, yt-dlp mới
│   ├── vieneu_worker.py   # tiến trình riêng đọc giọng VieNeu
│   ├── omni_worker.py     # tiến trình riêng chạy OmniVoice (bằng Python của .venv-omnivoice)
│   ├── launcher.pyw       # điểm vào bản cài đặt (icon khay hệ thống)
│   └── static/            # giao diện web (thanh bên + các trang) và các file giọng mẫu
├── ffmpeg/                # ffmpeg.exe (không nằm trong git) + giấy phép
├── requirements.txt
├── cai-dat.bat            # cài môi trường và thư viện
├── cai-omnivoice.bat      # tuỳ chọn: cài OmniVoice vào .venv-omnivoice
└── chay-app.bat           # chạy app
```

## Xử lý sự cố

| Triệu chứng | Cách xử lý |
|---|---|
| `unexpected keyword argument 'metadata_errors'` | Đang dùng `av` bản 19. Chạy `pip install "av>=18.1,<19"` |
| Không thấy nhóm giọng VieNeu | Chưa cài `vieneu`. Chạy `pip install --no-deps "vieneu==3.8.3"` rồi mở lại app |
| "Chưa có API key" | Nhập key ở mục *Dịch bằng AI* |
| Không tải được mô hình | Kiểm tra mạng và ổ đĩa; phần đã tải được giữ lại và tải tiếp lần sau |
| Text to Speech báo "không đọc được" một ngôn ngữ | Giọng chỉ đọc được ngôn ngữ của nó (hoặc giọng đa ngôn ngữ). Đổi ngôn ngữ hoặc chọn giọng khác trong danh sách |
| Speech to Text bấm dịch mà báo thiếu key | Bật *Dịch sang ngôn ngữ khác*, mở mục *API key* và lưu key |
| Giọng Microsoft lỗi hoặc không phản hồi | Dịch vụ trực tuyến thỉnh thoảng chậm; thử lại, hoặc dùng giọng VieNeu |
| Link YouTube/TikTok không tải được | Trang chặn tải tự động; tải video về máy rồi thả vào app |
| Cổng 7861 đã bị dùng | App đã chạy rồi; mở thẳng `http://127.0.0.1:7861` |
| Trang OmniVoice clone báo "Chưa cài OmniVoice" | Chạy `cai-omnivoice.bat` rồi tắt và mở lại app |

Nhật ký chạy từ dòng lệnh hiện ngay trong cửa sổ đen. Bản cài đặt (`launcher.pyw`) ghi vào `%LOCALAPPDATA%\LongTiengViet\nhat-ky.txt`.

## Bản quyền và giấy phép bên thứ ba

Xem [THONG-TIN-BAN-QUYEN.txt](THONG-TIN-BAN-QUYEN.txt) (FFmpeg GPLv3, edge-tts LGPLv3, VieNeu Apache 2.0, faster-whisper MIT, OmniVoice: mã Apache 2.0, trọng số CC-BY-NC…). Giọng Microsoft là dịch vụ trực tuyến gọi qua `edge-tts`, không phải sản phẩm được Microsoft hỗ trợ cho app này và có thể thay đổi hoặc ngừng bất kỳ lúc nào.

## Bảo mật

- Server chỉ nhận `127.0.0.1`/`localhost` và từ chối yêu cầu khác nguồn (chặn người lạ hoặc trang web khác gọi vào app).
- API key nằm trong `long-tieng/cau-hinh.json`. File này đã nằm trong `.gitignore`, **không bao giờ commit**.
- Lời thoại của video được gửi tới dịch vụ AI bạn chọn để dịch.
