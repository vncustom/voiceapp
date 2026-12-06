"""Quy trình lồng tiếng: nhận dạng giọng nói -> dịch -> đọc bằng tiếng đã chọn -> ghép vào video."""
import asyncio
import contextlib
import io
import json
import math
import os
import re
import shutil
import site
import subprocess
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import edge_tts
import numpy as np

import addons
import translator

SR = 48000
BASE = Path(__file__).resolve().parent
SAMPLES = BASE / 'static' / 'giong-mau'
SAMPLE_TEXT = 'Xin chào, đây là giọng đọc thử. Chúc bạn một ngày thật nhiều năng lượng bên ly cà phê thơm ngon.'
# Chạy từ mã nguồn: dùng lại môi trường có PyTorch của app clone giọng để đọc bằng card đồ hoạ.
# Bản cài đặt: Python của chính app đọc bằng CPU, mô hình tải khi cần vào VIENEU_DIR.
VIENEU_PY = Path(os.environ.get('LONGTIENG_VIENEU_PY')
                 or Path.home() / 'Documents' / 'VoiceCloneNhanVien' / '.venv' / 'Scripts' / 'python.exe')
VIENEU_WORKER = BASE / 'vieneu_worker.py'
VIENEU_DIR = os.environ.get('LONGTIENG_VIENEU_DIR')
# Giữ đúng phiên bản đã thử chung với gói vieneu 3.8.3: (kho, phiên bản, các file, thư mục con)
VIENEU_MODELS = (
    ('pnnbao-ump/VieNeu-TTS-v3-Turbo', '61b85e3d937fbbacb387714180e8182823512523', ['onnx_update/*'], '.'),
    ('OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX', 'ceff0d0749bfb3fa2d61149794ec6feef0d1e1ae',
     ['moss_audio_tokenizer_decode*', 'codec_browser_onnx_meta.json'], 'moss'),
)
VIENEU_SIZE = 520650240
# Phần thêm để clone giọng: bộ trích đặc trưng giọng, bộ khử ồn (gốc kho VieNeu) và bộ mã hoá âm của MOSS
VIENEU_CLONE_MODELS = (
    ('pnnbao-ump/VieNeu-TTS-v3-Turbo', '61b85e3d937fbbacb387714180e8182823512523',
     ['speaker_encoder.onnx', 'denoiser.onnx'], '.'),
    ('OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX', 'ceff0d0749bfb3fa2d61149794ec6feef0d1e1ae',
     ['moss_audio_tokenizer_encode*'], 'moss'),
)
VIENEU_CLONE_SIZE = 116287748
CUSTOM_DIR = addons.DATA / 'giong-cua-toi'  # giọng clone: mỗi giọng một thư mục có voice.json, mau.mp3, mau-goc.wav
CUSTOM_GROUP = 'Giọng của tôi'
CLONE_MIN, CLONE_MAX = 3, 12  # giây lời nói cần trong đoạn mẫu; VieNeu chỉ dùng 8 giây đầu
EDGE_GROUP = 'Microsoft, giọng Việt'
MULTI_GROUP = 'Microsoft đa ngôn ngữ, có thể hơi lơ lớ'
VIENEU_GROUP = 'VieNeu, chạy ngay trên máy'
VIENEU_VOICES = [
    ('Trúc Ly', 'Nữ · miền Bắc · tự nhiên'), ('Mai Anh', 'Nữ · miền Bắc · tin tức'),
    ('Ngọc Huyền', 'Nữ · miền Bắc · tự nhiên'), ('Ngọc Linh', 'Nữ · miền Bắc · kể chuyện'),
    ('Đoan Trang', 'Nữ · miền Bắc · tự nhiên'), ('Quỳnh Anh', 'Nữ · miền Bắc · đọc truyện'),
    ('Ngọc Trân', 'Nữ · miền Trung · tự nhiên'), ('Thùy Dung', 'Nữ · miền Nam · tin tức'),
    ('Thục Đoan', 'Nữ · miền Nam · kể chuyện'), ('Mỹ Duyên', 'Nữ · miền Nam · đọc truyện'),
    ('Kim Thanh', 'Nữ · miền Nam · đọc truyện'), ('Thiện Minh', 'Nam · miền Bắc · kể chuyện'),
    ('Hải Đăng', 'Nam · miền Bắc · tự nhiên'), ('Adam bựa', 'Nam · miền Bắc · tự nhiên'),
    ('Thiền Tâm Đức', 'Nam · miền Bắc · kể chuyện'), ('Minh Đức', 'Nam · miền Bắc · tin tức'),
    ('Phạm Tuyên', 'Nam · miền Bắc · tự nhiên'), ('Xuân Vĩnh', 'Nam · miền Bắc · tự nhiên'),
    ('Thanh Bình', 'Nam · miền Bắc · kể chuyện'), ('Quốc Tuấn', 'Nam · miền Bắc · tự nhiên'),
    ('Quang Sơn', 'Nam · miền Trung · tự nhiên'), ('Thái Sơn', 'Nam · miền Nam · kể chuyện'),
    ('Minh Triết', 'Nam · miền Nam · tin tức'), ('Đức Trí', 'Nam · miền Nam · đọc truyện'),
    ('Adam', 'Nam · miền Nam · tự nhiên'),
]
SAMPLE_TEXTS = {
    'vi': SAMPLE_TEXT,
    'en': 'Hello, this is a sample voice. Wishing you a day full of energy with a delicious cup of coffee.',
    'fr': "Bonjour, ceci est un essai de voix. Je vous souhaite une journée pleine d'énergie avec une bonne tasse de café.",
    'zh': '你好，这是试听的声音。祝你在一杯香浓的咖啡陪伴下，度过充满活力的一天。',
}
# Nhóm giọng chuẩn của từng tiếng đầu ra. lang: tiếng giọng đọc chuẩn; multi: giọng đa ngôn ngữ đọc được mọi tiếng
NATIVE_GROUPS = {'vi': EDGE_GROUP, 'en': 'Microsoft, giọng Anh', 'fr': 'Microsoft, giọng Pháp',
                 'zh': 'Microsoft, giọng Trung'}
VOICES = {
    'hoaimy': {'engine': 'edge', 'name': 'vi-VN-HoaiMyNeural', 'label': 'Hoài My', 'tag': 'Nữ', 'group': EDGE_GROUP,
               'backup': 'edge-ava', 'lang': 'vi'},
    'namminh': {'engine': 'edge', 'name': 'vi-VN-NamMinhNeural', 'label': 'Nam Minh', 'tag': 'Nam', 'group': EDGE_GROUP,
                'backup': 'edge-andrew', 'lang': 'vi'},
}
for _id, _short, _name, _tag, _backup in [
    ('en-jenny', 'en-US-JennyNeural', 'Jenny', 'Nữ · Mỹ', 'edge-ava'),
    ('en-guy', 'en-US-GuyNeural', 'Guy', 'Nam · Mỹ', 'edge-andrew'),
    ('en-sonia', 'en-GB-SoniaNeural', 'Sonia', 'Nữ · Anh', 'edge-emma'),
    ('en-ryan', 'en-GB-RyanNeural', 'Ryan', 'Nam · Anh', 'edge-brian'),
    ('fr-denise', 'fr-FR-DeniseNeural', 'Denise', 'Nữ · Pháp', 'edge-vivienne'),
    ('fr-henri', 'fr-FR-HenriNeural', 'Henri', 'Nam · Pháp', 'edge-remy'),
    ('fr-sylvie', 'fr-CA-SylvieNeural', 'Sylvie', 'Nữ · Canada', 'edge-vivienne'),
    ('fr-antoine', 'fr-CA-AntoineNeural', 'Antoine', 'Nam · Canada', 'edge-remy'),
    ('zh-xiaoxiao', 'zh-CN-XiaoxiaoNeural', 'Xiaoxiao', 'Nữ · ấm áp, tin tức', 'zh-xiaoyi'),
    ('zh-xiaoyi', 'zh-CN-XiaoyiNeural', 'Xiaoyi', 'Nữ · sôi nổi', 'zh-xiaoxiao'),
    ('zh-yunxi', 'zh-CN-YunxiNeural', 'Yunxi', 'Nam · kể chuyện', 'zh-yunyang'),
    ('zh-yunjian', 'zh-CN-YunjianNeural', 'Yunjian', 'Nam · mạnh mẽ', 'zh-yunxi'),
    ('zh-yunyang', 'zh-CN-YunyangNeural', 'Yunyang', 'Nam · tin tức', 'zh-yunxi'),
]:
    _lang = _id[:2]
    VOICES[_id] = {'engine': 'edge', 'name': _short, 'label': _name, 'tag': _tag, 'group': NATIVE_GROUPS[_lang],
                   'backup': _backup, 'lang': _lang}
