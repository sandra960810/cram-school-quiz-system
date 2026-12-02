"""一次檢查（並修好）所有模擬考的聽力錄音：托福、多益、雅思、日檢、韓檢、官網迷你模考。

    python tools/check_mock_audio.py                 全部檢查，只回報
    python tools/check_mock_audio.py --fix           檢查，壞掉的錄音換成重新產生的好錄音，受影響的整回音檔重做
    python tools/check_mock_audio.py toefl jlpt      只檢查某幾科（toefl toeic ielts jlpt topik mini）
    python tools/check_mock_audio.py --root 路徑      檢查別的資料夾（例如櫃台電腦正在跑的網站）

每一句都實際送 edge-tts 重新產生（和網站、產生音檔腳本用同一個聲音、語速、音高），比對：

1. 唸出來的字：語音回報的逐字邊界要和題目文字一字不差（英文比單字、日文韓文比去掉標點的字），沒有漏念、多念
2. 截斷：音檔長度要涵蓋最後一個字唸完的時間；網站快取或產生腳本快取裡的舊音檔若比完整的短，就是被截斷
3. 卡住：字和字之間停超過 1.5 秒、或開頭空白超過 1.2 秒，算卡住
4. 語速：扣掉頭尾空白後算每秒幾個字。英文 7 個字以上要在每秒 1.3～6.5 字；日文 14 字以上每秒 2.5～13 個字、韓文 12 字以上 2～9 個字
   （口語短問句本來就唸得快、到每秒 6 字；分好幾句的話句間停頓會讓速度看起來慢，N5、TOPIK I 刻意放慢）。
   短句（例如「Cheaper? Really?」「How long will you be gone?」）問句語調和句尾拉長占比大，算出來一定偏慢，所以不判語速，
   只看有沒有截斷、卡住；有阿拉伯數字的句子（電話號碼逐位唸）也不判語速
   （2026-12 全科 12,753 句實測：58 個短句和 1 個電話號碼被舊門檻誤判，都是正常聲音）

結果寫在畫面上，也寫進 mock_audio_check_log.txt（--root 那個資料夾）。有問題的句子會列出科目、第幾回、第幾段與文字。
"""
import argparse
import asyncio
import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
import time

ap = argparse.ArgumentParser()
ap.add_argument('only', nargs='*', help='只檢查這幾科：toefl toeic ielts jlpt topik mini')
ap.add_argument('--fix', action='store_true', help='壞掉的錄音換成新的，並重做受影響的整回音檔')
ap.add_argument('--root', default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ap.add_argument('--jobs', type=int, default=6, help='同時產生幾句（預設 6）')
ap.add_argument('--limit', type=int, default=0, help='每一科最多檢查幾句（試跑用）')
ARGS = ap.parse_args()
ROOT = os.path.abspath(ARGS.root)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))
os.chdir(ROOT)

import edge_tts  # noqa: E402

PROXY = os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy') or None
BYTES_PER_SEC = 6000          # edge-tts 預設輸出 24kHz 48kbps 單聲道 mp3
LOG = os.path.join(ROOT, 'mock_audio_check_log.txt')
_log = open(LOG, 'w', encoding='utf-8')


def say(*a):
    msg = ' '.join(str(x) for x in a)
    print(msg, flush=True)
    _log.write(msg + '\n')
    _log.flush()


# ---------------------------------------------------------------------------
# 收集每一科的錄音句子：(科目, 哪一回, 第幾段, 文字, 語音, 語速, 音高, 快取檔, 整回音檔代號)
# ---------------------------------------------------------------------------

def tag_path(voice, rate, pitch, text, with_pitch=True):
    """tools/.tts_cache 的檔名（和 make_*_audio.py 一樣的算法）"""
    key = f'{voice}|{rate}|{pitch}|{text}' if with_pitch else f'{voice}|{rate}|{text}'
    return os.path.join(ROOT, 'tools', '.tts_cache', hashlib.sha1(key.encode('utf-8')).hexdigest()[:20] + '.mp3')


