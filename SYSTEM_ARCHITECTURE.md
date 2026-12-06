# Kiến trúc hệ thống

Tài liệu mô tả cách app Lồng Tiếng được tổ chức và dữ liệu đi qua các thành phần như thế nào. Hướng dẫn cài đặt và sử dụng nằm ở [README.md](README.md).

## 1. Tổng quan

App là một **máy chủ web cục bộ** (Flask) kèm giao diện một trang (HTML/JS thuần) có **thanh bên trái** chuyển giữa sáu chức năng: *Lồng tiếng*, *Text to Speech*, *Speech to Text*, *Clone giọng*, *Phối giọng* và *OmniVoice clone* (tuỳ chọn). Mỗi chức năng là một "việc" (job) gửi lên máy chủ; máy chủ xếp việc vào hàng đợi, luồng nền xử lý và trang web hỏi trạng thái định kỳ (polling).

| Loại việc (`kind`) | Hàng đợi / luồng | Lý do |
|---|---|---|
| `dub` (lồng tiếng), `stt` (chép lời), `omni` (tạo giọng OmniVoice) và `tts` đọc bằng giọng OmniVoice | `tasks`, **một luồng `worker`** làm lần lượt | Đều nặng CPU/GPU (Whisper, PyTorch) nên không chạy song song |
| `tts` (đọc văn bản), `clone` (tạo giọng) và `remix` (phối giọng) | `tts_tasks`, luồng `tts_worker` riêng | Nhẹ, có hàng riêng để không phải chờ video đang lồng tiếng |

```mermaid
flowchart LR
    subgraph Browser["Trình duyệt (static/index.html)"]
        UI[Giao diện<br/>chọn tiếng, giọng, video]
    end

    subgraph Server["app.py - Flask 127.0.0.1:7861"]
        API[API và file tĩnh]
        Q[(Hàng đợi tasks<br/>dub và stt)]
        QT[(Hàng đợi tts_tasks)]
        W[Luồng worker]
        WT[Luồng tts_worker]
        J[(jobs trong bộ nhớ)]
    end

    subgraph Pipeline["Xử lý một video"]
        DL[downloader.py<br/>yt-dlp]
        DUB[dubber.py<br/>quy trình lồng tiếng]
        TR[translator.py<br/>Gemini / Claude / ChatGPT]
    end

    subgraph Local["Chạy cục bộ"]
        WH[faster-whisper]
        VN[vieneu_worker.py<br/>tiến trình con]
        FF[ffmpeg]
    end

    subgraph Cloud["Dịch vụ trực tuyến"]
        EDGE[Microsoft TTS<br/>edge-tts]
        LLM[API AI]
        HF[Hugging Face<br/>tải mô hình]
        SITES[YouTube, Facebook, ...]
    end

    UI -- "PUT /api/upload, POST /api/link<br/>POST /api/tts<br/>PUT /api/stt/upload, POST /api/stt/link" --> API
    UI -. "GET /api/status mỗi vài giây" .-> API
    API --> Q --> W
    API --> QT --> WT
    WT --> DUB
    W --> J
    WT --> J
    W --> DL --> SITES
    W --> DUB
    DUB --> WH
    DUB --> TR --> LLM
    DUB --> EDGE
    DUB --> VN
    DUB --> FF
    WH -. "lần đầu" .-> HF
    VN -. "lần đầu" .-> HF
```

## 2. Thành phần

