"""Chạy bằng Python có VieNeu: đọc danh sách câu trong file JSON rồi ghi mỗi câu thành một file wav.
Gọi với đường dẫn file JSON thì đọc một lượt rồi thoát. Gọi với --phien thì nạp giọng một lần rồi nhận
đường dẫn file JSON từng dòng qua stdin, xong mỗi file in HET, cho tới khi stdin đóng.
Gọi với --clone và đường dẫn file JSON thì tạo giọng mới từ một đoạn âm thanh mẫu."""
import json
import sys
from pathlib import Path

BATCH = 8
_voices = {}  # giọng clone đã đọc từ file, theo đường dẫn


def load(job):
    from vieneu import Vieneu
    folder = job.get('model_dir')
    if not folder:
        return Vieneu()  # máy có PyTorch: đọc bằng card đồ hoạ
    # Bản cài đặt: đọc bằng CPU, không cần PyTorch, mô hình nằm sẵn trong thư mục của app nên không gọi mạng
    from vieneu._v3_turbo_engine.onnx_runtime_lite import OnnxV3LiteEngine
    root = Path(folder)
    OnnxV3LiteEngine._fetch = staticmethod(lambda repo, files, subfolder: root / 'moss')
    return Vieneu(mode='v3turbo', device='cpu', backend='onnx', backbone_repo=str(root), onnx_dir=str(root / 'onnx_update'))


def save(path, wav, rate):
    import numpy as np
    import soundfile as sf
    sf.write(path, np.asarray(wav, dtype=np.float32), rate)


def voice_of(job):
    """Tên giọng có sẵn, hoặc {'file': ...} là giọng clone lưu trong file JSON (speaker_emb và codes)."""
    voice = job['voice']
    if not isinstance(voice, dict):
        return voice
    path = voice['file']
    if path not in _voices:
        import numpy as np
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        _voices[path] = {'speaker_emb': np.asarray(data['speaker_emb'], dtype=np.float32),
                         'codes': np.asarray(data['codes'], dtype=np.int64) if data.get('codes') else None}
    return _voices[path]


def read(job, tts):
    rate = tts.sample_rate
    voice = voice_of(job)
    size = 1 if tts.backend == 'onnx' else BATCH  # CPU đọc lần lượt: báo tiến độ từng câu
    # Xếp câu dài gần nhau để cả lô xong cùng lúc, nhanh hơn
    items = sorted(job['items'], key=lambda x: len(x['text']))
    done = 0
    for start in range(0, len(items), size):
        batch = items[start:start + size]
        try:
            for item, wav in zip(batch, tts.infer_batch([x['text'] for x in batch], voice=voice)):
                save(item['path'], wav, rate)
        except Exception as e:
            print(f'Lô lỗi, đọc lại từng câu: {e}', file=sys.stderr)
            for item in batch:
                try:
                    save(item['path'], tts.infer(item['text'], voice=voice), rate)
                except Exception as e2:
                    print(f'Câu lỗi: {e2}', file=sys.stderr)
        done += len(batch)
        print(f'XONG {done}', flush=True)


def clone(job, tts):
    """Tạo giọng từ đoạn mẫu: ghi speaker_emb và codes ra file JSON, rồi đọc thử một câu bằng giọng mới.
    Có blend {'voice': tên hoặc {'file': ...}, 'weight': 0..1} thì pha đặc trưng giọng với giọng đó."""
    import numpy as np
    emb, codes = tts.encode_reference(job['ref'], denoise=job.get('denoise', True))
    if emb is None or not np.any(emb):
        raise SystemExit('Không nhận ra giọng nói trong đoạn mẫu.')
    blend = job.get('blend')
    if blend and blend.get('weight'):
        other = voice_of({'voice': blend['voice']})
        if isinstance(other, str):
            other = tts.get_preset_voice(other)
        t = float(blend['weight'])
        emb = (1 - t) * np.asarray(emb, dtype=np.float32) + t * np.asarray(other['speaker_emb'], dtype=np.float32)
        if t >= 0.5 and other.get('codes') is not None:  # cách nói theo giọng chiếm phần nhiều hơn
            codes = other['codes']
    data = {'speaker_emb': np.asarray(emb, dtype=np.float32).round(6).tolist(),
            'codes': np.asarray(codes).astype(int).tolist() if codes is not None else None}
    Path(job['out']).write_text(json.dumps(data), encoding='utf-8')
    print('XONG 1', flush=True)
    job['voice'] = {'file': job['out']}
    save(job['sample_path'], tts.infer(job['sample_text'], voice=voice_of(job)), tts.sample_rate)
    print('XONG 2', flush=True)


def open_job(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def main():
    if sys.argv[1] == '--clone':
        job = open_job(sys.argv[2])
        clone(job, load(job))
        return
    if sys.argv[1] != '--phien':
        job = open_job(sys.argv[1])
        read(job, load(job))
        return
    tts = None
    for line in sys.stdin:
        if not line.strip():
            continue
        job = open_job(line.strip())
        tts = tts or load(job)
        read(job, tts)
        print('HET', flush=True)


if __name__ == '__main__':
    main()
