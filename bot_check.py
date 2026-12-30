"""防機器人驗證「我不是機器人」（2026-12-30 使用者要求「進去要有防機器人驗證」）。

學生登入、註冊、忘記密碼，工作人員登入、申請帳號送出前要勾選。完全由本站處理，不用外部服務與金鑰，
不會因為別家的服務連不上而讓大家都登不進來：
1. 勾選時瀏覽器向 /bot-check 要一題（簽章、有時效），算出符合條件的數字（一般手機不到 1 秒）
2. 答案跟表單一起送出，伺服器檢查簽章、時效、算得對不對，一題只能用一次
擋得住直接送表單的程式與大量亂試；沒有通過不算輸錯密碼。畫面在 templates/_bot_check.html。
"""
import hashlib
import secrets
import threading
import time

from flask import Blueprint, current_app, jsonify, request
from itsdangerous import BadData, URLSafeTimedSerializer

bp = Blueprint('bot_check', __name__)

BITS = 16                  # 答案的雜湊開頭要有幾個 0 位元：每加 1，瀏覽器平均多算一倍
MAX_AGE = 30 * 60          # 勾選後多久內要送出（秒）；畫面會提早把勾選清掉
MESSAGE = '請先勾選「我不是機器人」，再重新送出'

_used = {}                 # 用過的題目 → 何時可以忘記（gunicorn 只有一個 worker，記在記憶體即可）
_lock = threading.Lock()


def enabled():
    """檢查程式（TESTING）預設不驗證；tools/check_bot_check.py 用 BOT_CHECK=True 打開。"""
    return current_app.config.get('BOT_CHECK', not current_app.testing)


def _serializer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='bot-check')


def new_challenge():
    n = secrets.token_hex(12)
    return {'n': n, 'bits': BITS, 'token': _serializer().dumps(n)}


def solved(n, answer, bits=BITS):
    digest = hashlib.sha256(f'{n}:{answer}'.encode()).digest()
    return int.from_bytes(digest[:4], 'big') >> (32 - bits) == 0


def problem():
    """表單送來的驗證有沒有通過：通過回 None，沒通過回要顯示的訊息。"""
    if not enabled():
        return None
    token, _sep, answer = (request.form.get('bot_check') or '').rpartition('~')
    if not token or not answer.isascii() or not answer.isdigit() or len(answer) > 12:
        return MESSAGE
    try:
        n = _serializer().loads(token, max_age=MAX_AGE)
    except BadData:
        return MESSAGE
    if not isinstance(n, str) or not solved(n, answer):
        return MESSAGE
    now = time.time()
    with _lock:
        for k in [k for k, t in _used.items() if t < now]:
            del _used[k]
        if n in _used:
            return MESSAGE
        _used[n] = now + MAX_AGE + 60
    return None


@bp.route('/bot-check')
def challenge():
    r = jsonify(new_challenge())
    r.headers['Cache-Control'] = 'no-store'
    return r


def register(app):
    app.register_blueprint(bp)
    app.jinja_env.globals['bot_check_on'] = enabled
