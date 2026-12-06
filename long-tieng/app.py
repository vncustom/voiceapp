"""Máy chủ cục bộ của app: nhận video, xếp hàng xử lý, trả kết quả."""
import hashlib
import html
import importlib.util
import io
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
import webbrowser
import zipfile
from pathlib import Path

from urllib.parse import urlsplit

# Chạy từ mã nguồn (python app.py) thì chưa ai thêm ffmpeg vào PATH như launcher.pyw: tự thêm thư mục ffmpeg đi kèm
_FFMPEG = Path(__file__).resolve().parent.parent / 'ffmpeg'
if _FFMPEG.is_dir():
    os.environ['PATH'] = os.pathsep.join([str(_FFMPEG), os.environ.get('PATH', '')])
os.environ.setdefault('HF_HUB_DISABLE_SYMLINKS_WARNING', '1')
os.environ.setdefault('HF_HUB_DISABLE_TELEMETRY', '1')
# Giọng VieNeu: gói `vieneu` có trong môi trường Python đang chạy thì dùng luôn Python này để đọc bằng CPU (ONNX),
# mô hình (~520 MB) tự tải về long-tieng/mo-hinh/vieneu ở lần đầu chọn giọng VieNeu.
# Không có gói vieneu thì ẩn nhóm giọng này. Muốn dùng môi trường khác: đặt sẵn biến LONGTIENG_VIENEU_PY.
if importlib.util.find_spec('vieneu'):
    os.environ.setdefault('LONGTIENG_VIENEU_PY', sys.executable)
    os.environ.setdefault('LONGTIENG_VIENEU_DIR', str(Path(__file__).resolve().parent / 'mo-hinh' / 'vieneu'))

from flask import Flask, Response, abort, jsonify, request, send_file
from huggingface_hub import constants as hf_constants

import addons
import downloader
import dubber
import translator

VERSION = '1.3.1'
PORT = 7861
BASE = Path(__file__).resolve().parent
# Bản cài đặt để dữ liệu trong thư mục người dùng, chạy từ mã nguồn thì để ngay cạnh app
WORK = addons.DATA / 'tam'
OUT = Path(os.environ.get('LONGTIENG_OUT', BASE / 'ket-qua'))
CONFIG = addons.DATA / 'cau-hinh.json'  # chứa API key, chỉ nằm trên máy này
HISTORY = addons.DATA / 'lich-su.json'  # thông tin video đã làm, để mở lại app vẫn thấy trên trang
# Đuôi tên file theo tiếng đầu ra; tiếng Việt giữ đuôi cũ để video đã làm vẫn hiện trong danh sách
SUFFIXES = {'vi': 'long-tieng-viet', 'en': 'long-tieng-anh', 'fr': 'long-tieng-phap', 'zh': 'long-tieng-trung'}
OUTPUT_NAME = re.compile(r'^(.*)_(' + '|'.join(SUFFIXES.values()) + r')(?:_(\d+))?$')
MODEL_SHARE = 30  # phần trăm dành cho bước tải mô hình lần đầu
VIDEO_EXT = {'.mp4', '.mkv', '.mov', '.avi', '.webm', '.m4v', '.flv', '.wmv', '.ts', '.mpg', '.mpeg'}
MEDIA_EXT = VIDEO_EXT | downloader.AUDIO_EXT  # Speech to Text nhận cả file âm thanh
TEXT_EXT = {'.txt', '.md', '.srt', '.vtt', '.docx', '.text', '.csv'}
TTS_DIR, STT_DIR = 'text-to-speech', 'speech-to-text'  # thư mục con trong thư mục kết quả
MODELS = {
    'large-v3-turbo': ('Nhanh và chính xác (nên dùng)', 'mobiuslabsgmbh/faster-whisper-large-v3-turbo', '1,5 GB'),
    'medium': ('Cân bằng', 'Systran/faster-whisper-medium', '1,5 GB'),
    'small': ('Nhẹ máy', 'Systran/faster-whisper-small', '480 MB'),
    'large-v3': ('Chính xác nhất, chậm hơn', 'Systran/faster-whisper-large-v3', '3 GB'),
}
ROUNDS = ('0', '1', '2')

app = Flask(__name__, static_folder=None)
jobs = {}
lock = threading.Lock()
history_lock = threading.Lock()
tasks = queue.Queue()      # dịch video và chép lời: nặng, làm lần lượt từng việc
tts_tasks = queue.Queue()  # đọc văn bản: nhẹ, có hàng riêng để không phải chờ video đang lồng tiếng
device ={'name': None, 'card': False}


@app.before_request
def only_local():
    if request.host.split(':')[0] not in ('127.0.0.1', 'localhost'):
        abort(403)


@app.before_request
def same_origin():
    origin = request.headers.get('Origin')
    if request.method != 'GET' and origin and origin.split('//')[-1] != request.host:
        abort(403)


