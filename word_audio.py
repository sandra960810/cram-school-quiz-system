"""單字與例句的發音音檔：由櫃台電腦用 edge-tts（Edge 的微軟神經語音）產生 mp3。

為什麼需要：瀏覽器內建的語音合成在不同裝置上品質差很多，Android 手機的 Chrome
還有已知問題（連續按下一個字，唸出來的卻一直是同一個字）。改成由伺服器產生音檔，
不管學生或主管用什麼裝置，聽到的都是正確的字，而且是同一個自然的聲音。

- 網址 /tts?text=...&accent=EN|GB|US|KR|JP，同一段文字只產生一次，存在 instance/tts_cache/
  - EN：英文單字與例句（單字庫、背單字神器、主題圖鑑、學發音…）。2026-12 使用者反映「太英國腔」，
    改成美式語音；先用 Ava，使用者覺得「太像真人、有點不清楚」，同一天換成咬字清楚的 Jenny
    （en-US-JennyNeural，和瀏覽器端 static/ui.js 挑的 Edge 語音同一個人；單字由前端放慢到 0.9 倍）
  - GB、US：官網迷你模考用（雅思英國腔 Sonia、其他美國腔 Aria），刻意不動，模考錄音才不會換人
  - KR 是韓文、JP 是日文
- 產生失敗（例如沒裝 edge-tts 或沒網路）回 503，前端（static/ui.js）會改用瀏覽器語音
"""
import asyncio
import hashlib
import os
import threading

from flask import Blueprint, abort, request, send_file

bp = Blueprint('word_audio', __name__)

VOICES = {'EN': 'en-US-JennyNeural',   # 英文單字與例句（美式、咬字清楚）
          'GB': 'en-GB-SoniaNeural', 'US': 'en-US-AriaNeural',   # 官網迷你模考（school_mock.py）
          'KR': 'ko-KR-SunHiNeural',   # KR：韓檢
          'JP': 'ja-JP-NanamiNeural'}   # JP：日檢
VOCAB_VOICE = VOICES['EN']
MAX_CHARS = 400
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'tts_cache')
_locks = {}
_locks_guard = threading.Lock()


def cache_path(text, voice):
    key = hashlib.sha1(f'{voice}\n{text}'.encode('utf-8')).hexdigest()
    return os.path.join(CACHE_DIR, f'{key}.mp3')


async def _synth(text, voice, path):
    import edge_tts
    tmp = path + '.part'
    proxy = os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy') or None
    try:
        with open(tmp, 'wb') as f:
            async for chunk in edge_tts.Communicate(text, voice, proxy=proxy).stream():
                if chunk['type'] == 'audio':
                    f.write(chunk['data'])
        if os.path.getsize(tmp) == 0:
            raise RuntimeError('沒有收到音訊')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def synth_timeout(text):
    """產生音檔的等待秒數。edge-tts 大約要花和聲音一樣長的時間，長句子（迷你模考的獨白一句 16 秒以上）
    原本固定 15 秒會被砍掉、回 503，前端播到那句就停（主管說「像沒播完」），所以依字數放寬。"""
    return min(120, max(15, 10 + len(text) * 0.3))


def ensure_audio(text, voice, tries=1):
    """回傳音檔路徑；還沒產生過就現在產生（同一段文字同時只產生一次）。tries＞1 時失敗會再試。"""
    path = cache_path(text, voice)
    if os.path.exists(path):
        return path
    os.makedirs(CACHE_DIR, exist_ok=True)
    with _locks_guard:
        lock = _locks.setdefault(path, threading.Lock())
    with lock:
        for i in range(tries):
            if os.path.exists(path):
                break
            try:
                asyncio.run(asyncio.wait_for(_synth(text, voice, path), timeout=synth_timeout(text)))
            except Exception:
                if i == tries - 1:
                    raise
    return path


@bp.route('/tts')
def tts():
    text = ' '.join((request.args.get('text') or '').split())
    if not text or len(text) > MAX_CHARS:
        abort(400)
    # 沒帶或帶錯 accent 一律當英文單字（美式）
    voice = VOICES.get((request.args.get('accent') or 'EN').upper(), VOCAB_VOICE)
    try:
        path = ensure_audio(text, voice)
    except Exception as e:   # 沒裝 edge-tts、沒網路、逾時：讓前端改用瀏覽器語音
        print(f'[發音] 產生音檔失敗：{e!r}')
        return ('', 503)
    # 網址裡已經帶著文字，同一個網址永遠是同一段聲音，可以放心讓瀏覽器快取
    return send_file(path, mimetype='audio/mpeg', conditional=True, max_age=30 * 24 * 3600)