for _name, _short, _tag in [
    ('Ava', 'en-US-AvaMultilingualNeural', 'Nữ · Mỹ'), ('Emma', 'en-US-EmmaMultilingualNeural', 'Nữ · Mỹ'),
    ('Vivienne', 'fr-FR-VivienneMultilingualNeural', 'Nữ · Pháp'),
    ('Seraphina', 'de-DE-SeraphinaMultilingualNeural', 'Nữ · Đức'),
    ('Thalita', 'pt-BR-ThalitaMultilingualNeural', 'Nữ · Brazil'), ('Andrew', 'en-US-AndrewMultilingualNeural', 'Nam · Mỹ'),
    ('Brian', 'en-US-BrianMultilingualNeural', 'Nam · Mỹ'), ('William', 'en-AU-WilliamMultilingualNeural', 'Nam · Úc'),
    ('Rémy', 'fr-FR-RemyMultilingualNeural', 'Nam · Pháp'), ('Florian', 'de-DE-FlorianMultilingualNeural', 'Nam · Đức'),
    ('Giuseppe', 'it-IT-GiuseppeMultilingualNeural', 'Nam · Ý'), ('Hyunsu', 'ko-KR-HyunsuMultilingualNeural', 'Nam · Hàn'),
]:
    VOICES['edge-' + _name.lower().replace('é', 'e')] = {
        'engine': 'edge', 'name': _short, 'label': _name, 'tag': _tag, 'group': MULTI_GROUP, 'lang': _short[:2],
        'multi': True,
    }
TTS_TRIES = 6       # số lần thử mỗi câu trong một lượt: máy chủ giọng Việt thường trả rỗng vài lần đầu với câu mới
MAX_SPEED = 1.4     # đọc nhanh hơn mức này sẽ khó nghe
GAP = 0.08          # khoảng nghỉ tối thiểu giữa hai câu (giây)
EARLY = 0.3         # câu dài được bắt đầu sớm hơn lời gốc tối đa chừng này nếu ngay trước đó đang im lặng
SHORTEN_AT = 1.15   # câu phải đọc nhanh hơn mức này mới kịp thì nhờ AI nói gọn lại
SHORT_LINE = 25     # câu ngắn hơn số ký tự này dễ đổi nghĩa khi rút: chỉ rút khi đọc nhanh hết mức vẫn không kịp
LATE = 0.5          # câu bắt đầu trễ hơn lời gốc quá mức này thì tính là lệch hình
TARGET_LUFS = -14   # mức to YouTube, TikTok, Facebook dùng để chuẩn hoá âm lượng
EMPTY = np.zeros(0, dtype=np.int16)
SENTENCE_END = re.compile(r'[.!?…。！？]["\')\]]?$')
ABBREVIATION = re.compile(r'\b(?:mr|mrs|ms|dr|prof|st|vs|etc|e\.g|i\.e|u\.s)\.$', re.IGNORECASE)
CLAUSE_END = re.compile(r'[,;:，、；：]$')


def _voice_slug(name):
    plain = unicodedata.normalize('NFD', name.replace('Đ', 'D').replace('đ', 'd')).encode('ascii', 'ignore').decode()
    return 'vn-' + re.sub(r'[^a-z]+', '', plain.lower())


if VIENEU_PY.exists() and VIENEU_WORKER.exists():
    for _name, _tag in VIENEU_VOICES:
        VOICES[_voice_slug(_name)] = {'engine': 'vieneu', 'name': _name, 'label': _name, 'tag': _tag, 'group': VIENEU_GROUP,
                                      'lang': 'vi'}


def clone_available():
    return VIENEU_PY.exists() and VIENEU_WORKER.exists()


