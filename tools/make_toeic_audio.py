"""一次產生多益模擬考全部的聽力錄音（Part 1～4 每一回），存進 instance/tts_cache/（和網站共用）。

網站平常會在有人打開聽力頁時在背景產生，這支是給櫃台電腦一次先做好用的：
    python tools/make_toeic_audio.py            全部
    python tools/make_toeic_audio.py P3-2       只做某一回
已經產生過的句子會略過，所以可以重跑。
"""
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import toeic_mock  # noqa: E402
import word_audio  # noqa: E402

want = set(sys.argv[1:])
done = made = failed = 0
start = time.time()
for part in (1, 2, 3, 4):
    for rnd in toeic_mock.rounds(part):
        key = toeic_mock.tid(part, rnd)
        if want and key not in want:
            continue
        test = toeic_mock.load(part, rnd)
        clips = [c for c in test['timeline'] if 'pause' not in c]
        new = 0
        for c in clips:
            voice = toeic_mock.VOICES[c['v']]
            existed = word_audio.cache_path(c['t'], voice)
            had = pathlib.Path(existed).exists()
            try:
                word_audio.ensure_audio(c['t'], voice, tries=3)
                done += 1
                if not had:
                    new += 1
            except Exception as e:
                failed += 1
                print(f'  {key} 失敗：{c["t"][:40]}…（{e!r}）')
        made += new
        print(f'{key}：{len(clips)} 段，新產生 {new} 段')
print(f'完成：共 {done} 段（新產生 {made}），失敗 {failed}，花了 {int(time.time() - start)} 秒')
sys.exit(1 if failed else 0)