| File | Vai trò |
|---|---|
| [`app.py`](long-tieng/app.py) | Máy chủ Flask: API, hàng đợi, trạng thái việc, lưu cấu hình và lịch sử, phục vụ kết quả. Thêm `ffmpeg/` vào `PATH` và bật VieNeu nếu có gói `vieneu` |
| [`dubber.py`](long-tieng/dubber.py) | Lõi quy trình: nhận dạng giọng nói, tách câu, đọc lời, căn thời gian, trộn âm, ghép video; danh mục giọng đọc `VOICES`; `speak_text` cho Text to Speech |
| [`translator.py`](long-tieng/translator.py) | Dịch nhiều lượt bằng Gemini, Claude hoặc ChatGPT; kiểm tra API key; thông báo lỗi thân thiện. `dub=False` cho chế độ chỉ dịch chữ (Speech to Text); `ALL_LANGS` gồm 15 ngôn ngữ đích |
| [`downloader.py`](long-tieng/downloader.py) | Tải video hoặc chỉ âm thanh (`audio_only`) từ link bằng yt-dlp, chuẩn hoá link Bilibili, dịch lỗi sang tiếng Việt |
| [`addons.py`](long-tieng/addons.py) | Phần tải thêm sau cài đặt: thư viện card NVIDIA, bản yt-dlp mới (từ PyPI, kiểm tra SHA-256) |
| [`vieneu_worker.py`](long-tieng/vieneu_worker.py) | Tiến trình Python riêng đọc giọng VieNeu, nhận file JSON qua dòng lệnh hoặc stdin. `--clone` tạo giọng từ đoạn mẫu; giọng là tên có sẵn hoặc `{"file": voice.json}` của giọng clone |
| [`omni_worker.py`](long-tieng/omni_worker.py) | Tiến trình riêng chạy OmniVoice bằng Python của `.venv-omnivoice` (có PyTorch): nạp mô hình, tạo prompt từ đoạn mẫu và lời của nó, đọc từng đoạn thành wav 24 kHz; in `NAP` và `XONG n` để báo tiến độ |
| [`launcher.pyw`](long-tieng/launcher.pyw) | Điểm vào bản cài đặt: chạy nền, icon khay hệ thống, ghi log vào file, chọn cổng trống |
| [`static/index.html`](long-tieng/static/index.html) | Toàn bộ giao diện (CSS và JS nằm trong một file): thanh bên và sáu trang `page-dub`, `page-tts`, `page-stt`, `page-clone`, `page-remix`, `page-omni`, chuyển bằng `#dub`, `#tts`, `#stt`, `#clone`, `#remix`, `#omni` trên địa chỉ |
| [`translator.py`](long-tieng/translator.py) `remix_settings` | Nhờ AI đổi câu mô tả giọng thành thông số phối giọng (dùng chung client và API key với phần dịch) |
| `static/giong-mau/` | File mp3 nghe thử cho từng giọng và từng tiếng |

## 3. Quy trình lồng tiếng

Hàm `dubber.dub_video` chạy các bước sau. Số phần trăm là mốc tiến độ hiển thị trên giao diện.

```mermaid
flowchart TD
    A["Kiểm tra file bằng PyAV<br/>có hình, có tiếng"] --> B
    B["Nghe và chép lời - faster-whisper<br/>có mốc thời gian từng từ (1 đến 25%)"] --> C
    C["Tách thành câu - split_sentences<br/>theo dấu câu, khoảng lặng, độ dài"] --> D
    D["Dịch - Translator.translate (25 đến 55%)<br/>đọc cả video, dịch từng lô, soát lại"] --> E
    E["Đọc lời đã dịch - synthesize (55 đến 83%)<br/>edge-tts hoặc VieNeu"] --> F
    F["Rút gọn câu quá dài - shorten_lines (85 đến 87%)<br/>nhờ AI nói gọn rồi đọc lại"] --> G
    G["Căn thời gian - plan (87%)<br/>đọc nhanh tối đa 1,4 lần"] --> H
    H["Trộn âm - mix_audio (88 đến 96%)<br/>giảm âm gốc, chuẩn hoá -14 LUFS"] --> I
    I["Ghép - mux (96 đến 100%)<br/>mp4 + phụ đề srt"]
```

Chi tiết từng bước:

1. **Nghe lời nói.** `BatchedInferencePipeline` của faster-whisper. Dùng GPU (`int8_float16`) nếu có card NVIDIA và đủ thư viện cuBLAS/cuDNN, nếu không dùng CPU (`int8`). Lỗi CUDA hoặc hết bộ nhớ thì tự chuyển sang CPU và nhớ lại trong phiên.
2. **Tách câu.** Gộp từ thành câu; ngắt khi gặp dấu kết câu, khoảng lặng quá 0,7 giây, dài quá 200 ký tự hoặc 10 giây. Có xử lý từ viết tắt (`Mr.`, `Dr.`…).
3. **Dịch** ([`translator.py`](long-tieng/translator.py)):
   - *Study:* AI đọc toàn bộ lời thoại, lập bản tóm tắt, cách xưng hô, thuật ngữ, chỗ nghe nhầm (`brief`).
   - *Draft:* dịch từng lô 40 câu, 3 lô song song, kèm `brief` và câu lân cận làm ngữ cảnh. Câu thiếu hoặc dài bất thường được dịch lại riêng.
   - *Review:* 0 – 2 lượt biên tập viên AI soát, chỉ sửa câu có vấn đề.
   - Đầu ra có cấu trúc JSON theo schema; Gemini có xử lý giới hạn tốc độ, đua hai yêu cầu khi chậm và đổi model khi quá tải.
