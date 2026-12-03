"""檢查官網迷你模考題庫（public_site/mock/*.json）。改題目或新增考試後必跑。

    python tools/check_school_mock.py            # 只檢查題庫內容（不用網路）
    python tools/check_school_mock.py --audio    # 再把每一句錄音實際用 edge-tts 產生一次，比對語音唸出來的字（要網路）
    python tools/check_school_mock.py toefl --audio   # 只檢查某一份

內容檢查（每一份都做）：
- 每題有題目或選項、答案是有效的選項字母、有解析；同一題選項不重複
- 錄音每句 400 字以內；「男：」「女：」開頭的句子在 json 的 voices 有對應聲音
- 有 quote 的題目：quote 必須逐字出現在同一組錄音裡（確認答案真的聽得到）
- strict_audio（托福）：錄音不能有阿拉伯數字、縮寫、括號、斜線這類語音可能唸錯的寫法，一律寫成英文字；聽力每題都要有 quote

--audio：每一句實際送 edge-tts 產生（和網站用的同一個聲音），確認
- 聲音存在、音檔不是空的、長度合理（每秒唸的字數在正常範圍，沒有被截斷或卡住）
- 語音回報的逐字邊界（WordBoundary）和錄音文字的單字一字不差、順序相同（確認每個字都唸到、沒有漏念或多念）
"""
import argparse
import asyncio
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
MOCK_DIR = os.path.join(HERE, 'public_site', 'mock')
SPEAKER = re.compile(r'^(男|女)：\s*')
# 語音可能唸錯或唸法不一定的寫法（strict_audio 才檢查）
RISKY = [(re.compile(r'\d'), '阿拉伯數字（請寫成英文字，例如 six、fifteen）'),
         (re.compile(r'[()\[\]/&%$#@+=]'), '括號或符號'),
         (re.compile(r'\b(?:Dr|Mr|Mrs|Ms|St|Rm|etc|e\.g|i\.e|a\.m|p\.m)\.|\bNo\.(?=\s*\d)', re.I), '縮寫（請寫完整）'),
         (re.compile(r'\b(?!ID\b)[A-Z]{2,}\b'), '全大寫縮寫（語音可能逐字母唸；本來就逐字母唸的 ID 可以用）')]


def words(text):
    """把句子拆成小寫單字（縮寫 don't 算一個字），比對語音的逐字邊界用"""
    return re.findall(r"[a-z]+(?:'[a-z]+)?", text.lower().replace('’', "'"))


def check_content(key, data):
    errs, warns = [], []
    voices = data.get('voices') or {}
    strict = data.get('strict_audio')
    n = 0
    for part in data['parts']:
        for gi, g in enumerate(part['groups']):
            audio = g.get('audio', [])
            spoken = []
            for line in audio:
                m = SPEAKER.match(line)
                text = line[m.end():] if m else line
                spoken.append(text)
                where = f'{part["key"]} 第 {gi + 1} 組「{text[:30]}…」'
                if len(text) > 400:
                    errs.append(f'{where} 超過 400 字，請拆成兩句')
                if m and m.group(1) not in voices:
                    errs.append(f'{where} 用了「{m.group(1)}：」但 voices 沒有這個聲音')
                if strict:
                    for rx, why in RISKY:
                        hit = rx.search(text)
                        if hit:
                            errs.append(f'{where} 有{why}：{hit.group(0)}')
            joined = ' '.join(spoken)
            if g.get('image'):   # 圖片題：圖檔要在 static/ 裡，並寫出圖上的文字
                if not os.path.exists(os.path.join(HERE, 'static', g['image'])):
                    errs.append(f'{part["key"]} 第 {gi + 1} 組的圖片 {g["image"]} 不存在')
                if not (g.get('image_text') or '').strip():
                    errs.append(f'{part["key"]} 第 {gi + 1} 組有圖片但沒寫 image_text（圖上的文字）')
            for q in g['questions']:
                n += 1
                tag = f'第 {n} 題'
                opts = q.get('options') or []
                if len(opts) < 2:
                    errs.append(f'{tag} 選項少於 2 個')
                if len(set(opts)) != len(opts):
                    errs.append(f'{tag} 選項重複')
                if q.get('answer') not in [chr(65 + i) for i in range(len(opts))]:
                    errs.append(f'{tag} 答案 {q.get("answer")!r} 不是有效的選項')
                if not (q.get('explain') or '').strip():
                    errs.append(f'{tag} 沒有解析')
                if q.get('quote'):
                    if not audio:
                        errs.append(f'{tag} 有 quote 但這組沒有錄音')
                    elif q['quote'] not in joined:
                        errs.append(f'{tag} 的 quote「{q["quote"]}」在錄音裡找不到')
                elif audio and strict:
                    errs.append(f'{tag} 是聽力題但沒有 quote（strict_audio 要求每題都標出錄音裡的根據）')
                if g.get('passage') and q.get('quote') and q['quote'] not in g['passage']:
                    errs.append(f'{tag} 的 quote 在文章裡找不到')
    letters = [q['answer'] for p in data['parts'] for g in p['groups'] for q in g['questions']
               if len(q.get('options') or []) == 4]
    if letters:
        most = max(letters.count(c) for c in 'ABCD')
        if most > len(letters) * 0.4:
            warns.append(f'四選一的正解分布不平均（同一個字母 {most}/{len(letters)} 題）')
    return n, errs, warns


