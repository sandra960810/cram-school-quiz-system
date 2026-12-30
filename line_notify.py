"""LINE 綁定、通知與登入（2026-12-26 使用者要求：補習班自己的官方帳號，要上課提醒、扣課通知、停課通知、LINE 登入）。

- 設定（擁有者在後台「系統設定 › LINE 通知」自己填）：Messaging API 的 Channel ID／Channel secret、LINE Login 的 Channel ID／Channel secret。
  存在 instance/line.json（不進 git），兩個 secret 用打卡區的金鑰加密，存檔後畫面不再顯示
- 四個開關各自獨立、預設全部關閉（classes.db 的 settings：line_remind、line_charge、line_stop、line_login）
- 綁定存在 classes.db 的 line_links：一位學員可以綁多個 LINE（學生、家長），一個 LINE 也可以綁多位學員（兄弟姊妹）。
  綁定方式：①舊系統的 User ID 名單匯入 ②工作人員把學員頁的綁定連結傳給學員（7 天、只能用一次）③學生按「使用 LINE 登入」後以電子郵件登入一次
- LINE 的 User ID 每個「提供者」（Provider）不同：匯入時先向 LINE 查詢，一筆都查不到就不讓匯入
- 傳送：先寫進 line_outbox，由背景執行緒傳。扣課、停課延後 HOLD_MINUTES 分鐘才傳，按錯馬上取消就不會傳出去；
  夜間（QUIET）不傳。每筆固定一組 retry key，重試時 LINE 不會重複送
- access token 用 15 分鐘的 stateless token，不會讓其他系統正在用的長效 token 失效
- 傳訊息綁定（2026-12-28：LINE Developers 在原工程師手上、拿不到 LINE Login）：學員把帶綁定碼的訊息傳給官方帳號，由 webhook 收到後綁定，
  只要 Messaging API 就能用。官方帳號只能設一個 webhook，所以其他訊息原封不動轉給原本的網址（舊系統），綁定碼不轉
- 查詢選單（2026-12-28 使用者要求「內建按鈕，可以在 LINE 上面看課表、查堂數、停課通知」）：聊天室下方的圖文選單三個按鈕，
  按了由 webhook 收到 postback 直接回覆（回覆不計則數），不轉給舊系統；原本的預設選單記下來，關閉時還原
"""
import base64
import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from itsdangerous import BadData, URLSafeTimedSerializer

import admin
import classes as K

pub = Blueprint('line', __name__)      # 學生點的連結（不用先登入）

KINDS = [('remind', '上課提醒', '前一天晚上 7 點傳送隔天的課，同一位學員合併成一則；停課、請假中的不傳'),
         ('charge', '扣課通知', '報到、缺課、雲端補課扣堂後傳送，附方案剩餘堂數；取消報到時另外通知'),
         ('stop', '停課通知', '登記單一課程停課或全校停課後傳給受影響的學員；取消停課時通知恢復上課'),
         ('login', 'LINE 登入', '學生登入頁出現「使用 LINE 登入」按鈕，已綁定的學員不用輸入密碼')]
KIND_NAMES = dict([(k, n) for k, n, _d in KINDS] + [('test', '測試訊息')])
REMIND_HOUR = 19
HOLD_MINUTES = 3
QUIET = (8, 23)              # 只在這兩個整點之間傳送
MAX_TRIES = 5
LINK_DAYS = 7
UID = re.compile(r'^U[0-9a-f]{32}$')
API = 'https://api.line.me'
CODE_HOURS = 24
CODE_CHARS = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'      # 不用容易看錯的 I、O、0、1
CODE_RE = re.compile(r'綁定碼\s*[:：]?\s*([A-HJ-NP-Z2-9]{8})(?![A-Za-z0-9])')

SCHEMA = """
CREATE TABLE IF NOT EXISTS line_links (id INTEGER PRIMARY KEY, learner_id INTEGER, student_id INTEGER, line_id TEXT NOT NULL,
    name TEXT DEFAULT '', source TEXT DEFAULT '', created_at TEXT, created_by TEXT DEFAULT '', removed_at TEXT, removed_by TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS i_line_l ON line_links (learner_id);
CREATE INDEX IF NOT EXISTS i_line_u ON line_links (line_id);
CREATE TABLE IF NOT EXISTS line_outbox (id INTEGER PRIMARY KEY, learner_id INTEGER, line_id TEXT NOT NULL, kind TEXT, key TEXT,
    text TEXT, status TEXT DEFAULT 'new', tries INTEGER DEFAULT 0, error TEXT DEFAULT '', retry_key TEXT, send_after REAL, expires REAL,
    created_at TEXT, sent_at TEXT, UNIQUE (key, line_id, learner_id));
CREATE INDEX IF NOT EXISTS i_line_o ON line_outbox (status, send_after);
CREATE TABLE IF NOT EXISTS line_codes (code TEXT PRIMARY KEY, learner_id INTEGER, student_id INTEGER, expires REAL, used_by TEXT);
"""
STATUS = {'new': '等待傳送', 'sending': '傳送中', 'sent': '已傳送', 'failed': '傳送失敗', 'skip': '未傳送'}


# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------

def _path():
    return os.path.join(K._['app'].instance_path, 'line.json')


def config():
    """{bot_id, bot_secret, login_id, login_secret}，secret 已解密；沒設定的是空字串。"""
    import staff_hr
    try:
        with open(_path(), encoding='utf-8') as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = {}
    out = {k: raw.get(k, '') for k in ('bot_id', 'login_id')}
    for k in ('bot_secret', 'login_secret'):
        v = staff_hr.dec(raw.get(k, ''))
        out[k] = v if re.fullmatch(r'[0-9a-f]{32}', v) else ''
    return out


def save_config(cfg):
    import staff_hr
    raw = dict(bot_id=cfg['bot_id'], login_id=cfg['login_id'], bot_secret=staff_hr.enc(cfg['bot_secret']),
               login_secret=staff_hr.enc(cfg['login_secret']))
    tmp = _path() + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(raw, f)
    os.replace(tmp, _path())
    _token.clear()


def bot_ready(cfg=None):
    cfg = cfg or config()
    return bool(cfg['bot_id'] and cfg['bot_secret'])


def login_ready(cfg=None):
    cfg = cfg or config()
    return bool(cfg['login_id'] and cfg['login_secret'])


def _setting(key):
    r = K.q1('SELECT value FROM settings WHERE key=?', (key,))
    return r['value'] if r else ''


def hook_ready(cfg=None):
    """傳訊息綁定能不能用：已把 webhook 接到本站。"""
    return bot_ready(cfg) and _setting('line_hook') == '1'


def can_bind():
    return login_ready() or hook_ready()


def switch(kind, c=None):
    sql = 'SELECT value FROM settings WHERE key=?'
    r = c.execute(sql, ('line_' + kind,)).fetchone() if c else K.q1(sql, ('line_' + kind,))
    return bool(r and r['value'] == '1')


def login_on():
    """登入頁要不要顯示「使用 LINE 登入」。"""
    try:
        return switch('login') and login_ready()
    except sqlite3.Error:
        return False


# ---------------------------------------------------------------------------
# 呼叫 LINE
# ---------------------------------------------------------------------------

class LineError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


_token = {}


def _http(method, url, headers=None, body=None):
    """真正連到 LINE 的地方（檢查程式會換掉它）。回 (HTTP 狀態碼, JSON)；連不上時狀態碼是 0。"""
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            code, text = r.status, r.read()
    except urllib.error.HTTPError as e:
        code, text = e.code, e.read()
    except OSError:
        return 0, {}
    try:
        return code, json.loads(text or b'{}')
    except ValueError:
        return code, {}


def _form(url, **data):
    code, d = _http('POST', url, {'Content-Type': 'application/x-www-form-urlencoded'}, urllib.parse.urlencode(data).encode())
    if code != 200:
        raise LineError(code, d.get('error_description') or d.get('message') or d.get('error') or '')
    return d