def _add_custom(folder):
    try:
        meta = json.loads((folder / 'voice.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return
    voice = {'engine': 'vieneu', 'name': meta['label'], 'label': meta['label'], 'tag': meta['tag'],
             'group': CUSTOM_GROUP, 'lang': 'vi', 'custom': True, 'file': str(folder / 'voice.json'),
             'created': meta.get('created', 0)}
    if meta.get('engine') == 'omni':
        # Giọng OmniVoice đọc được mọi tiếng của app; chỉ dùng ở Text to Speech vì chạy chậm
        voice.update(engine='omni', lang=meta.get('lang', 'vi'), multi=True, steps=meta.get('steps', 16))
    VOICES[folder.name] = voice


def load_custom_voices():
    """Giọng đã clone từ trước (VieNeu: my-…, OmniVoice: omni-…), mới nhất ở trên."""
    if not CUSTOM_DIR.is_dir():
        return
    patterns = (['my-*'] if clone_available() else []) + ([OMNI_VOICE_PREFIX + '*'] if omni_available() else [])
    folders = [f for p in patterns for f in CUSTOM_DIR.glob(p)]
    for folder in sorted(folders, key=lambda p: -p.stat().st_mtime):
        _add_custom(folder)


def speaks(voice, target):
    """Giọng đọc được tiếng này: giọng chuẩn của tiếng đó, hoặc giọng Microsoft đa ngôn ngữ."""
    return voice['lang'] == target or bool(voice.get('multi'))


class DubError(Exception):
    """Lỗi có thông báo dễ hiểu để hiện cho người dùng."""


class Cancelled(Exception):
    pass


# ---------- ffmpeg ----------
def probe(path):
    """Độ dài và loại luồng của file, đọc bằng thư viện av có sẵn (faster-whisper dùng nó) nên bản cài
    không cần kèm ffprobe.exe nặng 100 MB."""
    import av
    try:
        with av.open(str(path)) as f:
            duration = (f.duration or 0) / av.time_base
            kinds = {s.type for s in f.streams}
            if not duration:  # vài định dạng không ghi độ dài chung: lấy luồng dài nhất
                duration = max((float(s.duration * s.time_base) for s in f.streams if s.duration and s.time_base),
                               default=0)
    except (OSError, ValueError, av.FFmpegError):
        raise DubError('Không đọc được file này, có thể file bị lỗi hoặc không phải video.')
    return {'duration': duration, 'video': 'video' in kinds, 'audio': 'audio' in kinds}


def decode_clip(path):
    """Đọc mp3 thành mảng int16 mono, cắt khoảng lặng hai đầu."""
    raw = subprocess.run(
        ['ffmpeg', '-v', 'error', '-i', str(path), '-f', 's16le', '-ac', '1', '-ar', str(SR), 'pipe:1'],
        capture_output=True, check=True,
    ).stdout
    pcm = np.frombuffer(raw, dtype=np.int16)
    loud = np.flatnonzero(np.abs(pcm.astype(np.int32)) > 300)
    if not loud.size:
        return pcm[:0]
    pad = int(SR * 0.03)
    return pcm[max(0, loud[0] - pad):loud[-1] + pad]


# ---------- Nhận dạng giọng nói ----------
_gpu_failed = False
MODEL_FILES = ['config.json', 'preprocessor_config.json', 'model.bin', 'tokenizer.json', 'vocabulary.*']


def _add_gpu_libs():
    """Gói pip của NVIDIA để DLL trong site-packages, còn ctranslate2 tìm chúng qua PATH."""
    roots = site.getsitepackages() + [site.getusersitepackages()]
    folders = [str(Path(r) / 'nvidia' / n / 'bin') for r in roots for n in ('cublas', 'cudnn')]
    folders = [f for f in folders if Path(f).is_dir()] + [str(addons.GPU_DIR)]  # thư mục này có thể xuất hiện sau
    os.environ['PATH'] = os.pathsep.join(folders + [os.environ.get('PATH', '')])


_add_gpu_libs()


def gpu_libs_ready():
    folders = [Path(p) for p in os.environ.get('PATH', '').split(os.pathsep) if p]
    return all(any((f / name).is_file() for f in folders) for name in ('cublas64_12.dll', 'cudnn_ops64_9.dll'))


def has_card():
    import ctranslate2
    return ctranslate2.get_cuda_device_count() > 0


def retry_gpu():
    global _gpu_failed
    _gpu_failed = False


def get_device():
    return 'cuda' if not _gpu_failed and gpu_libs_ready() and has_card() else 'cpu'


def fetch_model(repo, on_progress, patterns=MODEL_FILES, **options):
    """Tải mô hình lần đầu, báo on_progress(số byte đã có, tổng) và on_progress có thể raise để huỷ.
    Huỷ thì việc tải vẫn chạy nền cho xong; tắt app giữa chừng thì lần sau tải tiếp phần còn lại."""
    from huggingface_hub import snapshot_download
    from tqdm.auto import tqdm
    bars = []
    failure = []

    class Bytes(tqdm):
        def __init__(self, *args, **kwargs):
            kwargs.update(disable=False, file=io.StringIO())
            super().__init__(*args, **kwargs)
            if self.unit == 'B' and not str(self.desc).startswith('Downloading bytes'):
                bars.append(self)  # thanh tính theo dữ liệu đã ghi xuống đĩa

    def run():
        try:
            snapshot_download(repo, allow_patterns=patterns, tqdm_class=Bytes, **options)
        except Exception as e:
            failure.append(e)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    while thread.is_alive():
        # Có bộ tăng tốc hf_xet thì hub dùng một thanh chung; không có thì mỗi file một thanh, tải song song.
        # Lấy thanh có tổng lớn nhất (thanh chung, hoặc file mô hình chính) để file nhỏ không làm nhảy tiến độ.
        bar = max(bars, key=lambda b: b.total or 0, default=None)
        on_progress(bar.n if bar else 0, (bar.total or 0) if bar else 0)
        thread.join(0.4)
    if failure:
        print(f'Không tải được mô hình {repo}: {failure[0]}', flush=True)
        raise DubError('Không tải được mô hình nghe. Kiểm tra mạng và dung lượng ổ đĩa rồi thử lại, '
                       'phần đã tải sẽ được giữ lại.')


def _run_whisper(path, model_name, language, device, on_progress):
    from faster_whisper import BatchedInferencePipeline, WhisperModel
    gpu = device == 'cuda'
    model = WhisperModel(model_name, device=device, compute_type='int8_float16' if gpu else 'int8')
    on_progress(0)
    segments, info = BatchedInferencePipeline(model).transcribe(
        str(path), language=language or None, task='transcribe', batch_size=8 if gpu else 4,
        word_timestamps=True, without_timestamps=False, condition_on_previous_text=False,
    )
    words = []
    for s in segments:
        if s.text.strip() and not (s.no_speech_prob > 0.6 and s.avg_logprob < -1):
            words += [{'start': float(w.start), 'end': float(w.end), 'text': w.word} for w in s.words or []]
        on_progress(min(1, s.end / max(info.duration, 1)))
    return words, info.language


def transcribe(path, model_name, language, on_progress):
    """Nghe bằng card đồ hoạ nếu được; card thiếu thư viện hoặc hết bộ nhớ thì chuyển sang CPU."""
    global _gpu_failed
    device = get_device()
    try:
        return _run_whisper(path, model_name, language, device, on_progress)
    except RuntimeError as e:
        if device == 'cpu' or not re.search(r'cuda|cublas|cudnn|out of memory', str(e), re.IGNORECASE):
            raise
        print(f'Không nghe được bằng card đồ hoạ, chuyển sang CPU: {e}')
    _gpu_failed = True
    return _run_whisper(path, model_name, language, 'cpu', on_progress)


def split_sentences(words, max_chars=200, max_dur=10.0, max_gap=0.7):
    """Ghép từng từ thành câu: mỗi câu là một ý, không dính sang lời của người nói kế tiếp."""
    out, cur = [], []

    def flush(n):
        text = ''.join(w['text'] for w in cur[:n]).strip()
        if text:
            out.append({'start': cur[0]['start'], 'end': cur[n - 1]['end'], 'text': text})
        del cur[:n]

    for w in words:
        if cur and w['start'] - cur[-1]['end'] > max_gap:
            flush(len(cur))
        cur.append(w)
        text = ''.join(x['text'] for x in cur).strip()
        if SENTENCE_END.search(text) and not ABBREVIATION.search(text):
            flush(len(cur))
        elif len(text) > max_chars or cur[-1]['end'] - cur[0]['start'] > max_dur:
            commas = [i + 1 for i, x in enumerate(cur[:-1]) if CLAUSE_END.search(x['text'].strip())]
            flush(commas[-1] if commas else len(cur) - 1 or 1)
    flush(len(cur))
    return out


# ---------- Đọc lời đã dịch ----------
def vieneu_ready():
    return not VIENEU_DIR or (Path(VIENEU_DIR) / 'xong.txt').is_file()


def clone_ready():
    return not VIENEU_DIR or (Path(VIENEU_DIR) / 'clone-xong.txt').is_file()


def _fetch_parts(models, size, marker, on_progress):
    root = Path(VIENEU_DIR)
    base = 0
    for repo, revision, patterns, folder in models:
        seen = [0]

        def step(done, total):
            seen[0] = total
            on_progress(base + done, max(size, base + total))

        fetch_model(repo, step, patterns, revision=revision, local_dir=root / folder)
        base += seen[0]
    (root / marker).write_text('ok', encoding='utf-8')


def fetch_vieneu(on_progress):
    """Tải mô hình VieNeu bản chạy bằng CPU. Khi xong app đọc được mà không cần mạng."""
    _fetch_parts(VIENEU_MODELS, VIENEU_SIZE, 'xong.txt', on_progress)


def fetch_vieneu_clone(on_progress):
    """Tải phần mô hình chỉ dùng khi clone giọng (~110 MB), lần đầu clone mới cần."""
    _fetch_parts(VIENEU_CLONE_MODELS, VIENEU_CLONE_SIZE, 'clone-xong.txt', on_progress)


async def _save(text, voice, rate, path, tries, pitch=0):
    """Dịch vụ thỉnh thoảng trả về rỗng hoặc từ chối kết nối: thử lại vài lần. pitch tính bằng Hz."""
    for attempt in range(tries):
        try:
            # Thời gian chờ ngắn: một kết nối treo không được giữ chậm cả video
            await edge_tts.Communicate(text, voice, rate=f'{rate:+d}%', pitch=f'{pitch:+d}Hz', connect_timeout=6,
                                       receive_timeout=12).save(str(path))
            if path.stat().st_size:
                return True
        except Exception:
            pass
        await asyncio.sleep(min(0.3 + attempt * 0.3, 1.5))
    return False


async def _say(text, voice, rate, path, tries, split, pitch=0):
    if await _save(text, voice, rate, path, tries, pitch):
        return True
    # Câu vẫn lỗi -> đọc từng vế rồi nối lại (mp3 nối trực tiếp được)
    parts = [t.strip() for t in re.split(r'(?<=[,;:])\s+|(?<=[，；：、])', text) if re.search(r'\w', t)]
    if not split or len(parts) < 2:
        return False
    data = b''
    tmp = path.with_suffix('.part')
    for part in parts:
        if not await _save(part, voice, rate, tmp, tries, pitch):
            return False
        data += tmp.read_bytes()
    tmp.unlink(missing_ok=True)
    path.write_bytes(data)
    return True


_local = threading.local()


def _start_worker(args, log):
    return subprocess.Popen(
        [str(VIENEU_PY), '-X', 'utf8', str(VIENEU_WORKER), *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=log, text=True, encoding='utf-8', errors='replace',
        env=dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1'),
    )


def _stop_worker(proc):
    """Trên Windows venv chạy qua tiến trình trung gian nên phải tắt cả nhánh; Mac không có taskkill
    và venv không có tiến trình trung gian, tắt thẳng là đủ."""
    if proc.poll() is None:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)], capture_output=True)
        else:
            proc.kill()
        proc.wait()


def _worker_error(log):
    lines = Path(log).read_text(encoding='utf-8', errors='replace').strip().splitlines()
    return DubError('Không chạy được giọng VieNeu: ' + (lines[-1] if lines else 'lỗi không rõ'))


class VieneuSession:
    """Nạp giọng VieNeu một lần cho cả video: lượt đọc lại các câu đã rút gọn không phải chờ nạp lại.
    Chỉ có tác dụng trong luồng đang làm video, nút Nghe thử chạy song song vẫn đọc riêng."""

    def __init__(self, folder):
        self.log = Path(folder) / 'vieneu.log'
        self.err = None
        self.proc = None

    def __enter__(self):
        _local.vieneu = self
        return self

    def __exit__(self, kind, *rest):
        _local.vieneu = None
        if self.proc:
            if kind is None:  # xong việc: đóng stdin để tiến trình tự thoát
                try:
                    self.proc.stdin.close()
                    self.proc.wait(10)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            _stop_worker(self.proc)
        if self.err:
            self.err.close()

    def read(self, spec, count, on_progress):
        if not self.proc:
            self.err = open(self.log, 'w', encoding='utf-8')
            self.proc = _start_worker(['--phien'], self.err)
        try:
            self.proc.stdin.write(f'{spec}\n')
            self.proc.stdin.flush()
        except OSError:
            pass  # tiến trình đã tắt: báo lỗi bên dưới
        for line in self.proc.stdout:
            if line.startswith('XONG '):
                on_progress(int(line.split()[1]) / count)
            elif line.startswith('HET'):
                return
        self.err.flush()
        raise _worker_error(self.log)