def clips_toefl():
    import toefl_mock
    import word_audio
    for rnd in toefl_mock.rounds('L'):
        t = toefl_mock.load('L', rnd)
        for i, c in enumerate(t['clips']):
            v = toefl_mock.VOICES[c['v']]
            yield ('托福', t['id'], i, c['t'], v, '+0%', '+0Hz', word_audio.cache_path(c['t'], v), None)


def clips_toeic():
    import toeic_mock
    import word_audio
    for part in (1, 2, 3, 4):
        for rnd in toeic_mock.rounds(part):
            t = toeic_mock.load(part, rnd)
            for i, c in enumerate(t['timeline']):
                if 'pause' in c:
                    continue
                v = toeic_mock.VOICES[c['v']]
                yield ('多益', t['id'], i, c['t'], v, '+0%', '+0Hz', word_audio.cache_path(c['t'], v), None)


def clips_ielts():
    import bank_store
    m = importlib.import_module('make_listening_audio')
    for t in bank_store.all_tests('listening'):
        if t['trash']:
            continue
        for name in bank_store.names('listening', t['key']):
            if not name.startswith('part'):
                continue
            part = bank_store.read('listening', t['key'], name)
            for i, c in enumerate(part['cues']):
                if c['v'] == 'pause' or c['v'] not in m.VOICES:
                    continue
                v, rate = m.VOICES[c['v']]
                yield ('雅思', f'{t["key"]} Part {part["no"]}', i, c['t'], v, rate, '+0Hz',
                       tag_path(v, rate, None, c['t'], with_pitch=False), ('ielts', t['key'], part['no']))


def clips_jlpt():
    import jlpt_mock
    m = importlib.import_module('make_jlpt_audio')
    for level in jlpt_mock.LEVELS:
        for rnd in jlpt_mock.rounds(level):
            name = jlpt_mock.tid(level, rnd)
            test = jlpt_mock.load(level, rnd)
            for i, c in enumerate(jlpt_mock.listening_cues(test)):
                if c['v'] == 'pause':
                    continue
                v, rate, pitch = m.VOICES[c['v']]
                rate = m.shift(rate, m.LEVEL_RATE[level])
                yield ('日檢', name, i, c['t'], v, rate, pitch, tag_path(v, rate, pitch, c['t']), ('jlpt', name))


def clips_topik():
    import topik_mock
    m = importlib.import_module('make_topik_audio')
    for no in topik_mock.TESTS:
        for rnd in topik_mock.rounds(no):
            test = topik_mock.load(no, rnd)
            if not test:
                continue
            name = topik_mock.tid(no, rnd)
            for i, c in enumerate(topik_mock.listening_cues(test)):
                if c['v'] == 'pause':
                    continue
                v, rate, pitch = m.VOICES[c['v']]
                rate = m.shift(rate, m.LEVEL_RATE[no])
                yield ('韓檢', name, i, c['t'], v, rate, pitch, tag_path(v, rate, pitch, c['t']), ('topik', name))


def clips_mini():
    import school_mock
    import word_audio
    d = os.path.join(ROOT, 'public_site', 'mock')
    for f in sorted(os.listdir(d)):
        if not f.endswith('.json'):
            continue
        data = json.load(open(os.path.join(d, f), encoding='utf-8'))
        n = 0
        for part in data['parts']:
            for gi, g in enumerate(part['groups']):
                for line in g.get('audio', []):
                    text, v = school_mock.speaker(data, line)
                    yield ('迷你模考', f[:-5], n, text, v, '+0%', '+0Hz', word_audio.cache_path(text, v), None)
                    n += 1


SUBJECTS = {'toefl': clips_toefl, 'toeic': clips_toeic, 'ielts': clips_ielts, 'jlpt': clips_jlpt,
            'topik': clips_topik, 'mini': clips_mini}