async def synth_one(text, voice):
    import edge_tts
    proxy = os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy') or None
    com = edge_tts.Communicate(text, voice, boundary='WordBoundary', proxy=proxy)
    audio, got, end, start = 0, [], 0, None
    async for ch in com.stream():
        if ch['type'] == 'audio':
            audio += len(ch['data'])
        elif ch['type'] == 'WordBoundary':
            got.append(ch['text'])
            if start is None:
                start = ch['offset'] / 10_000_000
            end = (ch['offset'] + ch['duration']) / 10_000_000
    return audio, got, end, start or 0


def rate_ok(n_words, start, end):
    """語速正常嗎：扣掉開頭空白後算每秒幾個字。很短的句子（例如「Cheaper? Really?」）
    頭尾空白和問句語調占比大，以前直接用「字數 ÷ 總長」會誤判太慢，所以不到 7 個字只看有沒有卡住（開頭空白超過 1.2 秒）。
    回傳 (是否正常, 每秒字數)。"""
    wps = n_words / max(end - start, 0.01)
    if start > 1.2:
        return False, wps
    return (n_words < 7 or 1.6 <= wps <= 4.6), wps


def check_audio(key, data):
    import word_audio
    import school_mock
    errs, total_sec = [], 0
    for part in data['parts']:
        for gi, g in enumerate(part['groups']):
            for si, line in enumerate(g.get('audio', [])):
                text, voice = school_mock.speaker(data, line)
                where = f'{part["key"]} 第 {gi + 1} 組第 {si + 1} 句（{voice}）「{text[:40]}」'
                try:
                    size, got, sec, start = asyncio.run(synth_one(text, voice))
                except Exception as e:
                    errs.append(f'{where} 產生失敗：{e!r}')
                    continue
                want = words(text)
                said = words(' '.join(got))
                if size < 2000:
                    errs.append(f'{where} 音檔太小（{size} bytes）')
                if said != want:
                    i = next((k for k, (a, b) in enumerate(zip(want, said)) if a != b), min(len(want), len(said)))
                    errs.append(f'{where} 唸出來的字和文字不同：第 {i + 1} 個字附近，文字「{" ".join(want[i:i + 5])}」、語音「{" ".join(said[i:i + 5])}」')
                ok, wps = rate_ok(len(want), start, sec)
                if not ok:
                    errs.append(f'{where} 語速不正常（每秒 {wps:.1f} 字、{sec:.1f} 秒），可能被截斷或卡住')
                total_sec += sec
                # 順便放進網站的快取，學生第一次播放就不用等
                try:
                    word_audio.ensure_audio(text, voice, tries=2)
                except Exception as e:
                    errs.append(f'{where} 寫入網站音檔快取失敗：{e!r}')
    return errs, total_sec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('keys', nargs='*', help='只檢查這幾份（例如 toefl）；不寫就全部')
    ap.add_argument('--audio', action='store_true', help='實際產生每一句錄音並比對唸出來的字（要網路）')
    a = ap.parse_args()
    keys = a.keys or sorted(f[:-5] for f in os.listdir(MOCK_DIR) if f.endswith('.json'))
    bad = 0
    for key in keys:
        with open(os.path.join(MOCK_DIR, f'{key}.json'), encoding='utf-8') as f:
            data = json.load(f)
        n, errs, warns = check_content(key, data)
        line = f'{key}: {n} 題'
        if a.audio and any(g.get('audio') for p in data['parts'] for g in p['groups']):
            aerrs, sec = check_audio(key, data)
            errs += aerrs
            lines = sum(len(g.get('audio', [])) for p in data['parts'] for g in p['groups'])
            line += f'，錄音 {lines} 句全部產生並比對（共約 {sec / 60:.1f} 分鐘）' if not aerrs else ''
        print(('✗ ' if errs else '✓ ') + line)
        for e in errs:
            print('   錯誤：' + e)
        for w in warns:
            print('   提醒：' + w)
        bad += len(errs)
    if bad:
        print(f'\n共 {bad} 個錯誤')
        sys.exit(1)
    print('\n全部通過')


if __name__ == '__main__':
    main()