4. **Đọc lời.** Mỗi câu thành một file âm thanh.
   - *edge-tts:* tối đa 8 yêu cầu song song, thử lại nhiều lần; câu vẫn lỗi thì đọc từng vế rồi nối; vẫn lỗi thì dùng giọng dự phòng (`backup`).
   - *VieNeu:* chạy trong tiến trình con `vieneu_worker.py --phien`, nạp giọng một lần cho cả video (`VieneuSession`), đọc từng câu và báo tiến độ qua stdout (`XONG n` / `HET`).
5. **Căn thời gian** (`plan`). Mỗi câu bắt đầu đúng lúc lời gốc; câu dài được phép bắt đầu sớm tối đa 0,3 giây nếu trước đó im lặng; sau đó tăng tốc đọc (tối đa 1,4×) để xong trước câu kế. Với giọng Microsoft, câu cần nhanh được **đọc lại với tốc độ mới** (tự nhiên hơn tua âm thanh); với VieNeu dùng bộ lọc `atempo` của ffmpeg.
6. **Trộn âm.** Đường cong giảm âm gốc (`duck_envelope`) xuống mức người dùng chọn quanh lời đọc, trộn với giọng đọc, đo độ to lượt 1 (`ebur128`), chỉnh về −14 LUFS và mã hoá AAC 192 kbps lượt 2, có `alimiter` giữ đỉnh.
7. **Ghép.** `ffmpeg` ghép hình gốc (copy nếu được, nếu không thì mã hoá lại H.264), âm thanh mới và phụ đề thành track `mov_text` riêng; ghi file `.srt` UTF-8 kèm.

### Text to Speech

`dubber.speak_text` đọc văn bản dài thành một file mp3:

1. `chunk_text` chia văn bản thành các đoạn ≤ 450 ký tự, ngắt ở cuối câu (nếu câu quá dài thì ở dấu phẩy hoặc khoảng trắng).
2. `synthesize` đọc từng đoạn. Giọng Microsoft nhận **tốc độ** (`rate`, %) và **cao độ** (`pitch`, Hz; mỗi nấc ≈ 9 Hz) ngay lúc đọc. Đoạn lỗi thì thử lại, rồi đọc từng vế; vẫn lỗi thì báo lỗi (không tự đổi sang giọng khác như khi lồng tiếng).
3. Giọng VieNeu không tự chỉnh được nên `retune` chỉnh sau bằng ffmpeg: đổi cao độ bằng `asetrate` rồi bù tốc độ bằng `atempo` (giữ nguyên độ dài theo ý muốn).
4. ffmpeg ghép các đoạn bằng concat demuxer và mã hoá mp3 128 kbps vào `ket-qua/text-to-speech/`.

File .docx được đọc ở máy chủ (`/api/extract-text`, giải nén `word/document.xml`); .txt, .md, .srt, .vtt được trình duyệt tự đọc, phụ đề được bỏ số thứ tự và mốc thời gian.

### Speech to Text

`app.transcribe_job` (chạy trong `worker`, dùng chung bước tải link và tải mô hình Whisper với lồng tiếng):

1. Tải file hoặc link (`audio_only=True` lấy luồng âm thanh nhẹ nhất; chấp nhận cả link `.mp3`/`.wav` trực tiếp).
2. `dubber.transcribe` → `split_sentences` ra các câu có mốc thời gian, ngôn ngữ tự nhận diện nếu không chọn.
3. Nếu bật dịch và ngôn ngữ nhận diện khác ngôn ngữ đích: `Translator(..., dub=False).translate` (không giới hạn độ dài câu cho vừa lời đọc). Đã đúng ngôn ngữ đích thì bỏ qua bước dịch.
4. Ghi `ket-qua/speech-to-text/<tên>.txt`, `.srt` và (nếu dịch) `<tên>.<mã ngôn ngữ>.txt`, `.srt`. Các câu giữ trong bộ nhớ (`_segments`) để trang hiển thị qua `GET /api/stt/<id>`.

### Clone giọng