def bot_token():
    if _token.get('until', 0) > time.time():
        return _token['v']
    cfg = config()
    if not bot_ready(cfg):
        raise LineError(0, '尚未設定 Messaging API')
    d = _form(API + '/oauth2/v3/token', grant_type='client_credentials', client_id=cfg['bot_id'], client_secret=cfg['bot_secret'])
    _token.update(v=d['access_token'], until=time.time() + int(d.get('expires_in', 900)) - 120)
    return _token['v']


def bot_send(method, path, data):
    code, d = _http(method, API + path, {'Authorization': 'Bearer ' + bot_token(), 'Content-Type': 'application/json'},
                    json.dumps(data, ensure_ascii=False).encode('utf-8'))
    if code != 200:
        raise LineError(code, d.get('message', ''))
    return d


def bot_get(path):
    code, d = _http('GET', API + path, {'Authorization': 'Bearer ' + bot_token()})
    if code != 200:
        raise LineError(code, d.get('message', ''))
    return d


def bot_call(method, url, body=None, kind='application/json'):
    """不看回傳內容的呼叫（上傳選單圖片、設定與刪除選單）。"""
    code, d = _http(method, url, dict({'Authorization': 'Bearer ' + bot_token()}, **({'Content-Type': kind} if body else {})), body)
    if code != 200:
        raise LineError(code, d.get('message', ''))


def push(line_id, text, retry_key):
    code, d = _http('POST', API + '/v2/bot/message/push',
                    {'Authorization': 'Bearer ' + bot_token(), 'Content-Type': 'application/json', 'X-Line-Retry-Key': retry_key},
                    json.dumps(dict(to=line_id, messages=[dict(type='text', text=text)]), ensure_ascii=False).encode('utf-8'))
    if code not in (200, 409):      # 409＝同一組 retry key 先前已經收下，不用再傳
        raise LineError(code, d.get('message', ''))


# ---------------------------------------------------------------------------
# 綁定
# ---------------------------------------------------------------------------

LINKS_OF = ('SELECT k.* FROM line_links k WHERE k.removed_at IS NULL AND (k.learner_id=? OR (k.student_id IS NOT NULL AND k.student_id='
            '(SELECT student_id FROM learners WHERE id=?)))')


def links_of(lid, c=None):
    rows = c.execute(LINKS_OF, (lid, lid)).fetchall() if c else K.q(LINKS_OF, (lid, lid))
    return list({r['line_id']: r for r in rows}.values())


def bind(c, line_id, name='', learner_id=None, student_id=None, source='', by=None):
    """綁定；已經綁過同一位的不重複。回傳有沒有新增。"""
    if not UID.match(line_id or '') or not (learner_id or student_id):
        return False
    if c.execute('SELECT 1 FROM line_links WHERE line_id=? AND removed_at IS NULL AND ((learner_id IS NOT NULL AND learner_id=?) '
                 'OR (student_id IS NOT NULL AND student_id=?))', (line_id, learner_id, student_id)).fetchone():
        return False
    c.execute('INSERT INTO line_links (learner_id, student_id, line_id, name, source, created_at, created_by) VALUES (?,?,?,?,?,?,?)',
              (learner_id, student_id, line_id, (name or '')[:60], source, K.now_str(), by or K.who()))
    if learner_id:
        K.log(c, learner_id, '資料', f"綁定 LINE{'「' + name + '」' if name else ''}（{source}）", by=by)
    return True


def unbind(c, link_id, lid):
    r = next((x for x in links_of(lid, c) if x['id'] == link_id), None)
    if not r:
        return False
    c.execute('UPDATE line_links SET removed_at=?, removed_by=? WHERE line_id=? AND removed_at IS NULL AND (learner_id=? OR (student_id IS NOT NULL '
              'AND student_id=(SELECT student_id FROM learners WHERE id=?)))', (K.now_str(), K.who(), r['line_id'], lid, lid))
    c.execute("UPDATE line_outbox SET status='skip', error='已解除綁定' WHERE status='new' AND line_id=? AND learner_id=?", (r['line_id'], lid))
    K.log(c, lid, '資料', f"解除 LINE 綁定{'「' + r['name'] + '」' if r['name'] else ''}")
    return True


def _signer():
    return URLSafeTimedSerializer(K._['app'].secret_key, salt='line-bind')


def _used(lid):
    return K.q1('SELECT COUNT(*) n FROM line_links WHERE learner_id=?', (lid,))['n']


def bind_url(lid):
    """給學員的一鍵綁定連結：7 天有效；綁定成功後次數改變，舊連結就失效。"""
    import school_site
    return school_site.base_url().rstrip('/') + url_for('line.bind_page', token=_signer().dumps([lid, _used(lid)]))


def read_bind_token(token):
    try:
        lid, n = _signer().loads(token, max_age=LINK_DAYS * 86400)
    except (BadData, ValueError, TypeError):
        return None
    l = K.learner(lid)
    return l if l and n == _used(lid) else None


# ---------------------------------------------------------------------------
# 產生通知（在 classes 的交易裡呼叫，不能讓通知出錯擋住扣堂）
# ---------------------------------------------------------------------------

def _day(day):
    return f'{day.month}/{day.day}（{K.WEEKDAYS[day.weekday()]}）'


def _end_of(day):
    return datetime(day.year, day.month, day.day, 23, 59, tzinfo=K.TW).timestamp()


def queue(c, lid, kind, key, text, hold=HOLD_MINUTES * 60, expires=None):
    n = 0
    for k in links_of(lid, c):
        n += c.execute('INSERT OR IGNORE INTO line_outbox (learner_id, line_id, kind, key, text, retry_key, send_after, expires, created_at) '
                       'VALUES (?,?,?,?,?,?,?,?,?)', (lid, k['line_id'], kind, key, text, str(uuid.uuid4()), time.time() + hold,
                                                    expires or time.time() + 86400, K.now_str())).rowcount
    return n


def _undo(c, key, lid=None):
    """取消還沒傳的；回 True＝先前已經傳出去（要另外通知更正）。"""
    more, args = (' AND learner_id=?', (key, lid)) if lid else ('', (key,))
    gone = c.execute("SELECT 1 FROM line_outbox WHERE key=? AND status IN ('sent','sending')" + more, args).fetchone()
    c.execute("DELETE FROM line_outbox WHERE key=? AND status='new'" + more, args)
    return bool(gone)


def _safe(fn):
    """通知是附加功能：資料表有問題也不能讓報到、停課失敗。"""
    def run(c, *a, **kw):
        c.execute('SAVEPOINT line_q')
        try:
            fn(c, *a, **kw)
        except Exception as e:      # noqa: BLE001
            c.execute('ROLLBACK TO line_q')
            K._['app'].logger.warning('LINE 通知未建立（%s）：%r', fn.__name__, e)
        finally:
            c.execute('RELEASE line_q')
    return run


def _names(c, lid):
    r = c.execute('SELECT name, status, created_by FROM learners WHERE id=?', (lid,)).fetchone()
    return r['name'] if r and r['status'] != 'demo' else None


@_safe
def on_charge(c, att_id):
    """報到、缺課、雲端補課扣堂。"""
    if not switch('charge', c):
        return
    a = c.execute('SELECT a.*, co.name AS course, co.start, co.subject_id AS co_subject FROM attendance a JOIN courses co ON co.id=a.course_id WHERE a.id=?', (att_id,)).fetchone()
    name = _names(c, a['learner_id'])
    if not name or not a['deducted']:
        return
    day = K.pdate(a['day'])
    quota = c.execute('SELECT plan_name FROM cards WHERE id=?', (a['card_id'],)).fetchone()
    left = K.stop_left(c, a['card_id'], day)
    if left is None:
        cs = c.execute('SELECT quota FROM card_subjects WHERE card_id=? AND subject_id=?', (a['card_id'], a['subject_id'])).fetchone()
        left = None if cs and cs['quota'] is None else K.pool_left(c, a['card_id'], a['subject_id'])
        if K.is_timed(quota['plan_name']):
            left = None
    what = {K.ABSENT_MODE: '缺課', K.MAKEUP_MODE: '雲端補課'}.get(a['mode'], '已報到')
    lv = K.level_note(c, a['co_subject'], a['subject_id'])
    n = a['deducted']
    text = f"【{'上課' if left is None else '扣課'}通知】\n{name} 同學您好：\n{_day(day)} {a['start']}「{a['course']}」{what}{'' if left is None else f'，扣 {n} 堂' + (f'（{lv}）' if lv else '')}。\n方案「{quota['plan_name']}」" \
           + ('不限堂數。' if left is None else f'剩餘 {left} 堂。')
    if a['mode'] == K.ABSENT_MODE:
        text += f"\n此堂可申請雲端補課" + ('。' if left is None else f'，補看會另外扣 {n} 堂。')
    queue(c, a['learner_id'], 'charge', f'a:{att_id}', text + '\n如有疑問請洽櫃台。')


