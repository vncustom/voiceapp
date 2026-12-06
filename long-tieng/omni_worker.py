"""Chạy bằng Python của môi trường OmniVoice (.venv-omnivoice, có PyTorch): clone giọng từ đoạn mẫu rồi đọc
từng đoạn văn bản trong file JSON thành file wav 24 kHz. In NAP khi đã nạp xong mô hình, XONG n sau mỗi đoạn."""
import json
import os
import sys
from pathlib import Path

MODEL = 'k2-fsa/OmniVoice'
RATE = 24000


def main():
    job = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    import soundfile as sf
    import torch
    torch.set_num_threads(int(job.get('threads') or os.cpu_count() or 4))
    from omnivoice import OmniVoice
    model = OmniVoice.from_pretrained(MODEL, device_map='cpu', dtype=torch.float32)
    print('NAP', flush=True)
    prompt = model.create_voice_clone_prompt(ref_audio=job['ref'], ref_text=job['ref_text'])
    for i, item in enumerate(job['items'], 1):
        audio = model.generate(text=item['text'], language=job.get('lang') or 'vi', voice_clone_prompt=prompt,
                               num_step=int(job['steps']), speed=float(job.get('speed') or 1))
        sf.write(item['path'], audio[0], RATE)
        print(f'XONG {i}', flush=True)


if __name__ == '__main__':
    main()