def _synth_vieneu(jobs, voice, on_progress):
    spec = jobs[0][2].with_name('vieneu.json')
    items = [{'text': j[0], 'path': str(j[2])} for j in jobs]
    spec.write_text(json.dumps({'voice': voice, 'items': items, 'model_dir': VIENEU_DIR}, ensure_ascii=False),
                    encoding='utf-8')
    session = getattr(_local, 'vieneu', None)
    if session:
        session.read(spec, len(jobs), on_progress)
    else:
        log = spec.with_suffix('.log')
        with open(log, 'w', encoding='utf-8') as err:
            proc = _start_worker([str(spec)], err)
            proc.stdin.close()
            try:
                for line in proc.stdout:
                    if line.startswith('XONG '):
                        on_progress(int(line.split()[1]) / len(jobs))
                proc.wait()
            finally:
                _stop_worker(proc)  # bị huỷ giữa chừng
        if proc.returncode:
            raise _worker_error(log)
    return [i for i, j in enumerate(jobs) if not j[2].exists() or not j[2].stat().st_size]


def synthesize(jobs, voice, on_progress, tries=TTS_TRIES, split=False):
    """jobs: danh sách (text, rate, path) hoặc (text, rate, path, pitch_hz). Trả về chỉ số các câu không đọc được."""
    if jobs and voice['engine'] == 'vieneu':
        return _synth_vieneu(jobs, {'file': voice['file']} if voice.get('file') else voice['name'], on_progress)
    name = voice['name']
    failed = []

    async def run():
        sem = asyncio.Semaphore(8)
        done = [0]

        async def one(index, job):
            async with sem:
                if not await _say(job[0], name, job[1], job[2], tries, split, job[3] if len(job) > 3 else 0):
                    failed.append(index)
            done[0] += 1
            on_progress(done[0] / len(jobs))

        tasks = [asyncio.ensure_future(one(i, j)) for i, j in enumerate(jobs)]
        try:
            await asyncio.gather(*tasks)
        except BaseException:
            for t in tasks:
                t.cancel()
            raise

    if jobs:
        asyncio.run(run())
    return failed


def read_all(jobs, voice, report, label='tiếng Việt'):
    """Đọc mọi câu, câu lỗi được đọc lại ở lượt sau, cuối cùng dùng giọng dự phòng để video vẫn xong.
    Trả về (chỉ số các câu bỏ trống, số câu dùng giọng dự phòng)."""
    def again(failed, chosen, **options):
        order = sorted(failed)
        return {order[k] for k in synthesize([jobs[i] for i in order], chosen, lambda p: None, **options)}

    failed = set(synthesize(jobs, voice, lambda p: report(f'Đang đọc lời {label}…', 55 + p * 28)))
    if failed and voice['engine'] == 'edge':
        report(f'Đang đọc lời {label}, dịch vụ giọng đang chậm nên app thử lại…', 83)
        failed = again(failed, voice, split=True)
    backup = VOICES.get(voice.get('backup'))
    substituted = len(failed)
    if failed and backup:
        report(f'Đang đọc lời {label}, {substituted} câu dùng giọng dự phòng…', 84)
        failed = again(failed, backup)
    return failed, substituted - len(failed)


_sample_lock = threading.Lock()


def voice_sample(voice_id, lang='vi'):
    """Trả về file nghe thử của giọng đọc tiếng lang, chưa có thì tạo rồi lưu lại để lần sau mở ngay.
    Mẫu tiếng Việt giữ tên cũ để dùng lại các file đã có."""
    voice = VOICES[voice_id]
    if voice.get('custom'):  # giọng clone: mẫu tạo lúc clone, nằm cùng thư mục với giọng
        path = Path(voice['file']).with_name('mau.mp3')
        folder = path.parent
    else:
        name = f'{voice_id}.mp3' if lang == 'vi' else f'{voice_id}.{lang}.mp3'
        if (SAMPLES / name).exists():  # mẫu đóng sẵn trong gói
            return SAMPLES / name
        # Chạy từ mã nguồn thì lưu cạnh mẫu có sẵn để lần đóng gói sau mang theo; bản cài (thư mục app có thể
        # chỉ đọc, như gói app trên Mac) thì lưu vào thư mục dữ liệu
        folder = SAMPLES if addons.DATA.resolve() == BASE else addons.DATA / 'giong-mau'
        path = folder / name
    with _sample_lock:
        if path.exists():
            return path
        folder.mkdir(parents=True, exist_ok=True)
        raw = path.with_suffix('.wav' if voice['engine'] == 'vieneu' else '.tmp.mp3')
        if synthesize([(SAMPLE_TEXTS[lang], 0, raw)], voice, lambda p: None):
            raise DubError('Không tạo được giọng mẫu. Kiểm tra mạng rồi thử lại.')
        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(raw), '-ac', '1', '-b:a', '96k', str(path)],
                       capture_output=True, check=True)
        raw.unlink(missing_ok=True)
    return path


def clone_voice(src, workdir, label, tag, start, denoise, report):
    """Tạo giọng mới từ đoạn âm thanh mẫu src (bắt đầu từ giây start). Trả về mã giọng.
    report(chữ, phần trăm) có thể raise để huỷ."""
    workdir = Path(workdir)
    ref = workdir / 'mau-goc.wav'
    report('Đang chuẩn bị đoạn mẫu…', 10)
    # Bỏ lặng ở đầu và rút các quãng nghỉ dài: 8 giây đầu mô hình dùng được nhiều lời nói nhất
    clean = ('highpass=f=60,silenceremove=start_periods=1:start_threshold=-45dB:stop_periods=-1:'
             'stop_duration=0.5:stop_threshold=-45dB:stop_silence=0.2')
    r = subprocess.run(['ffmpeg', '-y', '-v', 'error', '-ss', f'{start:.2f}', '-i', str(src), '-vn', '-af', clean,
                        '-ac', '1', '-ar', '44100', '-t', str(CLONE_MAX), str(ref)], capture_output=True)
    if r.returncode or not ref.is_file():
        raise DubError('Không đọc được âm thanh trong file này. Hãy thử file khác như MP3, WAV, M4A.')
    seconds = probe(ref)['duration']
    if seconds < CLONE_MIN:
        raise DubError(f'Đoạn mẫu chỉ có khoảng {seconds:.0f} giây lời nói. Cần ít nhất {CLONE_MIN} giây, '
                       'tốt nhất 8 đến 12 giây nói liền, rõ ràng, không nhạc nền.')
    voice_id = 'my-' + os.urandom(4).hex()
    out, sample = _enroll(ref, workdir, denoise, report)
    report('Đang lưu giọng…', 95)
    _store(CUSTOM_DIR / voice_id, ref, out, sample,
           {'label': label, 'tag': tag, 'created': time.time(), 'seconds': round(seconds, 1), 'denoise': bool(denoise)})
    _add_custom(CUSTOM_DIR / voice_id)
    return voice_id


def _enroll(ref, workdir, denoise, report, blend=None):
    """Chạy worker tạo giọng từ ref. Trả về (file voice.json chỉ có emb và codes, file wav câu đọc thử)."""
    out = workdir / 'voice.json'
    sample = workdir / 'mau.wav'
    spec = workdir / 'clone.json'
    spec.write_text(json.dumps({'ref': str(ref), 'out': str(out), 'denoise': bool(denoise), 'model_dir': VIENEU_DIR,
                                'sample_text': SAMPLE_TEXT, 'sample_path': str(sample), 'blend': blend},
                               ensure_ascii=False), encoding='utf-8')
    report('Đang nạp mô hình giọng…', 20)
    log = workdir / 'clone.log'
    with open(log, 'w', encoding='utf-8') as err:
        proc = _start_worker(['--clone', str(spec)], err)
        proc.stdin.close()
        try:
            for line in proc.stdout:
                if line.startswith('XONG 1'):
                    report('Đang đọc thử bằng giọng mới…', 70)
            proc.wait()
        finally:
            _stop_worker(proc)  # bị huỷ giữa chừng
    if proc.returncode or not out.is_file() or not sample.is_file():
        raise _worker_error(log)
    return out, sample