@_safe
def on_charge_cancelled(c, att_id):
    if not _undo(c, f'a:{att_id}') or not switch('charge', c):
        return
    a = c.execute('SELECT a.*, co.name AS course FROM attendance a JOIN courses co ON co.id=a.course_id WHERE a.id=?', (att_id,)).fetchone()
    name = _names(c, a['learner_id'])
    if name:
        queue(c, a['learner_id'], 'charge', f'ax:{att_id}', f"【扣課更正】\n{name} 同學您好：\n{_day(K.pdate(a['day']))}「{a['course']}」的扣課紀錄已取消。\n如有疑問請洽櫃台。")


@_safe
def on_stop(c, sid, back=False):
    """單一課程停課；back＝取消停課。"""
    s = c.execute('SELECT s.*, co.name AS course, co.start, co.end FROM suspensions s JOIN courses co ON co.id=s.course_id WHERE s.id=?', (sid,)).fetchone()
    day = K.pdate(s['day'])
    on = switch('stop', c) and day >= K.today()
    for r in c.execute("SELECT DISTINCT e.learner_id, l.name FROM enrollments e JOIN learners l ON l.id=e.learner_id "
                       "WHERE e.course_id=? AND e.removed_at IS NULL AND l.status='active'", (s['course_id'],)).fetchall():
        _stop_msg(c, r, f's:{sid}', on, back, f"{_day(day)} {s['start']}–{s['end']}「{s['course']}」", s['reason'], day)


@_safe
def on_break(c, ext_id, back=False):
    """全校停課：傳給停課期間內有課的學員，一人一則。"""
    e = c.execute('SELECT * FROM extensions WHERE id=?', (ext_id,)).fetchone()
    first = K.pdate(e['first_day'])
    last = first + timedelta(days=e['days'] - 1)
    days = [d for d in (first + timedelta(days=i) for i in range(e['days'])) if d >= K.today()]
    on = switch('stop', c) and bool(days)
    seen = {}
    for r in c.execute("SELECT DISTINCT e.learner_id, l.name, co.* FROM enrollments e JOIN learners l ON l.id=e.learner_id JOIN courses co ON co.id=e.course_id "
                       "WHERE e.removed_at IS NULL AND l.status='active' AND co.active=1").fetchall():
        if any(K.runs_on(r, d) for d in days):
            seen.setdefault(r['learner_id'], dict(learner_id=r['learner_id'], name=r[1]))
    when = _day(first) + (f'～{_day(last)}' if last != first else '')
    for r in seen.values():
        _stop_msg(c, r, f'b:{ext_id}', on, back, f'{when} 全校', e['name'], last)


def _stop_msg(c, r, key, on, back, what, reason, day):
    if back:
        if not _undo(c, key, r['learner_id']) or not on:
            return
        text = f"【恢復上課】\n{r['name']} 同學您好：\n{what}原通知停課，現已取消停課，照常上課。"
        key += ':x'
    elif not on:
        return
    else:
        text = f"【停課通知】\n{r['name']} 同學您好：\n{what}停課" + (f'（{reason}）' if reason else '') + '，請勿前往。'
    queue(c, r['learner_id'], 'stop', key, text + '\n如有疑問請洽櫃台。', expires=_end_of(day))


def make_reminders(day):
    """隔天的上課提醒：同一位學員的課合併成一則。回傳建立幾則。"""
    if day in K.closures(day, day):
        return 0
    todo = {}
    for co in K.all_courses():
        if not K.runs_on(co, day) or K.suspended(co['id'], day):
            continue
        for r in K.roster(co['id']):
            if r['status'] == 'active':
                todo.setdefault(r['id'], dict(name=r['name'], rows=[]))['rows'].append((co['start'], co['end'], co['name'], r['mode']))
    n = 0
    with K.Tx() as c:
        for lid, x in todo.items():
            if K.on_leave(c, lid, day):
                continue
            done = {r['course_id'] for r in c.execute('SELECT course_id FROM attendance WHERE learner_id=? AND day=? AND cancelled_at IS NULL', (lid, day.isoformat()))}
            if len(done) >= len(x['rows']):      # 已預先改成雲端補課
                continue
            lines = '\n'.join(f'・{s}–{e}「{nm}」{md}' for s, e, nm, md in sorted(x['rows']))
            n += queue(c, lid, 'remind', f'r:{day}', f"【上課提醒】\n{x['name']} 同學您好，明天 {_day(day)} 有課：\n{lines}", hold=0,
                       expires=datetime(day.year, day.month, day.day, 8, tzinfo=K.TW).timestamp())
    return n


# ---------------------------------------------------------------------------
# 背景傳送
# ---------------------------------------------------------------------------

def send_due(now=None, limit=200):
    """傳送到時間的通知，回傳 (傳出幾則, 失敗幾則)。"""
    now = now or datetime.now(K.TW)
    ts = now.timestamp()
    if not bot_ready():
        return 0, 0
    with K.Tx() as c:
        c.execute("UPDATE line_outbox SET status='skip', error='已過時效' WHERE status='new' AND expires<?", (ts,))
        c.execute("UPDATE line_outbox SET status='new' WHERE status='sending' AND send_after<?", (ts - 600,))      # 傳到一半網站重啟
        for kind, _n, _d in KINDS:
            if not switch(kind, c):
                c.execute("UPDATE line_outbox SET status='skip', error='通知已關閉' WHERE status='new' AND kind=?", (kind,))
    ok = bad = 0
    quiet = not QUIET[0] <= now.hour < QUIET[1]
    for r in K.q("SELECT * FROM line_outbox WHERE status='new' AND send_after<=?" + (" AND kind='test'" if quiet else '') + ' ORDER BY id LIMIT ?', (ts, limit)):
        with K.Tx() as c:
            if not c.execute("UPDATE line_outbox SET status='sending', tries=tries+1, send_after=? WHERE id=? AND status='new'", (ts, r['id'])).rowcount:
                continue
        stop = False
        try:
            push(r['line_id'], r['text'], r['retry_key'])
            st, err, after, ok = 'sent', '', ts, ok + 1
        except LineError as e:
            quota = e.code == 429 and 'monthly' in e.message.lower()
            again = (e.code in (0, 429) or e.code >= 500) and not quota and r['tries'] + 1 < MAX_TRIES
            err = '本月訊息則數已用完' if quota else f"LINE 回應 {e.code or '無法連線'} {e.message}".strip()[:200]
            st, after, bad = 'new' if again else 'failed', ts + 60 * 2 ** r['tries'], bad + 1
            stop = again       # 連不上或限流：這一輪先停，等下一輪
        with K.Tx() as c:
            c.execute('UPDATE line_outbox SET status=?, error=?, send_after=?, sent_at=? WHERE id=?', (st, err, after, K.now_str() if st == 'sent' else None, r['id']))
        if stop:
            break
    return ok, bad


def tick(now=None):
    now = now or datetime.now(K.TW)
    if not bot_ready():
        return
    if now.hour >= REMIND_HOUR and switch('remind'):
        day = now.date() + timedelta(days=1)
        with K.Tx() as c:
            first = c.execute('INSERT OR IGNORE INTO settings (key, value) VALUES (?,?)', (f'line_reminded:{day}', K.now_str())).rowcount
            c.execute("DELETE FROM settings WHERE key LIKE 'line_reminded:%' AND key<?", (f'line_reminded:{now.date()}',))
        if first:
            make_reminders(day)
    send_due(now)


