"""檢查托福模擬考題庫（toefl_mock/R-1.txt、L-1.txt…）：改完題目必跑，必過才能上線。

    python tools/check_toefl_mock.py            # 只檢查題庫內容（不用網路）
    python tools/check_toefl_mock.py --audio    # 再把每一句錄音實際用 edge-tts 產生一次，比對語音唸出來的字（要網路，櫃台電腦跑）
    python tools/check_toefl_mock.py L-3 --audio   # 只檢查某一回
    python tools/check_toefl_mock.py --show-blanks  # 列出 Complete the Words 每一格（人工確認答案唯一）

內容檢查：
- 題組種類、組數、每組題數比照 2026 新制（閱讀 50 題、聽力 47 題，見 toefl_mock.KINDS）
- 選擇題四個選項不重複、剛好一個正解、有中文解析且開頭「正解 (X)」和標的正解一致；正解位置不能太集中
- Complete the Words：每篇 10 格、每格都有解析且「單字｜」和挖掉的字一致，段落長度約 70～120 字
- 字數：生活短文 15～150 字、學術短文 170～260 字、廣播 40～95 字、講課 100～260 字
- 聽力：每題都有 " 根據且逐字出現在同一組錄音裡；錄音不能有阿拉伯數字、縮寫、符號（語音可能唸錯）；
  選出回應一組只有一句；對話至少兩個不同的人；廣播與講課只有一個人
- 各回之間不能重複（也不能和官網托福迷你模考 public_site/mock/toefl.json 重複）：文章句子、錄音句子、題幹、整組選項、標題

--audio：每一句實際送 edge-tts 產生（和網站用的同一個聲音），確認聲音存在、音檔不是空的、
語速正常（扣掉開頭空白；不到 4 個字的短句只看有沒有卡住），而且語音回報的逐字邊界和文字一字不差、順序相同（每個字都唸到、沒有漏念或多念）；
順便放進網站快取，學生第一次播放就不用等。
"""
import argparse
import asyncio
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'tools'))
import toefl_mock  # noqa: E402
from check_school_mock import RISKY, rate_ok, synth_one, words as spoken_words  # noqa: E402

WORDS_RANGE = {'daily': (15, 150), 'academic': (170, 260), 'announcement': (40, 95), 'talk': (100, 260),
               'words': (60, 120)}


def wc(text):
    return len(re.findall(r"[A-Za-z]+(?:['’-][A-Za-z]+)*", toefl_mock.plain(text)))


def norm(text):
    return re.sub(r'[^a-z0-9 ]', '', re.sub(r'\s+', ' ', toefl_mock.plain(text).lower().replace('’', "'"))).strip()


def sentences(text):
    return [s for s in re.split(r'(?<=[.!?])\s+', toefl_mock.plain(text)) if len(s.split()) >= 4]


seen = {}
problems = []


def remember(kind, text, where):
    key = (kind, norm(text))
    if not key[1]:
        return
    first = seen.get(key)
    if first and first.split('：')[0] != where.split('：')[0]:
        problems.append(f'{where}：和 {first} 重複（{kind}：{toefl_mock.plain(text)[:50]}）')
    else:
        seen.setdefault(key, where)