def _store(folder, ref, out, sample, meta):
    """Lưu giọng vào folder: voice.json (emb, codes và thông tin), mau.mp3 nghe thử, mau-goc.wav để phối lại sau."""
    data = json.loads(out.read_text(encoding='utf-8'))
    data.update(meta)
    folder.mkdir(parents=True)
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(sample), '-ac', '1', '-b:a', '96k', str(folder / 'mau.mp3')],
                   capture_output=True, check=True)
    shutil.copyfile(ref, folder / 'mau-goc.wav')
    (folder / 'voice.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


# ---------- Phối giọng (voice remix) ----------
REMIX_DRAFTS = CUSTOM_DIR / '_nhap'  # giọng phối thử, chưa lưu; xoá khi mở app
BASE_CACHE = CUSTOM_DIR / '_goc'     # đoạn đọc mẫu của giọng có sẵn, làm nguyên liệu để phối
REMIX_TEXT = ('Xin chào các bạn, hôm nay mình sẽ kể cho các bạn nghe một câu chuyện nhỏ. '
              'Ngày xưa, ở một ngôi làng ven sông, có một cậu bé rất thích đọc sách và hay hỏi ông nội đủ thứ chuyện.')
# Tên: (thấp nhất, cao nhất, mặc định). pitch, formant: nửa cung; tempo: lần; warmth: dB; tremble: 0 - 10
REMIX_PARAMS = {'pitch': (-8, 8, 0), 'formant': (-4, 4, 0), 'tempo': (0.75, 1.3, 1), 'warmth': (-6, 6, 0),
                'tremble': (0, 10, 0)}


def remix_params(values):
    """Thông số phối giọng đã kẹp trong giới hạn. Giá trị không phải số thì ValueError."""
    return {k: round(min(hi, max(lo, float(values.get(k, d)))), 2) for k, (lo, hi, d) in REMIX_PARAMS.items()}


def remix_filter(p, rate=44100):
    """Chuỗi bộ lọc ffmpeg: đổi âm sắc (formant) bằng asetrate, phần cao độ còn lại bằng rubberband giữ formant,
    rồi nhịp nói, độ ấm (bass/treble) và độ run."""
    shift = 2 ** (p['formant'] / 12)
    rest = 2 ** ((p['pitch'] - p['formant']) / 12)
    parts = [f'aresample={rate}']
    if shift != 1:
        parts += [f'asetrate={rate * shift:.0f}', f'aresample={rate}']
    parts.append(f'atempo={p["tempo"] / shift:.5f}')
    if rest != 1:
        parts.append(f'rubberband=pitch={rest:.5f}:formant=preserved')
    if p['warmth']:
        parts += [f'bass=g={p["warmth"]:.1f}:f=200', f'treble=g={-p["warmth"]:.1f}:f=3500']
    if p['tremble']:
        parts.append(f'vibrato=f=5.5:d={p["tremble"] * 0.025:.3f}')
    return ','.join(parts)


def _base_audio(voice_id, workdir):
    """Đoạn giọng làm nguyên liệu: giọng clone dùng đúng đoạn mẫu đã lưu; giọng có sẵn thì đọc một đoạn mẫu
    (lưu lại cho lần sau). Trả về (file wav, có nên khử ồn không)."""
    voice = VOICES[voice_id]
    if voice.get('custom'):
        ref = Path(voice['file']).with_name('mau-goc.wav')
        if ref.is_file():
            meta = json.loads(Path(voice['file']).read_text(encoding='utf-8'))
            return ref, bool(meta.get('denoise', True))
    path = BASE_CACHE / f'{voice_id}.wav'
    if not path.is_file():
        BASE_CACHE.mkdir(parents=True, exist_ok=True)
        raw = Path(workdir) / ('goc.wav' if voice['engine'] == 'vieneu' else 'goc.mp3')
        if synthesize([(REMIX_TEXT, 0, raw)], voice, lambda p: None, split=True):
            raise DubError('Không đọc được đoạn mẫu bằng giọng gốc. Kiểm tra mạng rồi thử lại, hoặc chọn giọng khác.')
        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(raw), '-ac', '1', '-ar', '44100', str(path)],
                       capture_output=True, check=True)
    return path, False


def remix_voice(base_id, params, blend_id, blend, workdir, report):
    """Phối giọng base_id theo params, có thể pha với giọng blend_id (tỉ lệ blend 0..0,75).
    Kết quả là bản nháp; trả về mã bản nháp, lưu bằng save_remix."""
    workdir = Path(workdir)
    report('Đang chuẩn bị giọng gốc…', 5)
    base, denoise = _base_audio(base_id, workdir)
    report('Đang biến đổi đoạn mẫu…', 12)
    ref = workdir / 'mau-goc.wav'
    r = subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(base), '-af', remix_filter(params), '-ac', '1',
                        str(ref)], capture_output=True)
    if r.returncode or not ref.is_file():
        print(r.stderr.decode('utf-8', 'replace'), flush=True)
        raise DubError('Không biến đổi được đoạn mẫu. Hãy chỉnh nhẹ các thông số rồi thử lại.')
    mix = None
    if blend_id and blend:
        other = VOICES[blend_id]
        mix = {'voice': {'file': other['file']} if other.get('file') else other['name'], 'weight': blend}
    out, sample = _enroll(ref, workdir, denoise, report, mix)
    report('Đang lưu bản phối…', 95)
    draft = 'nhap-' + os.urandom(4).hex()
    _store(REMIX_DRAFTS / draft, ref, out, sample, {'base': base_id, 'params': params, 'blendVoice': blend_id,
                                                    'blend': blend, 'denoise': denoise})
    return draft


def draft_folder(draft):
    if not re.fullmatch(r'nhap-[0-9a-f]{8}', draft or ''):
        return None
    folder = REMIX_DRAFTS / draft
    return folder if (folder / 'voice.json').is_file() else None


def save_remix(draft, label, tag):
    """Chuyển bản nháp vào Giọng của tôi. Trả về mã giọng, hoặc None nếu bản nháp không còn."""
    folder = draft_folder(draft)
    if not folder:
        return None
    meta = json.loads((folder / 'voice.json').read_text(encoding='utf-8'))
    meta.update(label=label, tag=tag, created=time.time())
    (folder / 'voice.json').write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
    voice_id = 'my-' + os.urandom(4).hex()
    os.replace(folder, CUSTOM_DIR / voice_id)
    _add_custom(CUSTOM_DIR / voice_id)
    return voice_id


def remove_custom_voice(voice_id):
    voice = VOICES.get(voice_id)
    if not voice or not voice.get('custom'):
        return False
    VOICES.pop(voice_id, None)
    shutil.rmtree(Path(voice['file']).parent, ignore_errors=True)
    return True


def speed_up(pcm, speed):
    r = subprocess.run(
        ['ffmpeg', '-v', 'error', '-f', 's16le', '-ac', '1', '-ar', str(SR), '-i', 'pipe:0',
         '-af', f'atempo={speed:.3f}', '-f', 's16le', 'pipe:1'],
        input=pcm.tobytes(), capture_output=True, check=True,
    )
    return np.frombuffer(r.stdout, dtype=np.int16)


def _limit(cues, i, total):
    """Lúc câu i phải đọc xong để câu sau bắt đầu đúng giờ."""
    return cues[i + 1]['start'] - GAP if i + 1 < len(cues) else total


def plan(cues, durs, total):
    """Xếp lời đọc: mỗi câu bắt đầu đúng lúc lời gốc, câu dài được bắt đầu sớm hơn chút nếu trước đó im lặng,
    rồi đọc nhanh hơn (tối đa MAX_SPEED) để xong trước câu kế tiếp. Trả về (lúc bắt đầu, tốc độ) của từng câu."""
    starts, speeds = [], []
    end = 0.0
    for i, c in enumerate(cues):
        if not durs[i]:  # câu không đọc được: bỏ trống
            starts.append(c['start'])
            speeds.append(1.0)
            continue
        limit = _limit(cues, i, total)
        start = max(c['start'], end + GAP)
        over = durs[i] - (limit - start)
        if over > 0:
            start = max(end + GAP, c['start'] - EARLY, start - over)
        speed = min(MAX_SPEED, max(1.0, durs[i] / max(0.3, limit - start)))
        starts.append(start)
        speeds.append(speed)
        end = start + durs[i] / speed
    return starts, speeds


def too_long_lines(cues, durs, total, cps=translator.LANGS['vi']['cps']):
    """Các câu phải đọc nhanh hơn SHORTEN_AT mới kịp (câu ngắn: nhanh hơn MAX_SPEED), xét trong khoảng của riêng câu đó.
    Câu ngắn tính theo thời gian đọc, quy từ SHORT_LINE ký tự tiếng Việt sang tiếng đầu ra theo cps.
    Trả về {chỉ số câu: số ký tự tối đa để đọc vừa ở tốc độ thường}."""
    short = SHORT_LINE * cps / translator.LANGS['vi']['cps']
    found = {}
    for i, c in enumerate(cues):
        if not durs[i]:
            continue
        silence = c['start'] - (cues[i - 1]['end'] if i else 0)  # khoảng lặng ngay trước câu trong lời gốc
        room = _limit(cues, i, total) - c['start'] + min(EARLY, max(0.0, silence - GAP))
        need = durs[i] / max(0.3, room)
        if need > MAX_SPEED or (need > SHORTEN_AT and len(c['vi']) >= short):
            found[i] = max(round(8 * cps / translator.LANGS['vi']['cps']), int(len(c['vi']) / need * 0.95))
    return found