_started = threading.Event()


def _loop():
    while True:
        try:
            tick()
        except Exception as e:      # noqa: BLE001 背景執行緒不能停
            K._['app'].logger.warning('LINE 背景傳送出錯：%r', e)
        time.sleep(30)


def _start():
    """網站收到第一個請求才啟動，匯入單字、檢查程式等只載入 app 的工具不會傳訊息。"""
    if not _started.is_set() and not K._['app'].testing:
        _started.set()
        threading.Thread(target=_loop, daemon=True, name='line-notify').start()


# ---------------------------------------------------------------------------
# 傳訊息綁定（webhook）
# ---------------------------------------------------------------------------

_pool = ThreadPoolExecutor(4, thread_name_prefix='line-hook')


def hook_url():
    import school_site
    return school_site.base_url().rstrip('/') + url_for('line.webhook')


def make_code(learner_id, student_id):
    """綁定碼：CODE_HOURS 小時有效、只能用一次；還有效的沿用同一組，重新整理頁面不會一直產生。"""
    now = time.time()
    with K.Tx() as c:
        c.execute('DELETE FROM line_codes WHERE expires<?', (now,))
        r = c.execute('SELECT code FROM line_codes WHERE learner_id IS ? AND student_id IS ? AND used_by IS NULL AND expires>?',
                      (learner_id, student_id, now + 3600)).fetchone()
        if r:
            return r['code']
        code = ''.join(secrets.choice(CODE_CHARS) for _i in range(8))
        c.execute('INSERT INTO line_codes (code, learner_id, student_id, expires) VALUES (?,?,?,?)', (code, learner_id, student_id, now + CODE_HOURS * 3600))
    return code


def _message_page(name, learner_id, student_id):
    """按一下就打開 LINE、訊息已經打好，學員按傳送就完成。"""
    text = '驅勢綁定碼 ' + make_code(learner_id, student_id)
    basic = _setting('line_basic')
    url = 'https://line.me/R/oaMessage/' + urllib.parse.quote(basic, safe='') + '/?' + urllib.parse.quote(text, safe='')
    return render_template('line_bind.html', name=name, msg=text, msg_url=url, basic=basic, oa=_setting('line_oa'))


def _use_code(code, uid):
    """學員傳來綁定碼：回傳要回覆的文字；None＝同一則重複送來，不用回。"""
    try:
        name = bot_get('/v2/bot/profile/' + uid).get('displayName', '')
    except LineError:
        name = ''
    with K.Tx() as c:
        r = c.execute('SELECT * FROM line_codes WHERE code=? AND expires>?', (code, time.time())).fetchone()
        if r and r['used_by'] == uid:
            return None
        if not r or r['used_by']:
            return '此綁定碼已使用過或已失效，請重新開啟綁定頁面，或洽櫃台協助。'
        c.execute('UPDATE line_codes SET used_by=? WHERE code=?', (uid, code))
        l = c.execute('SELECT * FROM learners WHERE id=?', (r['learner_id'],)).fetchone() if r['learner_id'] else None
        bind(c, uid, name, learner_id=r['learner_id'], student_id=r['student_id'], source='傳訊息綁定', by='學生')
    return f"LINE 綁定完成。\n{l['name'] + ' 同學，' if l else ''}之後的上課、扣課與停課通知會傳到此 LINE。請保持本帳號為好友，封鎖後將無法收到通知。"


# ---------------------------------------------------------------------------
# 查詢選單（圖文選單）：課表、堂數、停課
# ---------------------------------------------------------------------------

MENU = [('week', '近期課表'), ('left', '剩餘堂數'), ('stop', '停課通知')]      # 順序和 static/images/line_menu.png 由左到右一致
MENU_LINK = ('學員登入', '/login?openExternalBrowser=1')      # 最右邊一格直接開網站；用手機瀏覽器開，LINE 內建瀏覽器留不住登入
MENU_SIZE = (2500, 843)
MENU_KEY = 'tlc:'            # postback 資料的開頭，舊系統的按鈕不會誤認
MENU_DAYS = 7
MAX_REPLY = 5                # LINE 一次最多回覆 5 則


def _site():
    import school_site
    return (school_site.info().get('site_url') or '').strip().rstrip('/')


def learners_of(line_id):
    """這個 LINE 綁定的在學學員（家長可能綁兩個孩子）。"""
    return K.q("SELECT DISTINCT l.* FROM learners l JOIN line_links k ON k.learner_id=l.id OR (k.student_id IS NOT NULL AND k.student_id=l.student_id) "
               "WHERE k.line_id=? AND k.removed_at IS NULL AND l.status='active' ORDER BY l.id", (line_id,))


# 回覆做成表格卡片（LINE Flex Message；2026-12-28 使用者說純文字「太陽春了」「做成表格之類的」）。
# 內容先整理成 blocks：[{head, sub, side, rows: [[格, …], …], note}]，格是文字或 {t, sub, bad, big}；
# 同一份再轉成卡片（_bubble）與純文字（_plain，LINE 不收卡片時改傳）。
PAPER, SOFT, RULE = '#F5F6F7', '#F3ECDB', '#E1E4E7'      # LINE 卡片讀不到 theme.css，色碼照抄那裡的變數
INK, MUTED, ORANGE, BAD = '#141414', '#6F6A5F', '#E3AA7C', '#C23B2E'
COLS = dict(week=[('時間', 3, 'start'), ('課程', 7, 'start'), ('上課地點', 5, 'start')],
            left=[('堂數類別', 6, 'start'), ('總堂數', 4, 'end'), ('已使用', 4, 'end'), ('剩餘', 4, 'end')],
            stop=[('日期', 5, 'start'), ('停課課程', 6, 'start'), ('原因', 6, 'start')])
MAX_ROWS = 20                # 一張卡片的列數上限（LINE 一張卡片最多 30 KB）


def _slash(day):
    return str(day).replace('-', '/')


def week_blocks(l):
    t = K.today()
    mine, closed, out = K.enrolled(l['id']), K.closures(t, t + timedelta(days=MENU_DAYS - 1)), []
    if not mine:
        return [], '目前沒有選課。'
    c = K.conn()
    try:
        for i in range(MENU_DAYS):
            d = t + timedelta(days=i)
            rows = []
            for co in sorted(mine, key=lambda x: x['start']):
                if not K.runs_on(co, d):
                    continue
                note = ('停課' if d in closed or K.suspended(co['id'], d) else '請假' if K.on_leave(c, l['id'], d) else '')
                rows.append([dict(t=co['start'], sub='至 ' + co['end']), dict(t=co['name'], bad=note),
                             dict(t=co['mode'], sub=(co.get('rooms') or {}).get(co['mode'], ''))])
            if rows:
                out.append(dict(head=_day(d), side='今天' if i == 0 else '明天' if i == 1 else '', rows=rows))
    finally:
        c.close()
    return out, f'{MENU_DAYS} 天內沒有課程。'


def left_blocks(l):
    out = []
    for x in K.student_cards(l['id']):
        if x['state'] not in ('on', 'makeup'):
            continue

        def row(name, total, used, left):
            return [name, str(total), str(used), dict(t=str(left), big=True, bad=isinstance(left, int) and left <= 0)]
        rows = [row(g['grp'], g['total'], g['used'], max(g['left'], 0)) for g in x['groups']] if x['has_pool'] else []
        if x['unlimited_names']:
            rows.append(row('其他科目' if rows else '全部科目', '時間制' if x['timed'] else '不限', x['free_used'], '不限'))
        if x['gift_cloud_left']:
            rows.append(row('贈送雲端課', x['gift_cloud'], x['gift_cloud_used'], x['gift_cloud_left']))
        if x['stop_left'] is not None:
            rows.append(row('停課補課', x['stop_n'] or 0, (x['stop_n'] or 0) - x['stop_left'], max(x['stop_left'], 0)))
        when = f"期限至 {_slash(x['end_date'])}" if x['end_date'] else '不限期'
        if x['state'] == 'makeup':
            when += '（已到期，仍可上課）' if x['hide_makeup'] else f"，可補課至 {_slash(x['makeup_until'])}"
        out.append(dict(head=x['plan_name'], sub=when, rows=rows))
    return out, '目前沒有有效方案，如有疑問請洽櫃台。'