VieNeu v3 Turbo mô tả một giọng bằng hai thứ: `speaker_emb` (vector 192 số, âm sắc) và `codes` (mã âm của đoạn mẫu, cách nói). Giọng có sẵn và giọng clone đều ở dạng này, nên giọng clone đi qua đúng đường đọc của VieNeu ở Text to Speech và Lồng tiếng.

`app.clone_job` → `dubber.clone_voice`:

1. Lần đầu: tải mô hình VieNeu nếu chưa có, rồi bộ clone (`fetch_vieneu_clone`, ~110 MB: `speaker_encoder.onnx`, `denoiser.onnx` ở gốc thư mục mô hình, `moss_audio_tokenizer_encode*` trong `moss/`; xong thì ghi `clone-xong.txt`).
2. ffmpeg cắt từ giây người dùng chọn, lọc tiếng ù (`highpass`), bỏ lặng đầu và rút quãng lặng dài (`silenceremove`), mono 44,1 kHz, tối đa 12 giây. Còn dưới 3 giây lời nói thì báo lỗi.
3. `vieneu_worker.py --clone`: `encode_reference` (khử ồn nếu bật; thư viện chỉ dùng 8 giây đầu) → ghi `voice.json`, rồi đọc câu mẫu bằng giọng mới.
4. Lưu vào `giong-cua-toi/my-xxxxxxxx/`: `voice.json` (emb, codes, tên, tag, thời điểm tạo), `mau.mp3` (nghe thử), `mau-goc.wav` (đoạn mẫu đã làm sạch). `dubber.VOICES` thêm giọng vào nhóm *Giọng của tôi*; trang thấy danh sách giọng đổi thì vẽ lại các ô chọn giọng.

### Phối giọng

Không có mô hình mở nào tạo giọng tiếng Việt từ mô tả chữ, nên app phối bằng cách **biến đổi đoạn giọng mẫu rồi clone lại**: mô hình học âm sắc mới và đọc tự nhiên bằng giọng đó, thay vì áp hiệu ứng lên từng file đầu ra. `app.remix_job` → `dubber.remix_voice`:

1. Nguyên liệu (`_base_audio`): giọng clone dùng chính `mau-goc.wav` đã lưu; giọng có sẵn (VieNeu hoặc Microsoft) đọc `REMIX_TEXT` một lần, lưu ở `giong-cua-toi/_goc/<id>.wav` cho lần sau.
2. `remix_filter` dựng chuỗi lọc ffmpeg từ thông số (`REMIX_PARAMS`, máy chủ kẹp giới hạn): âm sắc bằng `asetrate` (dời cả cao độ lẫn formant), phần cao độ còn lại bằng `rubberband` giữ formant, nhịp bằng `atempo`, độ ấm bằng `bass`/`treble`, độ run bằng `vibrato`.
3. `_enroll` như clone; có pha giọng thì worker trộn `speaker_emb` tuyến tính `(1 − t)·A + t·B` (t ≤ 0,75) và lấy `codes` của giọng chiếm phần hơn. Đo thử: trộn hai giọng cùng giới chuyển dần, khác giới thì nhảy hẳn quanh 0,5 – 0,7.
4. Kết quả là bản nháp `giong-cua-toi/_nhap/nhap-xxxxxxxx/` (xoá khi mở app). `save_remix` đặt tên, tag rồi chuyển thành `my-…` như giọng clone.

Gợi ý bằng AI (`/api/remix/suggest`) chỉ trả thông số cho các thanh trượt, không tự tạo bản phối. Mô hình kéo giọng về gần giọng tự nhiên một phần (−5 nửa cung đo được khoảng −3). Phối lại một giọng đã phối dùng đoạn mẫu đã biến đổi của nó, phần pha giọng (nằm trong `speaker_emb`) không được giữ.

### OmniVoice clone
Tuỳ chọn, chỉ bật khi có Python của `.venv-omnivoice` (`dubber.omni_available`). OmniVoice (k2-fsa, 0,6 tỷ tham số, khuếch tán) cần PyTorch nên chạy trong môi trường riêng, không trộn vào `.venv` chính. Giọng OmniVoice không có vector giọng: nó chỉ là đoạn mẫu và lời của đoạn đó, mỗi lần đọc mô hình nghe lại đoạn mẫu.

