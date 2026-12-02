"""英文單字與例句的發音音檔（/tts 的 EN：美式 Ava）：實際產生、比對唸出來的字，並放進網站快取。

2026-12 使用者反映單字「太英國腔」，英文單字與例句改成美式自然語音（word_audio.VOCAB_VOICE）。
換了聲音之後快取檔名不同（檔名包含聲音），舊的英國腔音檔不會再被用到；這支程式把新的先產生好，
學生第一次按發音就不用等，順便檢查語音唸的字和單字庫的文字一字不差。

    python tools/check_word_audio.py                 抽查 300 個單字＋200 句例句（約 3 分鐘）
    python tools/check_word_audio.py --all           雅思、多益、托福、零基礎、一般英文的全部單字與例句（好幾個小時，可以中斷，下次會跳過做好的）
    python tools/check_word_audio.py --words-only    只做單字（不做例句）
    python tools/check_word_audio.py --root 路徑      指定網站資料夾（預設是這支程式上一層）

只讀資料庫（instance/quiz.db），不改學生資料、不重啟網站。結果寫在 word_audio_check_log.txt。
雲端開發環境連不到微軟語音服務，要在櫃台電腦跑。
"""
import argparse
import asyncio
import os
import random
import re
import sqlite3
import sys

ap = argparse.ArgumentParser()
ap.add_argument('--all', action='store_true', help='全部單字與例句')
ap.add_argument('--words-only', action='store_true')
ap.add_argument('--words', type=int, default=300, help='抽查幾個單字（預設 300）')
ap.add_argument('--sentences', type=int, default=200, help='抽查幾句例句（預設 200）')
ap.add_argument('--jobs', type=int, default=6)
ap.add_argument('--root', default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ARGS = ap.parse_args()
ROOT = os.path.abspath(ARGS.root)
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import edge_tts  # noqa: E402

ENGLISH_COURSES = ('IELTS', 'TOEIC', 'TOEFL', 'BASIC', 'GENERAL')
PROXY = os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy') or None
LOG = open(os.path.join(ROOT, 'word_audio_check_log.txt'), 'w', encoding='utf-8')


def say(*a):
    msg = ' '.join(str(x) for x in a)
    print(msg, flush=True)
    LOG.write(msg + '\n')
    LOG.flush()


def load_word_audio():
    """只拿 word_audio.py 的聲音設定與快取檔名，不需要裝 Flask 也能跑"""
    import importlib.util
    import types
    if 'flask' not in sys.modules:
        try:
            import flask  # noqa: F401
        except ImportError:
            fake = types.ModuleType('flask')
            fake.Blueprint = lambda *a, **k: types.SimpleNamespace(route=lambda *a, **k: (lambda f: f))
            fake.abort = fake.request = fake.send_file = None
            sys.modules['flask'] = fake
    spec = importlib.util.spec_from_file_location('word_audio', os.path.join(ROOT, 'word_audio.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def en_words(text):
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", text.lower().replace('’', "'"))


def clean(text):
    # 和 /tts 一樣：空白合併成一個（網址帶的文字也是這樣處理）
    return ' '.join((text or '').split())


def texts():
    db = os.path.join(ROOT, 'instance', 'quiz.db')
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    q = 'SELECT word, sentence FROM vocabulary WHERE category IN (%s)' % ','.join('?' * len(ENGLISH_COURSES))
    words, sents = set(), set()
    for w, s in con.execute(q, ENGLISH_COURSES):
        w, s = clean(w), clean(s)
        if w and len(w) <= 400:
            words.add(w)
        if s and len(s) <= 400:
            sents.add(s)
    con.close()
    words, sents = sorted(words), sorted(sents)
    if not ARGS.all:
        rnd = random.Random(20261202)
        words = rnd.sample(words, min(ARGS.words, len(words)))
        sents = rnd.sample(sents, min(ARGS.sentences, len(sents)))
    return words, ([] if ARGS.words_only else sents)


async def synth(text, voice):
    com = edge_tts.Communicate(text, voice, boundary='WordBoundary', proxy=PROXY)
    audio, said = bytearray(), []
    async for ch in com.stream():
        if ch['type'] == 'audio':
            audio += ch['data']
        elif ch['type'] == 'WordBoundary':
            said.append(ch['text'])
    return bytes(audio), ' '.join(said)


async def main():
    wa = load_word_audio()
    voice = wa.VOCAB_VOICE
    os.makedirs(wa.CACHE_DIR, exist_ok=True)
    words, sents = texts()
    items = [('單字', t) for t in words] + [('例句', t) for t in sents]
    say(f'聲音 {voice}；要檢查 {len(words)} 個單字、{len(sents)} 句例句')
    sem = asyncio.Semaphore(ARGS.jobs)
    stats = {'ok': 0, 'cached': 0, 'bad': 0, 'fail': 0}
    done = [0]

    async def one(kind, text):
        async with sem:
            path = wa.cache_path(text, voice)
            fresh = not os.path.exists(path)
            if not fresh and ARGS.all:      # 全部模式：做好的跳過，中斷後再跑可以接著做
                stats['cached'] += 1
                done[0] += 1
                return
            for attempt in range(3):
                try:
                    audio, said = await asyncio.wait_for(synth(text, voice), timeout=wa.synth_timeout(text) + 15)
                    break
                except Exception as e:
                    if attempt == 2:
                        stats['fail'] += 1
                        say(f'  產生失敗 {kind}「{text}」：{e!r}')
                        return
                    await asyncio.sleep(2)
            if len(audio) < 1000:
                stats['fail'] += 1
                say(f'  音檔太小 {kind}「{text}」')
                return
            if en_words(text) != en_words(said):
                stats['bad'] += 1
                say(f'  唸的字不同 {kind}：文字「{text}」／語音「{said}」')
            else:
                stats['ok'] += 1
            if fresh:     # 新產生的放進網站快取；已經有的不動
                tmp = path + '.part'
                with open(tmp, 'wb') as f:
                    f.write(audio)
                os.replace(tmp, path)
            else:
                stats['cached'] += 1
            done[0] += 1
            if done[0] % 200 == 0:
                say(f'  …{done[0]}/{len(items)}')

    await asyncio.gather(*(one(k, t) for k, t in items))
    say(f'完成：一致 {stats["ok"]}、唸的字不同 {stats["bad"]}、產生失敗 {stats["fail"]}（原本就有快取 {stats["cached"]}）')
    say('「唸的字不同」多半是縮寫或符號（例如 e.g.、a.m.、£5）語音讀成完整的字，請看上面列出的句子確認')
    return 1 if stats['fail'] else 0


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