def stop_blocks(l):
    rows = []
    for x in K.stop_notices(None, l):
        rows.append([dict(t=_day(x['first']), sub=f"至 {_day(x['last'])}" if x['last'] != x['first'] else ''), x['title'], x['text'].replace('・', '\n', 1)])
    return [dict(rows=rows)] if rows else [], f'接下來 {K.STOP_NOTICE_DAYS} 天沒有停課。'


def _t(text, **kw):
    return dict(type='text', text=str(text) or '－', color=kw.pop('color', INK), size=kw.pop('size', 'sm'), wrap=True, **kw)


def _cell(x, flex, align):
    x = x if isinstance(x, dict) else dict(t=x)
    late = isinstance(x.get('bad'), str) and x['bad']      # 停課、請假：課名變灰，下面標紅字
    out = [_t(x['t'], weight='bold' if x.get('big') else 'regular', align=align, size='md' if x.get('big') else 'sm',
              color=MUTED if late else BAD if x.get('bad') else INK)]
    if late:
        out.append(_t(late, color=BAD, weight='bold', align=align))
    if x.get('sub'):
        out.append(_t(x['sub'], color=MUTED, size='xs', align=align))
    return dict(type='box', layout='vertical', flex=flex, contents=out)


def _bubble(what, l, blocks, empty, link=None):
    cols, body = COLS[what], []
    if not blocks:
        body.append(_t(empty, color=MUTED))
    else:
        body.append(dict(type='box', layout='horizontal', spacing='md', contents=[_t(n, flex=f, align=a, color=MUTED, size='xs') for n, f, a in cols]))
    n = 0
    for b in blocks:
        if n >= MAX_ROWS:
            body.append(_t('其餘內容請至網站查看。', color=MUTED, size='xs', margin='lg'))
            break
        if b.get('head'):
            line = [_t(b['head'], weight='bold', flex=1)]
            if b.get('side'):
                line.append(_t(b['side'], weight='bold', flex=0, align='end'))
            head = [dict(type='box', layout='horizontal', spacing='md', contents=line)]
            if b.get('sub'):
                head.append(_t(b['sub'], color=MUTED, size='xs', margin='xs'))
            body.append(dict(type='box', layout='vertical', backgroundColor=SOFT, cornerRadius='6px', paddingAll='10px', margin='lg' if n else 'md', contents=head))
        for i, r in enumerate(b['rows'][:MAX_ROWS - n]):
            if i or not b.get('head'):
                body.append(dict(type='separator', color=RULE, margin='md'))
            body.append(dict(type='box', layout='horizontal', spacing='md', margin='md', contents=[_cell(x, f, a) for x, (_n, f, a) in zip(r, cols)]))
        n += len(b['rows'])
    out = dict(type='bubble', size='giga',
               header=dict(type='box', layout='horizontal', backgroundColor=PAPER, paddingAll='18px', alignItems='center', contents=[
                   _t(dict(MENU)[what], size='xl', weight='bold', flex=0), _t(l['name'], color=MUTED, align='end', flex=1)]),
               body=dict(type='box', layout='vertical', paddingAll='18px', contents=body))
    if link:
        out['footer'] = dict(type='box', layout='vertical', paddingAll='14px', contents=[_button(*link)])
    return out


def _button(label, uri):
    return dict(type='button', style='secondary', color=ORANGE, height='sm', action=dict(type='uri', label=label, uri=uri))


def _plain(what, l, blocks, empty):
    out = []
    for b in blocks:
        rows = []
        for r in b['rows']:
            cells = [x if isinstance(x, dict) else dict(t=x) for x in r]
            rows.append('・' + '　'.join((n + ' ' if what == 'left' and i else '') + str(x['t']).replace('\n', ' ') + (f"【{x['bad']}】" if isinstance(x.get('bad'), str) and x['bad'] else '')
                                       + (' ' + x['sub'] if x.get('sub') else '') for i, (x, (n, _f, _a)) in enumerate(zip(cells, COLS[what]))))
        out.append('\n'.join([x for x in [' '.join(y for y in [b.get('side'), b.get('head')] if y), b.get('sub')] if x] + rows))
    return f"【{dict(MENU)[what]}】{l['name']}\n\n" + ('\n\n'.join(out) or empty)


def _card(text, bubble):
    """一則卡片訊息；text 是 LINE 不收卡片時改傳的文字，聊天列表與通知只顯示第一行。"""
    return dict(type='flex', altText=text.split('\n')[0][:300], contents=bubble), text[:4900]


def answer(what, uid):
    """按了選單按鈕要回覆的訊息（一位學員一則）：[(卡片, 純文字)]。"""
    rows = learners_of(uid)
    if not rows:
        url = _site() + '/line/connect'
        note = '此 LINE 尚未綁定學員，綁定後即可查詢課表、堂數與停課。'
        return [_card(f'{note}\n綁定請點：{url}', dict(
            type='bubble', body=dict(type='box', layout='vertical', paddingAll='18px', contents=[_t('尚未綁定學員', size='lg', weight='bold'), _t(note, color=MUTED, margin='md')]),
            footer=dict(type='box', layout='vertical', paddingAll='14px', contents=[_button('綁定 LINE', url)])))]
    out = []
    for l in rows[:MAX_REPLY]:
        blocks, empty = dict(week=week_blocks, left=left_blocks, stop=stop_blocks)[what](l)
        link, text = None, _plain(what, l, blocks, empty)
        if K.is_open() and len(rows) == 1 and l['student_id']:
            link = ('方案明細' if what == 'left' else '前往課程頁', f"{_site()}/classes/{l['student_id']}" + ('/profile/plans' if what == 'left' else ''))
            text += '\n\n詳細內容：' + link[1]
        out.append(_card(text, _bubble(what, l, blocks, empty, link)))
    return out


def _reply(token, pairs):
    """回覆；LINE 不收卡片格式時改傳純文字，學員一定收得到內容。"""
    try:
        bot_send('POST', '/v2/bot/message/reply', dict(replyToken=token, messages=[c for c, _x in pairs]))
    except LineError as e:
        if e.code != 400:
            raise
        K._['app'].logger.warning('LINE 卡片未送出，改傳文字：%s', e.message)
        bot_send('POST', '/v2/bot/message/reply', dict(replyToken=token, messages=[dict(type='text', text=x) for _c, x in pairs]))


def _menu_body():
    w, h = MENU_SIZE
    acts = [dict(type='postback', data=MENU_KEY + k, displayText=nm) for k, nm in MENU] + [dict(type='uri', label=MENU_LINK[0], uri=_site() + MENU_LINK[1])]
    n = len(acts)
    xs = [round(w * i / n) for i in range(n + 1)]
    return dict(size=dict(width=w, height=h), selected=True, name='官網查詢選單', chatBarText='查詢選單',
                areas=[dict(bounds=dict(x=xs[i], y=0, width=xs[i + 1] - xs[i], height=h), action=a) for i, a in enumerate(acts)])


def menu_now():
    """目前對所有好友顯示的選單代號（只查得到用 API 設定的；在官方帳號後台做的查不到）。"""
    try:
        return bot_get('/v2/bot/user/all/richmenu').get('richMenuId', '')
    except LineError as e:
        if e.code == 404:
            return ''
        raise


def menu_info():
    """設定頁用：{on, other}，other 是別的系統設定的選單名稱與按鈕。"""
    now = menu_now()
    ours = _setting('line_menu')
    other = None
    if now and now != ours:
        m = bot_get('/v2/bot/richmenu/' + now)
        other = dict(name=m.get('name', ''), items=[(a.get('action') or {}).get('label') or (a.get('action') or {}).get('displayText') or (a.get('action') or {}).get('text')
                                                   or (a.get('action') or {}).get('uri') or '按鈕' for a in m.get('areas', [])])
    return dict(on=bool(ours and now == ours), other=other)


