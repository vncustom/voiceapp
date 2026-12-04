"""Những phần tải thêm sau khi cài: thư viện card NVIDIA và bản yt-dlp mới nhất.

Cả hai đều lấy từ PyPI, nơi NVIDIA và nhóm yt-dlp tự phát hành, và được kiểm tra mã SHA-256 trước khi dùng."""
import hashlib
import http.client
import importlib.metadata
import json
import os
import re
import shutil
import ssl
import sys
import threading
import time
import traceback
import urllib.request
import zipfile
from pathlib import Path

import certifi

DATA = Path(os.environ.get('LONGTIENG_DATA', Path(__file__).resolve().parent))
GPU_DIR = DATA / 'thu-vien-card'
GPU_WHEELS = (('nvidia-cublas-cu12', '12.9.2.10'), ('nvidia-cudnn-cu12', '9.27.0.42'))  # đúng bản đã chạy thử
GPU_SPACE = 4 * 2 ** 30  # file tải về và file giải nén cùng nằm trên ổ đĩa một lúc
YTDLP_DIR = DATA / 'yt-dlp'      # bản đang dùng
YTDLP_NEW = DATA / 'yt-dlp-moi'  # bản vừa tải, chờ lần nạp kế tiếp
YTDLP_CHECK_EVERY = 24 * 3600
STAMP = 'phien-ban.txt'
TLS = ssl.create_default_context(cafile=certifi.where())

gpu = {'status': 'idle', 'stage': '', 'done': 0, 'total': 0, 'error': ''}
_gpu_lock = threading.Lock()
_ytdlp_lock = threading.Lock()


def _wheel(name, version=None):
    """Thông tin file cài cho Windows 64-bit trên PyPI."""
    path = f'{name}/{version}' if version else name
    with urllib.request.urlopen(f'https://pypi.org/pypi/{path}/json', timeout=20, context=TLS) as r:
        data = json.load(r)
    for item in data['urls']:
        if re.search(r'(win_amd64|none-any)\.whl$', item['filename']):
            return {**item, 'version': data['info']['version'], 'requires': data['info'].get('requires_python') or ''}
    raise OSError(f'PyPI không có bản Windows của {name}.')


def _fetch(wheel, folder, on_size):
    """Tải file về folder, đứt mạng thì tải tiếp từ chỗ dở. on_size(số byte đã có)."""
    path = folder / (wheel['filename'] + '.part')
    for attempt in range(8):
        have = path.stat().st_size if path.exists() else 0
        if have >= wheel['size']:
            break
        request = urllib.request.Request(wheel['url'], headers={'Range': f'bytes={have}-'})
        try:
            with urllib.request.urlopen(request, timeout=30, context=TLS) as r, open(path, 'ab') as f:
                if r.status != 206:  # máy chủ không cho tải tiếp: làm lại từ đầu
                    f.truncate(0)
                    have = 0
                while chunk := r.read(1 << 20):
                    f.write(chunk)
                    have += len(chunk)
                    on_size(have)
        except (OSError, http.client.HTTPException) as e:
            print(f'Tải {wheel["filename"]} bị ngắt ({e}), thử lại lần {attempt + 1}.', flush=True)
            time.sleep(2 * (attempt + 1))
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    if digest.hexdigest() != wheel['digests']['sha256']:
        path.unlink()
        raise OSError(f'File {wheel["filename"]} tải về không đúng.')
    return path


def _install_gpu():
    if shutil.disk_usage(DATA).free < GPU_SPACE:
        raise OSError(f'Ổ đĩa cần trống ít nhất {GPU_SPACE // 2 ** 30} GB.')
    temp = GPU_DIR.with_name(GPU_DIR.name + '-tam')  # cả thư mục xuất hiện một lần, không có trạng thái dở dang
    temp.mkdir(parents=True, exist_ok=True)  # giữ file .part của lần trước để tải tiếp
    wheels = [_wheel(*w) for w in GPU_WHEELS]
    gpu.update(stage='Đang tải bộ tăng tốc…', total=sum(w['size'] for w in wheels))
    files, base = [], 0
    for wheel in wheels:
        files.append(_fetch(wheel, temp, lambda n, start=base: gpu.update(done=start + n)))
        base += wheel['size']
    gpu.update(stage='Đang giải nén, mất khoảng một phút…', total=0)
    out = temp / 'dll'
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    for file in files:
        with zipfile.ZipFile(file) as z:
            for member in z.infolist():
                if member.filename.lower().endswith('.dll'):
                    with z.open(member) as src, open(out / Path(member.filename).name, 'wb') as dst:
                        shutil.copyfileobj(src, dst, 1 << 20)
    out.rename(GPU_DIR)
    shutil.rmtree(temp, ignore_errors=True)


