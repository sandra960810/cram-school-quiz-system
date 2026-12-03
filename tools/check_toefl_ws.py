"""檢查托福模擬考寫作、口說題庫（toefl_mock/W-1.json、S-1.json…）：改完題目必跑，必過才能上線。

    python tools/check_toefl_ws.py            # 只檢查題庫內容（不用網路）
    python tools/check_toefl_ws.py --audio    # 再把口說每一段錄音實際用 edge-tts 產生一次並比對（要網路，櫃台電腦跑）
    python tools/check_toefl_ws.py S-3 --audio   # 只檢查某一回

內容檢查：
- 寫作：Build a Sentence 剛好 10 題，每題 4～7 個詞組、詞組不重複、多出來的詞組（extra）不能和任何詞組一樣、
  正解句子首字大寫（前面沒有 pre 時）、句尾有標點、有中文解析、打亂後的順序不能剛好是正解；
  Write an Email 有情境、收件人、主旨、剛好 3 個要點；Academic Discussion 有課名、教授的問題（要有問號）、剛好 2 位同學的貼文（各 35～90 字）
- 口說：Listen and Repeat 剛好 7 句、由短到長（3～20 個字）；Take an Interview 剛好 4 題、每題有問號；
  所有錄音文字不能有阿拉伯數字、縮寫、符號（語音可能唸錯），聲音代號要在 toefl_mock.VOICES
- 各回之間不能重複：排句子的正解句、對話情境、電子郵件情境、討論題目、跟讀句、面試題目；也不能和閱讀聽力題庫的錄音句子重複

--audio：口說每一段錄音實際送 edge-tts 產生（和網站同一個聲音），比對語音回報的逐字邊界和文字一字不差、語速正常、
沒被截斷，順便放進網站快取（學生第一次播放就不用等）。
"""
import argparse
import asyncio
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'tools'))
import toefl_mock  # noqa: E402
import toefl_ws  # noqa: E402
from check_school_mock import RISKY, rate_ok, synth_one, words as spoken_words  # noqa: E402

problems = []
seen = {}


def norm(text):
    return ' '.join(re.findall(r"[a-z0-9']+", (text or '').lower()))


def remember(kind, text, where):
    k = (kind, norm(text))
    if not k[1]:
        return
    if k in seen and seen[k] != where:
        problems.append(f'{where}：{kind}和 {seen[k]} 重複「{text[:50]}」')
    seen.setdefault(k, where)


def risky(text, where):
    for pat, why in RISKY:
        if pat.search(text):
            problems.append(f'{where}：錄音文字有{why}「{text[:60]}」')


def check_writing(rnd):
    t = toefl_ws.load('W', rnd)
    w = t['id']
    b = t.get('build') or []
    if len(b) != 10:
        problems.append(f'{w}：Build a Sentence 要 10 題（現在 {len(b)}）')
    for x in b:
        at = f'{w} 排句子第 {x["n"]} 題'
        ch = x.get('chunks') or []
        if not 4 <= len(ch) <= 7:
            problems.append(f'{at}：詞組要 4～7 個（現在 {len(ch)}）')
        if len(set(ch)) != len(ch):
            problems.append(f'{at}：詞組重複')
        if x.get('extra') and x['extra'] in ch:
            problems.append(f'{at}：多出來的詞組和正解的詞組一樣')
        if not x.get('ctx') or not x.get('explain'):
            problems.append(f'{at}：缺對話情境或解析')
        full = (x.get('pre') or '') + x['answer'] + (x.get('post') or '')
        if not full[:1].isupper():
            problems.append(f'{at}：句子開頭要大寫「{full[:30]}」')
        if not re.search(r'[.?!]$', full.strip()):
            problems.append(f'{at}：句尾要有標點')
        if x['shuffled'][:len(ch)] == ch:
            problems.append(f'{at}：打亂後剛好是正解順序')
        remember('排句子正解', full, w)
        remember('排句子情境', x.get('ctx', ''), w)
    e = t.get('email') or {}
    if not all(e.get(k) for k in ('to', 'subject', 'situation')) or len(e.get('points') or []) != 3:
        problems.append(f'{w}：Write an Email 要有收件人、主旨、情境與剛好 3 個要點')
    remember('電子郵件情境', e.get('situation', ''), w)
    d = t.get('discussion') or {}
    prof = (d.get('professor') or {}).get('text', '')
    if not d.get('course') or '?' not in prof:
        problems.append(f'{w}：Academic Discussion 要有課名，教授的話要有問題（問號）')
    posts = d.get('posts') or []
    if len(posts) != 2:
        problems.append(f'{w}：Academic Discussion 要剛好 2 位同學的貼文')
    for p in posts:
        n = len(p.get('text', '').split())
        if not 35 <= n <= 90:
            problems.append(f'{w}：{p.get("name")} 的貼文 {n} 字（要 35～90 字）')
        remember('討論貼文', p.get('text', ''), w)
    remember('討論題目', prof, w)
    return t