def menu_on():
    """建立選單、上傳圖片、設成預設。中途失敗就刪掉新建的，原本的選單不動。"""
    now, ours = menu_now(), _setting('line_menu')
    with open(os.path.join(K._['app'].static_folder, 'images', 'line_menu.png'), 'rb') as f:
        img = f.read()
    new = bot_send('POST', '/v2/bot/richmenu', _menu_body())['richMenuId']
    try:
        bot_call('POST', f'https://api-data.line.me/v2/bot/richmenu/{new}/content', img, 'image/png')
        bot_call('POST', f'{API}/v2/bot/user/all/richmenu/{new}')
    except LineError:
        _menu_delete(new)
        raise
    _save_settings(line_menu=new, line_menu_old=_setting('line_menu_old') if now and now == ours else now)
    if ours:
        _menu_delete(ours)


def menu_off():
    """還原成原本的選單；原本沒有就取消預設。"""
    ours, old = _setting('line_menu'), _setting('line_menu_old')
    if ours and menu_now() == ours:
        try:
            bot_call(*(('POST', f'{API}/v2/bot/user/all/richmenu/{old}') if old else ('DELETE', f'{API}/v2/bot/user/all/richmenu')))
        except LineError as e:
            if not old or e.code not in (400, 404):
                raise
            bot_call('DELETE', f'{API}/v2/bot/user/all/richmenu')      # 原本的選單已被刪除
    if ours:
        _menu_delete(ours)
    _save_settings(line_menu='', line_menu_old='')


def _menu_delete(mid):
    try:
        bot_call('DELETE', f'{API}/v2/bot/richmenu/{mid}')
    except LineError as e:
        K._['app'].logger.warning('LINE 舊選單未刪除：%s %s', e.code, e.message)


def _relay(url, raw, headers):
    """轉給舊系統（檢查程式會換掉它）。回 HTTP 狀態碼，連不上是 0。"""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=raw, headers=headers, method='POST'), timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (OSError, ValueError):
        return 0


def _forward(url, raw, headers):
    code = _relay(url, raw, headers)
    if code == 0 or code >= 500:
        time.sleep(2)
        code = _relay(url, raw, headers)
    if not 200 <= code < 300:
        K._['app'].logger.warning('LINE 訊息轉給舊系統失敗：%s', code or '連不上')


def _handle(mine):
    for token, uid, code in mine:
        try:
            if code.startswith(MENU_KEY):
                pairs = answer(code[len(MENU_KEY):], uid)
            else:
                pairs = [(dict(type='text', text=x), x) for x in [_use_code(code, uid)] if x]
            if pairs and token:
                _reply(token, pairs)
        except Exception as e:      # noqa: BLE001 一則出錯不影響其他則
            K._['app'].logger.warning('LINE 訊息處理出錯：%r', e)


@pub.route('/line/webhook', methods=['POST'])
def webhook():
    if (request.content_length or 0) > 2_000_000:
        abort(413)
    raw, sign, secret = request.get_data(), request.headers.get('X-Line-Signature', ''), config()['bot_secret']
    good = base64.b64encode(hmac.new(secret.encode(), raw, hashlib.sha256).digest()).decode()
    if not secret or not hmac.compare_digest(good.encode(), sign.encode('utf-8', 'replace')):
        abort(400)
    try:
        events = json.loads(raw).get('events') or []
    except (ValueError, AttributeError):
        abort(400)
    mine, other = [], False
    for e in events:
        src, msg = e.get('source') or {}, e.get('message') or {}
        m = CODE_RE.search(msg.get('text') or '') if e.get('type') == 'message' and msg.get('type') == 'text' and src.get('type') == 'user' else None
        data = str((e.get('postback') or {}).get('data') or '') if e.get('type') == 'postback' else ''
        if m and UID.match(src.get('userId') or ''):
            mine.append((e.get('replyToken'), src['userId'], m.group(1)))
        elif data.startswith(MENU_KEY):      # 本站的查詢選單，不轉給舊系統
            if data[len(MENU_KEY):] in dict(MENU) and src.get('type') == 'user' and UID.match(src.get('userId') or ''):
                mine.append((e.get('replyToken'), src['userId'], data))
        else:
            other = True
    # LINE 要求盡快回應，處理與轉送都放到背景
    if mine:
        _pool.submit(_handle, mine)
    url = _setting('line_forward')
    if other and url:      # 內容與簽章原封不動，舊系統才驗得過
        _pool.submit(_forward, url, raw, {'Content-Type': request.headers.get('Content-Type', 'application/json'), 'X-Line-Signature': sign,
                                          'User-Agent': 'LineBotWebhook/2.0'})
    return 'OK'


def _save_settings(**kw):
    with K.Tx() as c:
        for k, v in kw.items():
            c.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)', (k, v))


def hook_info():
    """LINE 那邊目前設定的 webhook：(網址, 是否啟用)。"""
    try:
        d = bot_get('/v2/bot/channel/webhook/endpoint')
    except LineError as e:
        if e.code == 404:      # 沒設定過
            return '', False
        raise
    return d.get('endpoint', ''), bool(d.get('active'))


def hook_on():
    """把官方帳號的 webhook 接到本站，原本的網址記下來繼續轉送。先請 LINE 測試連得到本站，失敗就不更動。"""
    ours, (now, active) = hook_url(), hook_info()
    d = bot_send('POST', '/v2/bot/channel/webhook/test', dict(endpoint=ours))
    if not d.get('success'):
        raise LineError(d.get('statusCode', 0), 'LINE 連不到本站：' + str(d.get('reason', '')))
    b = bot_get('/v2/bot/info')
    old = _setting('line_forward') if now == ours else now
    _save_settings(line_forward=old, line_basic=b.get('basicId', ''), line_oa=b.get('displayName', ''))
    if now != ours:
        bot_send('PUT', '/v2/bot/channel/webhook/endpoint', dict(endpoint=ours))
    _save_settings(line_hook='1')
    return active


def hook_off():
    """還原成原本的網址。"""
    if _setting('line_menu'):      # 按鈕要靠 webhook 才會回覆
        menu_off()
    old = _setting('line_forward')
    if old and hook_info()[0] == hook_url():
        bot_send('PUT', '/v2/bot/channel/webhook/endpoint', dict(endpoint=old))
    _save_settings(line_hook='0')


# ---------------------------------------------------------------------------
# LINE 登入與綁定（LINE Login v2.1）
# ---------------------------------------------------------------------------

def _callback():
    import school_site
    return school_site.base_url().rstrip('/') + url_for('line.callback')


def _go(purpose):
    cfg = config()
    if not login_ready(cfg):
        abort(404)
    st = dict(purpose, state=secrets.token_urlsafe(24), nonce=secrets.token_urlsafe(24), at=time.time())
    session['line_oauth'] = st
    return redirect('https://access.line.me/oauth2/v2.1/authorize?' + urllib.parse.urlencode(dict(
        response_type='code', client_id=cfg['login_id'], redirect_uri=_callback(), state=st['state'], nonce=st['nonce'],
        scope='openid profile', bot_prompt='aggressive'), quote_via=urllib.parse.quote))


def _identity(code, nonce):
    """用授權碼換身分，並請 LINE 驗證 ID token。回 (User ID, 顯示名稱)。"""
    cfg = config()
    d = _form(API + '/oauth2/v2.1/token', grant_type='authorization_code', code=code, redirect_uri=_callback(),
              client_id=cfg['login_id'], client_secret=cfg['login_secret'])
    p = _form(API + '/oauth2/v2.1/verify', id_token=d.get('id_token', ''), client_id=cfg['login_id'], nonce=nonce)
    if p.get('aud') != cfg['login_id'] or p.get('nonce') != nonce or not UID.match(p.get('sub', '')):
        raise LineError(400, 'ID token 不正確')
    return p['sub'], p.get('name', '')


def _done(title, text, ok=True):
    return render_template('line_done.html', title=title, text=text, ok=ok)