Tạo giọng (`app.omni_job`, việc `omni` trong hàng `tasks`):
1. Đoạn mẫu: file tải lên (hoặc `mau-goc.wav` của một giọng clone VieNeu) được `dubber.omni_ref` cắt thành wav 24 kHz mono, tối đa 10 giây (cần ít nhất 3 giây).
2. Lời trong đoạn mẫu: người dùng gõ, hoặc app nghe bằng faster-whisper (`large-v3-turbo` nếu đã tải, không thì `small`). Nhờ vậy OmniVoice không phải nạp Whisper riêng của nó.
3. `dubber.omni_render` đọc câu mẫu `SAMPLE_TEXTS[lang]`: ghi `omni.json`, chạy `omni_worker.py` bằng Python của `.venv-omnivoice`; một luồng canh cờ huỷ và tắt tiến trình con ngay khi người dùng bấm Huỷ.
4. `save_omni_voice` lưu `giong-cua-toi/omni-xxxxxxxx/` gồm `voice.json` (`engine: omni`, tên, tag, lời mẫu, tiếng, số bước), `mau-goc.wav`, `mau.mp3`, rồi `_add_custom` thêm vào `VOICES` (nhóm *Giọng của tôi*, `multi`: đọc mọi tiếng).

Đọc văn bản: `/api/tts` với giọng `engine == 'omni'` giới hạn `OMNI_TTS_MAX` (5.000) ký tự và xếp vào hàng `tasks` (`add_job(heavy=True)`), `worker` gọi chung `tts_job`. `speak_text` chia đoạn ≤ 220 ký tự, gọi `omni_render` với số bước của giọng; tốc độ 0,7 – 1,5 do OmniVoice tự đọc, phần ngoài khoảng đó và cao độ chỉnh bằng `retune` (ffmpeg); phụ đề `.srt` làm như các giọng khác. Lồng tiếng (`read_settings`) và Phối giọng từ chối giọng OmniVoice; giao diện ẩn chúng khỏi hai danh sách đó (`voiceGroup(v, t, tts)`).

Đo trên Core i5-1145G7 (8 luồng): nạp mô hình khoảng 11 giây; mỗi giây âm thanh mất 5,3 giây (8 bước), 9,5 giây (16 bước), khoảng 26 giây (32 bước). Tạo một giọng mất khoảng 1 – 1,5 phút. Trọng số mô hình theo giấy phép CC-BY-NC (phi thương mại).

## 4. API của máy chủ

| Phương thức và đường dẫn | Chức năng |
|---|---|
| `GET /` | Trang giao diện |
| `GET /api/status` | Trạng thái chung: phiên bản, thiết bị, danh sách giọng, model, ngôn ngữ đích (`targets` cho lồng tiếng và Text to Speech, `sttLangs` cho dịch của Speech to Text), mọi việc đang có (có trường `kind`) |
| `POST /api/tts` | Tạo việc đọc văn bản: `text`, `voice`, `lang`, `speed` (0,5–2), `pitch` (−10…10). Giọng OmniVoice tối đa 5.000 ký tự |
| `PUT /api/clone?...` | Tải đoạn mẫu lên (luồng nhị phân) và tạo việc clone: `name`, `label`, `gender` (Nữ/Nam), `region` (miền Bắc/Trung/Nam), `start` (giây), `denoise`, `consent=1` |
| `POST /api/voices/<id>/remove` | Xoá một giọng clone, giọng phối hoặc giọng OmniVoice (giọng có sẵn trả 404) |
| `POST /api/remix` | Tạo bản phối: `voice` (giọng gốc đọc được tiếng Việt), `pitch`, `formant`, `tempo`, `warmth`, `tremble`, `blendVoice` (giọng VieNeu), `blend` (0 – 0,75) |
| `POST /api/remix/suggest` | Mô tả bằng chữ → thông số: `text`, `voice`, `provider`, `aiModel` (key đã lưu) |
| `GET /api/remix/<nháp>/sample` | Nghe thử bản phối (đã lưu thì lấy mẫu của giọng đã lưu) |
| `POST /api/remix/<nháp>/save` | Lưu bản phối thành giọng: `label`, `gender`, `region` |
| `POST /api/omni` | Tạo giọng OmniVoice, form multipart: `ref` (file mẫu) hoặc `source` (`my-…`: dùng đoạn mẫu của giọng clone VieNeu), `refText` (để trống thì tự nghe), `label`, `gender`, `region`, `lang` (tiếng trong đoạn mẫu), `steps` (8/16/32, dùng khi đọc), `start`, `consent=1` |
| `PUT /api/extract-text?name=` | Lấy chữ từ file .docx (và các file văn bản khác) |
| `PUT /api/stt/upload?...` | Tải file âm thanh/video lên để chép lời; tuỳ chọn trong query: `model`, `language`, `translate`, `target`, `provider`, `aiModel` |
| `POST /api/stt/link` | Chép lời từ link |
| `GET /api/stt/<id>` | Các câu đã chép (và bản dịch) của một việc |
| `GET /van-ban/<id>/<audio\|txt\|srt\|txt-dich\|srt-dich>` | Phát hoặc tải kết quả của Text to Speech và Speech to Text |
| `POST /api/key` | Kiểm tra và lưu API key (ô trống = xoá) |
| `POST /api/gpu` | Tải thư viện card NVIDIA |
| `PUT /api/upload?...` | Tải video lên (luồng nhị phân, tuỳ chọn trong query) và tạo việc |
| `POST /api/link` | Tạo việc từ link video |
| `POST /api/jobs/<id>/cancel` | Huỷ việc |
| `POST /api/jobs/<id>/remove` | Bỏ khỏi danh sách (file kết quả vẫn giữ) |
| `GET /ket-qua/<id>/<video\|srt\|vtt>` | Phát hoặc tải kết quả; `vtt` là phụ đề chuyển tức thời cho trình duyệt |
| `GET /api/voice-sample/<voice>?lang=` | Giọng nghe thử, tạo và lưu lại nếu chưa có |
| `POST /api/open-output` | Mở thư mục kết quả trong Explorer; body `{"sub": "text-to-speech"}` hoặc `"speech-to-text"` để mở thư mục con |

