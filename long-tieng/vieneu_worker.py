"""Chạy bằng Python có VieNeu: đọc danh sách câu trong file JSON rồi ghi mỗi câu thành một file wav.
Gọi với đường dẫn file JSON thì đọc một lượt rồi thoát. Gọi với --phien thì nạp giọng một lần rồi nhận
đường dẫn file JSON từng dòng qua stdin, xong mỗi file in HET, cho tới khi stdin đóng."""
import json
import sys
from pathlib import Path

BATCH = 8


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


def read(job, tts):
    rate = tts.sample_rate
    size = 1 if tts.backend == 'onnx' else BATCH  # CPU đọc lần lượt: báo tiến độ từng câu
    # Xếp câu dài gần nhau để cả lô xong cùng lúc, nhanh hơn
    items = sorted(job['items'], key=lambda x: len(x['text']))
    done = 0
    for start in range(0, len(items), size):
        batch = items[start:start + size]
        try:
            for item, wav in zip(batch, tts.infer_batch([x['text'] for x in batch], voice=job['voice'])):
                save(item['path'], wav, rate)
        except Exception as e:
            print(f'Lô lỗi, đọc lại từng câu: {e}', file=sys.stderr)
            for item in batch:
                try:
                    save(item['path'], tts.infer(item['text'], voice=job['voice']), rate)
                except Exception as e2:
                    print(f'Câu lỗi: {e2}', file=sys.stderr)
        done += len(batch)
        print(f'XONG {done}', flush=True)


def open_job(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def main():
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