def accounts_of(line_id):
    """這個 LINE 可以登入哪些學生帳號（家長可能綁了兩個孩子）。"""
    import accounts
    ids = {r['sid'] for r in K.q('SELECT COALESCE(l.student_id, k.student_id) sid FROM line_links k LEFT JOIN learners l ON l.id=k.learner_id '
                                 'WHERE k.line_id=? AND k.removed_at IS NULL', (line_id,)) if r['sid']}
    rows = [accounts._['db'].session.get(accounts._['Student'], i) for i in sorted(ids)]
    return [s for s in rows if s and s.status not in ('demo', 'disabled', 'rejected')]


def _login_as(st):
    import accounts
    session['student_id'], session['student_pw'] = st.id, accounts.pw_tag(st)
    session.permanent = True
    g.pop('login_student', None)
    return redirect(accounts.home_url(st) if accounts.cls_usable(st) else url_for('accounts.status'))


@pub.route('/line/login')
def login():
    if not login_on():
        abort(404)
    return _go(dict(do='login'))


@pub.route('/line/connect')
def connect():
    """已登入的學生在「個人資料」綁定自己的 LINE。"""
    import accounts
    st = accounts.current_student()
    if not st:
        session['line_want'] = time.time()      # 登入後接著綁定（accounts.login 會帶回來）
        flash('請先登入，登入後即可綁定 LINE。', 'warn')
        return redirect(url_for('accounts.login'))
    session.pop('line_want', None)
    if login_ready():
        return _go(dict(do='connect', sid=st.id))
    if not hook_ready() or st.status == 'demo':
        abort(404)
    l = K.learner_of_student(st)
    return _message_page(st.display_name, l['id'] if l else None, st.id)


def wants_connect():
    """學生是從共用綁定連結來登入的：登入後帶回綁定頁。"""
    return time.time() - session.pop('line_want', 0) < 1800 and can_bind()


@pub.route('/line/bind/<token>', methods=['GET', 'POST'])
def bind_page(token):
    l = read_bind_token(token)
    if not l or not can_bind():
        return _done('連結已失效', '此綁定連結已使用過或超過 7 天，請向櫃台索取新的連結。', ok=False), 410
    if not login_ready():
        return _message_page(l['name'], l['id'], l['student_id'])
    if request.method == 'POST':      # 按了才前往 LINE：通訊軟體自動預覽連結時不會用掉
        return _go(dict(do='bind', token=token))
    return render_template('line_bind.html', name=l['name'])


@pub.route('/line/callback')
def callback():
    st = session.pop('line_oauth', None)
    if not st or not secrets.compare_digest(st['state'], request.args.get('state', '')) or time.time() - st['at'] > 900:
        return _done('操作逾時', '請回到原本的頁面重新操作一次。', ok=False), 400
    if request.args.get('error') or not request.args.get('code'):
        return _done('尚未完成', '您已取消 LINE 授權，未進行任何變更。', ok=False)
    try:
        uid, name = _identity(request.args['code'], st['nonce'])
    except LineError as e:
        K._['app'].logger.warning('LINE 登入失敗：%s %s', e.code, e.message)
        return _done('LINE 驗證失敗', '請稍後再試一次；若持續發生請洽櫃台。', ok=False), 502
    if st['do'] == 'bind':
        l = read_bind_token(st['token'])
        if not l:
            return _done('連結已失效', '此綁定連結已使用過或超過 7 天，請向櫃台索取新的連結。', ok=False), 410
        with K.Tx() as c:
            bind(c, uid, name, learner_id=l['id'], student_id=l['student_id'], source='綁定連結', by='學生')
        return _done('LINE 綁定完成', f"{l['name']} 同學，之後的上課與扣課通知會傳到此 LINE。請保持補習班官方帳號為好友，封鎖後將無法收到通知。")
    if st['do'] == 'connect':
        import accounts
        me = accounts.current_student()
        if not me or me.id != st['sid']:
            return redirect(url_for('accounts.login'))
        l = K.learner_of_student(me)
        with K.Tx() as c:
            bind(c, uid, name, learner_id=l['id'] if l else None, student_id=me.id, source='學生綁定', by='學生')
        return _done('LINE 綁定完成', '之後的上課與扣課通知會傳到此 LINE。請保持補習班官方帳號為好友，封鎖後將無法收到通知。')
    if not login_on():
        abort(404)
    rows = accounts_of(uid)
    if len(rows) == 1:
        return _login_as(rows[0])
    if rows:
        session['line_pick'] = dict(ids=[s.id for s in rows], at=time.time())
        return redirect(url_for('line.pick'))
    session['line_pending'] = dict(uid=uid, name=name, at=time.time())
    flash('此 LINE 尚未綁定。請先以電子郵件登入一次，登入後會自動綁定，之後即可使用 LINE 登入。', 'warn')
    return redirect(url_for('accounts.login'))


@pub.route('/line/pick', methods=['GET', 'POST'])
def pick():
    import accounts
    p = session.get('line_pick')
    if not p or time.time() - p['at'] > 600:
        return redirect(url_for('accounts.login'))
    rows = [s for s in (accounts._['db'].session.get(accounts._['Student'], i) for i in p['ids']) if s]
    if request.method == 'POST':
        accounts._check_csrf()
        s = next((s for s in rows if s.id == request.form.get('id', type=int)), None)
        if not s:
            abort(400)
        session.pop('line_pick')
        return _login_as(s)
    return render_template('line_pick.html', rows=rows, csrf=accounts._csrf())


def claim_pending(st):
    """學生用電子郵件登入成功後，把剛才 LINE 登入過的帳號綁上去（accounts.login 呼叫）。"""
    p = session.pop('line_pending', None)
    if not p or time.time() - p['at'] > 1800 or not login_on() or st.status == 'demo':
        return
    l = K.learner_of_student(st)
    with K.Tx() as c:
        bind(c, p['uid'], p['name'], learner_id=l['id'] if l else None, student_id=st.id, source='LINE 登入', by='學生')


# ---------------------------------------------------------------------------
# 後台
# ---------------------------------------------------------------------------

def read_ids(text):
    """匯入名單：每行「學號,LINE User ID」，也可以直接貼 Excel 的兩欄。回 (可匯入 [(學員, User ID)], 問題 [(行號, 原因)])。"""
    rows, bad, seen = [], [], set()
    by_no = {}
    for r in K.q("SELECT * FROM learners WHERE student_no<>'' AND status<>'demo'"):
        by_no.setdefault(r['student_no'].strip().upper(), []).append(r)
    dialect = 'excel-tab' if '\t' in text else 'excel'
    for i, cols in enumerate(csv.reader(io.StringIO(text.lstrip('\ufeff')), dialect), 1):
        cols = [x.strip() for x in cols]
        if not any(cols):
            continue
        uid = next((x for x in cols if UID.match(x)), '')
        no = next((x for x in cols if x and x != uid), '')
        if not uid:
            if i > 1:
                bad.append((i, '沒有正確的 LINE User ID（U 開頭共 33 碼）'))
            continue
        ls = by_no.get(no.upper(), [])
        if len(ls) != 1:
            bad.append((i, '學號對到多位學員' if ls else '找不到這個學號'))
        elif (ls[0]['id'], uid) not in seen:
            seen.add((ls[0]['id'], uid))
            rows.append((ls[0], uid))
    return rows, bad


