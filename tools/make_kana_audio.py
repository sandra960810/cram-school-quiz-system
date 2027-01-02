"""產生五十音（清音、濁音、半濁音、拗音共 104 個）的發音檔 static/audio/kana/*.mp3。

為什麼不直接用 /tts：2027-01 使用者反映「聲調很詭異」。語音只收到一個假名時，實測 46 個音的長度只有 0.1～0.2 秒，
語調忽高忽低（え、く、ゆ、れ 句尾往上飄 8 個半音以上，し、せ、ほ 往下掉），像問句。
這裡改唸長一點（かー。），再用 WORLD 聲碼器把音高換成同一條平穩、句尾微降的線、長度也拉到差不多，
每個音聽起來才一致。做好的檔案進 git，網站直接播，不用現場產生。

    pip install pyworld soundfile numpy      # 只有產生時要用，網站不用裝；另外需要 ffmpeg
    python tools/make_kana_audio.py          # 產生（來源音檔取自正式網站的 /tts）
    python tools/make_kana_audio.py --check  # 只量現有檔案的音高與長度
"""
import os
import subprocess
import sys
import tempfile
import urllib.parse

import numpy as np
import pyworld as pw
import soundfile as sf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import alphabet  # noqa: E402

SITE = os.environ.get('KANA_TTS', 'https://www.tlc.tw/tts')
FS, STEP = 24000, 5.0          # 取樣率、音框（毫秒）
BASE = 225.0                   # 平穩的音高（Nanami 平常說話的高度）
VOWEL_MS = 380                 # 有聲部分拉到這麼長
FORMS = ('{}ー。', '{}ー', '{}ーー。')


def all_kana():
    return [c['h'] for t in alphabet._kana_payload()['tables'] for r in t['rows'] for c in r['cells'] if c]


def decode(path):
    wav = path + '.wav'
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', path, '-ar', str(FS), '-ac', '1', wav], check=True)
    return sf.read(wav)[0]


def fetch(text, tmp):
    path = os.path.join(tmp, f'{text}.mp3')
    if not os.path.exists(path):
        subprocess.run(['curl', '-sf', '--retry', '4', '-o', path,
                        f'{SITE}?accent=JP&text={urllib.parse.quote(text)}'], check=True)
    return decode(path)


def energy(x, t):
    h = int(.012 * FS)
    return np.array([np.sqrt(np.mean(x[max(0, int(a * FS) - h):int(a * FS) + h + 1] ** 2) + 1e-12) for a in t])


VOICELESS = set('かきくけこさしすせそたちつてとはひふへほぱぴぷぺぽ')


def vowel_on(x, t, top):
    """母音從哪個音框開始：看 1000 赫茲以下的能量（氣音、摩擦音幾乎沒有低頻）。"""
    spec = np.fft.rfft(x)
    spec[np.fft.rfftfreq(len(x), 1 / FS) > 1000] = 0
    e = energy(np.fft.irfft(spec, len(x)), t)
    return int(np.flatnonzero(e > e.max() * top)[0])


def track(x):
    """(音高, 時間, 有聲起點, 有聲終點)；中間斷掉的用內插補，八度跳動用中位數擋掉。"""
    f0, t = pw.harvest(x, FS, f0_floor=130, f0_ceil=420, frame_period=STEP)
    e = energy(x, t)
    v = (f0 > 0) & (e > e.max() * .08)
    idx = np.flatnonzero(v)
    runs = np.split(idx, np.flatnonzero(np.diff(idx) > 8) + 1)
    run = max(runs, key=len)                       # 最長的一段有聲＝母音（含有聲子音）
    a, b = run[0], run[-1]
    loud = np.flatnonzero(e > e.max() * .06)
    b = max(b, min(loud[-1], b + 20))
    mid = np.median(f0[run])
    good = run[np.abs(12 * np.log2(f0[run] / mid)) < 7]
    clean = np.interp(np.arange(len(f0)), good, f0[good])
    return clean, t, a, b, len(run)


