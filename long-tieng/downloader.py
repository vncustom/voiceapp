"""Tải video từ link (YouTube, TikTok, Facebook, link mp4 trực tiếp...) bằng yt-dlp."""
import re
import shutil
import subprocess
from urllib.parse import parse_qs, urlsplit

import addons

VIDEO_EXT = {'.mp4', '.mkv', '.webm', '.mov', '.m4v', '.flv', '.ts', '.avi'}
AUDIO_EXT = {'.mp3', '.m4a', '.wav', '.ogg', '.opus', '.aac', '.flac', '.weba', '.wma'}
# Bilibili có bản nhiều ngôn ngữ (bilibili.com/vi/video/...), còn yt-dlp chỉ nhận đường dẫn gốc
BILI_HOST = re.compile(r'(?:www\.|m\.)?bilibili\.com', re.IGNORECASE)
BILI_LOCALE = r'/[a-z]{2,3}(?:-[a-z]{2,4})?'
BILI_LOCALE_PAGE = re.compile(BILI_LOCALE + r'(?=/(?:video|bangumi|cheese|list|medialist|festival)/)', re.IGNORECASE)
BILI_HOME = re.compile(rf'(?:{BILI_LOCALE})?/?', re.IGNORECASE)


class LinkError(Exception):
    """Lỗi có thông báo dễ hiểu để hiện cho người dùng."""


class _Quiet:
    def debug(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        pass


def valid_url(url):
    parts = urlsplit(url)
    return parts.scheme in ('http', 'https') and bool(parts.netloc)


def normalize_url(url):
    """Đưa các dạng link Bilibili mà yt-dlp không nhận về link video gốc."""
    parts = urlsplit(url)
    host = parts.netloc.lower()
    player = host == 'player.bilibili.com'
    if not player and not BILI_HOST.fullmatch(host):
        return url
    if player or BILI_HOME.fullmatch(parts.path):  # khung nhúng, hoặc trang chủ đang mở xem nhanh một video
        query = parse_qs(parts.query)
        video = query.get('bvid', [None])[0] or ('av' + query['aid'][0] if 'aid' in query else None)
        page = (query.get('p') or query.get('page') or [None])[0]
        if video:
            return f'https://www.bilibili.com/video/{video}' + (f'?p={page}' if page else '')
        return url
    return parts._replace(path=BILI_LOCALE_PAGE.sub('', parts.path, count=1)).geturl()


def _friendly(text):
    low = text.lower()
    if 'unsupported url' in low or 'is unusual and will be skipped' in low:
        return 'App chưa đọc được video từ trang này. Hãy tải video về máy rồi thả vào app.'
    if 'drm' in low:
        return 'Video này có khoá bản quyền (DRM) nên không tải được.'
    if 'impersonat' in low or '[tiktok]' in low or 'http error 403' in low:
        return 'Trang này chặn tải tự động. Hãy tải video về máy rồi thả vào app.'
    if any(x in low for x in ('sign in', 'log in', 'login', 'private', 'cookies', 'members-only', 'age-restricted')):
        return 'Video này cần đăng nhập, là video riêng tư hoặc giới hạn độ tuổi nên app không tải được.'
    if 'not available in your country' in low or 'geo' in low:
        return 'Video này bị chặn theo quốc gia nên không tải được.'
    if '404' in low or 'not found' in low or 'unavailable' in low or 'has been removed' in low:
        return 'Không tìm thấy video. Link có thể sai hoặc video đã bị xoá.'
    if 'timed out' in low or 'getaddrinfo' in low or 'connection' in low:
        return 'Không kết nối được tới trang video. Kiểm tra mạng rồi thử lại.'
    if 'requested format' in low or 'no video formats' in low:
        return 'Không tìm thấy định dạng video tải được từ link này.'
    return 'Không tải được video từ link này. Hãy thử lại, hoặc tải video về máy rồi thả vào app.'


def _seconds(path):
    """Độ dài thật của file; không đọc được thì trả về 0 để bỏ qua bước so sánh."""
    import av  # đọc bằng thư viện có sẵn của faster-whisper, bản cài không cần kèm ffprobe
    try:
        with av.open(str(path)) as f:
            return (f.duration or 0) / av.time_base
    except (OSError, ValueError, av.FFmpegError):
        return 0


def download(url, folder, on_title, on_progress, audio_only=False):
    """Tải về folder/input.*. on_progress(0-1) có thể raise để huỷ. Trả về (đường dẫn file, tiêu đề).
    audio_only: chỉ cần tiếng (chép lời), lấy luồng âm thanh tốt nhất cho nhẹ; link file mp3/wav trực tiếp cũng nhận."""
    url = normalize_url(url)
    yt_dlp = addons.load_ytdlp()
    best = [0.0]

    def hook(d):
        if d['status'] == 'downloading':
            total = d.get('total_bytes') or d.get('total_bytes_estimate')
            if total:
                best[0] = max(best[0], min(1.0, d.get('downloaded_bytes', 0) / total))
        on_progress(best[0])

    opts = {
        'logger': _Quiet(), 'quiet': True, 'no_warnings': True, 'noprogress': True,
        'noplaylist': True, 'playlist_items': '1', 'overwrites': True,
        'outtmpl': str(folder / 'input.%(ext)s'), 'paths': {},
        # Đủ nét cho lồng tiếng, ưu tiên H.264/AAC để trình duyệt nào cũng phát được
        'format': 'ba/b' if audio_only else 'bv*+ba/b',
        'format_sort': ['abr'] if audio_only else ['res:1080', 'vcodec:h264', 'acodec:aac'],
        'merge_output_format': 'mp4/mkv',
        'retries': 3, 'fragment_retries': 5, 'socket_timeout': 20, 'concurrent_fragment_downloads': 4,
        'progress_hooks': [hook],
    }
    if shutil.which('node'):  # YouTube cần chạy JavaScript để lấy link tải
        opts['js_runtimes'] = {'node': {}}
    with yt_dlp.YoutubeDL(opts) as ydl:
        try:
            info = ydl.extract_info(url, download=False)
            if info.get('entries') is not None:
                entries = list(info['entries'])
                if not entries:
                    raise LinkError('Không tìm thấy video nào trong link này.')
                info = entries[0]
            if info.get('is_live'):
                raise LinkError('Video đang phát trực tiếp. Hãy đợi buổi phát kết thúc rồi thử lại.')
            title = (info.get('title') or 'video').strip() or 'video'
            on_title(title)
            ydl.process_ie_result(info, download=True)
        # Bộ đọc của từng trang có thể lỗi lập trình khi trang đổi cấu trúc, không chỉ DownloadError
        except (yt_dlp.utils.YoutubeDLError, TypeError, KeyError, IndexError, AttributeError, ValueError) as e:
            print(f'Lỗi tải link {url}: {e}', flush=True)  # giữ nguyên văn để tra cứu khi cần
            raise LinkError(_friendly(str(e)))
    allowed = VIDEO_EXT | AUDIO_EXT if audio_only else VIDEO_EXT
    found = [p for p in folder.glob('input.*') if p.suffix.lower() in allowed]
    if not found:
        raise LinkError('Không tải được video từ link này.')
    expected, actual = info.get('duration') or 0, _seconds(found[0])
    if actual and actual < expected * 0.6:  # video trả phí chỉ cho tải đoạn xem trước, yt-dlp không báo lỗi
        raise LinkError(f'Trang chỉ cho tải đoạn xem trước {round(actual)} giây trên tổng {round(expected)} giây, '
                        'có thể vì video trả phí hoặc chỉ dành cho thành viên.')
    return found[0], title