## 5. Vòng đời một việc (job)

```text
queued ──► running ──► done
   │          ├──────► error
   └──────────┴──────► cancelled
```

- `jobs` là từ điển trong bộ nhớ, bảo vệ bằng `lock`. Khoá bắt đầu bằng `_` (như `_cancel`, `_opts`, `_ai`) là nội bộ, không gửi ra giao diện (`public()`).
- Huỷ chỉ là đặt cờ `_cancel`; các hàm báo tiến độ (`report`) kiểm tra cờ và ném `Cancelled` để dừng ngay.
- Lúc `finally`, thư mục tạm của việc bị xoá (thử lại nhiều lần vì Windows nhả file chậm).
- Khi khởi động, `load_old_jobs` quét `ket-qua/` và dựng lại danh sách video đã làm, kết hợp `lich-su.json` để hiện thống kê.

## 6. Dữ liệu trên đĩa

| Đường dẫn | Nội dung | Vào git? |
|---|---|---|
| `long-tieng/cau-hinh.json` | API key | **Không** |
| `long-tieng/lich-su.json` | Thông tin video đã làm, video đã ẩn | Không |
| `long-tieng/ket-qua/` | Video `.mp4` và `.srt` lồng tiếng | Không |
| `long-tieng/ket-qua/text-to-speech/` | File `.mp3` của Text to Speech (tên theo ngày giờ và giọng) | Không |
| `long-tieng/ket-qua/speech-to-text/` | File `.txt`, `.srt` của Speech to Text, kèm bản dịch | Không |
| `long-tieng/tam/<id>/` | Thư mục làm việc tạm; xoá khi xong và khi mở app | Không |
| `long-tieng/mo-hinh/vieneu/` | Mô hình VieNeu (~520 MB), có `xong.txt` khi tải đủ; thêm bộ clone (~110 MB) và `clone-xong.txt` sau lần clone đầu | Không |
| `long-tieng/giong-cua-toi/` | Giọng clone và giọng phối đã lưu, mỗi giọng một thư mục `my-…`; `_nhap/` bản phối chưa lưu, `_goc/` đoạn đọc mẫu của giọng có sẵn; `omni-…` giọng OmniVoice (`voice.json`, `mau-goc.wav`, `mau.mp3`) | Không |
| `.venv-omnivoice/` | Môi trường Python riêng có PyTorch CPU và gói `omnivoice` (~1 GB), cài bằng `cai-omnivoice.bat` | Không |
| `~/.cache/huggingface/` | Mô hình Whisper và OmniVoice (~3 GB) (nơi `HF_HOME` trỏ tới) | Ngoài dự án |
| `long-tieng/static/giong-mau/` | Giọng mẫu đóng sẵn | Có |