def make(x, kana):
    f0, t, a, b, _ = track(x)
    v = min(max(a, vowel_on(x, t, .35)), b - 10)
    if kana[0] in VOICELESS:          # 清音的子音不能有聲，從母音才開始給音高
        a = min(max(a, vowel_on(x, t, .15)), v)
    voiced = np.zeros(len(f0))
    voiced[a:b + 1] = f0[a:b + 1]
    sp, ap = pw.cheaptrick(x, voiced, t, FS), pw.d4c(x, voiced, t, FS)
    # 前面只留子音（最多 160 毫秒），母音拉長：起頭 50 毫秒不動，只拉後面
    e = energy(x, t)
    on = np.flatnonzero(e > e.max() * .03)[0]
    start = max(0, on - 4, a - 32)
    keep = min(v + 8, b)
    want = max(b - v, int(VOWEL_MS / STEP)) - (keep - v)
    src = np.concatenate([np.arange(start, keep), np.linspace(keep, b, want)])
    lo = np.floor(src).astype(int)
    hi, w = np.minimum(lo + 1, len(f0) - 1), (src - lo)[:, None]
    sp2 = np.exp(np.log(sp[lo]) * (1 - w) + np.log(sp[hi]) * w)
    ap2 = ap[lo] * (1 - w) + ap[hi] * w
    n0 = a - start
    u = np.linspace(0, 1, len(src) - n0)
    semi = -1.8 * (np.clip(u - .55, 0, 1) / .45) ** 1.5       # 平，句尾微降
    line = np.zeros(len(src))
    line[n0:] = BASE * 2 ** (semi / 12)
    y = pw.synthesize(line, sp2.copy(order='C'), ap2.copy(order='C'), FS, STEP)
    fade = int(.09 * FS)
    y[-fade:] *= np.linspace(1, 0, fade) ** 1.5
    y[:60] *= np.linspace(0, 1, 60)
    loud = np.sqrt(np.mean(y[int(n0 * STEP / 1000 * FS):] ** 2))
    y *= min(.13 / loud, .9 / np.abs(y).max())
    return np.concatenate([np.zeros(int(.05 * FS)), y, np.zeros(int(.12 * FS))])


def measure(x):
    """母音的 (毫秒, 頭尾音高差, 音高幅度)，單位半音。"""
    f0, t = pw.harvest(x, FS, f0_floor=90, f0_ceil=600, frame_period=STEP)
    f0 = pw.stonemask(x, f0, t, FS)
    e = energy(x, t)
    f = f0[(f0 > 0) & (e > e.max() * .15) & (np.arange(len(f0)) >= vowel_on(x, t, .5))]
    s, n = 12 * np.log2(f / BASE), max(3, len(f) // 5)
    return len(f) * STEP, np.median(s[-n:]) - np.median(s[:n]), np.percentile(s, 95) - np.percentile(s, 5)


def main():
    out = os.path.join(ROOT, 'static', 'audio', 'kana')
    os.makedirs(out, exist_ok=True)
    bad = 0
    with tempfile.TemporaryDirectory() as tmp:
        for k in all_kana():
            path = os.path.join(ROOT, 'static', alphabet.kana_audio(k))
            if '--check' not in sys.argv:
                best = max((fetch(f.format(k), tmp) for f in FORMS), key=lambda x: track(x)[4])
                wav = os.path.join(tmp, 'out.wav')
                sf.write(wav, make(best, k), FS)
                subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', wav, '-map_metadata', '-1',
                                '-b:a', '64k', path], check=True)
            copy = os.path.join(tmp, 'm.mp3')
            with open(path, 'rb') as a, open(copy, 'wb') as b:
                b.write(a.read())
            ms, slope, rng = measure(decode(copy))
            good = ms >= 260 and -3 <= slope <= .6 and rng <= 3.5
            bad += not good
            print(f"{'✓' if good else '✗'} {k} 長 {ms:.0f} 毫秒，頭尾差 {slope:+.1f}，幅度 {rng:.1f} 半音")
    print('全部平穩' if not bad else f'{bad} 個不合格')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