# ---------- Trộn âm ----------
def duck_envelope(spans, total, level, fs=100):
    """Âm gốc: nhỏ lại quanh các đoạn có lời, trở về bình thường ở đoạn nghỉ dài."""
    n = int(math.ceil(total * fs)) + 2
    g = np.ones(n, dtype=np.float32)
    merged = []
    for a, b in sorted(spans):
        if merged and a - merged[-1][1] < 0.7:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    for a, b in merged:
        g[int(a * fs):int(b * fs) + 1] = level
    up = (1 - level) / (0.5 * fs)    # trả lại từ từ sau câu
    down = (1 - level) / (0.15 * fs)  # giảm trước khi câu bắt đầu
    for i in range(1, n):
        g[i] = min(g[i], g[i - 1] + up)
    for i in range(n - 2, -1, -1):
        g[i] = min(g[i], g[i + 1] + down)
    return np.arange(n) / fs, g


def _mixed(src, dub, env_t, env_g, total, on_step):
    """Âm gốc nhỏ lại theo đường giảm âm lượng cộng giọng đọc, từng đoạn 2 giây, stereo float32.
    on_step(phần đã trộn 0-1) được gọi sau mỗi đoạn và có thể raise để huỷ."""
    dec = subprocess.Popen(
        ['ffmpeg', '-v', 'error', '-i', str(src), '-map', '0:a:0', '-f', 'f32le', '-ac', '2', '-ar', str(SR), 'pipe:1'],
        stdout=subprocess.PIPE,
    )
    frames = int(total * SR)
    pos = 0
    step = SR * 2
    try:
        while pos < frames:
            m = min(step, frames - pos)
            raw = dec.stdout.read(m * 8)
            orig = np.zeros((m, 2), dtype=np.float32)
            got = np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)
            orig[:len(got)] = got
            gain = np.interp(np.arange(pos, pos + m) / SR, env_t, env_g).astype(np.float32)
            voice = dub[pos:pos + m].astype(np.float32) / 32768
            yield orig * gain[:, None] + voice[:, None] * 0.85
            pos += m
            on_step(pos / frames)
    finally:
        dec.stdout.close()
        dec.kill()
        dec.wait()


def _feed(chunks, args, log=subprocess.DEVNULL):
    """Đưa âm thanh đã trộn vào ffmpeg, trả về mã thoát."""
    enc = subprocess.Popen(['ffmpeg', '-y', '-hide_banner', '-nostats', '-f', 'f32le', '-ac', '2', '-ar', str(SR),
                            '-i', 'pipe:0', *args], stdin=subprocess.PIPE, stderr=log)
    try:
        for chunk in chunks:
            enc.stdin.write(chunk.tobytes())
    finally:
        enc.stdin.close()
        enc.wait()
    return enc.returncode


def mix_audio(src, dub, env_t, env_g, total, out, on_progress):
    """Trộn hai lượt: lượt đầu đo độ to, lượt sau chỉnh về TARGET_LUFS rồi mã hoá. Trả về số dB đã chỉnh.
    on_progress(phần đã xong 0-1) có thể raise để huỷ."""
    log = Path(out).with_name('do-to.txt')
    with open(log, 'wb') as f:
        _feed(_mixed(src, dub, env_t, env_g, total, lambda p: on_progress(p / 2)),
              ['-af', 'ebur128=framelog=quiet', '-f', 'null', '-'], f)
    text = log.read_text(encoding='utf-8', errors='replace')
    found = re.search(r'I:\s+(-?[\d.]+) LUFS', text[text.rfind('Summary:'):])
    loudness = float(found.group(1)) if found else None
    # Video gần như im lặng thì không kéo to, tránh khuếch đại tiếng ồn
    gain = min(10.0, max(-10.0, TARGET_LUFS - loudness)) if loudness and loudness > -50 else 0.0
    if _feed(_mixed(src, dub, env_t, env_g, total, lambda p: on_progress(0.5 + p / 2)),
             # Trần 0,75 để đỉnh sau khi mã hoá AAC vẫn dưới -1 dBTP như các nền tảng khuyên
             ['-v', 'error', '-af', f'volume={gain:.2f}dB,alimiter=limit=0.75:level=false', '-c:a', 'aac', '-b:a', '192k',
              str(out)]):
        raise DubError('Không ghép được âm thanh.')
    return round(gain, 1)


SUB_TRACKS = {'vi': ('vie', 'Tiếng Việt'), 'en': ('eng', 'English'), 'fr': ('fra', 'Français'), 'zh': ('chi', '中文')}


def mux(video, audio, srt, out, target='vi'):
    """Ghép hình, tiếng và phụ đề. Phụ đề là một track riêng nên trình phát nào cũng bật tắt được."""
    code, title = SUB_TRACKS[target]
    base = ['ffmpeg', '-y', '-v', 'error', '-i', str(video), '-i', str(audio), '-i', str(srt),
            '-map', '0:v:0', '-map', '1:a:0', '-map', '2:s:0']
    tail = ['-c:a', 'copy', '-c:s', 'mov_text', '-metadata:s:s:0', f'language={code}', '-metadata:s:s:0', f'title={title}',
            '-movflags', '+faststart', str(out)]
    if subprocess.run(base + ['-c:v', 'copy'] + tail, capture_output=True).returncode == 0:
        return
    # Định dạng hình không đưa thẳng vào mp4 được -> mã hoá lại
    r = subprocess.run(base + ['-c:v', 'libx264', '-preset', 'fast', '-crf', '20', '-pix_fmt', 'yuv420p'] + tail,
                       capture_output=True)
    if r.returncode:
        raise DubError('Không xuất được video kết quả.')


def srt_time(t):
    ms = int(round(t * 1000))
    return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'


def write_srt(placed, path):
    rows = []
    for i, (start, end, text) in enumerate(placed, 1):
        rows.append(f'{i}\n{srt_time(start)} --> {srt_time(end)}\n{text}\n')
    Path(path).write_text('\n'.join(rows), encoding='utf-8-sig')


def shorten_lines(cues, clips, total, ai, voice, path_for, report):
    """Câu không kịp đọc trong khoảng của nó: nhờ AI nói gọn lại rồi đọc lại, tự nhiên hơn là đọc thật nhanh.
    Sửa thẳng cues và clips, trả về số câu đã rút gọn. path_for(số thứ tự câu) là file cho lần đọc lại."""
    targets = too_long_lines(cues, [len(c) / SR for c in clips], total, ai.cps)
    if not targets:
        return 0
    stage = f'Đang rút gọn {len(targets)} câu dài cho khớp thời gian…'
    report(stage, 85)
    items = [{'id': i, 'source': cues[i]['text'], 'text': cues[i]['vi'], 'max_chars': limit,
              'before': cues[i - 1]['vi'] if i else '', 'after': cues[i + 1]['vi'] if i + 1 < len(cues) else ''}
             for i, limit in targets.items()]
    new = ai.shorten(items, lambda text=None: report(text or stage, 85))
    order = sorted(new)
    if not order:
        return 0
    report('Đang đọc lại các câu đã rút gọn…', 86)
    again = [(new[i], 0, path_for(i)) for i in order]
    bad = set(synthesize(again, voice, lambda p: report('Đang đọc lại các câu đã rút gọn…', 86 + p)))
    shortened = 0
    for k, i in enumerate(order):
        clip = EMPTY if k in bad else decode_clip(again[k][2])
        if len(clip) and len(clip) < len(clips[i]):  # chỉ nhận khi thật sự đọc xong nhanh hơn
            clips[i] = clip
            cues[i]['vi'] = new[i]
            shortened += 1
    return shortened


# ---------- Text to Speech: đọc văn bản dài thành một file âm thanh ----------
TTS_CHUNK = 450          # ký tự mỗi đoạn gửi cho giọng đọc: đoạn ngắn thì dịch vụ ít lỗi và báo tiến độ mượt hơn
TTS_MAX_CHARS = 60000
SUBTITLE_LINE = 90       # ký tự tối đa mỗi dòng phụ đề của file .srt đi kèm
HZ_PER_STEP = 9          # một nấc cao độ (nửa cung) tương đương chừng này Hz với giọng Microsoft
SENTENCE_SPLIT = re.compile(r'(?<=[.!?…。！？])\s*|\n+')


def chunk_text(text, limit=TTS_CHUNK):
    """Chia văn bản thành các đoạn không dài quá limit ký tự, ngắt ở cuối câu, nếu không được thì ở dấu phẩy hoặc khoảng trắng."""
    pieces = []
    for sentence in (s.strip() for s in SENTENCE_SPLIT.split(text)):
        if not sentence:
            continue
        while len(sentence) > limit:
            cut = max(sentence.rfind(m, 0, limit) for m in (', ', '; ', ': ', '，', '；', '：', '、', ' '))
            cut = cut + 1 if cut > limit // 3 else limit
            pieces.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if sentence:
            pieces.append(sentence)
    chunks, cur = [], ''
    for p in pieces:
        if cur and len(cur) + 1 + len(p) > limit:
            chunks.append(cur)
            cur = p
        else:
            cur = f'{cur} {p}' if cur else p
    if cur:
        chunks.append(cur)
    return [c for c in chunks if re.search(r'\w', c)]