def check_test(sec, rnd, show_blanks=False):
    name = toefl_mock.tid(sec, rnd)
    try:
        test = toefl_mock.load(sec, rnd)
    except ValueError as e:
        problems.append(f'{name}：格式錯誤：{e}')
        return None
    if test['section'] != sec or test['round'] != rnd:
        problems.append(f'{name}：第一行 @test 寫的是 {test["section"]}｜{test["round"]}，和檔名不一致')
    info = toefl_mock.SECTIONS[sec]
    if test['total'] != info['count']:
        problems.append(f'{name}：共 {test["total"]} 題，正式是 {info["count"]} 題')
    count = Counter(g['kind'] for g in test['groups'])
    for kind, (ksec, zh, en, per, sets) in toefl_mock.KINDS.items():
        if ksec != sec:
            continue
        if count[kind] != sets:
            problems.append(f'{name}：{en} 有 {count[kind]} 組，應該 {sets} 組')
    daily = sum(len(g['items']) for g in test['groups'] if g['kind'] == 'daily')
    if sec == 'R' and daily != 15:
        problems.append(f'{name}：Read in Daily Life 共 {daily} 題，應該 15 題')
    letters = Counter()
    for gi, g in enumerate(test['groups'], 1):
        ksec, zh, en, per, sets = toefl_mock.KINDS[g['kind']]
        w = f'{name}：第 {gi} 組 {en}'
        if ksec != sec:
            problems.append(f'{w} 不屬於{info["name"]}')
        n = len(g['items'])
        if per and n != per:
            problems.append(f'{w} 有 {n} 題，應該 {per} 題')
        if g['kind'] == 'daily' and n not in (2, 3):
            problems.append(f'{w} 有 {n} 題，生活短文每篇 2～3 題')
        body = ' '.join(line for d in g['docs'] for line in d['lines'])
        audio = ' '.join(toefl_mock.plain(c['t']) for c in g['cues'])
        lo_hi = WORDS_RANGE.get(g['kind'])
        if lo_hi:
            size = wc(audio if g['cues'] else body)
            if not lo_hi[0] <= size <= lo_hi[1]:
                problems.append(f'{w} 長度 {size} 字，應該 {lo_hi[0]}～{lo_hi[1]} 字')
        if g['kind'] in ('academic', 'talk', 'conversation', 'announcement') and not g['title']:
            problems.append(f'{w} 沒有標題／情境說明（# 種類｜標題）')
        if g['title'] and g['kind'] == 'academic':
            remember('標題', g['title'], w)
        # 錄音
        if sec == 'L':
            if not g['cues']:
                problems.append(f'{w} 沒有錄音')
            speakers = {c['v'] for c in g['cues']}
            if g['kind'] == 'response' and len(g['cues']) != 1:
                problems.append(f'{w} 選出回應只能有一句錄音')
            if g['kind'] == 'conversation' and len(speakers) < 2:
                problems.append(f'{w} 對話至少要兩個不同的人')
            if g['kind'] in ('announcement', 'talk') and len(speakers) != 1:
                problems.append(f'{w} 廣播、講課只能有一個人說話')
            for c in g['cues']:
                for rx, why in RISKY:
                    hit = rx.search(c['t'])
                    if hit:
                        problems.append(f'{w} 錄音有{why}：{hit.group(0)}（「{c["t"][:40]}」）')
                if re.search(r'<[^>]+>', c['t']):
                    problems.append(f'{w} 錄音裡不能有 HTML')
                for s in sentences(c['t']) or [c['t']]:
                    remember('錄音句子', s, w)
        elif g['cues']:
            problems.append(f'{w} 閱讀題組不能有錄音')
        for line in (d for doc in g['docs'] for d in doc['lines']):
            for s in sentences(line):
                remember('文章句子', s, w)
        # 題目
        if g['kind'] == 'words':
            if len(g['notes']) != 10:
                problems.append(f'{w} 有 {len(g["notes"])} 行解析（=），應該剛好 10 行，對應 10 格')
            for it in g['items']:
                head = it['note_word']
                if not it['explain']:
                    problems.append(f'{w} 第 {it["n"]} 題：沒有解析（格式：= 單字｜解析）')
                if head != it['word']:
                    problems.append(f'{w} 第 {it["n"]} 題：挖掉的字是 {it["word"]}，解析寫的是「{head}」（順序對不上）')
                if show_blanks:
                    print(f'  {name} 第 {it["n"]:>2} 題 {it["shown"]}{"_" * len(it["missing"])}  → {it["word"]}')
            continue
        for it in g['items']:
            q = f'{name} 第 {it["n"]} 題'
            if len(it['options']) != 4:
                problems.append(f'{q}：選項有 {len(it["options"])} 個，應該 4 個')
            if len(set(norm(o) for o in it['options'])) != len(it['options']):
                problems.append(f'{q}：選項重複')
            if not it['answer']:
                problems.append(f'{q}：沒有標正解（*）')
            else:
                letters[toefl_mock.LETTERS[it['answer'] - 1]] += 1
            if not it['explain']:
                problems.append(f'{q}：沒有中文解析')
            else:
                m = re.match(r'正解 \(([A-D])\)', it['explain'][0])
                if not m:
                    problems.append(f'{q}：解析要用「正解 (X)。」開頭')
                elif it['answer'] and m.group(1) != toefl_mock.LETTERS[it['answer'] - 1]:
                    problems.append(f'{q}：解析寫正解 ({m.group(1)})，但標的正解是 ({toefl_mock.LETTERS[it["answer"] - 1]})')
                first = re.search(r'(?<![A-Za-z])([A-D])「', ' '.join(it['explain']))
                if g['kind'] == 'response' and first and it['answer'] and \
                        first.group(1) != toefl_mock.LETTERS[it['answer'] - 1]:
                    problems.append(f'{q}：解析先翻譯的是 ({first.group(1)})，但正解是 ({toefl_mock.LETTERS[it["answer"] - 1]})')
            if sec == 'L':
                if not it['quote']:
                    problems.append(f'{q}：聽力題要有 " 根據（錄音裡的原句）')
                elif norm(it['quote']) not in norm(audio):
                    problems.append(f'{q}：根據「{it["quote"]}」在錄音裡找不到')
            elif it['quote'] and norm(it['quote']) not in norm(body):
                problems.append(f'{q}：根據「{it["quote"]}」在文章裡找不到')
            if len(it['stem'].split()) >= 9:      # 「What is the talk mainly about?」這類通用題幹本來就會重複
                remember('題幹', it['stem'], q)
            remember('整組選項', ' / '.join(sorted(norm(o) for o in it['options'])), q)
    total = sum(letters.values())
    if total:
        most, c = letters.most_common(1)[0]
        if c > total * 0.35:
            problems.append(f'{name}：正解太集中在 ({most})（{c}/{total} 題）')
        missing = [L for L in toefl_mock.LETTERS if not letters[L]]
        if missing:
            problems.append(f'{name}：沒有任何一題的正解是 {"、".join(missing)}')
    return test