def load_config():
    try:
        return json.loads(CONFIG.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')


def load_history():
    try:
        data = json.loads(HISTORY.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    return {'videos': data.get('videos', {}), 'hidden': data.get('hidden', [])}


def change_history(edit):
    with history_lock:
        data = load_history()
        edit(data)
        temp = HISTORY.with_suffix('.tmp')
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
        os.replace(temp, HISTORY)


def remember(job):
    """Ghi lại video vừa xong để lần sau mở app vẫn thấy cùng thông tin."""
    def edit(data):
        data['videos'][job['video']] = {'name': job['name'], 'stats': job['stats'], 'finished': time.time()}
        if job['video'] in data['hidden']:
            data['hidden'].remove(job['video'])
    change_history(edit)


def forget(video):
    """Bỏ khỏi danh sách trên trang. File video vẫn giữ nguyên trong thư mục kết quả."""
    def edit(data):
        data['videos'].pop(video, None)
        if video not in data['hidden']:
            data['hidden'].append(video)
    change_history(edit)


def load_old_jobs():
    """Video đã làm từ trước trong thư mục kết quả hiện lại trên trang, mới nhất ở trên."""
    data = load_history()
    found = []
    for path in OUT.glob('*.mp4'):
        match = OUTPUT_NAME.match(path.stem)
        if not match or path.name in data['hidden']:
            continue
        info = data['videos'].get(path.name, {})
        srt = path.with_suffix('.srt')
        found.append({
            'id': 'h' + hashlib.md5(path.name.encode('utf-8')).hexdigest()[:9], 'kind': 'dub',
            'name': info.get('name') or match.group(1) + (f' ({match.group(3)})' if match.group(3) else ''),
            'target': next(k for k, v in SUFFIXES.items() if v == match.group(2)),
            'status': 'done', 'stage': 'Hoàn tất', 'pct': 100, 'error': None, 'stats': info.get('stats'),
            'video': path.name, 'srt': srt.name if srt.exists() else None, 'link': False, 'started': None,
            'old': True, 'finished': info.get('finished') or path.stat().st_mtime, '_cancel': False,
        })
    found.sort(key=lambda j: -j['finished'])
    with lock:
        for job in found:
            jobs.setdefault(job['id'], job)


def model_cached(repo):
    snapshots = Path(hf_constants.HF_HUB_CACHE) / ('models--' + repo.replace('/', '--')) / 'snapshots'
    return any(snapshots.glob('*/model.bin'))


def public(job):
    return {k: v for k, v in job.items() if not k.startswith('_')}


def busy():
    with lock:
        working = any(j['status'] in ('queued', 'running') for j in jobs.values())
    return working or addons.gpu['status'] == 'running'


def gb(size):
    return f'{size / 2 ** 30:.1f}'.replace('.', ',')


@app.get('/')
def index():
    return send_file(BASE / 'static' / 'index.html')


@app.get('/api/status')
def status():
    with lock:
        items = [public(j) for j in jobs.values()]
    return jsonify({
        'version': VERSION,
        'device': device['name'],
        'gpu': {**addons.gpu, 'card': device['card'], 'ready': dubber.gpu_libs_ready()},
        'vieneuReady': dubber.vieneu_ready(),
        'clone': {'available': dubber.clone_available(), 'ready': dubber.vieneu_ready() and dubber.clone_ready()},
        'omni': {'available': dubber.omni_available(), 'ready': dubber.omni_available() and dubber.omni_ready(),
                 'ttsMax': dubber.OMNI_TTS_MAX, 'rtf': dubber.OMNI_RTF},
        'keys': {p: bool(load_config().get('keys', {}).get(p)) for p in translator.MODELS},
        'aiModels': {p: [{'id': m, 'label': t} for m, t in v] for p, v in translator.MODELS.items()},
        'models': [{'id': k, 'label': v[0], 'size': v[2], 'cached': model_cached(v[1])} for k, v in MODELS.items()],
        'voices': [{'id': k, 'label': v['label'], 'tag': v['tag'], 'group': v['group'], 'lang': v['lang'],
                    'multi': bool(v.get('multi')), 'engine': v['engine'], 'custom': bool(v.get('custom')),
                    'created': v.get('created'), 'steps': v.get('steps')} for k, v in list(dubber.VOICES.items())],
        'targets': [{'id': k, 'label': v['label'], 'group': dubber.NATIVE_GROUPS[k]} for k, v in translator.LANGS.items()],
        'sttLangs': [{'id': k, 'label': v['label']} for k, v in translator.ALL_LANGS.items()],
        'ttsMaxChars': dubber.TTS_MAX_CHARS,
        'jobs': items,
    })


@app.post('/api/key')
def set_key():
    data = request.get_json(silent=True) or {}
    provider, key = data.get('provider'), str(data.get('key') or '').strip()
    if provider not in translator.MODELS:
        return jsonify(error='Tuỳ chọn không hợp lệ.'), 400
    cfg = load_config()
    keys = cfg.setdefault('keys', {})
    if not key:  # ô trống = xoá key
        keys.pop(provider, None)
        save_config(cfg)
        return jsonify(ok=True)
    problem = translator.check_key(provider, key)
    if problem:
        return jsonify(error=problem), 400
    keys[provider] = key
    save_config(cfg)
    return jsonify(ok=True)


@app.post('/api/gpu')
def install_gpu():
    """Thư viện card NVIDIA nặng hơn cả app nên chỉ tải khi người dùng bấm."""
    addons.start_gpu_install(gpu_installed)
    return jsonify(ok=True)


@app.get('/api/voice-sample/<voice_id>')
def voice_sample(voice_id):
    lang = request.args.get('lang', 'vi')
    voice = dubber.VOICES.get(voice_id)
    if not voice or lang not in translator.LANGS or not dubber.speaks(voice, lang):
        abort(404)
    try:
        return send_file(dubber.voice_sample(voice_id, lang), mimetype='audio/mpeg')
    except Exception:
        traceback.print_exc()
        return jsonify(error='Không tạo được giọng mẫu.'), 500


def read_settings(values):
    """Kiểm tra tuỳ chọn gửi lên. Trả về (phần cài đặt của job, None) hoặc (None, câu báo lỗi)."""
    get = lambda name, default='': str(values.get(name, default))  # noqa: E731
    model, voice, rounds = get('model', 'large-v3-turbo'), get('voice', 'hoaimy'), get('rounds', '1')
    language, provider, ai_model = get('language'), get('provider', 'gemini'), get('aiModel')
    target = get('target', 'vi')
    if ai_model not in [m for m, _ in translator.MODELS.get(provider, [])]:
        return None, 'Hãy chọn model AI để dịch.'
    key = load_config().get('keys', {}).get(provider)
    if not key:
        return None, 'Chưa có API key. Hãy nhập key ở mục "Dịch bằng AI" rồi thử lại.'
    if (model not in MODELS or voice not in dubber.VOICES or rounds not in ROUNDS or target not in translator.LANGS
            or not re.fullmatch(r'[a-z]{0,3}', language)):
        return None, 'Tuỳ chọn không hợp lệ.'
    if dubber.VOICES[voice]['engine'] == 'omni':
        return None, 'Giọng OmniVoice đọc chậm nên chỉ dùng ở Text to Speech. Hãy chọn giọng khác để lồng tiếng.'
    if not dubber.speaks(dubber.VOICES[voice], target):
        return None, f'Giọng {dubber.VOICES[voice]["label"]} không đọc được {translator.LANGS[target]["label"]}. Hãy chọn giọng khác.'
    try:
        duck = min(0.5, max(0.0, float(get('duck', 0.12))))
    except ValueError:
        return None, 'Tuỳ chọn không hợp lệ.'
    return {
        '_opts': {'voice': voice, 'model': model, 'language': language, 'duck': duck, 'rounds': int(rounds)},
        '_ai': (provider, ai_model, key, target),
    }, None


def add_job(job_id, name, folder, path, settings, url=None, kind='dub', heavy=False):
    ai = settings.get('_ai')
    job = {
        'id': job_id, 'kind': kind, 'name': name, 'status': 'queued', 'stage': 'Đang chờ đến lượt…', 'pct': 0,
        'error': None, 'stats': None, 'video': None, 'srt': None, 'files': {}, 'link': bool(url), 'started': None,
        'target': ai[3] if ai else None,
        '_folder': folder, '_input': path, '_url': url, '_cancel': False, **settings,
    }
    with lock:
        jobs[job_id] = job
    (tts_tasks if kind in ('tts', 'clone', 'remix') and not heavy else tasks).put(job_id)
    return jsonify(public(job))


def new_folder():
    job_id = uuid.uuid4().hex[:10]
    folder = WORK / job_id
    folder.mkdir(parents=True)
    return job_id, folder


def save_stream(folder, ext):
    path = folder / ('input' + ext)
    try:
        with open(path, 'wb') as f:
            shutil.copyfileobj(request.stream, f, 1024 * 1024)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return path


# ---------- Text to Speech ----------
def read_tts_settings(data):
    text = str(data.get('text') or '').replace('\r\n', '\n').strip()
    voice, lang = str(data.get('voice') or ''), str(data.get('lang') or 'vi')
    if not re.search(r'\w', text):
        return None, 'Hãy nhập hoặc dán văn bản cần đọc.'
    if len(text) > dubber.TTS_MAX_CHARS:
        return None, f'Văn bản dài quá {dubber.TTS_MAX_CHARS:,} ký tự. Hãy chia nhỏ rồi đọc từng phần.'.replace(',', '.')
    if voice not in dubber.VOICES or lang not in translator.LANGS:
        return None, 'Tuỳ chọn không hợp lệ.'
    if not dubber.speaks(dubber.VOICES[voice], lang):
        return None, f'Giọng {dubber.VOICES[voice]["label"]} không đọc được {translator.LANGS[lang]["label"]}. Hãy chọn giọng khác.'
    if dubber.VOICES[voice]['engine'] == 'omni':
        if not dubber.omni_available():
            return None, 'Máy này chưa cài OmniVoice nên chưa đọc được giọng này. Hãy chạy cai-omnivoice.bat rồi mở lại app.'
        if len(text) > dubber.OMNI_TTS_MAX:
            return None, (f'Giọng OmniVoice đọc khá chậm nên mỗi lần tối đa {dubber.OMNI_TTS_MAX:,} ký tự. '
                          'Hãy chia nhỏ văn bản rồi đọc từng phần.').replace(',', '.', 1)
    try:
        speed = min(2.0, max(0.5, float(data.get('speed', 1))))
        pitch = min(10, max(-10, round(float(data.get('pitch', 0)))))
    except (TypeError, ValueError):
        return None, 'Tuỳ chọn không hợp lệ.'
    return {'text': text, 'voice': voice, 'lang': lang, 'speed': speed, 'pitch': pitch}, None


@app.post('/api/tts')
def add_tts():
    opts, problem = read_tts_settings(request.get_json(silent=True) or {})
    if problem:
        return jsonify(error=problem), 400
    job_id, folder = new_folder()
    first = re.sub(r'\s+', ' ', opts['text'])
    name = first[:48] + ('…' if len(first) > 48 else '')
    # Giọng OmniVoice nặng CPU như lồng tiếng: xếp chung hàng để không chạy hai mô hình lớn cùng lúc
    heavy = dubber.VOICES[opts['voice']]['engine'] == 'omni'
    return add_job(job_id, name, folder, None, {'_opts': opts}, kind='tts', heavy=heavy)


# ---------- Clone giọng ----------
CLONE_GENDERS = ('Nữ', 'Nam')
CLONE_REGIONS = ('miền Bắc', 'miền Trung', 'miền Nam')


@app.put('/api/clone')
def add_clone():
    """Nhận đoạn âm thanh mẫu (luồng nhị phân), tuỳ chọn trong query: label, gender, region, start, denoise."""
    if not dubber.clone_available():
        return jsonify(error='Máy này chưa có giọng VieNeu nên chưa clone giọng được.'), 400
    get = lambda k, d='': str(request.args.get(k, d)).strip()  # noqa: E731
    name = Path(get('name', 'mau.wav')).name
    ext = Path(name).suffix.lower()
    label = re.sub(r'\s+', ' ', get('label'))
    if ext not in MEDIA_EXT:
        return jsonify(error='Định dạng này chưa hỗ trợ. Hãy chọn file âm thanh như MP3, WAV, M4A.'), 400
    if not label or len(label) > 40 or not re.search(r'\w', label):
        return jsonify(error='Hãy đặt tên cho giọng, tối đa 40 ký tự.'), 400
    if get('gender') not in CLONE_GENDERS or get('region') not in CLONE_REGIONS or get('consent') != '1':
        return jsonify(error='Tuỳ chọn không hợp lệ.'), 400
    try:
        start = min(3600.0, max(0.0, float(get('start', 0) or 0)))
    except ValueError:
        return jsonify(error='Giây bắt đầu phải là một con số.'), 400
    opts = {'label': label, 'tag': f"{get('gender')} · {get('region')} · giọng clone", 'start': start,
            'denoise': get('denoise', '1') == '1'}
    job_id, folder = new_folder()
    return add_job(job_id, label, folder, save_stream(folder, ext), {'_opts': opts}, kind='clone')


@app.post('/api/voices/<voice_id>/remove')
def remove_voice(voice_id):
    if not dubber.remove_custom_voice(voice_id):
        abort(404)
    return jsonify(ok=True)


# ---------- Phối giọng ----------
@app.post('/api/remix')
def add_remix():
    """Tạo bản phối thử: voice (giọng gốc), các thông số trong dubber.REMIX_PARAMS, blendVoice và blend (0 - 0,75)."""
    data = request.get_json(silent=True) or {}
    base, other = str(data.get('voice') or ''), str(data.get('blendVoice') or '')
    if not dubber.clone_available():
        return jsonify(error='Máy này chưa có giọng VieNeu nên chưa phối giọng được.'), 400
    if (base not in dubber.VOICES or not dubber.speaks(dubber.VOICES[base], 'vi')
            or dubber.VOICES[base]['engine'] == 'omni'):
        return jsonify(error='Hãy chọn giọng gốc đọc được tiếng Việt (giọng VieNeu, Microsoft hoặc giọng clone).'), 400
    try:
        params = dubber.remix_params(data)
        blend = round(min(0.75, max(0.0, float(data.get('blend') or 0))), 2)
    except (TypeError, ValueError):
        return jsonify(error='Tuỳ chọn không hợp lệ.'), 400
    if blend and dubber.VOICES.get(other, {}).get('engine') != 'vieneu':
        return jsonify(error='Chỉ pha được với giọng VieNeu hoặc giọng của tôi.'), 400
    opts = {'voice': base, 'params': params, 'blendVoice': other if blend else None, 'blend': blend}
    p = params
    bits = [f'{name} {value}' for name, value, on in (
        ('cao độ', f"{p['pitch']:+g}", p['pitch']), ('âm sắc', f"{p['formant']:+g}", p['formant']),
        ('nhịp', f"{p['tempo']:g}×", p['tempo'] != 1), ('độ ấm', f"{p['warmth']:+g}", p['warmth']),
        ('run', f"{p['tremble']:g}", p['tremble'])) if on]
    if blend:
        bits.append(f"pha {round(blend * 100)}% {dubber.VOICES[other]['label']}")
    name = dubber.VOICES[base]['label'] + ' · ' + (', '.join(bits).replace('.', ',') or 'giữ nguyên')
    job_id, folder = new_folder()
    return add_job(job_id, name, folder, None, {'_opts': opts}, kind='remix')


@app.post('/api/remix/suggest')
def remix_suggest():
    data = request.get_json(silent=True) or {}
    text = str(data.get('text') or '').strip()[:500]
    provider, ai_model = str(data.get('provider') or ''), str(data.get('aiModel') or '')
    base = dubber.VOICES.get(str(data.get('voice') or ''))
    if not text:
        return jsonify(error='Hãy mô tả bạn muốn giọng thay đổi thế nào.'), 400
    if ai_model not in [m for m, _ in translator.MODELS.get(provider, [])]:
        return jsonify(error='Hãy chọn dịch vụ và model AI ở trang Lồng tiếng.'), 400
    key = load_config().get('keys', {}).get(provider)
    if not key:
        return jsonify(error='Chưa có API key. Hãy nhập key ở mục "Dịch bằng AI" trang Lồng tiếng, '
                             'hoặc chỉnh bằng các gợi ý nhanh và thanh trượt.'), 400
    try:
        out = translator.remix_settings(provider, ai_model, key, text,
                                        f"{base['label']} ({base['tag']})" if base else 'không rõ')
        params = dubber.remix_params(out)
    except translator.TranslateError as e:
        return jsonify(error=str(e)), 400
    except (TypeError, ValueError):
        return jsonify(error='AI trả lời sai dạng. Hãy thử lại.'), 400
    return jsonify(params=params, note=str(out.get('note') or '')[:300])


def find_remix_job(draft):
    with lock:
        return next((j for j in jobs.values() if j.get('kind') == 'remix' and (j.get('stats') or {}).get('draft') == draft),
                    None)


@app.get('/api/remix/<draft>/sample')
def remix_sample(draft):
    folder = dubber.draft_folder(draft)
    if folder:
        return send_file(folder / 'mau.mp3', mimetype='audio/mpeg')
    job = find_remix_job(draft)  # đã lưu: mẫu nằm trong thư mục giọng
    saved = job and job['stats'].get('saved')
    if saved in dubber.VOICES:
        return send_file(dubber.voice_sample(saved), mimetype='audio/mpeg')
    abort(404)


@app.post('/api/remix/<draft>/save')
def remix_save(draft):
    data = request.get_json(silent=True) or {}
    label = re.sub(r'\s+', ' ', str(data.get('label') or '')).strip()
    gender, region = str(data.get('gender') or ''), str(data.get('region') or '')
    if not label or len(label) > 40 or not re.search(r'\w', label):
        return jsonify(error='Hãy đặt tên cho giọng, tối đa 40 ký tự.'), 400
    if gender not in CLONE_GENDERS or region not in CLONE_REGIONS:
        return jsonify(error='Tuỳ chọn không hợp lệ.'), 400
    voice_id = dubber.save_remix(draft, label, f'{gender} · {region} · giọng phối')
    if not voice_id:
        return jsonify(error='Bản phối này không còn. Hãy tạo lại.'), 404
    job = find_remix_job(draft)
    if job:
        job['stats']['saved'] = voice_id
        job['stats']['label'] = label
    return jsonify(voice=voice_id)


def remix_job(job, report):
    ensure_clone_models(report)
    opts = job['_opts']
    draft = dubber.remix_voice(opts['voice'], opts['params'], opts['blendVoice'], opts['blend'], job['_folder'], report)
    job.update(status='done', pct=100, stage='Hoàn tất',
               stats={'draft': draft, 'base': opts['voice'], 'params': opts['params'], 'blend': opts['blend'],
                      'blendVoice': opts['blendVoice'], 'took': round(time.time() - job['started'])})


# ---------- OmniVoice clone ----------
@app.post('/api/omni')
def add_omni():
    """Tạo giọng OmniVoice. Form multipart: ref (file mẫu) hoặc source (giọng clone my-… dùng lại đoạn mẫu của nó),
    refText (lời trong đoạn mẫu, trống thì app tự nghe), label, gender, region, lang (tiếng trong đoạn mẫu),
    steps (chất lượng khi đọc), start, consent=1."""
    if not dubber.omni_available():
        return jsonify(error='Máy này chưa cài OmniVoice. Hãy chạy cai-omnivoice.bat rồi mở lại app.'), 400
    f = request.form
    ref_text = re.sub(r'\s+', ' ', str(f.get('refText') or '')).strip()[:500]
    label = re.sub(r'\s+', ' ', str(f.get('label') or '')).strip()
    gender, region = str(f.get('gender') or ''), str(f.get('region') or '')
    lang, source = str(f.get('lang') or 'vi'), str(f.get('source') or '')
    if not label:
        return jsonify(error='Hãy đặt tên cho giọng.'), 400
    if (len(label) > 40 or gender not in CLONE_GENDERS or region not in CLONE_REGIONS + ('',)
            or lang not in translator.LANGS or f.get('consent') != '1'):
        return jsonify(error='Tuỳ chọn không hợp lệ.'), 400
    try:
        steps = int(f.get('steps') or 16)
        start = min(3600.0, max(0.0, float(f.get('start') or 0)))
    except ValueError:
        return jsonify(error='Tuỳ chọn không hợp lệ.'), 400
    if steps not in dubber.OMNI_STEPS:
        return jsonify(error='Tuỳ chọn không hợp lệ.'), 400
    upload = request.files.get('ref')
    job_id, folder = new_folder()
    if upload and upload.filename:
        ext = Path(upload.filename).suffix.lower()
        if ext not in MEDIA_EXT:
            shutil.rmtree(folder, ignore_errors=True)
            return jsonify(error='Định dạng file mẫu chưa hỗ trợ. Hãy chọn file âm thanh như MP3, WAV, M4A.'), 400
        src = folder / ('input' + ext)
        upload.save(src)
    else:
        mine = dubber.VOICES.get(source) if source.startswith('my-') else None
        src = mine and Path(mine['file']).with_name('mau-goc.wav')
        if not src or not src.is_file():
            shutil.rmtree(folder, ignore_errors=True)
            return jsonify(error='Hãy chọn file giọng mẫu hoặc ghi âm một đoạn.'), 400
        start = 0.0
    tag = ' · '.join(x for x in (gender, region, 'OmniVoice, đọc chậm') if x)
    opts = {'src': str(src), 'refText': ref_text, 'label': label, 'tag': tag, 'lang': lang, 'steps': steps,
            'start': start}
    return add_job(job_id, label, folder, None, {'_opts': opts}, kind='omni')


def omni_job(job, report):
    """Cắt đoạn mẫu, nghe lời trong đó nếu người dùng không gõ, đọc thử một câu rồi lưu vào Giọng của tôi."""
    opts = job['_opts']
    work = job['_folder']
    report('Đang chuẩn bị đoạn mẫu…', 2)
    ref = dubber.omni_ref(opts['src'], opts['start'], work)
    ref_text = opts['refText']
    if not ref_text:
        model = 'large-v3-turbo' if model_cached(MODELS['large-v3-turbo'][1]) else 'small'
        report('Đang nghe lời trong đoạn mẫu…', 4)
        words, _ = dubber.transcribe(ref, model, opts['lang'], lambda p: report('Đang nghe lời trong đoạn mẫu…', 4 + p * 8))
        ref_text = ' '.join(c['text'] for c in dubber.split_sentences(words)).strip()
        if not ref_text:
            raise dubber.DubError('Không nghe ra lời nào trong đoạn mẫu. Hãy chọn đoạn có người nói rõ ràng.')
    sample, = dubber.omni_render(ref, ref_text, [dubber.SAMPLE_TEXTS[opts['lang']]], opts['lang'], opts['steps'], 1,
                                 work, report, lambda: job['_cancel'], 12, 96)
    report('Đang lưu giọng…', 97)
    voice_id = dubber.save_omni_voice(ref, ref_text, sample, {'label': opts['label'], 'tag': opts['tag'],
                                                              'lang': opts['lang'], 'steps': opts['steps']})
    job.update(status='done', pct=100, stage='Hoàn tất',
               stats={'voice': voice_id, 'refText': ref_text, 'took': round(time.time() - job['started'])})


def ensure_clone_models(report):
    """Lần đầu clone hoặc phối giọng: tải mô hình VieNeu và bộ clone nếu chưa có."""
    downloads = []
    if not dubber.vieneu_ready():
        downloads.append((dubber.fetch_vieneu, 'mô hình giọng đọc'))
    if not dubber.clone_ready():
        downloads.append((dubber.fetch_vieneu_clone, 'bộ clone giọng'))
    for fetch, label in downloads:
        def on_model(done, total, label=label):
            report(f'Lần đầu dùng, đang tải {label}: {gb(done)} / {gb(total)} GB…' if total
                   else f'Lần đầu dùng, đang tải {label}…', (done / total if total else 0) * 8)
        fetch(on_model)


def clone_job(job, report):
    opts = job['_opts']
    ensure_clone_models(report)
    voice_id = dubber.clone_voice(job['_input'], job['_folder'], opts['label'], opts['tag'], opts['start'],
                                  opts['denoise'], report)
    job.update(status='done', pct=100, stage='Hoàn tất',
               stats={'voice': voice_id, 'label': opts['label'], 'took': round(time.time() - job['started'])})


@app.put('/api/extract-text')
def extract_text():
    """Lấy chữ từ file văn bản người dùng chọn. File .docx là file nén nên đọc ở đây, các loại khác trình duyệt tự đọc được."""
    name = Path(request.args.get('name', 'van-ban.txt')).name
    ext = Path(name).suffix.lower()
    if ext not in TEXT_EXT:
        return jsonify(error='Chưa đọc được loại file này. Hãy dùng .txt, .md, .srt, .vtt hoặc .docx.'), 400
    data = request.get_data(cache=False)
    if len(data) > 20 * 2 ** 20:
        return jsonify(error='File quá lớn.'), 400
    try:
        text = docx_text(data) if ext == '.docx' else data.decode('utf-8-sig', errors='replace')
    except (zipfile.BadZipFile, KeyError, ValueError):
        return jsonify(error='Không đọc được file này, có thể file bị lỗi.'), 400
    return jsonify(text=text)


def docx_text(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read('word/document.xml').decode('utf-8')
    xml = re.sub(r'</w:p>', '\n', xml)
    xml = re.sub(r'<w:(?:tab|br)\s*/>', ' ', xml)
    return html.unescape(re.sub(r'<[^>]+>', '', xml)).strip()


# ---------- Speech to Text ----------
def read_stt_settings(values):
    get = lambda name, default='': str(values.get(name, default))  # noqa: E731
    model, language = get('model', 'large-v3-turbo'), get('language')
    if model not in MODELS or not re.fullmatch(r'[a-z]{0,3}', language):
        return None, 'Tuỳ chọn không hợp lệ.'
    settings = {'_opts': {'model': model, 'language': language}, '_ai': None}
    if get('translate') in ('1', 'true', 'True'):
        provider, ai_model, target = get('provider', 'gemini'), get('aiModel'), get('target')
        if target not in translator.ALL_LANGS:
            return None, 'Hãy chọn ngôn ngữ để dịch sang.'
        if ai_model not in [m for m, _ in translator.MODELS.get(provider, [])]:
            return None, 'Hãy chọn model AI để dịch.'
        key = load_config().get('keys', {}).get(provider)
        if not key:
            return None, 'Chưa có API key. Hãy nhập key ở mục "Dịch bằng AI" rồi thử lại.'
        settings['_ai'] = (provider, ai_model, key, target)
    return settings, None


@app.post('/api/stt/link')
def add_stt_link():
    data = request.get_json(silent=True) or {}
    url = str(data.get('url') or '').strip()
    if not downloader.valid_url(url):
        return jsonify(error='Link chưa đúng. Hãy dán đầy đủ link, bắt đầu bằng http hoặc https.'), 400
    settings, problem = read_stt_settings(data)
    if problem:
        return jsonify(error=problem), 400
    job_id, folder = new_folder()
    return add_job(job_id, urlsplit(url).netloc, folder, None, settings, url, kind='stt')


@app.put('/api/stt/upload')
def stt_upload():
    name = Path(request.args.get('name', 'audio')).name
    ext = Path(name).suffix.lower()
    if ext not in MEDIA_EXT:
        return jsonify(error='Định dạng này chưa hỗ trợ. Hãy chọn file âm thanh hoặc video như MP3, WAV, MP4, MOV.'), 400
    settings, problem = read_stt_settings(request.args)
    if problem:
        return jsonify(error=problem), 400
    job_id, folder = new_folder()
    return add_job(job_id, name, folder, save_stream(folder, ext), settings, kind='stt')


@app.get('/api/stt/<job_id>')
def stt_result(job_id):
    with lock:
        job = jobs.get(job_id)
    if not job or job.get('kind') != 'stt' or '_segments' not in job:
        abort(404)
    return jsonify(segments=job['_segments'], language=job['stats']['language'], target=job['target'])


@app.get('/van-ban/<job_id>/<kind>')
def text_result(job_id, kind):
    """File kết quả của Text to Speech (audio) và Speech to Text (txt, srt, txt-dich, srt-dich)."""
    with lock:
        job = jobs.get(job_id)
    rel = job and job.get('files', {}).get(kind)
    path = (OUT / rel).resolve() if rel else None
    if not path or OUT.resolve() not in path.parents or not path.is_file():
        abort(404)
    return send_file(path, conditional=True, as_attachment='tai' in request.args, download_name=path.name)


@app.post('/api/link')
def add_link():
    data = request.get_json(silent=True) or {}
    url = str(data.get('url') or '').strip()
    if not downloader.valid_url(url):
        return jsonify(error='Link chưa đúng. Hãy dán đầy đủ link, bắt đầu bằng http hoặc https.'), 400
    settings, problem = read_settings(data)
    if problem:
        return jsonify(error=problem), 400
    job_id = uuid.uuid4().hex[:10]
    folder = WORK / job_id
    folder.mkdir(parents=True)
    return add_job(job_id, urlsplit(url).netloc, folder, None, settings, url)


@app.put('/api/upload')
def upload():
    name = Path(request.args.get('name', 'video')).name
    ext = Path(name).suffix.lower()
    if ext not in VIDEO_EXT:
        return jsonify(error='Định dạng này chưa hỗ trợ. Hãy chọn file video như MP4, MKV, MOV.'), 400
    settings, problem = read_settings(request.args)
    if problem:
        return jsonify(error=problem), 400

    job_id = uuid.uuid4().hex[:10]
    folder = WORK / job_id
    folder.mkdir(parents=True)
    path = folder / ('input' + ext)
    try:
        with open(path, 'wb') as f:
            shutil.copyfileobj(request.stream, f, 1024 * 1024)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return add_job(job_id, name, folder, path, settings)


@app.post('/api/jobs/<job_id>/cancel')
def cancel(job_id):
    with lock:
        job = jobs.get(job_id)
        if not job:
            abort(404)
        job['_cancel'] = True
        if job['status'] == 'queued':
            job['status'] = 'cancelled'
    return jsonify(ok=True)


@app.post('/api/jobs/<job_id>/remove')
def remove(job_id):
    """Bỏ khỏi danh sách trên trang; file kết quả vẫn giữ trong thư mục ket-qua."""
    with lock:
        job = jobs.get(job_id)
        if job and job['status'] in ('done', 'error', 'cancelled'):
            del jobs[job_id]
        else:
            job = None
    if job and job.get('video'):  # mở lại app cũng không hiện lại
        forget(job['video'])
    return jsonify(ok=True)


@app.get('/ket-qua/<job_id>/<kind>')
def result(job_id, kind):
    with lock:
        job = jobs.get(job_id)
    if job and kind == 'vtt' and job.get('srt'):  # trình duyệt chỉ hiện được phụ đề dạng WebVTT
        text = (OUT / job['srt']).read_text(encoding='utf-8-sig')
        body = 'WEBVTT\n\n' + re.sub(r'(\d\d:\d\d:\d\d),(\d{3})', r'\1.\2', text)
        return Response(body, mimetype='text/vtt; charset=utf-8')
    if not job or kind not in ('video', 'srt') or not job.get(kind):
        abort(404)
    path = OUT / job[kind]
    if not path.is_file():  # người dùng đã xoá hoặc chuyển file đi
        abort(404)
    return send_file(path, conditional=True, as_attachment='tai' in request.args, download_name=path.name)


@app.post('/api/open-output')
def open_output():
    sub = (request.get_json(silent=True) or {}).get('sub')
    folder = OUT / sub if sub in (TTS_DIR, STT_DIR) else OUT  # chỉ nhận các thư mục con của app
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == 'darwin':
        subprocess.Popen(['open', str(folder)])
    else:
        os.startfile(folder)
    return jsonify(ok=True)


def unique_stem(name, target='vi'):
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name)[:120].strip(' .') or 'video'
    candidate = f'{stem}_{SUFFIXES[target]}'
    n = 2
    while (OUT / f'{candidate}.mp4').exists():
        candidate = f'{stem}_{SUFFIXES[target]}_{n}'
        n += 1
    return candidate


def safe_stem(name, fallback):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name)[:100].strip(' .') or fallback


def free_stem(folder, stem, exts):
    """Tên không trùng file nào đã có trong folder với các đuôi exts."""
    candidate, n = stem, 2
    while any((folder / f'{candidate}{e}').exists() for e in exts):
        candidate = f'{stem}_{n}'
        n += 1
    return candidate


def timestamp(seconds):
    s = int(seconds)
    return f'{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}' if s >= 3600 else f'{s // 60}:{s % 60:02d}'


def transcribe_job(job, report, fetched):
    """Speech to Text: nghe, (tuỳ chọn) dịch, rồi ghi file .txt và .srt cạnh nhau trong thư mục speech-to-text."""
    opts, src = job['_opts'], job['_input']
    translating = job['_ai']
    info = dubber.probe(src)
    if not info['audio']:
        raise dubber.DubError('File này không có âm thanh nên không có gì để chép.')
    listen_share = 70 if translating else 95
    report('Đang tải mô hình nhận dạng giọng nói…', 1)
    words, lang = dubber.transcribe(src, opts['model'], opts['language'],
                                    lambda p: report('Đang nghe và chép lại lời nói…', 2 + p * (listen_share - 2)))
    cues = dubber.split_sentences(words)
    if not cues:
        raise dubber.DubError('Không nghe thấy lời nói nào trong file.')
    ai, translated = None, None
    if translating and lang != translating[3]:  # đã đúng tiếng cần dịch thì không dịch nữa
        provider, ai_model, key, target = translating
        ai = translator.Translator(provider, ai_model, key, target, dub=False)
        for c in cues:
            c['seconds'] = 60  # chỉ dịch chữ, không cần ngắn cho vừa lời đọc
        try:
            translated = ai.translate(cues, lambda stage, p: report(stage, listen_share + p * (99 - listen_share)), 0)
        except translator.TranslateError as e:
            raise dubber.DubError(str(e))
    segments = [{'start': round(c['start'], 2), 'end': round(c['end'], 2), 'text': c['text'],
                 **({'translation': t} if translated else {})} for c, t in zip(cues, translated or [None] * len(cues))]

    folder = OUT / STT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    stem = free_stem(folder, safe_stem(Path(job['name']).stem if not job['_url'] else job['name'], 'van-ban'),
                     ('.txt', '.srt'))
    files = {}

    def write(kind, suffix, rows, srt):
        path = folder / f'{stem}{suffix}'
        if srt:
            dubber.write_srt([(r['start'], r['end'], r['text']) for r in rows], path)
        else:
            path.write_text('\n'.join(r['text'] for r in rows) + '\n', encoding='utf-8-sig')
        files[kind] = f'{STT_DIR}/{path.name}'

    write('txt', '.txt', segments, False)
    write('srt', '.srt', segments, True)
    if translated:
        done = [{'start': s['start'], 'end': s['end'], 'text': s['translation']} for s in segments if s['translation']]
        write('txt-dich', f'.{translating[3]}.txt', done, False)
        write('srt-dich', f'.{translating[3]}.srt', done, True)
    job['_segments'] = segments
    job.update(status='done', pct=100, stage='Hoàn tất', files=files, stats={
        'language': lang, 'target': translating[3] if translated else None, 'lines': len(segments),
        'duration': round(info['duration']), 'seconds': round(time.time() - job['started']),
        'tokens': ai.tokens if ai else 0, 'skippedTranslation': bool(translating and not translated),
    })


def tts_job(job, report):
    opts = job['_opts']
    voice = dubber.VOICES.get(opts['voice'])
    if not voice:
        raise dubber.DubError('Giọng này vừa bị xoá. Hãy chọn giọng khác rồi đọc lại.')
    if voice['engine'] == 'vieneu' and not dubber.vieneu_ready():
        def on_model(done, total):
            report(f'Lần đầu dùng, đang tải mô hình giọng đọc: {gb(done)} / {gb(total)} GB…' if total
                   else 'Lần đầu dùng, đang tải mô hình giọng đọc…', (done / total if total else 0) * 5)
        dubber.fetch_vieneu(on_model)
    folder = OUT / TTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    stem = free_stem(folder, time.strftime('%Y%m%d-%H%M%S') + '_' + voice['label'].replace(' ', ''),
                     ('.mp3', '.srt'))
    seconds = dubber.speak_text(opts['text'], voice, opts['speed'], opts['pitch'], job['_folder'],
                                folder / f'{stem}.mp3', report, opts.get('lang', 'vi'), lambda: job['_cancel'])
    job.update(status='done', pct=100, stage='Hoàn tất',
               files={'audio': f'{TTS_DIR}/{stem}.mp3', 'srt': f'{TTS_DIR}/{stem}.srt'},
               stats={'seconds': seconds, 'chars': len(opts['text']), 'voice': voice['label'],
                      'took': round(time.time() - job['started'])})


def tts_worker():
    """Đọc văn bản thành file mp3. Chạy riêng để đọc xong nhanh, không phải chờ video đang lồng tiếng."""
    while True:
        job_id = tts_tasks.get()
        with lock:
            job = jobs.get(job_id)
            if not job or job['_cancel']:
                if job:
                    shutil.rmtree(job['_folder'], ignore_errors=True)
                continue
            job.update(status='running', stage='Đang bắt đầu…', started=time.time())

        def report(stage, pct):
            if job['_cancel']:
                raise dubber.Cancelled()
            job['stage'] = stage
            job['pct'] = round(pct, 1)

        try:
            ({'clone': clone_job, 'remix': remix_job}.get(job['kind']) or tts_job)(job, report)
        except dubber.Cancelled:
            job['status'] = 'cancelled'
        except dubber.DubError as e:
            job.update(status='error', error=str(e))
        except Exception as e:
            traceback.print_exc()
            job.update(status='error', error=f'Lỗi không mong muốn: {e}')
        finally:
            for _ in range(20):
                shutil.rmtree(job['_folder'], ignore_errors=True)
                if not job['_folder'].exists():
                    break
                time.sleep(0.3)


def worker():
    while True:
        job_id = tasks.get()
        with lock:
            job = jobs[job_id]
            if job['_cancel']:
                shutil.rmtree(job['_folder'], ignore_errors=True)
                continue
            job.update(status='running', stage='Đang bắt đầu…', started=time.time())

        share = [10 if job['_url'] else 0]  # phần trăm dành cho bước tải từ link

        def report(stage, pct):
            if job['_cancel']:
                raise dubber.Cancelled()
            job['stage'] = stage
            job['pct'] = round(share[0] + pct * (100 - share[0]) / 100, 1)

        def report_download(part):
            if job['_cancel']:
                raise dubber.Cancelled()
            job['stage'] = 'Đang tải video từ link…'
            job['pct'] = round(part * share[0], 1)

        def progress_for(label, part):
            def report_model(done, total):
                if job['_cancel']:
                    raise dubber.Cancelled()
                size = f': {gb(done)} / {gb(total)} GB' if total else ''
                job['stage'] = f'Lần đầu dùng, đang tải {label}{size}…'
                job['pct'] = round(share[0] + (done / total if total else 0) * part, 1)
            return report_model

        try:
            if job['kind'] in ('omni', 'tts'):  # tts ở đây là đọc bằng giọng OmniVoice
                (omni_job if job['kind'] == 'omni' else tts_job)(job, report)
                continue  # finally vẫn chạy: dọn thư mục tạm
            started = time.monotonic()
            if job['_url']:
                job['stage'] = 'Đang mở link…'
                job['_input'], _ = downloader.download(job['_url'], job['_folder'], lambda t: job.update(name=t),
                                                       report_download, audio_only=job['kind'] == 'stt')
            repo = MODELS[job['_opts']['model']][1]
            downloads = []
            if not model_cached(repo):
                downloads.append(('mô hình nghe', lambda report: dubber.fetch_model(repo, report)))
            if (job['kind'] == 'dub' and dubber.VOICES.get(job['_opts']['voice'], {}).get('engine') == 'vieneu'
                    and not dubber.vieneu_ready()):
                downloads.append(('mô hình giọng đọc', dubber.fetch_vieneu))
            for label, fetch in downloads:
                part = MODEL_SHARE / len(downloads)
                fetch(progress_for(label, part))
                share[0] += part
            fetched = time.monotonic() - started
            OUT.mkdir(parents=True, exist_ok=True)
            if job['kind'] == 'stt':
                transcribe_job(job, report, fetched)
                continue
            stem = unique_stem(Path(job['name']).stem if not job['_url'] else job['name'], job['_ai'][3])
            ai = translator.Translator(*job['_ai'])
            stats = dubber.dub_video(job['_input'], job['_folder'], OUT / f'{stem}.mp4', OUT / f'{stem}.srt', ai,
                                     report=report, **job['_opts'])
            stats['seconds'] += round(fetched)
            job.update(status='done', pct=100, stage='Hoàn tất', stats=stats, video=f'{stem}.mp4', srt=f'{stem}.srt')
            try:
                remember(job)
            except OSError:
                traceback.print_exc()  # video vẫn xong, chỉ là lần sau không hiện thông tin chi tiết
        except dubber.Cancelled:
            job['status'] = 'cancelled'
        except (dubber.DubError, downloader.LinkError) as e:
            job.update(status='error', error=str(e))
        except Exception as e:
            traceback.print_exc()
            job.update(status='error', error=f'Lỗi không mong muốn: {e}')
        finally:
            detect_device()  # card có thể vừa lỗi và app đã chuyển sang CPU
            for _ in range(20):  # Windows nhả file chậm sau khi tắt tiến trình đọc giọng
                shutil.rmtree(job['_folder'], ignore_errors=True)
                if not job['_folder'].exists():
                    break
                time.sleep(0.3)


def detect_device():
    try:
        device['card'] = dubber.has_card()
        device['name'] = dubber.get_device()
    except Exception:
        device['name'] = 'cpu'


def gpu_installed():
    dubber.retry_gpu()
    detect_device()


def start_workers():
    shutil.rmtree(WORK, ignore_errors=True)
    shutil.rmtree(dubber.REMIX_DRAFTS, ignore_errors=True)  # bản phối thử chưa lưu của lần mở trước
    load_old_jobs()
    threading.Thread(target=detect_device, daemon=True).start()
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=tts_worker, daemon=True).start()


def port_in_use():
    with socket.socket() as s:
        return s.connect_ex(('127.0.0.1', PORT)) == 0


if __name__ == '__main__':
    # Console Windows mặc định không in được tiếng Việt
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    url = f'http://127.0.0.1:{PORT}'
    show_browser = '--khong-mo-trinh-duyet' not in sys.argv
    if port_in_use():  # app đã chạy rồi
        if show_browser:
            webbrowser.open(url)
        sys.exit(0)
    start_workers()
    if show_browser:
        threading.Timer(1, webbrowser.open, [url]).start()
    print(f'App đang chạy tại {url} - đóng cửa sổ này để tắt app.')
    app.run(host='127.0.0.1', port=PORT, threaded=True)
