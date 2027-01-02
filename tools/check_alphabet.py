"""檢查日文五十音、韓文 40 音的資料（alphabet.py），加 --audio 時把會唸到的每一個字都產生音檔放進網站快取。

    python tools/check_alphabet.py            資料檢查：數量（清音 46、韓文子音 19＋母音 21）、羅馬拼音、例字裡有沒有這個字、組字
    python tools/check_alphabet.py --audio    再用 edge-tts 實際產生每個會唸的字（單字、例字、子音名稱、拼拼看的 399 個字），
                                              確認聲音有產生、長度正常，順便放進 instance/tts_cache（學生第一次按就不用等）

雲端開發環境連不到微軟語音服務，--audio 要在主機上跑（/opt/quiz-system/venv/bin/python tools/check_alphabet.py --audio）。
"""
import argparse
import os
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import alphabet as A  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('--audio', action='store_true')
ap.add_argument('--jobs', type=int, default=6)
ARGS = ap.parse_args()

errors = []


def err(msg):
    errors.append(msg)
    print('  ✗', msg)


def to_kata(s):
    return ''.join(chr(ord(c) + 0x60) if 'ぁ' <= c <= 'ゖ' else c for c in s)


# ---- 日文 ----
kana = A._kana_payload()
basic = [c for r in kana["tables"][0]["rows"] for c in r["cells"] if c]
if len(basic) != 46:
    err(f'清音應該 46 個，現在 {len(basic)} 個')
for t in kana["tables"]:
    cells = [c for r in t["rows"] for c in r["cells"] if c]
    seen = set()
    for c in cells:
        if c["h"] in seen:
            err(f'{t["name"]} 重複：{c["h"]}')
        seen.add(c["h"])
        if not c["r"].isascii() or not c["r"].isalpha():
            err(f'{c["h"]} 的羅馬拼音怪怪的：{c["r"]}')
for c in basic:
    ex = kana["examples"].get(c["h"])
    if not ex:
        err(f'{c["h"]} 沒有例字')
        continue
    if ex["h"] and c["h"] not in ex["h"][0]:
        err(f'{c["h"]} 的例字「{ex["h"][0]}」裡沒有這個字')
    if ex["k"] and to_kata(c["h"]) not in ex["k"][0]:
        err(f'{to_kata(c["h"])} 的例字「{ex["k"][0]}」裡沒有這個字')
for t in kana["tables"]:
    for c in (c for r in t["rows"] for c in r["cells"] if c):
        f = os.path.join(os.path.dirname(os.path.abspath(A.__file__)), 'static', A.kana_audio(c["h"]))
        if not os.path.exists(f) or os.path.getsize(f) < 2000:
            err(f'{c["h"]} 沒有發音檔，要跑 tools/make_kana_audio.py')
print(f'日文：清音 {len(basic)}、濁音半濁音 {sum(1 for r in kana["tables"][1]["rows"] for c in r["cells"] if c)}、'
      f'拗音 {sum(len(r["cells"]) for r in kana["tables"][2]["rows"])}')

# ---- 韓文 ----
ko = A._hangul_payload()
if len(ko["consonants"]) != 19 or len(ko["vowels"]) != 21:
    err(f'韓文應該子音 19、母音 21，現在 {len(ko["consonants"])}、{len(ko["vowels"])}')
if {x["c"] for x in ko["consonants"]} != set(A.CHO):
    err('子音和 Unicode 初聲 19 個對不上')
if {x["c"] for x in ko["vowels"]} != set(A.JUNG):
    err('母音和 Unicode 中聲 21 個對不上')
if A.compose('ㄱ', 'ㅏ') != '가' or A.compose('ㅎ', 'ㅢ') != '희' or A.compose('ㅇ', 'ㅘ') != '와':
    err('組字算錯')


def parts(ch):
    code = ord(ch) - 0xAC00
    if not 0 <= code <= 11171:
        return ()
    return A.CHO[code // 588], A.JUNG[(code % 588) // 28]


for x in ko["consonants"] + ko["vowels"]:
    if not any(x["c"] in parts(ch) for ch in x["ex"]):
        err(f'{x["c"]} 的例字「{x["ex"]}」裡沒有這個字母')
print(f'韓文：子音 {len(ko["consonants"])}、母音 {len(ko["vowels"])}、反切表 {len(ko["chart"])}×{len(ko["chart"][0])}')

# ---- 音檔 ----
if ARGS.audio:
    import word_audio
    jobs = set()
    for t in kana["tables"]:
        for r in t["rows"]:
            for c in r["cells"]:
                if c:
                    jobs.add((c["h"], 'JP'))
    for ex in kana["examples"].values():
        for pair in (ex["h"], ex["k"]):
            if pair:
                jobs.add((pair[0], 'JP'))
    for x in ko["consonants"]:
        jobs |= {(x["name"], 'KR'), (x["ex"], 'KR'), (x["say"], 'KR'), (x["qsay"], 'KR')}
    for x in ko["vowels"]:
        jobs |= {(x["ex"], 'KR'), (x["say"], 'KR')}
    for c in A.CHO:
        for v in A.JUNG:
            jobs.add((A.compose(c, v), 'KR'))
    print(f'產生音檔 {len(jobs)} 個…')

    def one(job):
        text, acc = job
        try:
            path = word_audio.ensure_audio(text, word_audio.VOICES[acc], tries=3)
            size = os.path.getsize(path)
            # 24kbps mp3：一個單音節最少也有 0.3 秒，約 1KB 以上
            return None if size > 1000 else f'{text}：音檔太短（{size} bytes）'
        except Exception as e:
            return f'{text}：產生失敗 {e!r}'

    with ThreadPoolExecutor(ARGS.jobs) as ex:
        for msg in ex.map(one, sorted(jobs)):
            if msg:
                err(msg)

print('全部通過' if not errors else f'有 {len(errors)} 個問題')
sys.exit(1 if errors else 0)