def check_mini_mock():
    """官網托福迷你模考的句子、題目先記起來，模擬考不能和它重複。"""
    path = os.path.join(HERE, 'public_site', 'mock', 'toefl.json')
    if not os.path.exists(path):
        return
    data = json.load(open(path, encoding='utf-8'))
    for part in data['parts']:
        for gi, g in enumerate(part['groups'], 1):
            w = f'官網迷你模考：{part["key"]} 第 {gi} 組'
            for line in g.get('audio', []):
                text = re.sub(r'^(男|女)：\s*', '', line)
                for s in sentences(text) or [text]:
                    remember('錄音句子', s, w)
            for s in sentences(g.get('passage') or ''):
                remember('文章句子', s, w)
            for q in g['questions']:
                if q.get('q') and len(q['q'].split()) >= 9:
                    remember('題幹', q['q'], w)
                remember('整組選項', ' / '.join(sorted(norm(o) for o in q.get('options') or [])), w)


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
    ap.add_argument('only', nargs='?', help='只檢查某一回，例如 L-3')
    ap.add_argument('--audio', action='store_true')
    ap.add_argument('--show-blanks', action='store_true')
    args = ap.parse_args()
    check_mini_mock()
    tests = []
    for sec in toefl_mock.SECTIONS:
        for rnd in toefl_mock.rounds(sec):
            t = check_test(sec, rnd, args.show_blanks)
            if t:
                tests.append(t)
    for f in sorted(os.listdir(toefl_mock.BANK_DIR)):
        if f.endswith('.txt') and not re.fullmatch(r'[RL]-\d+\.txt', f):
            problems.append(f'{f}：檔名要是 R-回數.txt 或 L-回數.txt')
    if args.only:
        tests = [t for t in tests if t['id'] == args.only]
    print(f'托福模擬考：{len(tests)} 份，{sum(t["total"] for t in tests)} 題')
    if args.audio:
        n = 0
        for t in tests:
            if not t['clips']:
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