def check_speaking(rnd):
    t = toefl_ws.load('S', rnd)
    s = t['id']
    rp, iv = t['repeat'], t['interview']
    for v in (rp.get('voice'), iv.get('voice')):
        if v not in toefl_mock.VOICES:
            problems.append(f'{s}：聲音代號 {v} 不在 toefl_mock.VOICES')
    if len(rp['sentences']) != 7:
        problems.append(f'{s}：Listen and Repeat 要 7 句（現在 {len(rp["sentences"])}）')
    lens = [len(x.split()) for x in rp['sentences']]
    if any(not 3 <= n <= 20 for n in lens):
        problems.append(f'{s}：跟讀句每句要 3～20 個字（{lens}）')
    if lens != sorted(lens):
        problems.append(f'{s}：跟讀句要由短排到長（{lens}）')
    for x in rp['sentences']:
        remember('跟讀句', x, s)
    if len(iv['questions']) != 4:
        problems.append(f'{s}：Take an Interview 要 4 題')
    for q in iv['questions']:
        if '?' not in q:
            problems.append(f'{s}：面試題目要有問號「{q[:40]}」')
        remember('面試題目', q, s)
    remember('跟讀情境', rp['setting'], s)
    remember('面試主題', iv['intro'], s)
    for c in t['clips']:
        risky(c['t'], s)
    return t


def check_audio(test):
    import word_audio
    errs, secs = [], 0
    for i, c in enumerate(test['clips']):
        voice = toefl_mock.VOICES[c['v']]
        where = f'{test["id"]} 第 {i} 段（{c["v"]} {voice}）「{c["t"][:40]}」'
        try:
            size, got, sec, start = asyncio.run(synth_one(c['t'], voice))
        except Exception as e:
            errs.append(f'{where} 產生失敗：{e!r}')
            continue
        want, said = spoken_words(c['t']), spoken_words(' '.join(got))
        if size < 2000:
            errs.append(f'{where} 音檔太小（{size} bytes）')
        if said != want:
            k = next((j for j, (a, b) in enumerate(zip(want, said)) if a != b), min(len(want), len(said)))
            errs.append(f'{where} 唸出來的字和文字不同：第 {k + 1} 個字附近，文字「{" ".join(want[k:k + 5])}」、'
                        f'語音「{" ".join(said[k:k + 5])}」')
        ok, wps = rate_ok(len(want), start, sec)
        if not ok:
            errs.append(f'{where} 語速不正常（每秒 {wps:.1f} 字、{sec:.1f} 秒），可能被截斷或卡住')
        secs += sec
        try:
            word_audio.ensure_audio(c['t'], voice, tries=2)
        except Exception as e:
            errs.append(f'{where} 寫入網站音檔快取失敗：{e!r}')
    return errs, secs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('only', nargs='?', help='只檢查某一回，例如 S-3')
    ap.add_argument('--audio', action='store_true')
    args = ap.parse_args()
    # 先記下閱讀、聽力題庫的錄音句子，口說的句子不能和它們重複
    for sec in toefl_mock.SECTIONS:
        for rnd in toefl_mock.rounds(sec):
            t = toefl_mock.load(sec, rnd)
            for c in t.get('clips') or []:
                if len(c['t'].split()) >= 6:
                    remember('跟讀句', c['t'], t['id'])
    tests = [check_writing(r) for r in toefl_ws.rounds('W')] + [check_speaking(r) for r in toefl_ws.rounds('S')]
    for f in sorted(os.listdir(toefl_ws.BANK_DIR)):
        if f.endswith('.json') and not re.fullmatch(r'[WS]-\d+\.json', f):
            problems.append(f'{f}：檔名要是 W-回數.json 或 S-回數.json')
    if args.only:
        tests = [t for t in tests if t['id'] == args.only]
    print(f'托福寫作 {len(toefl_ws.rounds("W"))} 回、口說 {len(toefl_ws.rounds("S"))} 回')
    if args.audio:
        n = 0
        for t in tests:
            if t['section'] != 'S':
                continue
            errs, secs = check_audio(t)
            n += len(t['clips'])
            print(f'  {t["id"]}：{len(t["clips"])} 段錄音、共 {secs / 60:.1f} 分鐘，{"沒問題" if not errs else f"{len(errs)} 個問題"}')
            problems.extend(errs)
        print(f'錄音：{n} 段')
    if problems:
        print(f'\n有 {len(problems)} 個問題：')
        for p in problems:
            print(' -', p)
        sys.exit(1)
    print('全部通過')


if __name__ == '__main__':
    main()