def probe(rows, n=20):
    """向 LINE 查前幾筆是不是這個官方帳號看得到的好友。回 (查幾筆, 查得到幾筆)。"""
    ids = list(dict.fromkeys(u for _l, u in rows))
    ids = ids[::max(1, len(ids) // n)][:n]
    hit = 0
    for u in ids:
        try:
            bot_get('/v2/bot/profile/' + u)
            hit += 1
        except LineError as e:
            if e.code != 404:
                raise
    return len(ids), hit


@K.bp.route('/admin/classes/line', methods=['GET', 'POST'], endpoint='line_page')
@K.staff_only
def line_page():
    own = admin.is_owner()
    here = redirect(url_for('cls.line_page'))
    preview = None
    if request.method == 'POST':
        if not own:
            abort(403)
        act = request.form.get('action')
        if act == 'config':
            cfg = config()
            for k in ('bot_id', 'login_id'):
                v = request.form.get(k, '').strip()
                if v and not re.fullmatch(r'\d{6,15}', v):
                    flash('Channel ID 是一串數字，請確認後重新填寫', 'warn')
                    return here
                cfg[k] = v
            for k in ('bot_secret', 'login_secret'):
                v = request.form.get(k, '').strip()
                if v and not re.fullmatch(r'[0-9a-f]{32}', v):
                    flash('Channel secret 是 32 碼英數字，請確認後重新填寫', 'warn')
                    return here
                cfg[k] = v or cfg[k]      # 留空＝不變
            save_config(cfg)
            admin.log_action('LINE：修改連線設定', '')
            flash('已儲存設定', 'ok')
        elif act in ('hook_on', 'hook_off'):
            if not bot_ready():
                flash('請先填寫 Messaging API 的連線設定', 'warn')
                return here
            try:
                if act == 'hook_on':
                    active = hook_on()
                    flash('已啟用傳訊息綁定' + ('' if active else '。官方帳號的 Webhook 目前為關閉，請至官方帳號後台「設定 › 回應設定」開啟'), 'ok' if active else 'warn')
                else:
                    hook_off()
                    flash('已停用傳訊息綁定，Webhook 已還原為原本的網址', 'ok')
                admin.log_action('LINE：' + ('啟用' if act == 'hook_on' else '停用') + '傳訊息綁定', '')
            except LineError as e:
                flash(f"未能完成，LINE 回應 {e.code or '無法連線'} {e.message}".strip(), 'warn')
        elif act in ('menu_on', 'menu_off'):
            if not hook_ready():
                flash('請先啟用傳訊息綁定', 'warn')
                return here
            try:
                menu_on() if act == 'menu_on' else menu_off()
                flash('已開啟查詢選單，好友重新開啟聊天室後即可看到' if act == 'menu_on' else '已關閉查詢選單，並還原為原本的選單', 'ok')
                admin.log_action('LINE：' + ('開啟' if act == 'menu_on' else '關閉') + '查詢選單', '')
            except LineError as e:
                flash(f"未能完成，LINE 回應 {e.code or '無法連線'} {e.message}".strip(), 'warn')
        elif act == 'switch':
            kind = request.form.get('kind')
            if kind not in dict((k, 1) for k, _n, _d in KINDS):
                abort(400)
            on = request.form.get('on') == '1'
            if on and not (login_ready() if kind == 'login' else bot_ready()):
                flash('請先填寫下方的連線設定', 'warn')
                return here
            with K.Tx() as c:
                c.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)', ('line_' + kind, '1' if on else '0'))
            admin.log_action('LINE：' + ('開啟' if on else '關閉'), KIND_NAMES[kind])
            flash(f"已{'開啟' if on else '關閉'}{KIND_NAMES[kind]}", 'ok')
        elif act in ('check', 'import'):
            text = request.form.get('ids', '')[:400000]
            rows, bad = read_ids(text)
            try:
                asked, hit = probe(rows) if rows else (0, 0)
            except LineError as e:
                flash(f'無法向 LINE 查詢（{e.code or "連線失敗"}），請確認連線設定後再試', 'warn')
                return here
            if act == 'import' and hit:
                with K.Tx() as c:
                    n = sum(bind(c, u, learner_id=l['id'], student_id=l['student_id'], source='舊系統匯入') for l, u in rows)
                admin.log_action('LINE：匯入舊系統綁定', f'{n} 筆')
                flash(f'已匯入 {n} 筆綁定' + (f'，{len(rows) - n} 筆先前已綁定' if len(rows) > n else ''), 'ok')
                return here
            preview = dict(text=text, rows=rows, bad=bad, asked=asked, hit=hit)
        if not preview:
            return here
    cfg = config()
    info = hook = menu = None
    if own and bot_ready(cfg):
        try:
            b, qt, used = bot_get('/v2/bot/info'), bot_get('/v2/bot/message/quota'), bot_get('/v2/bot/message/quota/consumption')
            info = dict(name=b.get('displayName', ''), basic=b.get('basicId', ''), quota=qt.get('value') if qt.get('type') == 'limited' else None,
                        used=used.get('totalUsage', 0))
            ep, active = hook_info()
            hook = dict(ours=ep == hook_url(), active=active, forward=_setting('line_forward') if ep == hook_url() else ep)
            menu = menu_info()
        except LineError as e:
            info = dict(error=f"LINE 回應 {e.code or '無法連線'} {e.message}".strip())
    n = K.q1("SELECT COUNT(*) n FROM learners WHERE status='active' AND created_by<>?", (K.TEST_BY,))['n']
    linked = K.q1("SELECT COUNT(DISTINCT l.id) n FROM learners l JOIN line_links k ON k.removed_at IS NULL AND (k.learner_id=l.id OR k.student_id=l.student_id) "
                  "WHERE l.status='active'")['n']
    box = [r for r in K.q('SELECT o.*, l.name, l.student_no, l.branch FROM line_outbox o JOIN learners l ON l.id=o.learner_id ORDER BY o.id DESC LIMIT 100') if K.learner_ok(r)]
    return render_template('classes/line.html', own=own, cfg=cfg, info=info, kinds=[(k, nm, d, switch(k)) for k, nm, d in KINDS], n=n, linked=linked,
                           box=box, kind_names=KIND_NAMES, status=STATUS, preview=preview, callback=_callback(), login_url=_callback().replace('/line/callback', '/line/login'), bot_ready=bot_ready(cfg), login_ready=login_ready(cfg),
                           hook=hook, menu=menu, hook_ready=hook_ready(cfg), connect_url=_callback().replace('/line/callback', '/line/connect'))


@K.bp.route('/admin/classes/learner/<int:lid>/line', methods=['POST'], endpoint='line_learner')
@K.staff_only
def line_learner(lid):
    l = K.learner(lid)
    if not l or not K.learner_ok(l):
        abort(404)
    if request.form.get('action') == 'unbind':
        with K.Tx() as c:
            ok = unbind(c, request.form.get('link', type=int), lid)
        flash('已解除 LINE 綁定' if ok else '找不到這筆綁定', 'ok' if ok else 'warn')
    elif request.form.get('action') == 'test' and bot_ready():
        with K.Tx() as c:
            n = queue(c, lid, 'test', f't:{uuid.uuid4()}', f"【測試訊息】\n{l['name']} 同學您好，此為驅勢英日韓的 LINE 通知測試，無須回覆。", hold=0)
        flash('測試訊息約一分鐘內送達，結果請至「LINE 通知」查看' if n else '此學員尚未綁定 LINE', 'ok' if n else 'warn')
    return redirect(url_for('cls.learner_page', lid=lid) + '#line')


def learner_card(l):
    """學員頁的 LINE 卡片。"""
    return dict(links=links_of(l['id']), url=bind_url(l['id']) if can_bind() else '', ready=bot_ready())


def needs_bind(st):
    """主頁要不要顯示「綁定 LINE」：可以綁定、不是示範帳號，而且還沒綁過（用帳號或用學員資料綁的都算綁過）。"""
    if not st or st.status == 'demo' or not can_bind():
        return False
    return not K.q1('SELECT 1 x FROM line_links WHERE removed_at IS NULL AND (student_id=? OR learner_id IN (SELECT id FROM learners WHERE student_id=?))', (st.id, st.id))


def init_db():
    c = K.conn()
    c.executescript(SCHEMA)
    c.commit()
    c.close()


def register(app):
    """由 classes.register 在註冊藍圖之前呼叫。"""
    init_db()
    app.register_blueprint(pub)
    app.before_request(_start)
    app.jinja_env.globals['line_card'] = learner_card
    app.jinja_env.globals['line_login_on'] = login_on
    app.jinja_env.globals['line_can_bind'] = can_bind
    app.jinja_env.globals['line_links_of'] = links_of
    app.jinja_env.globals['line_needs_bind'] = needs_bind