# ---------------------------------------------------------------------------
# 產生並比對
# ---------------------------------------------------------------------------

def en_words(text):
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", text.lower().replace('’', "'"))


def cjk_chars(text):
    """日文、韓文：去掉標點與空白，只比字"""
    return re.sub(r'[\s\W_]+', '', text)


async def synth(text, voice, rate, pitch):
    com = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, boundary='WordBoundary', proxy=PROXY)
    audio, marks = bytearray(), []
    async for ch in com.stream():
        if ch['type'] == 'audio':
            audio += ch['data']
        elif ch['type'] == 'WordBoundary':
            marks.append((ch['offset'] / 1e7, (ch['offset'] + ch['duration']) / 1e7, ch['text']))
    return bytes(audio), marks


def report_glitch(want, got):
    """日韓文：語音回報的字只比文字多出零星一個字（其他完全一樣）＝逐字位置回報錯開，不是唸錯"""
    import difflib
    ops = [o for o in difflib.SequenceMatcher(None, want, got, autojunk=False).get_opcodes() if o[0] != 'equal']
    # 韓語廣播在句首、數字附近常多報一個「오」（可能不只一處），其他字完全一樣
    # （有時連同前一個字一起重報，例如「공연」報成「공오공연」，所以容許插入兩個字、其中有「오」）
    return bool(ops) and all(o[0] == 'insert' and o[4] - o[3] <= 2 and '오' in got[o[3]:o[4]] for o in ops)