def retune(src, dst, speed, steps):
    """Đổi tốc độ và cao độ (steps nửa cung) của file bằng ffmpeg, cho giọng không tự chỉnh được như VieNeu."""
    factor = 2 ** (steps / 12)
    tempo = speed / factor  # đổi cao độ bằng asetrate làm nhanh theo, bù lại bằng atempo
    filters = ['aresample=48000']
    if steps:
        filters += [f'asetrate={48000 * factor:.0f}', 'aresample=48000']
    while tempo > 2.0:
        filters.append('atempo=2.0')
        tempo /= 2.0
    while tempo < 0.5:
        filters.append('atempo=0.5')
        tempo /= 0.5
    if abs(tempo - 1) > 0.005:
        filters.append(f'atempo={tempo:.4f}')
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(src), '-af', ','.join(filters), '-ac', '1', str(dst)],
                   capture_output=True, check=True)


def speak_text(text, voice, speed, steps, workdir, out, report, lang='vi', stopped=lambda: False):
    """Đọc cả văn bản thành file mp3 `out`. speed: 0,5 - 2 lần; steps: cao độ, -10 đến +10 nấc.
    report(chữ, phần trăm) có thể raise để huỷ; stopped() để dừng ngay giọng OmniVoice đang đọc dở.
    Trả về độ dài âm thanh (giây)."""
    workdir = Path(workdir)
    omni = voice['engine'] == 'omni'
    chunks = chunk_text(text, OMNI_CHUNK if omni else TTS_CHUNK)
    if not chunks:
        raise DubError('Không có chữ nào để đọc.')
    if omni:
        # OmniVoice tự đọc nhanh chậm (tự nhiên hơn tua lại); chỉ tốc độ ngoài khoảng nó hỗ trợ mới tua thêm bằng ffmpeg
        meta = json.loads(Path(voice['file']).read_text(encoding='utf-8'))
        native = min(OMNI_SPEED[1], max(OMNI_SPEED[0], speed))
        files = omni_render(Path(voice['file']).with_name('mau-goc.wav'), meta['ref_text'], chunks, lang,
                            voice.get('steps', 16), native, workdir, report, stopped, 3, 82)
        speed /= native
        local = True
    else:
        local = voice['engine'] == 'vieneu'
        ext = '.wav' if local else '.mp3'
        rate, hz = round((speed - 1) * 100), round(steps * HZ_PER_STEP)
        jobs = [(c, rate, workdir / f'{i}{ext}', hz) for i, c in enumerate(chunks)]
        label = f'{len(chunks)} đoạn' if len(chunks) > 1 else 'văn bản'
        report(f'Đang đọc {label}…', 5)
        failed = set(synthesize(jobs, voice, lambda p: report(f'Đang đọc {label}…', 5 + p * 75)))
        if failed and not local:
            report('Dịch vụ giọng đang chậm, app thử lại…', 80)
            order = sorted(failed)
            failed = {order[k] for k in synthesize([jobs[i] for i in order], voice, lambda p: None, split=True)}
        if failed:
            raise DubError('Dịch vụ giọng đọc không phản hồi. Kiểm tra mạng rồi thử lại, hoặc chọn giọng khác như VieNeu.')
        files = [j[2] for j in jobs]
    if local and (abs(speed - 1) > 0.005 or steps):
        report('Đang chỉnh tốc độ và cao độ…', 84)
        tuned = [f.with_name(f.stem + '_t.wav') for f in files]
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda pair: retune(pair[0], pair[1], speed, steps), zip(files, tuned)))
        files = tuned
    report('Đang ghép âm thanh…', 90)
    listing = workdir / 'danh-sach.txt'
    listing.write_text(''.join(f"file '{f.as_posix()}'\n" for f in files), encoding='utf-8')
    r = subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', str(listing),
                        '-ac', '1', '-c:a', 'libmp3lame', '-b:a', '128k', str(out)], capture_output=True)
    if r.returncode or not Path(out).exists():
        raise DubError('Không ghép được file âm thanh.')
    # Phụ đề .srt: các đoạn nối liền nhau nên mốc thời gian là tổng độ dài các đoạn trước; trong một đoạn chia theo số chữ
    cues, start = [], 0.0
    for chunk, f in zip(chunks, files):
        length = probe(f)['duration']
        lines = chunk_text(chunk, SUBTITLE_LINE) or [chunk]
        weight = sum(len(x) for x in lines)
        at = start
        for x in lines:
            end = at + length * len(x) / weight
            cues.append((at, end, x))
            at = end
        start += length
    write_srt(cues, Path(out).with_suffix('.srt'))
    return round(probe(out)['duration'], 1)


# ---------- OmniVoice clone ----------
# Mô hình k2-fsa/OmniVoice (trọng số CC-BY-NC, chỉ dùng phi thương mại) chạy trong môi trường Python riêng có PyTorch,
# cài bằng cai-omnivoice.bat. Giọng OmniVoice chỉ là đoạn mẫu và lời của nó: mỗi lần đọc mô hình nghe lại đoạn mẫu.
# Chạy bằng CPU khá chậm nên chỉ dùng ở Text to Speech (giới hạn ký tự riêng), không dùng để lồng tiếng.
OMNI_PY = Path(os.environ.get('LONGTIENG_OMNI_PY') or BASE.parent / '.venv-omnivoice' / 'Scripts' / 'python.exe')
OMNI_WORKER = BASE / 'omni_worker.py'
OMNI_REPO = 'k2-fsa/OmniVoice'
OMNI_TTS_MAX = 5000             # ký tự tối đa mỗi lần Text to Speech bằng giọng OmniVoice (~6 phút âm thanh)
OMNI_CHUNK = 220                # chia nhỏ để báo tiến độ từng đoạn
OMNI_STEPS = (8, 16, 32)
OMNI_SPEED = (0.7, 1.5)         # tốc độ OmniVoice tự đọc được; ngoài khoảng này tua thêm bằng ffmpeg
OMNI_RTF = {8: 5.5, 16: 9.5, 32: 26}  # giây xử lý cho mỗi giây âm thanh, đo trên CPU Core i5 thế hệ 11
OMNI_REF_MIN, OMNI_REF_MAX = 3, 10   # giây lời nói trong đoạn mẫu, theo khuyến nghị của OmniVoice
OMNI_VOICE_PREFIX = 'omni-'     # giong-cua-toi/omni-xxxxxxxx/{voice.json, mau-goc.wav, mau.mp3}


def omni_available():
    return OMNI_PY.exists() and OMNI_WORKER.exists()


def omni_ready():
    """Mô hình OmniVoice đã tải về chưa (lần đầu tải khoảng 3 GB)."""
    from huggingface_hub import constants
    snapshots = Path(constants.HF_HUB_CACHE) / ('models--' + OMNI_REPO.replace('/', '--')) / 'snapshots'
    return any(snapshots.glob('*/model.safetensors'))


def omni_ref(src, start, workdir):
    """Cắt đoạn mẫu: bỏ lặng đầu, rút quãng nghỉ dài, mono 24 kHz, tối đa OMNI_REF_MAX giây. Trả về file wav."""
    ref = Path(workdir) / 'mau-goc.wav'
    clean = ('highpass=f=60,silenceremove=start_periods=1:start_threshold=-45dB:stop_periods=-1:'
             'stop_duration=0.5:stop_threshold=-45dB:stop_silence=0.2')
    r = subprocess.run(['ffmpeg', '-y', '-v', 'error', '-ss', f'{start:.2f}', '-i', str(src), '-vn', '-af', clean,
                        '-ac', '1', '-ar', '24000', '-t', str(OMNI_REF_MAX), str(ref)], capture_output=True)
    if r.returncode or not ref.is_file():
        raise DubError('Không đọc được âm thanh trong file mẫu. Hãy thử file khác như MP3, WAV, M4A.')
    seconds = probe(ref)['duration']
    if seconds < OMNI_REF_MIN:
        raise DubError(f'Đoạn mẫu chỉ có khoảng {seconds:.0f} giây lời nói. Cần ít nhất {OMNI_REF_MIN} giây, '
                       'tốt nhất 6 đến 10 giây nói liền, rõ ràng, không nhạc nền.')
    return ref


