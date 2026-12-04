"""Điểm vào của bản cài đặt: không có cửa sổ đen, chạy nền và có biểu tượng ở khay hệ thống."""
import ctypes
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

NAME = 'Lồng Tiếng Việt'
MUTEX = 'LongTiengVietApp'  # bộ cài cũng dùng tên này để biết app đang mở
FIRST_PORT = 7861
SLOW_START = 4  # giây chờ trước khi báo đang khởi động
ERROR_ALREADY_EXISTS = 183
MB_YESNO, MB_ICONERROR, MB_ICONQUESTION, IDYES = 0x4, 0x10, 0x20, 6
HERE = Path(__file__).resolve().parent
DATA = Path(os.environ['LOCALAPPDATA']) / 'LongTiengViet'
PORT_FILE = DATA / 'cong.txt'
LOG = DATA / 'nhat-ky.txt'
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
running = {}  # module app sau khi đã nạp xong, và địa chỉ trang


def message(text, flags):
    return ctypes.windll.user32.MessageBoxW(None, text, NAME, flags)


def show_failure():
    traceback.print_exc()
    message(f'Không mở được app. Thông tin lỗi nằm trong file:\n{LOG}', MB_ICONERROR)


def url_of(port):
    return f'http://127.0.0.1:{port}'


def videos_folder():
    """Thư mục Videos thật của người dùng, kể cả khi đã chuyển sang ổ khác."""
    buffer = ctypes.create_unicode_buffer(260)
    failed = ctypes.windll.shell32.SHGetFolderPathW(None, 14, None, 0, buffer)  # 14 = CSIDL_MYVIDEO
    return Path(buffer.value) if not failed and buffer.value else Path.home() / 'Videos'


def open_running_app():
    """App đã mở từ trước: chỉ mở lại trang. Có thể nó vẫn đang khởi động nên đợi một lúc."""
    for _ in range(300):
        try:
            url = url_of(int(PORT_FILE.read_text(encoding='utf-8')))
            urllib.request.urlopen(url + '/api/status', timeout=2).close()
            webbrowser.open(url)
            return
        except (OSError, ValueError):
            time.sleep(0.2)
    message('App đang khởi động. Hãy đợi một chút rồi mở lại.', 0)


def prepare():
    DATA.mkdir(parents=True, exist_ok=True)
    PORT_FILE.unlink(missing_ok=True)
    if LOG.exists():
        LOG.replace(DATA / 'nhat-ky-truoc.txt')
    # pythonw không có console, thư viện nào in ra màn hình sẽ lỗi nếu không chuyển sang file
    sys.stdout = sys.stderr = open(LOG, 'a', encoding='utf-8', errors='replace', buffering=1)
    print('Mở app lúc', time.strftime('%Y-%m-%d %H:%M:%S'))
    os.environ.update(
        LONGTIENG_DATA=str(DATA),
        LONGTIENG_OUT=str(videos_folder() / 'LongTiengViet'),
        HF_HOME=str(DATA / 'mo-hinh'),
        LONGTIENG_VIENEU_PY=str(HERE.parent / 'python' / 'python.exe'),
        LONGTIENG_VIENEU_DIR=str(DATA / 'mo-hinh' / 'vieneu'),
        HF_HUB_DISABLE_TELEMETRY='1',
        HF_HUB_DISABLE_SYMLINKS_WARNING='1',
        PATH=os.pathsep.join([str(HERE.parent / 'ffmpeg'), os.environ.get('PATH', '')]),
    )
    start_process = subprocess.Popen.__init__

    def without_window(self, *args, **kwargs):  # mỗi lần gọi ffmpeg sẽ loé một cửa sổ đen nếu không chặn
        kwargs['creationflags'] = kwargs.get('creationflags', 0) | subprocess.CREATE_NO_WINDOW
        start_process(self, *args, **kwargs)

    subprocess.Popen.__init__ = without_window


def free_port():
    for port in range(FIRST_PORT, FIRST_PORT + 40):
        # Trên Windows thử bind vẫn thành công khi app khác (Flask chạy từ mã nguồn) đang nghe cổng này:
        # hỏi thử trước, có ai trả lời thì bỏ qua để hai app không nghe chung một cổng
        with socket.socket() as probe:
            probe.settimeout(0.3)
            if probe.connect_ex(('127.0.0.1', port)) == 0:
                continue
        with socket.socket() as s:
            try:
                s.bind(('127.0.0.1', port))
                return port
            except OSError:
                continue
    raise OSError('Không còn cổng trống.')


def start_server(icon):
    icon.visible = True
    # Máy chậm có thể mất nửa phút: báo để người dùng không tưởng app chưa mở
    hint = threading.Timer(SLOW_START, icon.notify, ['Đang khởi động, trang app sẽ tự mở sau ít giây.', NAME])
    hint.start()
    try:
        import app
        import addons
        from werkzeug.serving import make_server
        logging.getLogger('werkzeug').setLevel(logging.WARNING)  # trang hỏi trạng thái liên tục, không ghi từng lượt
        port = free_port()
        server = make_server('127.0.0.1', port, app.app, threaded=True)
        app.start_workers()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        PORT_FILE.write_text(str(port), encoding='utf-8')
        running.update(app=app, url=url_of(port))
        threading.Thread(target=addons.keep_ytdlp_fresh, daemon=True).start()
    except Exception:
        hint.cancel()
        show_failure()
        icon.stop()
        return
    icon.title = f'{NAME} {app.VERSION}'
    hint.cancel()
    icon.remove_notification()
    webbrowser.open(running['url'])


def open_page(icon=None, item=None):
    if running:
        webbrowser.open(running['url'])


def open_output(icon=None, item=None):
    if running:
        running['app'].OUT.mkdir(parents=True, exist_ok=True)
        os.startfile(running['app'].OUT)


def quit_app(icon, item=None):
    if running and running['app'].busy():
        answer = message('App đang xử lý dở. Thoát bây giờ sẽ huỷ việc đó. Vẫn thoát?', MB_YESNO | MB_ICONQUESTION)
        if answer != IDYES:
            return
    icon.stop()


def main():
    kernel32.CreateMutexW(None, False, MUTEX)  # giữ đến khi tiến trình kết thúc
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        open_running_app()
        return
    prepare()
    import pystray
    from PIL import Image
    menu = pystray.Menu(
        pystray.MenuItem('Mở app', open_page, default=True),
        pystray.MenuItem('Thư mục kết quả', open_output),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem('Thoát', quit_app),
    )
    icon = pystray.Icon('LongTiengViet', Image.open(HERE / 'icon.ico'), f'{NAME} đang khởi động…', menu)
    icon.run(start_server)
    print('Thoát app lúc', time.strftime('%Y-%m-%d %H:%M:%S'))
    os._exit(0)  # máy chủ và các việc nền đều dừng theo


if __name__ == '__main__':
    try:
        main()
    except Exception:
        show_failure()