Với bản cài đặt (`launcher.pyw`), dữ liệu chuyển sang `%LOCALAPPDATA%\LongTiengViet\` và video kết quả vào thư mục *Videos* của người dùng, nhờ các biến môi trường `LONGTIENG_DATA`, `LONGTIENG_OUT`, `HF_HOME`.

## 7. Biến môi trường

| Biến | Tác dụng |
|---|---|
| `LONGTIENG_DATA` | Thư mục dữ liệu (mặc định: thư mục `long-tieng/`) |
| `LONGTIENG_OUT` | Thư mục lưu video kết quả (mặc định: `long-tieng/ket-qua`) |
| `LONGTIENG_VIENEU_PY` | Python dùng để chạy giọng VieNeu. Khi chạy từ mã nguồn, `app.py` tự đặt bằng Python hiện tại nếu có gói `vieneu` |
| `LONGTIENG_VIENEU_DIR` | Nơi lưu mô hình VieNeu bản ONNX/CPU. Có biến này thì dùng chế độ CPU không cần PyTorch |
| `LONGTIENG_OMNI_PY` | Python có gói `omnivoice` để chạy OmniVoice clone (mặc định: `.venv-omnivoice\Scripts\python.exe` cạnh thư mục `long-tieng`) |
| `HF_HOME` | Nơi Hugging Face lưu mô hình Whisper và OmniVoice |

## 8. Chế độ chạy

| | Chạy từ mã nguồn | Bản cài đặt |
|---|---|---|
| Lệnh | `chay-app.bat` / `python app.py` | `launcher.pyw` (pythonw, không có cửa sổ đen) |
| Cổng | Cố định 7861; đã có app thì chỉ mở trình duyệt | Thử 7861 trở đi (40 cổng), ghi vào `cong.txt` |
| Chống mở trùng | Kiểm tra cổng | Mutex Windows `LongTiengVietApp` |
| Log | Cửa sổ lệnh | `nhat-ky.txt` |
| Python | `.venv` của dự án | `python/` đóng gói cùng app |

## 9. Bảo mật và độ bền

- **Chỉ cục bộ:** máy chủ bind `127.0.0.1`; `only_local` từ chối `Host` lạ (chống DNS rebinding) và `same_origin` từ chối yêu cầu ghi có `Origin` khác (chống trang web khác gọi vào app).
- **Kiểm tra đầu vào:** đuôi file video, link phải là http/https, mọi tuỳ chọn gửi lên đều được đối chiếu với danh sách cho phép; tên file kết quả được làm sạch ký tự cấm.
- **Bí mật:** API key chỉ nằm trong `cau-hinh.json` cục bộ; không ghi log, không gửi tới nơi nào ngoài dịch vụ AI tương ứng.
- **Nội dung video là dữ liệu, không phải lệnh:** các prompt dịch dặn AI coi lời thoại chỉ là nội dung cần dịch.
- **Chịu lỗi:** mô hình tải dở được tải tiếp; AI hoặc dịch vụ giọng lỗi tạm thời được thử lại, đổi model hoặc giọng dự phòng; bước soát lỗi hay rút gọn lỗi thì giữ bản đang có để video vẫn xong; yt-dlp mới không chạy được thì lùi về bản cài sẵn.
- **Ghi file an toàn:** lịch sử ghi qua file tạm rồi `os.replace`, bảo vệ bằng khoá.

## 10. Giới hạn đã biết

- Mỗi lần chỉ xử lý **một video hoặc một file chép lời** (cùng một luồng); các việc sau xếp hàng. Text to Speech có luồng riêng nên không phải chờ.
- Trạng thái việc đang chạy nằm trong bộ nhớ: tắt app giữa chừng thì việc đó mất (kết quả đã xong vẫn còn trong `ket-qua/`). Danh sách Text to Speech và Speech to Text không tự hiện lại khi mở lại app, chỉ riêng video lồng tiếng được dựng lại từ thư mục kết quả.
- Text to Speech: cao độ của giọng Microsoft chỉ là xấp xỉ (tính theo Hz, giọng khác nhau sẽ nghe khác nhau); văn bản tối đa 60.000 ký tự.
- Speech to Text chưa tách người nói và dùng các câu do Whisper tách theo dấu câu, khoảng lặng.
- Giọng Microsoft phụ thuộc dịch vụ trực tuyến không chính thức.
- Chạy bằng CPU, video dài với model lớn có thể mất nhiều thời gian.
- Chưa hỗ trợ tách nhiều người nói thành nhiều giọng khác nhau.