def omni_render(ref, ref_text, chunks, lang, steps, speed, workdir, report, stopped, lo=12, hi=95):
    """Đọc từng đoạn trong chunks bằng giọng của đoạn mẫu ref (lời là ref_text) thành các file wav 24 kHz.
    Tiến độ báo trong khoảng lo - hi phần trăm; stopped() trả True khi người dùng huỷ. Trả về danh sách file."""
    workdir = Path(workdir)
    items = [{'text': c, 'path': str(workdir / f'omni-{i}.wav')} for i, c in enumerate(chunks)]
    spec = workdir / 'omni.json'
    spec.write_text(json.dumps({'ref': str(ref), 'ref_text': ref_text, 'items': items, 'lang': lang, 'steps': steps,
                                'speed': speed, 'threads': os.cpu_count() or 4}, ensure_ascii=False), encoding='utf-8')
    report('Đang nạp mô hình OmniVoice…' if omni_ready() else 'Lần đầu dùng, đang tải mô hình OmniVoice (khoảng 3 GB)…', lo)
    start = lo + (hi - lo) * 0.05
    log = workdir / 'omni.log'
    cancelled = threading.Event()
    with open(log, 'w', encoding='utf-8') as err:
        proc = subprocess.Popen([str(OMNI_PY), '-X', 'utf8', str(OMNI_WORKER), str(spec)], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=err, text=True, encoding='utf-8', errors='replace',
                                env=dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1',
                                         HF_HUB_DISABLE_SYMLINKS_WARNING='1', HF_HUB_DISABLE_TELEMETRY='1'))

        def watch():  # mỗi đoạn có thể mất cả phút: huỷ phải dừng ngay, không chờ đoạn đang đọc xong
            while proc.poll() is None:
                if stopped():
                    cancelled.set()
                    _stop_worker(proc)
                    return
                time.sleep(0.5)

        threading.Thread(target=watch, daemon=True).start()
        try:
            for line in proc.stdout:
                if line.startswith('NAP'):
                    report(f'Đang đọc đoạn 1 / {len(chunks)}…' if len(chunks) > 1 else 'Đang đọc…', start)
                elif line.startswith('XONG '):
                    n = int(line.split()[1])
                    if n < len(chunks):
                        report(f'Đang đọc đoạn {n + 1} / {len(chunks)}…', start + (hi - start) * n / len(chunks))
            proc.wait()
        finally:
            _stop_worker(proc)
    if cancelled.is_set():
        raise Cancelled()
    files = [Path(x['path']) for x in items]
    if proc.returncode or not all(f.is_file() for f in files):
        lines = log.read_text(encoding='utf-8', errors='replace').strip().splitlines()
        print('\n'.join(lines[-20:]), flush=True)
        raise DubError('OmniVoice không đọc được: ' + (lines[-1] if lines else 'lỗi không rõ'))
    return files


def save_omni_voice(ref, ref_text, sample, meta):
    """Lưu giọng OmniVoice vào giong-cua-toi/omni-xxxxxxxx và thêm vào nhóm Giọng của tôi. Trả về id giọng."""
    voice_id = OMNI_VOICE_PREFIX + os.urandom(4).hex()
    folder = CUSTOM_DIR / voice_id
    folder.mkdir(parents=True)
    shutil.copyfile(ref, folder / 'mau-goc.wav')
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(sample), '-ac', '1', '-b:a', '96k', str(folder / 'mau.mp3')],
                   capture_output=True, check=True)
    (folder / 'voice.json').write_text(json.dumps({**meta, 'engine': 'omni', 'ref_text': ref_text,
                                                   'created': time.time()}, ensure_ascii=False), encoding='utf-8')
    _add_custom(folder)
    return voice_id


load_custom_voices()


# ---------- Toàn bộ quy trình ----------
def dub_video(src, workdir, out_video, out_srt, ai, voice='hoaimy', model='large-v3-turbo', language='', duck=0.12,
              rounds=1, report=lambda stage, pct: None):
    """Tiếng đầu ra theo ai.target (bộ dịch đã tạo cho tiếng đó)."""
    """report(chữ mô tả, phần trăm) được gọi liên tục; có thể raise Cancelled để dừng."""
    src, workdir = Path(src), Path(workdir)
    info = probe(src)
    if not info['video']:
        raise DubError('File này không có hình. Hãy chọn một file video.')
    if not info['audio']:
        raise DubError('Video này không có âm thanh nên không có gì để dịch.')
    total = info['duration']
    clock = [time.monotonic()]
    timing = {}

    def lap(name):
        now = time.monotonic()
        timing[name] = round(now - clock[0], 1)
        clock[0] = now

    report('Đang tải mô hình nhận dạng giọng nói…', 1)
    words, lang = transcribe(src, model, language, lambda p: report('Đang nghe và chép lại lời nói…', 2 + p * 23))
    lap('nghe')
    label = translator.LANGS[ai.target]['label']
    if lang == ai.target:
        raise DubError(f'Video này đã là {label} rồi.')
    cues = split_sentences(words)
    if not cues:
        raise DubError('Không nghe thấy lời nói nào trong video.')

    report('Đang đọc toàn bộ nội dung để hiểu ngữ cảnh…', 25)
    for i, c in enumerate(cues):
        limit = cues[i + 1]['start'] if i + 1 < len(cues) else total
        c['seconds'] = max(0.5, limit - c['start'])
    try:
        viet = ai.translate(cues, lambda stage, p: report(stage, 25 + p * 30), rounds)
    except translator.TranslateError as e:
        raise DubError(str(e))
    lap('dich')
    for c, t in zip(cues, viet):
        c['vi'] = t
    cues = [c for c in cues if re.search(r'\w', c['vi'])]
    if not cues:
        raise DubError('Bản dịch trống, không có gì để đọc.')

    chosen = VOICES.get(voice, VOICES['hoaimy'])
    local = chosen['engine'] == 'vieneu'
    clip_dir = workdir / 'clips'
    clip_dir.mkdir(exist_ok=True)
    ext = '.wav' if local else '.mp3'
    jobs = [(c['vi'], 0, clip_dir / f'{i}{ext}') for i, c in enumerate(cues)]
    report('Đang nạp giọng VieNeu…' if local else f'Đang đọc lời {label}…', 55)
    with VieneuSession(clip_dir) if local else contextlib.nullcontext():
        failed, substituted = read_all(jobs, chosen, report, label)
        if len(failed) > max(2, len(jobs) * 0.05):
            raise DubError('Dịch vụ giọng đọc không phản hồi. Kiểm tra mạng rồi thử lại, hoặc chọn giọng khác như VieNeu, Ava.')
        with ThreadPoolExecutor(8) as pool:
            clips = list(pool.map(lambda x: EMPTY if x[0] in failed else decode_clip(x[1][2]), enumerate(jobs)))
        shortened = shorten_lines(cues, clips, total, ai, chosen, lambda i: clip_dir / f'{i}_gon{ext}', report)

    starts, speeds = plan(cues, [len(c) / SR for c in clips], total)
    redo = [i for i, s in enumerate(speeds) if s > 1.02 and len(clips[i])]
    report('Đang căn lời khớp thời gian…', 87)
    if local:
        with ThreadPoolExecutor(8) as pool:
            for i, clip in zip(redo, pool.map(lambda k: speed_up(clips[k], speeds[k]), redo)):
                clips[i] = clip
    else:
        # Đọc lại các câu dài với tốc độ nhanh hơn: giọng tự nhiên hơn là tua âm thanh
        fit = synthesize([(cues[i]['vi'], math.ceil((speeds[i] - 1) * 100), clip_dir / f'{i}_fit.mp3') for i in redo],
                         chosen, lambda p: report('Đang căn lời khớp thời gian…', 87 + p), tries=3)
        for k, i in enumerate(redo):  # đọc lại không được thì tua nhanh bản đã có
            clips[i] = speed_up(clips[i], speeds[i]) if k in fit else decode_clip(clip_dir / f'{i}_fit.mp3')
    lap('doc')

    report('Đang trộn âm thanh…', 88)
    frames = int(total * SR)
    dub = np.zeros(frames, dtype=np.int16)
    placed, spans, delays = [], [], []
    end = 0.0
    for c, clip, planned in zip(cues, clips, starts):
        if not len(clip):
            continue
        start = max(planned, end + GAP)
        i = int(start * SR)
        part = clip[:max(0, frames - i)]
        if not len(part):
            break
        dub[i:i + len(part)] = part
        end = start + len(part) / SR
        placed.append((start, end, c['vi']))
        delays.append(start - c['start'])
        spans.append((c['start'], c['end']))
        spans.append((start, end))
    if not placed:
        raise DubError('Không tạo được giọng đọc cho video này.')

    env_t, env_g = duck_envelope(spans, total, duck)
    m4a = workdir / 'mix.m4a'
    gain = mix_audio(src, dub, env_t, env_g, total, m4a, lambda p: report('Đang trộn âm thanh…', 88 + p * 8))
    report('Đang xuất video…', 96)
    write_srt(placed, out_srt)
    mux(src, m4a, out_srt, out_video, ai.target)
    lap('ghep')
    return {'language': lang, 'target': ai.target, 'lines': len(placed), 'skipped': len(failed), 'backup': substituted, 'fitted': len(redo),
            'shortened': shortened, 'late': sum(d > LATE for d in delays), 'max_drift': round(max(delays), 2),
            'gain': gain, 'tokens': ai.tokens, 'edited': ai.edited, 'context': ai.context_ok,
            'timing': timing, 'seconds': round(sum(timing.values()))}