def start_gpu_install(on_done):
    with _gpu_lock:
        if gpu['status'] == 'running':
            return
        gpu.update(status='running', stage='Đang chuẩn bị…', done=0, total=0, error='')

    def run():
        try:
            _install_gpu()
            on_done()
            gpu['status'] = 'done'
        except Exception as e:
            traceback.print_exc()
            room = isinstance(e, OSError) and 'Ổ đĩa' in str(e)
            gpu.update(status='error', error=str(e) if room else 'Tải chưa xong. Kiểm tra mạng rồi bấm tải lại, '
                                                                 'app sẽ tải tiếp phần còn thiếu.')

    threading.Thread(target=run, daemon=True).start()


def _numbers(version):
    return [int(x) for x in re.findall(r'\d+', version)]


def _version_of(folder):
    stamp = folder / STAMP
    return stamp.read_text(encoding='utf-8').strip() if stamp.exists() else None


def update_ytdlp():
    """Các trang video đổi cách phát thường xuyên: giữ yt-dlp mới. Bản mới chờ sẵn cho lần tải link kế tiếp."""
    wheel = _wheel('yt-dlp')
    current = _version_of(YTDLP_NEW) or _version_of(YTDLP_DIR) or importlib.metadata.version('yt-dlp')
    if _numbers(wheel['version']) <= _numbers(current):
        return
    needed = re.search(r'>=\s*(\d+)\.(\d+)', wheel['requires'])
    if needed and sys.version_info[:2] < (int(needed[1]), int(needed[2])):
        return
    temp = DATA / 'yt-dlp-tam'
    shutil.rmtree(temp, ignore_errors=True)
    temp.mkdir(parents=True)
    file = _fetch(wheel, temp, lambda n: None)
    out = temp / 'ban-moi'
    with zipfile.ZipFile(file) as z:
        z.extractall(out, [m for m in z.namelist() if m.startswith('yt_dlp/')])
    (out / STAMP).write_text(wheel['version'], encoding='utf-8')
    with _ytdlp_lock:
        shutil.rmtree(YTDLP_NEW, ignore_errors=True)
        out.rename(YTDLP_NEW)
    shutil.rmtree(temp, ignore_errors=True)
    print(f'Đã tải yt-dlp {wheel["version"]}.', flush=True)


def keep_ytdlp_fresh():
    while True:
        try:
            update_ytdlp()
        except Exception as e:  # mất mạng hay PyPI lỗi thì dùng tiếp bản đang có
            print(f'Chưa kiểm tra được bản yt-dlp mới: {e}', flush=True)
        time.sleep(YTDLP_CHECK_EVERY)


def load_ytdlp():
    """Nạp bản yt-dlp mới nhất đang có trên máy; bản tải thêm không chạy được thì quay về bản cài sẵn."""
    with _ytdlp_lock:
        if 'yt_dlp' not in sys.modules:
            if YTDLP_NEW.exists():
                shutil.rmtree(YTDLP_DIR, ignore_errors=True)
                YTDLP_NEW.rename(YTDLP_DIR)
            if YTDLP_DIR.exists():
                sys.path.insert(0, str(YTDLP_DIR))
        try:
            import yt_dlp
        except Exception:
            traceback.print_exc()
            sys.path[:] = [p for p in sys.path if p != str(YTDLP_DIR)]
            for name in [m for m in sys.modules if m == 'yt_dlp' or m.startswith('yt_dlp.')]:
                del sys.modules[name]
            shutil.rmtree(YTDLP_DIR, ignore_errors=True)
            import yt_dlp
    return yt_dlp