def judge(text, voice, audio, marks):
    """回傳問題清單（空的＝沒問題）與統計"""
    errs = []
    lang = voice[:2]
    sec = len(audio) / BYTES_PER_SEC
    if len(audio) < 1500:
        return [f'音檔太小（{len(audio)} bytes）'], sec
    if not marks:
        return ['語音沒有回報任何字（可能沒唸）'], sec
    said = ' '.join(m[2] for m in marks)
    if lang == 'en':
        want, got = en_words(text), en_words(said)
        n = len(want)
    else:
        want, got = cjk_chars(text), cjk_chars(said)
        n = len(want)
    if want != got and lang != 'en' and report_glitch(want, got):
        got = want      # 韓語在數字、오전／오후附近逐字位置會多報一個字，聲音本身沒有多唸
    if want != got:
        k = next((j for j, (a, b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
        if lang == 'en':
            errs.append(f'唸出來的字和文字不同：第 {k + 1} 個字附近，文字「{" ".join(want[k:k + 5])}」、語音「{" ".join(got[k:k + 5])}」')
        else:
            errs.append(f'唸出來的字和文字不同：第 {k + 1} 個字附近，文字「{want[k:k + 8]}」、語音「{got[k:k + 8]}」')
    first, last = marks[0][0], marks[-1][1]
    if sec + 0.05 < last:
        errs.append(f'音檔被截斷：最後一個字到 {last:.1f} 秒才唸完，音檔只有 {sec:.1f} 秒')
    if first > 1.2:
        errs.append(f'開頭空白 {first:.1f} 秒（卡住）')
    gaps = [(marks[i + 1][0] - marks[i][1], marks[i][2]) for i in range(len(marks) - 1)]
    if gaps:
        g, w = max(gaps)
        if g > 1.5:
            errs.append(f'「{w}」後面停了 {g:.1f} 秒（卡住）')
    speak = max(last - first, 0.01)
    rate = n / speak
    lo, hi, min_n = {'en': (1.3, 6.5, 7), 'ja': (2.5, 13, 14), 'ko': (2.0, 9, 12)}.get(lang, (0, 99, 999))
    if n >= min_n and not re.search(r'\d', text) and not lo <= rate <= hi:
        errs.append(f'語速不正常（扣掉頭尾空白每秒 {rate:.1f} {"字" if lang == "en" else "個字"}）')
    return errs, sec


async def check_one(sem, c, stats, bad, rebuild):
    subj, rnd, idx, text, voice, rate, pitch, cache, round_file = c
    where = f'{subj} {rnd} 第 {idx} 段（{voice} {rate}）「{text[:50]}」'
    async with sem:
        audio = marks = None
        for attempt in range(4):
            try:
                audio, marks = await asyncio.wait_for(synth(text, voice, rate, pitch), timeout=60 + len(text) * 0.3)
                break
            except Exception as e:
                last = e
                await asyncio.sleep(2 * (attempt + 1))
        if audio is None:
            bad.append(f'{where} 產生失敗：{last!r}')
            return
        errs, sec = judge(text, voice, audio, marks)
        # 正常產生的新錄音：和網站／產生腳本快取裡的舊錄音比，舊的比較短就是被截斷
        stale = None
        if not errs and os.path.exists(cache):
            old = os.path.getsize(cache) / BYTES_PER_SEC
            if old + 0.15 < marks[-1][1]:
                stale = f'快取裡的舊錄音被截斷（{old:.1f} 秒，完整應該 {sec:.1f} 秒）'
        stats['n'] += 1
        stats['sec'] += sec
        if errs:
            bad.append(f'{where}：' + '；'.join(errs))
        if stale:
            bad.append(f'{where}：{stale}' + ('，已換成新的' if ARGS.fix else ''))
            if ARGS.fix:
                os.makedirs(os.path.dirname(cache), exist_ok=True)
                with open(cache + '.part', 'wb') as f:
                    f.write(audio)
                os.replace(cache + '.part', cache)
                if round_file:
                    rebuild.add(round_file)
        elif ARGS.fix and not errs and not os.path.exists(cache):
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            with open(cache + '.part', 'wb') as f:
                f.write(audio)
            os.replace(cache + '.part', cache)


async def main():
    keys = ARGS.only or list(SUBJECTS)
    start = time.time()
    total_bad = 0
    rebuild = set()
    say(f'模擬考錄音檢查（{time.strftime("%Y-%m-%d %H:%M")}）資料夾：{ROOT}')
    for key in keys:
        clips = list(SUBJECTS[key]())
        if ARGS.limit:
            clips = clips[:ARGS.limit]
        # 同一句同一個聲音只要檢查一次
        uniq = {}
        for c in clips:
            uniq.setdefault((c[3], c[4], c[5], c[6]), c)
        stats, bad = {'n': 0, 'sec': 0}, []
        sem = asyncio.Semaphore(ARGS.jobs)
        say(f'\n【{clips[0][0] if clips else key}】{len(clips)} 段錄音（不重複 {len(uniq)} 句），檢查中…')
        tasks = [check_one(sem, c, stats, bad, rebuild) for c in uniq.values()]
        for i in range(0, len(tasks), 200):
            await asyncio.gather(*tasks[i:i + 200])
            print(f'   … {min(i + 200, len(tasks))}/{len(tasks)}', flush=True)
        say(f'   產生並比對 {stats["n"]} 句、共 {stats["sec"] / 60:.1f} 分鐘，'
            + ('全部正常' if not bad else f'{len(bad)} 個問題：'))
        for b in sorted(bad):
            say('   - ' + b)
        total_bad += len(bad)
    if ARGS.fix and rebuild:
        say('\n重做受影響的整回音檔：' + '、'.join(sorted('/'.join(map(str, r[1:])) for r in rebuild)))
        py = sys.executable
        for kind, *rest in sorted(rebuild):
            script = {'ielts': 'make_listening_audio.py', 'jlpt': 'make_jlpt_audio.py', 'topik': 'make_topik_audio.py'}[kind]
            subprocess.run([py, os.path.join(ROOT, 'tools', script), *map(str, rest), '--force'], cwd=ROOT)
    say(f'\n總共 {total_bad} 個問題，花了 {int(time.time() - start) // 60} 分鐘')
    _log.close()
    sys.exit(1 if total_bad else 0)


if __name__ == '__main__':
    asyncio.run(main())
