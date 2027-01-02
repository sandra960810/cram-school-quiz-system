"""打卡區（2026-12 使用者要求）：工作人員登入後台後，和「AI學習系統管理後台」並排的另一個區塊。

網址都在 /admin/hr 底下，要先用工作人員帳號登入（admin.py 的帳號）。
- 員工：第一次進來先「建檔」（依勞基法第 7 條工人名卡需要的資料；正職填完整、兼職少填學歷與畢業證書）→
  看內部公告並簽名 → GPS 打卡（要在自己任職校區的範圍內才算成功）、上班計時、休息開始／結束也計時 →
  日曆看每天工時 → 第一次填固定班表給管理者審核，之後要改（長期或某一天臨時）都要提出申請、管理者核准
- 打卡區管理者：擁有者（補習班經營者）一定是；其他帳號由擁有者在「打卡區設定」指定（預設 felicity.e）。
  管理者可以發公告、看誰簽了、看所有人的工時與修正打卡、審核排班、看員工資料（含證件照片）、設定校區座標與範圍

個資：
- 全部存在 instance/hr.db（獨立檔、不進 git；quiz.db 有進 git 所以不能放那裡），每日備份照 leads.db 的做法
- 身分證字號、身分證與畢業證書照片用 Fernet（AES）加密後才寫進硬碟，金鑰在 instance/hr_key.txt（不進 git，權限 600）
- 照片只有打卡區管理者能看，每次看都寫進操作紀錄（admin.log_action）；回應帶 no-store 不讓瀏覽器快取
"""
import base64
import hashlib
import json
import ipaddress
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from functools import wraps

from flask import (Blueprint, Response, make_response, abort, flash, jsonify, redirect, render_template, request, session,
                   url_for, current_app)

import admin

bp = Blueprint('hr', __name__, url_prefix='/admin/hr')
_ = {}
TW = timezone(timedelta(hours=8))
_lock = threading.Lock()

# 打卡區管理者的預設名單（擁有者一定是，不用列）。之後由擁有者在「打卡區設定」開關，存在 admin.json 帳號的 hr_admin
DEFAULT_HR_ADMINS = ('felicity.e',)
# 打卡區「全部權限」的帳號：和擁有者一樣一定是管理者，也能指定別人當打卡區管理者
# （2026-12 使用者要求「admin 帳號也能當打卡區管理員、有全部權限」）
HR_FULL_ACCOUNTS = ('admin',)
# 這些帳號自己的打卡不顯示更改標示（管理者修正、補登、原因、修改人），2027-01-02 使用者要求；
# 只是畫面不顯示，shifts 的 note／edited_by 與操作紀錄照樣保留
HIDE_EDIT_MARKS = ('admin',)

# 校區座標：2026-12 用 Google 地圖查 site_info.json 的地址得到的建築物位置。管理者可在「校區設定」修改
CAMPUS_COORDS = {
    'taipei': (25.0445831, 121.5148277),
    'taoyuan': (24.9902803, 121.3149936),
    'nankan': (25.0509093, 121.288831),
    'zhongli': (24.9554285, 121.2264626),
    'hsinchu': (24.8021608, 120.9720264),
}
DEFAULT_RADIUS = 150        # 公尺：離校區座標多遠以內算在校區
MAX_ACCURACY = 300          # 手機回報的定位誤差超過這個就不收（多半是用網路粗略定位）
ACCURACY_ALLOW = 50         # 定位誤差最多抵掉多少公尺（室內 GPS 會飄）
LONG_SHIFT = 16 * 3600      # 上班超過 16 小時還沒下班打卡，提醒管理者
WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日']
EMP_TYPES = {'full': '正職', 'part': '兼職（PT）'}
GENDERS = ['女', '男', '其他']
EDUCATION = ['國中', '高中職', '專科', '大學', '碩士', '博士']
FILE_KINDS = {'id_front': '身分證正面', 'id_back': '身分證反面', 'diploma': '最高學歷畢業證書'}
MAX_PHOTO = 8 * 1024 * 1024


# ---------------------------------------------------------------------------
# 時間
# ---------------------------------------------------------------------------

def now_ts():
    return int(time.time())


def tw(ts):
    return datetime.fromtimestamp(ts, TW)


def fmt(ts, f='%m/%d %H:%M'):
    return tw(ts).strftime(f) if ts else ''


def today_tw():
    return datetime.now(TW).date()


def hm(seconds):
    """秒數 → 「7 小時 30 分」"""
    seconds = max(0, int(seconds or 0))
    h, m = seconds // 3600, seconds % 3600 // 60
    return f'{h} 小時 {m} 分' if h else f'{m} 分'


def hours(seconds):
    return f'{max(0, seconds or 0) / 3600:.1f}'


def parse_local(value):
    """datetime-local 的值（台灣時間）→ epoch 秒"""
    try:
        return int(datetime.strptime(value, '%Y-%m-%dT%H:%M').replace(tzinfo=TW).timestamp())
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 資料庫與加密
# ---------------------------------------------------------------------------

def db_path():
    return os.path.join(_['app'].instance_path, 'hr.db')


def files_dir():
    return os.path.join(_['app'].instance_path, 'hr_files')


SCHEMA = """
CREATE TABLE IF NOT EXISTS campuses (slug TEXT PRIMARY KEY, lat REAL, lng REAL, radius INTEGER,
    address TEXT DEFAULT '', updated_by TEXT DEFAULT '', updated_at TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS profiles (username TEXT PRIMARY KEY, emp_type TEXT, name TEXT, gender TEXT, birthday TEXT,
    phone TEXT, national_id TEXT, address TEXT, education TEXT, school TEXT, emergency_name TEXT, emergency_phone TEXT,
    start_date TEXT, campus TEXT, created_at TEXT, updated_at TEXT, updated_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS files (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, kind TEXT, path TEXT,
    mime TEXT, size INTEGER, uploaded_at TEXT);
CREATE TABLE IF NOT EXISTS announcements (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, body TEXT,
    author TEXT, author_name TEXT, created_at INTEGER, archived INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS ann_signs (ann_id INTEGER, username TEXT, name TEXT, signed_at INTEGER, signature TEXT,
    PRIMARY KEY (ann_id, username));
CREATE TABLE IF NOT EXISTS shifts (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, campus TEXT,
    start_at INTEGER, end_at INTEGER, start_lat REAL, start_lng REAL, start_dist INTEGER,
    end_lat REAL, end_lng REAL, end_dist INTEGER, note TEXT DEFAULT '', edited_by TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS shifts_user ON shifts (username, start_at);
CREATE TABLE IF NOT EXISTS campus_networks (id INTEGER PRIMARY KEY AUTOINCREMENT, campus TEXT, ip TEXT, label TEXT DEFAULT '',
    added_by TEXT DEFAULT '', added_at TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS campus_beacons (id INTEGER PRIMARY KEY AUTOINCREMENT, campus TEXT, token_hash TEXT, label TEXT DEFAULT '',
    added_by TEXT DEFAULT '', added_at TEXT DEFAULT '', last_ip TEXT DEFAULT '', last_at INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS breaks (id INTEGER PRIMARY KEY AUTOINCREMENT, shift_id INTEGER, start_at INTEGER, end_at INTEGER);
CREATE TABLE IF NOT EXISTS schedules (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, kind TEXT, status TEXT,
    items TEXT, day TEXT DEFAULT '', effective TEXT DEFAULT '', reason TEXT DEFAULT '', submitted_at INTEGER,
    reviewed_by TEXT DEFAULT '', reviewed_at INTEGER, review_note TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS closures (campus TEXT, day TEXT, note TEXT DEFAULT '', added_by TEXT DEFAULT '', added_at INTEGER,
    PRIMARY KEY (campus, day));
CREATE TABLE IF NOT EXISTS roster_pubs (campus TEXT, month TEXT, at INTEGER, by TEXT DEFAULT '', PRIMARY KEY (campus, month));
CREATE TABLE IF NOT EXISTS roster_drafts (campus TEXT, username TEXT, day TEXT, items TEXT, reset INTEGER DEFAULT 0,
    by TEXT DEFAULT '', at INTEGER, PRIMARY KEY (campus, username, day));
CREATE TABLE IF NOT EXISTS roster_draft_closures (campus TEXT, day TEXT, closed INTEGER, note TEXT DEFAULT '',
    by TEXT DEFAULT '', at INTEGER, PRIMARY KEY (campus, day));
CREATE TABLE IF NOT EXISTS devices (username TEXT PRIMARY KEY, token_hash TEXT, ua TEXT DEFAULT '', bound_at TEXT DEFAULT '');
"""


def conn():
    os.makedirs(_['app'].instance_path, exist_ok=True)
    c = sqlite3.connect(db_path(), timeout=10)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    cols = {r['name'] for r in c.execute('PRAGMA table_info(schedules)')}
    for col, typ in (('leave_type', "TEXT DEFAULT ''"), ('leave_hours', 'REAL DEFAULT 0'),
                     ('overtime', 'INTEGER DEFAULT 0'), ('ot_hours', 'REAL DEFAULT 0')):
        if col not in cols:     # 假別、請假時數、加班與加班時數（2026-12 加上）
            c.execute(f'ALTER TABLE schedules ADD COLUMN {col} {typ}')
    scols = {r['name'] for r in c.execute('PRAGMA table_info(shifts)')}
    for col in ('start_ip', 'end_ip', 'start_net', 'end_net'):
        if col not in scols:    # 打卡時連的網路（2026-12 加上，辦公室網路驗證用）；_net 是 Wi-Fi／行動網路（只標示、不擋）
            c.execute(f"ALTER TABLE shifts ADD COLUMN {col} TEXT DEFAULT ''")
    if 'extra_campuses' not in {r['name'] for r in c.execute('PRAGMA table_info(profiles)')}:
        # 其他可以打卡的校區（2026-12 使用者要求：有的員工有時在台北、有時在桃園），JSON 陣列
        c.execute("ALTER TABLE profiles ADD COLUMN extra_campuses TEXT DEFAULT ''")
    have = {r['slug'] for r in c.execute('SELECT slug FROM campuses')}
    for slug, (lat, lng) in CAMPUS_COORDS.items():
        if slug not in have:
            c.execute('INSERT INTO campuses (slug, lat, lng, radius) VALUES (?, ?, ?, ?)', (slug, lat, lng, DEFAULT_RADIUS))
    # 排班表「確認公布」上線那個月（含）以前視為已公布，工作人員才不會突然看不到這個月的班；之後的月份要管理者按過才公布
    c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('roster_pub_base', ?)", (today_tw().strftime('%Y-%m'),))
    c.commit()
    return c


_fernet = None


def fernet():
    """個資加密用的金鑰（instance/hr_key.txt，不進 git）。第一次用時產生。"""
    global _fernet
    if _fernet is None:
        from cryptography.fernet import Fernet
        path = os.path.join(_['app'].instance_path, 'hr_key.txt')
        with _lock:
            try:
                with open(path, 'rb') as f:
                    key = f.read().strip()
            except OSError:
                key = b''
            if not key:
                key = Fernet.generate_key()
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, 'wb') as f:
                    f.write(key)
        _fernet = Fernet(key)
    return _fernet


def enc(text):
    return fernet().encrypt(text.encode('utf-8')).decode('ascii') if text else ''


def dec(token):
    if not token:
        return ''
    try:
        return fernet().decrypt(token.encode('ascii')).decode('utf-8')
    except Exception:   # 金鑰不對或資料壞掉：不要讓整頁掛掉
        return '（無法解密）'


def mask_id(nid):
    return nid[:2] + '＊' * 5 + nid[-3:] if len(nid) >= 6 else nid


# ---------------------------------------------------------------------------
# 校區
# ---------------------------------------------------------------------------

def site_campuses():
    path = os.path.join(_['app'].root_path, 'public_site', 'site_info.json')
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f).get('campuses') or []
    except (OSError, ValueError):
        return []


def campuses(c=None):
    """[{slug, name, label, address, lat, lng, radius}]，依官網校區順序。"""
    own = c is None
    c = c or conn()
    rows = {r['slug']: dict(r) for r in c.execute('SELECT * FROM campuses')}
    if own:
        c.close()
    out = []
    for s in site_campuses():
        r = rows.get(s['slug'], {})
        out.append(dict(slug=s['slug'], name=s.get('name', s['slug']), label=s.get('label') or s.get('name'),
                        address=r.get('address') or s.get('address', ''), lat=r.get('lat'), lng=r.get('lng'),
                        radius=r.get('radius') or DEFAULT_RADIUS, updated_by=r.get('updated_by', ''),
                        updated_at=r.get('updated_at', '')))
    return out


def campus_of(slug, c=None):
    return next((x for x in campuses(c) if x['slug'] == slug), None)


def distance_m(lat1, lng1, lat2, lng2):
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def client_ip():
    """員工手機對外的網路位址（Caddy 會把真正連線的 IP 放進 Cf-Connecting-Ip，訪客自己帶的會被蓋掉）。"""
    return admin.client_ip()


def same_network(a, b):
    """IPv4 要完全一樣；IPv6 看前 64 位元（同一個網路裡每台手機後半段不同）。"""
    try:
        x, y = ipaddress.ip_address(a), ipaddress.ip_address(b)
    except ValueError:
        return False
    if x.version != y.version:
        return False
    if x.version == 4:
        return x == y
    return int(x) >> 64 == int(y) >> 64


def campus_networks(c, slug=None):
    q = 'SELECT * FROM campus_networks' + (' WHERE campus = ?' if slug else '') + ' ORDER BY id'
    return [dict(r) for r in c.execute(q, (slug,) if slug else ())]


# 2026-12-09 使用者先說「晚點說，先不要用」，同一天又要「簡單的方法設定電腦」，所以開著；要關改成 False（設定頁不顯示、不能設定）
OFFICE_PC_ENABLED = True
BEACON_COOKIE = 'hr_office'
BEACON_EVERY = 120      # 辦公室電腦位址沒變時，隔幾秒才再寫一次資料庫


def campus_beacons(c, slug=None):
    """辦公室電腦（2026-12 主管要求「以連接網路為準」，但辦公室是浮動 IP）：管理者在校區一台不會帶走的電腦上按一次設定，
    那個瀏覽器存一個長期 cookie，之後它每次開網站就回報現在的對外位址，位址換了自動跟上。"""
    q = 'SELECT * FROM campus_beacons' + (' WHERE campus = ?' if slug else '') + ' ORDER BY id'
    return [dict(r) for r in c.execute(q, (slug,) if slug else ())]


def _beacon_hash(token):
    import hashlib
    return hashlib.sha256((token or '').encode()).hexdigest()


def beacon_ping():
    """帶著辦公室電腦 cookie 的請求：更新該校區辦公室現在的網路位址。回傳那筆設定（沒有就 None）。出錯不能影響網站。"""
    token = request.cookies.get(BEACON_COOKIE)
    if not token or len(token) > 100:
        return None
    try:
        c = conn()
        try:
            row = c.execute('SELECT * FROM campus_beacons WHERE token_hash = ?', (_beacon_hash(token),)).fetchone()
            if not row:
                return None
            ip, now = client_ip(), now_ts()
            try:
                if not ipaddress.ip_address((ip or '').strip()).is_global:
                    return dict(row)
            except ValueError:
                return dict(row)
            if ip != row['last_ip'] or now - (row['last_at'] or 0) >= BEACON_EVERY:
                c.execute('UPDATE campus_beacons SET last_ip = ?, last_at = ? WHERE id = ?', (ip, now, row['id']))
                c.commit()
                if ip != row['last_ip'] and row['last_ip']:
                    camp = campus_of(row['campus'], c)
                    admin.log_action('辦公室網路位址更新', f"{camp['label'] if camp else row['campus']}：{row['last_ip']} → {ip}（辦公室電腦自動回報）")
            return dict(row, last_ip=ip, last_at=now)
        finally:
            c.close()
    except Exception:
        return None


@bp.before_app_request
def _beacon_before():
    if request.cookies.get(BEACON_COOKIE) and not request.path.startswith('/static/'):
        beacon_ping()


@bp.route('/office')
def office_pc():
    """辦公室電腦開著的頁面：每 3 分鐘回報一次（頁面自己重新抓）。不用登入，只認 cookie。"""
    b = beacon_ping()
    camp = campus_of(b['campus']) if b else None
    if request.args.get('ping'):
        return jsonify(ok=bool(b), ip=b['last_ip'] if b else '', at=fmt(b['last_at'], '%H:%M') if b and b['last_at'] else '')
    resp = make_response(render_template('hr/office.html', b=b, camp=camp,
                                         at=fmt(b['last_at'], '%H:%M') if b and b['last_at'] else ''))
    resp.headers['Cache-Control'] = 'no-store'
    return resp


OFFICE_LINK_DAYS = 7


def _office_signer():
    from itsdangerous import URLSafeTimedSerializer
    return URLSafeTimedSerializer(current_app.secret_key, salt='hr-office-pc')


def office_link(slug):
    """設定連結（2026-12 使用者要求「簡單的方法設定電腦」）：管理者把連結傳給校區，同事在辦公室電腦點開、按一個按鈕就設定好，不用登入。7 天內有效。"""
    import school_site
    return (school_site.base_url() or 'https://www.tlc.tw').rstrip('/') + url_for('hr.office_setup', token=_office_signer().dumps(slug))


def add_beacon(c, camp, label, by):
    """把目前這個瀏覽器設成校區的辦公室電腦。回傳 (cookie 值, 錯誤訊息)。"""
    ip = client_ip()
    try:
        if not ipaddress.ip_address((ip or '').strip()).is_global:
            raise ValueError
    except ValueError:
        return None, '無法取得此電腦的網路位址，請重新整理後再試'
    token = secrets.token_urlsafe(32)
    old = request.cookies.get(BEACON_COOKIE)
    if old:     # 這台電腦原本設成別的校區：換掉
        c.execute('DELETE FROM campus_beacons WHERE token_hash = ?', (_beacon_hash(old),))
    c.execute('INSERT INTO campus_beacons (campus, token_hash, label, added_by, added_at, last_ip, last_at) '
              'VALUES (?, ?, ?, ?, ?, ?, ?)', (camp['slug'], _beacon_hash(token), label, by, admin._now(), ip, now_ts()))
    c.commit()
    admin.log_action(f"設定辦公室電腦（{camp['label']}：{ip}，{by}）")
    return token, ''


# ---------------------------------------------------------------------------
# 只能用自己的手機打卡（2026-12-09 使用者決定「綁定個人手機＋擋電腦」）
#   開關在「校區與設定」（settings 的 device_lock，預設開）。上下班打卡：電腦一律擋下；
#   每位員工第一次打卡成功的手機瀏覽器記下來（長期 cookie hr_dev，資料庫只存雜湊），之後只能用那支手機；
#   同一支手機不能綁兩個人（防代打卡）。換手機、清過瀏覽器資料時由打卡區管理者在設定頁重設。
# ---------------------------------------------------------------------------
DEVICE_COOKIE = 'hr_dev'
MOBILE_UA_RE = re.compile(r'Android|iPhone|iPad|iPod|Mobile', re.I)


def device_lock_on(c=None):
    return get_setting('device_lock', '1', c) != '0'


def _device_hash(token):
    return hashlib.sha256(('hr-dev|' + (token or '')).encode()).hexdigest()


def device_label(ua):
    ua = ua or ''
    kind = 'iPhone' if 'iPhone' in ua else 'iPad' if 'iPad' in ua else 'Android 手機' if 'Android' in ua else '手機'
    app = 'LINE' if 'Line/' in ua else 'Chrome' if ('CriOS' in ua or 'Chrome' in ua) else 'Safari' if 'Safari' in ua else '瀏覽器'
    return f'{kind}・{app}'


def device_check(c, username):
    """上下班打卡前檢查裝置。回傳 (可以嗎, 訊息, 要綁定的新代碼或 None)。"""
    if not device_lock_on(c):
        return True, '', None
    ua = request.headers.get('User-Agent') or ''
    if not MOBILE_UA_RE.search(ua):
        return False, '上下班打卡僅限使用個人手機，電腦無法打卡。請以個人手機開啟本網站後再行打卡。', None
    token = request.cookies.get(DEVICE_COOKIE) or ''
    row = c.execute('SELECT token_hash FROM devices WHERE username = ?', (username,)).fetchone()
    if row:
        if token and _device_hash(token) == row['token_hash']:
            return True, '', None
        return False, ('此裝置並非您綁定的打卡手機。請使用首次打卡時的手機與瀏覽器；'
                       '若已更換手機或清除瀏覽器資料，請洽打卡區管理者重設綁定。'), None
    if token and c.execute('SELECT 1 FROM devices WHERE token_hash = ?', (_device_hash(token),)).fetchone():
        return False, '此手機已綁定其他員工，無法代為打卡。請使用您本人的手機。', None
    return True, '', (token or secrets.token_urlsafe(32))


def set_beacon_cookie(resp, token):
    resp.set_cookie(BEACON_COOKIE, token, max_age=3 * 365 * 86400, httponly=True, samesite='Lax',
                    secure=request.is_secure or request.headers.get('X-Forwarded-Proto') == 'https')
    return resp


@bp.route('/office/setup/<token>', methods=['GET', 'POST'])
def office_setup(token):
    """設定連結點開的頁面：GET 只顯示確認（LINE 預覽抓連結不會誤設），按按鈕 POST 才設定。"""
    from itsdangerous import BadData
    if not OFFICE_PC_ENABLED:
        abort(404)
    try:
        slug = _office_signer().loads(token, max_age=OFFICE_LINK_DAYS * 86400)
    except BadData:
        slug = None
    camp = campus_of(slug) if slug else None
    error = ''
    if camp and request.method == 'POST':
        c = conn()
        try:
            cookie, error = add_beacon(c, camp, '用設定連結設定', '設定連結')
        finally:
            c.close()
        if cookie:
            return set_beacon_cookie(redirect(url_for('hr.office_pc')), cookie)
    resp = make_response(render_template('hr/office.html', b=None, camp=camp, setup=True, error=error, at=''))
    resp.headers['Cache-Control'] = 'no-store'
    return resp


def check_network(c, campus, ip=None):
    """辦公室網路驗證（2026-12 主管要求「進到辦公室才能打卡」）：校區登記過網路就要連著其中一個；沒登記過的校區不檢查。
    回傳 (成功?, 訊息)。"""
    nets = campus_networks(c, campus['slug'])
    pcs = campus_beacons(c, campus['slug'])
    if not nets and not pcs:
        return True, ''
    ip = ip or client_ip()
    if any(same_network(ip, n['ip']) for n in nets) or any(b['last_ip'] and same_network(ip, b['last_ip']) for b in pcs):
        return True, ''
    if pcs:
        return False, (f"請先連接{campus['label']}的辦公室 Wi-Fi 後再打卡（手機連接 Wi-Fi 即可，無須關閉行動網路）。"
                       "若已連接仍無法打卡：請先以辦公室電腦開啟本網站一次（辦公室網路位址變更時，辦公室電腦開啟網站後即自動更新），再重新打卡。"
                       "如有使用 VPN，請將 www.tlc.tw 設為不經 VPN；iPhone 請至 設定 → Wi‑Fi → 辦公室網路旁的 ⓘ → 關閉「限制 IP 位址追蹤」")
    return False, (f"請先連接{campus['label']}的辦公室 Wi-Fi 後再打卡（手機連接 Wi-Fi 即可，無須關閉行動網路）。"
                   "如有使用 VPN：請於 VPN App 將 www.tlc.tw 設為「不經 VPN／排除」，即無須每次關閉；"
                   "iPhone 的「iCloud 私密轉送」無須完全關閉，至 設定 → Wi‑Fi → 辦公室網路旁的 ⓘ → 關閉「限制 IP 位址追蹤」即可。"
                   "若仍無法打卡，請管理者至「校區與設定」重新登記網路")


AUTO_NET_LABEL = '自動記下'
AUTO_NET_KEEP = 10      # 每個校區自動記下的位址最多留幾個（舊的刪掉；管理者自己登記的不動）


def remember_network(c, campus, ip, user):
    """位址和登記的不同、但定位在校區範圍內打卡成功時，把這個位址記成該校區的網路。"""
    try:
        if not ipaddress.ip_address((ip or '').strip()).is_global:
            return
    except ValueError:
        return
    c.execute('INSERT INTO campus_networks (campus, ip, label, added_by, added_at) VALUES (?, ?, ?, ?, ?)',
              (campus['slug'], ip, AUTO_NET_LABEL, user['username'], now_ts()))
    old = c.execute('SELECT id FROM campus_networks WHERE campus = ? AND label = ? ORDER BY id DESC LIMIT -1 OFFSET ?',
                    (campus['slug'], AUTO_NET_LABEL, AUTO_NET_KEEP)).fetchall()
    for r in old:
        c.execute('DELETE FROM campus_networks WHERE id = ?', (r['id'],))
    admin.log_action('自動記下辦公室網路', f"{campus['label']} {ip}（{user['username']} 定位在範圍內打卡）")


def extra_slugs(prof):
    """員工資料裡「其他可以打卡的校區」的代號（不含任職校區）。"""
    try:
        v = json.loads((prof or {}).get('extra_campuses') or '[]')
    except ValueError:
        v = []
    return [x for x in v if isinstance(x, str) and x != (prof or {}).get('campus')] if isinstance(v, list) else []


def staff_campuses(prof, c=None, first=None):
    """這位員工可以打卡的校區（任職校區在最前面，再來是管理者另外勾的）。first：要排最前面的校區代號（下班時是上班打卡的那個校區）。"""
    if not prof:
        return []
    slugs = []
    for x in [first, prof.get('campus')] + extra_slugs(prof):
        if x and x not in slugs:
            slugs.append(x)
    return [x for x in (campus_of(sl, c) for sl in slugs) if x]


def work_campuses(username):
    """任職校區與管理者另外勾的校區的簡稱（例如 ['台北']）；還沒建檔回空的。線上協議書依校區限制用（agreements.my_campuses）。"""
    c = conn()
    try:
        r = c.execute('SELECT campus, extra_campuses FROM profiles WHERE username = ?', (username,)).fetchone()
        return [x['name'] for x in staff_campuses(dict(r), c)] if r else []
    finally:
        c.close()


def locate_campus(camps, data):
    """在可以打卡的校區裡找定位符合的那一個。回傳 (校區, 成功?, 距離, 訊息, lat, lng)；都不符合時回最近的那個校區的訊息。"""
    if not camps:
        return (None,) + check_location(None, data)
    tries = [(x,) + check_location(x, data) for x in camps]
    good = [t for t in tries if t[1]]
    if good:
        return min(good, key=lambda t: t[2])
    far = [t for t in tries if t[2] is not None]
    if far and len(camps) > 1:
        t = min(far, key=lambda t: t[2])
        names = '、'.join(x['label'] for x in camps)
        return (t[0], False, t[2], f"您目前不在可打卡的校區範圍內（{names}）。距離最近的是{t[0]['label']}，約 {t[2]} 公尺，"
                                   f"須在 {t[0]['radius']} 公尺範圍內方可打卡。請抵達校區後再打卡", t[4], t[5])
    return (far or tries)[0]


def check_location(campus, data):
    """回傳 (成功?, 距離公尺, 訊息, lat, lng)。"""
    try:
        lat, lng = float(data.get('lat')), float(data.get('lng'))
        acc = float(data.get('acc') or 0)
    except (TypeError, ValueError):
        return False, None, '未取得定位資料，請允許瀏覽器使用位置後再試一次', None, None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return False, None, '定位資料不正確', None, None
    if campus is None or campus['lat'] is None:
        return False, None, '您的任職校區尚未設定位置，請洽打卡區管理者於「校區與設定」設定', lat, lng
    if acc > MAX_ACCURACY:
        return False, None, f'定位誤差過大（約 {int(acc)} 公尺），請開啟手機的「精確位置」並移至窗邊後再試一次', lat, lng
    dist = distance_m(lat, lng, campus['lat'], campus['lng'])
    if dist - min(acc, ACCURACY_ALLOW) > campus['radius']:
        return False, int(dist), (f"您目前距離{campus['label']}約 {int(dist)} 公尺，須在 {campus['radius']} 公尺範圍內方可打卡。"
                                  f"請抵達校區後再打卡"), lat, lng
    return True, int(dist), '', lat, lng


# ---------------------------------------------------------------------------
# 權限
# ---------------------------------------------------------------------------

def me():
    return admin.current_user()


def is_hr_full(u=None):
    """打卡區全部權限：擁有者，以及 HR_FULL_ACCOUNTS 裡的帳號。"""
    u = me() if u is None else u
    if not u or not u.get('active') or u.get('status') == 'pending':
        return False
    if u.get('view_as'):      # 擁有者切到工作人員／老師視角時，看一般員工的打卡區
        return False
    return admin.is_owner(u) or u.get('username') in HR_FULL_ACCOUNTS


def is_hr_admin(u=None):
    u = me() if u is None else u
    if not u or not u.get('active') or u.get('status') == 'pending':
        return False
    if is_hr_full(u):
        return True
    if u.get('view_as'):
        return False
    if 'hr_admin' in u:
        return bool(u['hr_admin'])
    return u.get('username') in DEFAULT_HR_ADMINS


def has_user_data(username):
    """打卡區有沒有綁在這個帳號上的資料（更改登入帳號前檢查新帳號是乾淨的）。"""
    c = conn()
    try:
        return any(c.execute(f'SELECT 1 FROM {t} WHERE username = ? LIMIT 1', (username,)).fetchone()
                   for t in ('profiles', 'files', 'ann_signs', 'shifts', 'schedules'))
    finally:
        c.close()


def rename_user(old, new):
    """工作人員更改登入帳號時，把打卡區綁在舊帳號上的資料（員工資料、證件、打卡、排班、公告簽名）轉到新帳號。"""
    c = conn()
    try:
        for table in ('profiles', 'files', 'ann_signs', 'shifts', 'schedules', 'devices', 'roster_drafts'):
            c.execute(f'UPDATE {table} SET username = ? WHERE username = ?', (new, old))
        c.commit()
    finally:
        c.close()


def staff_accounts():
    """可以打卡的人：所有已開通、沒停用的工作人員帳號（擁有者除外，除非他也建了檔；教師不用打卡）。"""
    users = admin._load_users()
    owner = admin.owner_of(users)
    return {k: dict(u, username=k) for k, u in users.items()
            if u.get('active') and u.get('status') != 'pending' and k != owner and u.get('role') != 'teacher'}


def hr_login(view):
    """登入的工作人員都能用打卡區（唯讀人員也要打卡，所以這裡不擋他們送出表單）。"""
    @wraps(view)
    def wrapper(*a, **kw):
        u = me()
        if not u:
            return redirect(url_for('admin.login', next=request.full_path.rstrip('?')))
        if request.method == 'POST':
            token = request.form.get('csrf') or request.headers.get('X-CSRF')
            if not token or token != session.get('admin_csrf'):
                if request.is_json:
                    return jsonify(ok=False, msg='頁面已過期，請重新整理'), 400
                abort(400, description='表單已過期，請重新整理頁面後再次送出')
        if u.get('must_change'):
            return redirect(url_for('admin.change_password'))
        if u.get('role') == 'teacher':     # 教師不用打卡（2026-12-15 使用者要求）
            if request.is_json or request.method == 'POST':
                abort(403, description='教師帳號無須打卡')
            flash('教師帳號無須打卡。', 'warn')
            return redirect(url_for('admin.home'))
        return view(*a, **kw)
    return wrapper


def hr_admin_required(view):
    @wraps(view)
    @hr_login
    def wrapper(*a, **kw):
        if not is_hr_admin():
            abort(403, description='此頁面僅限打卡區管理者使用')
        return view(*a, **kw)
    return wrapper


def profile_of(username, c=None):
    own = c is None
    c = c or conn()
    r = c.execute('SELECT * FROM profiles WHERE username = ?', (username,)).fetchone()
    files = {f['kind']: dict(f) for f in c.execute(
        'SELECT * FROM files WHERE username = ? ORDER BY id', (username,))}
    if own:
        c.close()
    if not r:
        return None
    p = dict(r)
    p['national_id'] = dec(p.get('national_id'))
    p['files'] = files
    return p


def profile_required(view):
    """員工功能要先建檔。"""
    @wraps(view)
    @hr_login
    def wrapper(*a, **kw):
        if not profile_of(me()['username']):
            flash('首次使用打卡區，請先填寫員工資料（建檔）。', 'warn')
            return redirect(url_for('hr.onboarding'))
        return view(*a, **kw)
    return wrapper


@bp.app_context_processor
def _inject():
    return {'hr_annual_leave_on': ANNUAL_LEAVE_ON, 'hr_annual_leave': annual_leave, 'hr_fmt_hours': fmt_hours, 'hr_leave_types': LEAVE_TYPES, 'hr_is_admin': is_hr_admin, 'hr_roster': lambda: bool(me()) and bool(roster_slugs()), 'hr_is_owner': lambda: bool(me()) and admin.is_owner(me()), 'hr_hm': hm, 'hr_fmt': fmt, 'hr_weekdays': WEEKDAYS, 'hr_emp_types': EMP_TYPES}


# ---------------------------------------------------------------------------
# 建檔
# ---------------------------------------------------------------------------

TW_ID_RE = re.compile(r'^[A-Z][12890]\d{8}$')   # 身分證與新式居留證（第二碼 8、9）
TW_LETTERS = 'ABCDEFGHJKLMNPQRSTUVXYWZIO'        # 對應 10～35


def national_id_ok(nid):
    if not TW_ID_RE.match(nid):
        return False
    n = TW_LETTERS.index(nid[0]) + 10
    digits = [n // 10, n % 10] + [int(x) for x in nid[1:]]
    weights = [1, 9, 8, 7, 6, 5, 4, 3, 2, 1, 1]
    return sum(d * w for d, w in zip(digits, weights)) % 10 == 0


PHONE_RE = re.compile(r'^(09\d{8}|0\d{1,3}-?\d{6,8}(#\d+)?)$')


def required_fields(emp_type):
    base = ['name', 'gender', 'birthday', 'phone', 'national_id', 'address', 'emergency_name', 'emergency_phone',
            'campus']       # 到職日期不必填（2026-12-09 使用者要求）：沒填＝當現職員工、免上傳證件，特休等填了才算
    return base + ['education', 'school']   # 正職、兼職都要填學歷（2026-12-09 使用者要求「都要填學歷」）；畢業證書照片仍只有正職


# 證件照片（2026-12-09 使用者公告）：新進員工必須上傳身分證正反面（正職另加畢業證書）才能完成建檔；
# 現職員工（到職日期在 NEW_HIRE_FROM 之前）免上傳，要上傳也可以。PHOTO_UPLOAD 改成 False 就完全不收照片
PHOTO_UPLOAD = False            # 2026-12-10 使用者要求「身分證跟畢業證書上傳這些都拉掉」：建檔不再收證件照片（已上傳的管理者照樣看得到）
NEW_HIRE_FROM = '2026-12-10'    # 到職日期在這天（含）以後＝新進員工
PHOTO_REQUIRED = False          # 2026-12-09 使用者再改：新進員工上傳證件也不是必填（可以傳、不強制）；改回 True 新進員工就必傳


def is_new_hire(start_date):
    return bool(start_date) and start_date >= NEW_HIRE_FROM


def required_files(emp_type, start_date=''):
    if not PHOTO_UPLOAD or not PHOTO_REQUIRED or not is_new_hire(start_date):
        return []
    return ['id_front', 'id_back'] + (['diploma'] if emp_type == 'full' else [])


FIELD_NAMES = dict(name='姓名', gender='性別', birthday='出生日期', phone='手機', national_id='身分證字號', address='戶籍／通訊地址',
                   emergency_name='緊急聯絡人', emergency_phone='緊急聯絡人電話', start_date='到職日期', campus='任職校區',
                   education='最高學歷', school='學校與科系')


def sniff_image(data):
    if data[:3] == b'\xff\xd8\xff':
        return 'image/jpeg'
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def save_photo(c, username, kind, storage):
    data = storage.read(MAX_PHOTO + 1)
    if len(data) > MAX_PHOTO:
        return f'{FILE_KINDS[kind]}的照片檔案過大（上限 8MB）'
    mime = sniff_image(data)
    if not mime:
        return f'{FILE_KINDS[kind]}請上傳 JPG、PNG 或 WEBP 照片'
    os.makedirs(files_dir(), exist_ok=True)
    name = secrets.token_hex(16) + '.bin'
    fd = os.open(os.path.join(files_dir(), name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(fernet().encrypt(data))
    old = c.execute('SELECT path FROM files WHERE username = ? AND kind = ?', (username, kind)).fetchall()
    c.execute('DELETE FROM files WHERE username = ? AND kind = ?', (username, kind))
    c.execute('INSERT INTO files (username, kind, path, mime, size, uploaded_at) VALUES (?, ?, ?, ?, ?, ?)',
              (username, kind, name, mime, len(data), admin._now()))
    for o in old:   # 換照片時舊檔刪掉，不留個資
        try:
            os.remove(os.path.join(files_dir(), o['path']))
        except OSError:
            pass
    return None


def profile_form(username, existing, by_admin=False):
    """處理建檔表單（員工自己或管理者修改）。回傳 (錯誤, 表單值)。"""
    f = request.form
    vals = {k: (f.get(k) or '').strip()[:120] for k in FIELD_NAMES}
    vals['emp_type'] = f.get('emp_type') if f.get('emp_type') in EMP_TYPES else ''
    vals['national_id'] = vals['national_id'].upper()
    vals['phone'] = vals['phone'].replace(' ', '')
    vals['emergency_phone'] = vals['emergency_phone'].replace(' ', '')
    if not vals['emp_type']:
        return '請選擇正職或兼職', vals
    missing = [FIELD_NAMES[k] for k in required_fields(vals['emp_type']) if not vals[k]]
    if missing:
        return '請填寫：' + '、'.join(missing), vals
    if vals['gender'] not in GENDERS:
        return '請選擇性別', vals
    if vals['education'] and vals['education'] not in EDUCATION:
        return '請選擇最高學歷', vals
    if not national_id_ok(vals['national_id']):
        return '身分證字號格式不正確（例如 A123456789），請再次確認', vals
    for k in ('phone', 'emergency_phone'):
        if not PHONE_RE.match(vals[k]):
            return f'{FIELD_NAMES[k]}格式不正確（手機為 09 開頭 10 碼，市話請加區碼）', vals
    for k in ('birthday', 'start_date'):
        if k == 'start_date' and not vals[k]:
            continue
        try:
            datetime.strptime(vals[k], '%Y-%m-%d')
        except ValueError:
            return f'{FIELD_NAMES[k]}格式不正確', vals
    slugs = {x['slug'] for x in campuses()}
    if vals['campus'] not in slugs:
        return '請選擇任職校區', vals
    if by_admin:    # 其他可以打卡的校區只有管理者能勾；員工自己存資料時不動
        vals['extra_campuses'] = json.dumps([x for x in dict.fromkeys(f.getlist('extra_campuses'))
                                             if x in slugs and x != vals['campus']])
    have = (existing or {}).get('files', {})
    uploads = {k: (request.files.get(k) if PHOTO_UPLOAD else None) for k in FILE_KINDS}
    if not by_admin:
        lack = [FILE_KINDS[k] for k in required_files(vals['emp_type'], vals['start_date'])
                if k not in have and not (uploads[k] and uploads[k].filename)]
        if lack:
            return '請上傳照片：' + '、'.join(lack), vals
    if not by_admin and not f.get('consent'):
        return '請勾選同意個人資料蒐集說明', vals
    c = conn()
    try:
        for k, st in uploads.items():
            if st and st.filename:
                problem = save_photo(c, username, k, st)
                if problem:
                    c.rollback()
                    return problem, vals
        if existing and existing.get('campus') != vals['campus']:      # 協議書依任職校區限制（agreements.my_campuses），改了要查得到
            admin.log_action('修改任職校區', f"{username}：{existing.get('campus')} → {vals['campus']}")
        now = admin._now()
        row = dict(vals, national_id=enc(vals['national_id']), updated_at=now, updated_by=me()['username'])
        if existing:
            sets = ', '.join(f'{k} = ?' for k in row)
            c.execute(f'UPDATE profiles SET {sets} WHERE username = ?', list(row.values()) + [username])
        else:
            row.update(username=username, created_at=now)
            c.execute(f"INSERT INTO profiles ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
        c.commit()
    finally:
        c.close()
    return None, vals


@bp.route('/onboarding', methods=['GET', 'POST'])
@hr_login
def onboarding():
    u = me()
    existing = profile_of(u['username'])
    error = None
    vals = dict(existing or {}, name=(existing or {}).get('name') or u.get('name', ''))
    if request.method == 'POST':
        error, vals = profile_form(u['username'], existing)
        if not error:
            admin.log_action('打卡區建檔' if not existing else '修改自己的員工資料', u['username'])
            flash('員工資料已儲存。' if existing else '建檔完成，即日起可使用打卡功能。')
            return redirect(url_for('hr.home'))
    return render_template('hr/onboarding.html', vals=vals, existing=existing, error=error, by_admin=False,
                           campuses=campuses(), genders=GENDERS, education=EDUCATION, file_kinds=FILE_KINDS, photo_upload=PHOTO_UPLOAD, new_hire_from=NEW_HIRE_FROM if PHOTO_REQUIRED else '9999-12-31', photo_required=PHOTO_REQUIRED, extra=extra_slugs(vals),
                           target=u['username'])


# ---------------------------------------------------------------------------
# 打卡
# ---------------------------------------------------------------------------

def open_shift(c, username):
    return c.execute('SELECT * FROM shifts WHERE username = ? AND end_at IS NULL ORDER BY id DESC LIMIT 1',
                     (username,)).fetchone()


def breaks_of(c, shift_id):
    return [dict(b) for b in c.execute('SELECT * FROM breaks WHERE shift_id = ? ORDER BY start_at', (shift_id,))]


def shift_seconds(shift, brks, at=None):
    """(上班總秒數, 休息秒數, 實際工時秒數)"""
    end = shift['end_at'] or at or now_ts()
    total = max(0, end - shift['start_at'])
    rest = 0
    for b in brks:
        b_end = min(b['end_at'] or end, end)
        rest += max(0, b_end - max(b['start_at'], shift['start_at']))
    return total, rest, max(0, total - rest)


def state_of(c, username):
    s = open_shift(c, username)
    if not s:
        return {'on': False}
    brks = breaks_of(c, s['id'])
    on_break = next((b for b in brks if not b['end_at']), None)
    total, rest, work = shift_seconds(s, brks)
    return {'on': True, 'shift_id': s['id'], 'start_at': s['start_at'], 'campus': s['campus'],
            'on_break': bool(on_break), 'break_start': on_break['start_at'] if on_break else None,
            'rest_done': rest - (now_ts() - on_break['start_at'] if on_break else 0),
            'total': total, 'rest': rest, 'work': work, 'server_now': now_ts()}


@bp.route('/')
@hr_login
def home():
    u = me()
    prof = profile_of(u['username'])
    if not prof and not is_hr_admin(u):
        return redirect(url_for('hr.onboarding'))
    c = conn()
    try:
        st = state_of(c, u['username']) if prof else {'on': False}
        unsigned = unsigned_announcements(c, u['username']) if prof else []
        today = today_tw()
        today_rows = day_shifts(c, u['username'], today) if prof else []
        sched = my_schedule_for_day(c, u, prof, today) if prof else None
        camps = staff_campuses(prof, c, first=st.get('campus') if st.get('on') else None)
        camp = camps[0] if camps else None
        net = None      # None＝校區都沒登記網路；True／False＝現在有沒有連著（其中一個校區的）辦公室網路
        checked = [x for x in camps if campus_beacons(c, x['slug']) or campus_networks(c, x['slug'])]
        if checked:
            net = any(check_network(c, x)[0] for x in checked)
        # 可以打卡的校區都以辦公室電腦為準時才顯示「不能打卡」；有一個放寬就照放寬的說明
        strict = bool(camps) and all(campus_beacons(c, x['slug']) for x in camps)
        alerts = admin_alerts(c) if is_hr_admin(u) else None
        bal = leave_balance(c, u['username'], prof)
    finally:
        c.close()
    _c = conn()
    try:
        dev_lock = device_lock_on(_c)
        dev_bound = bool(_c.execute('SELECT 1 FROM devices WHERE username = ?', (u['username'],)).fetchone()) if dev_lock else False
    finally:
        _c.close()
    return render_template('hr/home.html', device_lock=dev_lock, device_bound=dev_bound, prof=prof, st=st, unsigned=unsigned, today_rows=today_rows,
                           map_points=shift_points(today_rows), bal=bal, accuracy_allow=ACCURACY_ALLOW,
                           today_work=sum(r['work'] for r in today_rows), sched=sched, camp=camp, camps=camps, alerts=alerts, net=net, net_strict=strict)


@bp.route('/clock', methods=['POST'])
@profile_required
def clock():
    """打卡 API：action＝in（上班）、out（下班）、break_start、break_end。上下班要 GPS 在校區範圍內。"""
    u = me()
    data = request.get_json(silent=True) or {}
    action = data.get('action')
    prof = profile_of(u['username'])
    c = conn()
    try:
        s = open_shift(c, u['username'])
        now = now_ts()
        bind = None
        if action in ('in', 'out'):
            # 下班打卡只看定位（2026-12-09 上線當晚全體下不了班）：上班中的人不管手機綁定、辦公室網路對不對得上，
            # 定位在校區範圍內就能下班，否則會卡在上班中。嚴格的檢查只放在上班打卡
            leaving = bool(s) and action == 'out'
            dev_ok, dev_msg, bind = device_check(c, u['username'])
            if not dev_ok and leaving:
                dev_ok, bind = True, None
            if not dev_ok:
                return jsonify(ok=False, msg=dev_msg, device=False)
            # 可以打卡的校區不只一個的員工（管理者在員工資料勾的）：定位符合哪個校區就算在那個校區打卡
            camp, ok, dist, msg, lat, lng = locate_campus(
                staff_campuses(prof, c, first=s['campus'] if s and action == 'out' else None), data)
            if not ok:
                return jsonify(ok=False, msg=msg, dist=dist)
            # 2026-12 使用者決定放寬：辦公室是浮動 IP、隔天位址就換了。位址對不上但定位在校區範圍內照樣可以打卡，
            # 並把新位址自動記下來（主要靠定位把關）
            net_ok = check_network(c, camp)[0]
            ip = client_ip()
            if not net_ok:
                if campus_beacons(c, camp['slug']) and not leaving:     # 有設辦公室電腦的校區以網路為準，不放寬（下班打卡除外）
                    return jsonify(ok=False, msg=check_network(c, camp)[1], net=False)
                if not campus_beacons(c, camp['slug']):
                    remember_network(c, camp, ip, u)
            if action == 'in':
                if s:
                    return jsonify(ok=False, msg='您目前已在上班中')
                c.execute('INSERT INTO shifts (username, campus, start_at, start_lat, start_lng, start_dist, start_ip, start_net) '
                          'VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (u['username'], camp['slug'], now, lat, lng, dist, ip, net_kind(data.get('net'))))
                msg = f"上班打卡成功（{fmt(now, '%H:%M')}，{camp['label']}）"
            else:
                if not s:
                    return jsonify(ok=False, msg='您尚未上班打卡')
                c.execute('UPDATE breaks SET end_at = ? WHERE shift_id = ? AND end_at IS NULL', (now, s['id']))
                c.execute('UPDATE shifts SET end_at = ?, end_lat = ?, end_lng = ?, end_dist = ?, end_ip = ?, end_net = ? WHERE id = ?',
                          (now, lat, lng, dist, ip, net_kind(data.get('net')), s['id']))
                c.commit()
                _t, _r, work = shift_seconds(dict(s, end_at=now), breaks_of(c, s['id']))
                msg = f"下班打卡成功（{fmt(now, '%H:%M')}），本段工時 {hm(work)}"
        elif action in ('break_start', 'break_end'):
            if not s:
                return jsonify(ok=False, msg='須先上班打卡方可開始休息')
            opened = c.execute('SELECT id FROM breaks WHERE shift_id = ? AND end_at IS NULL', (s['id'],)).fetchone()
            if action == 'break_start':
                if opened:
                    return jsonify(ok=False, msg='目前已在休息中')
                c.execute('INSERT INTO breaks (shift_id, start_at) VALUES (?, ?)', (s['id'], now))
                msg = f"休息開始（{fmt(now, '%H:%M')}）"
            else:
                if not opened:
                    return jsonify(ok=False, msg='目前不在休息中')
                c.execute('UPDATE breaks SET end_at = ? WHERE id = ?', (now, opened['id']))
                msg = f"休息結束（{fmt(now, '%H:%M')}），繼續計時"
        else:
            return jsonify(ok=False, msg='無法辨識的操作'), 400
        if bind:      # 第一次打卡成功：把這支手機記成本人的打卡手機
            c.execute('INSERT OR REPLACE INTO devices (username, token_hash, ua, bound_at) VALUES (?, ?, ?, ?)',
                      (u['username'], _device_hash(bind), (request.headers.get('User-Agent') or '')[:300], admin._now()))
            msg += '。已將此手機綁定為您的打卡手機'
        c.commit()
        resp = jsonify(ok=True, msg=msg, state=state_of(c, u['username']))
        if bind:
            resp.set_cookie(DEVICE_COOKIE, bind, max_age=3 * 365 * 86400, httponly=True, samesite='Lax',
                            secure=request.is_secure or request.headers.get('X-Forwarded-Proto') == 'https')
        return resp
    finally:
        c.close()


# ---------------------------------------------------------------------------
# 工時日曆
# ---------------------------------------------------------------------------

def day_bounds(d):
    start = int(datetime(d.year, d.month, d.day, tzinfo=TW).timestamp())
    return start, start + 86400


# 假別（勞動基準法、性別平等工作法、勞工請假規則）；請假時在「請假／改班」選（2026-12 使用者要求「請假可以選擇特休或其他假別」）
LEAVE_TYPES = ['特休', '事假', '病假', '生理假', '婚假', '喪假', '公假', '公傷病假', '產假', '陪產檢及陪產假', '家庭照顧假', '補休', '其他']
# 2026-12-28 使用者要求「特休時數先拉掉」：不顯示、不計算剩餘特休，也不因時數不足擋下申請（假別照樣可以選特休）；要恢復改成 True
ANNUAL_LEAVE_ON = False
DAY_HOURS = 8    # 特休一天以 8 小時計


def leave_used(c, username, start, end):
    """[start, end] 期間已核准＋等審核的特休時數。"""
    return float(c.execute(
        "SELECT COALESCE(SUM(leave_hours), 0) FROM schedules WHERE username = ? AND kind = 'temp' AND leave_type = '特休' "
        "AND status IN ('approved', 'pending') AND day >= ? AND day <= ?",
        (username, start.isoformat(), end.isoformat())).fetchone()[0] or 0)


def leave_balance(c, username, prof, day=None):
    """那一天所在年度的特休：annual_leave 再加 {hours, used, left}（時數）；兼職、還沒有特休或特休時數停用時回 None。"""
    if not ANNUAL_LEAVE_ON or not prof or prof.get('emp_type') != 'full':
        return None
    al = annual_leave(prof.get('start_date'), day)
    if not al or not al['days']:
        return None
    used = leave_used(c, username, al['from'], al['to'])
    return dict(al, hours=al['days'] * DAY_HOURS, used=used, left=al['days'] * DAY_HOURS - used)


def fmt_hours(h):
    """時數 → 「2 天 4 小時」（一天 8 小時）。"""
    h = round(float(h or 0) * 2) / 2
    d, r = divmod(h, DAY_HOURS)
    out = (f'{int(d)} 天' if d else '') + (f' {r:g} 小時' if r else '')
    return out.strip() or '0 小時'


def _add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    m += 1
    return date(y, m, min(d.day, monthrange(y, m)[1]))


def leave_days_for(months):
    """勞基法第 38 條：工作滿 months 個月時，這一年度的特休天數。"""
    if months < 6:
        return 0
    if months < 12:
        return 3
    years = months // 12
    if years < 2:
        return 7
    if years < 3:
        return 10
    if years < 5:
        return 14
    if years < 10:
        return 15
    return min(30, 15 + years - 9)      # 滿 10 年起每年加 1 天，最多 30 天


def annual_leave(start_date, today=None):
    """依到職日期算特休（週年制，2026-12 使用者要求「正職員工依勞基法根據年資拿特休」）。
    回傳 {days, from, to, next_from, next_days, seniority}；還沒滿 6 個月 days＝0。"""
    try:
        hire = date.fromisoformat(str(start_date))
    except (TypeError, ValueError):
        return None
    today = today or today_tw()
    if hire > today:
        return {'days': 0, 'from': None, 'to': None, 'next_from': _add_months(hire, 6), 'next_days': 3, 'seniority': '尚未到職'}
    months = (today.year - hire.year) * 12 + today.month - hire.month - (1 if today.day < hire.day else 0)
    # 這一年度從哪天開始：滿 6 個月、滿 1 年、滿 2 年…
    marks = [6] + [12 * k for k in range(1, 60)]
    cur = max([m for m in marks if m <= months], default=None)
    nxt = min(m for m in marks if m > months)
    y, mo = divmod(months, 12)
    seniority = (f'{y} 年 ' if y else '') + f'{mo} 個月'
    out = {'days': leave_days_for(months), 'next_from': _add_months(hire, nxt), 'next_days': leave_days_for(nxt),
           'seniority': seniority, 'from': None, 'to': None}
    if cur is not None:
        out['from'] = _add_months(hire, cur)
        out['to'] = _add_months(hire, nxt) - timedelta(days=1)
    return out


NET_LABELS = {'wifi': 'Wi-Fi', 'cellular': '疑似行動網路', 'other': '其他網路', '': '無法判斷網路'}


def net_kind(v):
    """打卡時瀏覽器回報的連線種類（navigator.connection.type，只有 Android Chrome 有；iPhone 讀不到）。
    2026-12-10 使用者決定：不擋打卡，只記下來標示給管理者查核。"""
    v = str(v or '').strip().lower()
    if v in ('wifi', 'ethernet'):
        return 'wifi'
    if v in ('cellular', 'wimax'):
        return 'cellular'
    return 'other' if v in ('bluetooth', 'other', 'mixed') else ''


def net_note(s):
    """一筆打卡紀錄的網路標示，給管理者看：[(上班／下班, 種類代號, 文字)]；管理者補登的沒有。"""
    out = []
    for kind, word in (('start', '上班'), ('end', '下班')):
        if s.get(kind + '_at') and s.get(kind + '_lat') is not None:
            k = s.get(kind + '_net') or ''
            out.append((word, k, NET_LABELS.get(k, NET_LABELS[''])))
    return out


def shift_points(shifts):
    """打卡位置給地圖用：[{lat, lng, kind: in/out, label}]（管理者修正的紀錄沒有位置就略過）。"""
    pts = []
    for s in shifts:
        for kind, word in (('start', 'in'), ('end', 'out')):
            lat, lng, at = s.get(kind + '_lat'), s.get(kind + '_lng'), s.get(kind + '_at')
            if lat is not None and lng is not None and at:
                pts.append({'lat': lat, 'lng': lng, 'kind': word,
                            'label': ('上班 ' if word == 'in' else '下班 ') + fmt(at, '%H:%M') +
                                     (f"・離校區 {s.get(kind + '_dist')} 公尺" if s.get(kind + '_dist') is not None else '')})
    return pts


def day_shifts(c, username, d):
    a, b = day_bounds(d)
    out = []
    for s in c.execute('SELECT * FROM shifts WHERE username = ? AND start_at >= ? AND start_at < ? ORDER BY start_at',
                       (username, a, b)):
        s = dict(s)
        s['breaks'] = breaks_of(c, s['id'])
        s['total'], s['rest'], s['work'] = shift_seconds(s, s['breaks'])
        s['net'] = net_note(s)
        out.append(s)
    return out


def month_data(c, username, year, month):
    """{日期: {work, rest, shifts:[…]}}，班別依上班打卡那天算。"""
    first = date(year, month, 1)
    last = date(year, month, monthrange(year, month)[1])
    a, _x = day_bounds(first)
    _y, b = day_bounds(last)
    days = {}
    for s in c.execute('SELECT * FROM shifts WHERE username = ? AND start_at >= ? AND start_at < ? ORDER BY start_at',
                       (username, a, b)):
        s = dict(s)
        s['breaks'] = breaks_of(c, s['id'])
        s['total'], s['rest'], s['work'] = shift_seconds(s, s['breaks'])
        s['net'] = net_note(s)
        d = tw(s['start_at']).date()
        e = days.setdefault(d, {'work': 0, 'rest': 0, 'shifts': []})
        e['work'] += s['work']
        e['rest'] += s['rest']
        e['shifts'].append(s)
    return days


def month_arg():
    m = request.args.get('month', '')
    try:
        y, mo = (int(x) for x in m.split('-'))
        date(y, mo, 1)
        return y, mo
    except ValueError:
        t = today_tw()
        return t.year, t.month


def calendar_weeks(year, month):
    first = date(year, month, 1)
    start = first - timedelta(days=first.weekday())
    weeks = []
    d = start
    while True:
        weeks.append([d + timedelta(days=i) for i in range(7)])
        d += timedelta(days=7)
        if d.month != month and d > first:
            break
    return weeks


@bp.route('/calendar')
@hr_login
def calendar():
    u = me()
    who = request.args.get('user') or u['username']
    if who != u['username'] and not is_hr_admin(u):
        abort(403)
    prof = profile_of(who)
    if not prof:
        if who == u['username']:
            return redirect(url_for('hr.onboarding'))
        abort(404)
    year, month = month_arg()
    c = conn()
    try:
        days = month_data(c, who, year, month)
        weeks = calendar_weeks(year, month)
        unpublished = roster_hidden(c, u, prof, date(year, month, 1))
        plan = {} if unpublished else {d: schedule_for_day(c, who, d) for w in weeks for d in w if d.month == month}
    finally:
        c.close()
    prev_m = (date(year, month, 1) - timedelta(days=1)).strftime('%Y-%m')
    next_m = (date(year, month, monthrange(year, month)[1]) + timedelta(days=1)).strftime('%Y-%m')
    return render_template('hr/calendar.html', prof=prof, who=who, year=year, month=month, days=days, weeks=weeks,
                           plan=plan, unpublished=unpublished, total=sum(v['work'] for v in days.values()), prev_m=prev_m, next_m=next_m,
                           today=today_tw(), people=people_list() if is_hr_admin(u) else None, hours=hours,
                           shift_points=shift_points, show_edits=who not in HIDE_EDIT_MARKS,
                           camp_map={x['slug']: {'lat': x['lat'], 'lng': x['lng'], 'radius': x['radius'], 'label': x['label']}
                                     for x in campuses() if x['lat'] is not None})


def rest_minutes_arg():
    """表單的「休息（分鐘）」：空白＝不改，回傳 None；否則 0～720 的整數（格式不對回 -1）。"""
    v = (request.form.get('rest') or '').strip()
    if v == '':
        return None
    try:
        n = int(float(v))
    except ValueError:
        return -1
    return n if 0 <= n <= 720 else -1


def check_manual_times(start, end, rest):
    if not start:
        return '請填寫上班時間'
    if end is not None and end <= start:
        return '時間有誤：下班時間須晚於上班時間'
    if end and end - start > 24 * 3600:
        return '時間有誤：單段不得超過 24 小時'
    if rest is not None and rest < 0:
        return '休息時間請填 0～720 分鐘'
    if rest and end and rest * 60 >= end - start:
        return '休息時間不得超過上班時間'
    if rest and not end:
        return '須先填寫下班時間方可設定休息'
    if start > now_ts() + 3600:
        return '不得登記尚未到達的時間'
    return ''


def set_rest(c, shift_id, start, end, rest):
    """把這段班的休息換成一段 rest 分鐘（放在上班時間中間）。"""
    c.execute('DELETE FROM breaks WHERE shift_id = ?', (shift_id,))
    if rest and end:
        b0 = start + ((end - start) - rest * 60) // 2
        c.execute('INSERT INTO breaks (shift_id, start_at, end_at) VALUES (?, ?, ?)', (shift_id, b0, b0 + rest * 60))


@bp.route('/shift/new', methods=['POST'])
@hr_admin_required
def shift_new():
    """管理者補登打卡（整天忘了打卡、或在校區外上班等）。2026-12 使用者要求「管理者可以手動調整員工上班時間」"""
    who = request.form.get('user') or ''
    prof = profile_of(who)
    if not prof:
        abort(404)
    start = parse_local(request.form.get('start'))
    end = parse_local(request.form.get('end')) if request.form.get('end') else None
    note = (request.form.get('note') or '').strip()[:200]
    rest = rest_minutes_arg()
    back = url_for('hr.calendar', user=who, month=(tw(start).strftime('%Y-%m') if start else None))
    error = check_manual_times(start, end, rest)
    if not error and not end:
        error = '補登須填寫下班時間'
    if not error and not note:
        error = '請填寫補登原因（例如 忘記打卡、外出上課）'
    c = conn()
    try:
        if not error and c.execute('SELECT 1 FROM shifts WHERE username = ? AND start_at < ? AND (end_at IS NULL OR end_at > ?)',
                                   (who, end, start)).fetchone():
            error = '此時段與既有打卡紀錄重疊，請直接修正該筆紀錄'
        if error:
            flash(error, 'warn')
            return redirect(back)
        cur = c.execute("INSERT INTO shifts (username, campus, start_at, end_at, note, edited_by) VALUES (?, ?, ?, ?, ?, ?)",
                        (who, prof.get('campus') or '', start, end, note, admin.staff_name()))
        set_rest(c, cur.lastrowid, start, end, rest or 0)
        c.commit()
    finally:
        c.close()
    admin.log_action(f"補登打卡（{fmt(start, '%Y-%m-%d %H:%M')}～{fmt(end, '%H:%M')}）", who)
    flash('已補登打卡')
    return redirect(back)


@bp.route('/shift/<int:shift_id>', methods=['POST'])
@hr_admin_required
def shift_edit(shift_id):
    """管理者修正打卡（忘記下班打卡等）。"""
    c = conn()
    try:
        s = c.execute('SELECT * FROM shifts WHERE id = ?', (shift_id,)).fetchone()
        if not s:
            abort(404)
        back = url_for('hr.calendar', user=s['username'], month=tw(s['start_at']).strftime('%Y-%m'))
        if request.form.get('action') == 'delete':
            c.execute('DELETE FROM breaks WHERE shift_id = ?', (shift_id,))
            c.execute('DELETE FROM shifts WHERE id = ?', (shift_id,))
            c.commit()
            admin.log_action(f"刪除打卡紀錄（{fmt(s['start_at'], '%Y-%m-%d %H:%M')}）", s['username'])
            flash('已刪除此筆打卡紀錄')
            return redirect(back)
        start = parse_local(request.form.get('start'))
        end = parse_local(request.form.get('end')) if request.form.get('end') else None
        note = (request.form.get('note') or '').strip()[:200]
        rest = rest_minutes_arg()
        error = check_manual_times(start, end, rest)
        if not error and not note:
            error = '請填寫修正原因（例如 忘記下班打卡）'
        if error:
            flash(error, 'warn')
            return redirect(back)
        c.execute('UPDATE shifts SET start_at = ?, end_at = ?, note = ?, edited_by = ? WHERE id = ?',
                  (start, end, note, admin.staff_name(), shift_id))
        if rest is not None:        # 管理者直接改休息時間：換成一段休息
            set_rest(c, shift_id, start, end, rest)
        elif end:
            c.execute('UPDATE breaks SET end_at = ? WHERE shift_id = ? AND (end_at IS NULL OR end_at > ?)',
                      (end, shift_id, end))
        c.commit()
        admin.log_action(f"修正打卡（{fmt(start, '%Y-%m-%d %H:%M')}～{fmt(end, '%H:%M') if end else '未下班'}）",
                         s['username'])
        flash('打卡紀錄已修正')
        return redirect(back)
    finally:
        c.close()


# ---------------------------------------------------------------------------
# 公告
# ---------------------------------------------------------------------------

def unsigned_announcements(c, username):
    return [dict(r) for r in c.execute(
        'SELECT * FROM announcements a WHERE archived = 0 AND NOT EXISTS '
        '(SELECT 1 FROM ann_signs s WHERE s.ann_id = a.id AND s.username = ?) ORDER BY created_at DESC', (username,))]


@bp.route('/announcements')
@profile_required
def announcements():
    u = me()
    c = conn()
    try:
        rows = [dict(r) for r in c.execute(
            'SELECT a.*, s.signed_at FROM announcements a LEFT JOIN ann_signs s ON s.ann_id = a.id AND s.username = ? '
            'WHERE a.archived = 0 ORDER BY a.created_at DESC', (u['username'],))]
    finally:
        c.close()
    return render_template('hr/announcements.html', rows=rows)


@bp.route('/announcements/<int:ann_id>', methods=['GET', 'POST'])
@profile_required
def announcement(ann_id):
    u = me()
    c = conn()
    try:
        a = c.execute('SELECT * FROM announcements WHERE id = ?', (ann_id,)).fetchone()
        if not a or (a['archived'] and not is_hr_admin(u)):
            abort(404)
        mine = c.execute('SELECT * FROM ann_signs WHERE ann_id = ? AND username = ?', (ann_id, u['username'])).fetchone()
        if request.method == 'POST':
            sig = request.form.get('signature') or ''
            if mine:
                flash('您已完成簽名')
            elif not sig.startswith('data:image/png;base64,') or len(sig) > 300_000:
                flash('請先於框內簽名', 'warn')
            else:
                try:
                    raw = base64.b64decode(sig.split(',', 1)[1], validate=True)
                except ValueError:
                    raw = b''
                if sniff_image(raw) != 'image/png' or len(raw) < 500:
                    flash('請先於框內簽名', 'warn')
                else:
                    prof = profile_of(u['username'], c)
                    c.execute('INSERT INTO ann_signs (ann_id, username, name, signed_at, signature) VALUES (?, ?, ?, ?, ?)',
                              (ann_id, u['username'], prof['name'] if prof else u.get('name'), now_ts(), sig))
                    c.commit()
                    admin.log_action(f'簽收公告「{a["title"]}」', u['username'])
                    flash('已完成簽名確認，謝謝。')
                    nxt = unsigned_announcements(c, u['username'])
                    return redirect(url_for('hr.announcement', ann_id=nxt[0]['id']) if nxt else url_for('hr.home'))
            return redirect(url_for('hr.announcement', ann_id=ann_id))
    finally:
        c.close()
    return render_template('hr/announcement.html', a=dict(a), mine=dict(mine) if mine else None)


@bp.route('/manage/announcements', methods=['GET', 'POST'])
@hr_admin_required
def manage_announcements():
    u = me()
    c = conn()
    try:
        if request.method == 'POST':
            action = request.form.get('action', 'new')
            if action == 'new':
                title = (request.form.get('title') or '').strip()[:100]
                body = (request.form.get('body') or '').strip()[:5000]
                if not title or not body:
                    flash('公告須填寫標題與內容', 'warn')
                else:
                    c.execute('INSERT INTO announcements (title, body, author, author_name, created_at) VALUES (?, ?, ?, ?, ?)',
                              (title, body, u['username'], u.get('name') or u['username'], now_ts()))
                    c.commit()
                    admin.log_action(f'發布內部公告「{title}」')
                    flash('公告已發布，員工進入打卡區時即會看到，並須簽名確認')
            elif action in ('archive', 'restore'):
                aid = int(request.form.get('id') or 0)
                c.execute('UPDATE announcements SET archived = ? WHERE id = ?', (1 if action == 'archive' else 0, aid))
                c.commit()
                admin.log_action(('下架' if action == 'archive' else '恢復') + f'內部公告 #{aid}')
            return redirect(url_for('hr.manage_announcements'))
        staff = staff_accounts()
        profiled = {r['username'] for r in c.execute('SELECT username FROM profiles')}
        target = [k for k in staff if k in profiled]
        rows = []
        for a in c.execute('SELECT * FROM announcements ORDER BY archived, created_at DESC'):
            signed = {s['username'] for s in c.execute('SELECT username FROM ann_signs WHERE ann_id = ?', (a['id'],))}
            rows.append(dict(a, signed=len([k for k in target if k in signed]), total=len(target)))
    finally:
        c.close()
    return render_template('hr/manage_announcements.html', rows=rows)


@bp.route('/manage/announcements/<int:ann_id>')
@hr_admin_required
def manage_announcement(ann_id):
    c = conn()
    try:
        a = c.execute('SELECT * FROM announcements WHERE id = ?', (ann_id,)).fetchone()
        if not a:
            abort(404)
        signs = {s['username']: dict(s) for s in c.execute('SELECT * FROM ann_signs WHERE ann_id = ? ORDER BY signed_at',
                                                            (ann_id,))}
        names = {r['username']: r['name'] for r in c.execute('SELECT username, name FROM profiles')}
    finally:
        c.close()
    staff = staff_accounts()
    unsigned = [dict(username=k, name=names.get(k) or v.get('name'), profiled=k in names)
                for k, v in staff.items() if k not in signs]
    return render_template('hr/manage_announcement.html', a=dict(a), signs=list(signs.values()), unsigned=unsigned)


# ---------------------------------------------------------------------------
# 排班
# ---------------------------------------------------------------------------

TIME_RE = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')


def parse_items(weekly=True):
    """表單的班表 → [{wd, start, end}]（weekly）或 [{start, end}]（某一天）。回傳 (錯誤, items)。"""
    items = []
    rows = range(7) if weekly else [None]
    for wd in rows:
        for i in range(3):   # 一天最多三段（例如早上一段、晚上一段）
            key = f'{wd}_{i}' if weekly else f'd_{i}'
            s, e = (request.form.get(f's_{key}') or '').strip(), (request.form.get(f'e_{key}') or '').strip()
            if not s and not e:
                continue
            if not (TIME_RE.match(s) and TIME_RE.match(e)):
                return '時間格式不正確', items
            if e <= s:
                return f"{('星期' + WEEKDAYS[wd]) if weekly else '當日'}的下班時間須晚於上班時間", items
            items.append(dict(wd=wd, start=s, end=e) if weekly else dict(start=s, end=e))
    items.sort(key=lambda x: (x.get('wd', 0), x['start']))
    return None, items


def item_seconds(items):
    def sec(t):
        h, m = t.split(':')
        return int(h) * 3600 + int(m) * 60
    return sum(sec(x['end']) - sec(x['start']) for x in items)


def current_weekly(c, username, on=None):
    on = (on or today_tw()).isoformat()
    r = c.execute("SELECT * FROM schedules WHERE username = ? AND kind IN ('initial', 'change') AND status = 'approved' "
                  "AND effective <= ? ORDER BY effective DESC, id DESC LIMIT 1", (username, on)).fetchone()
    if not r:   # 生效日還沒到時，先用最早核准的那份
        r = c.execute("SELECT * FROM schedules WHERE username = ? AND kind IN ('initial', 'change') AND status = 'approved' "
                      "ORDER BY effective, id LIMIT 1", (username,)).fetchone()
    return dict(r, items=json.loads(r['items'])) if r else None


def schedule_for_day(c, username, d):
    """那天的班：{items:[{start,end}], temp:bool}；沒排班回 None。任職校區那天是公司放假日（排班表設定）就不排班。"""
    cl = c.execute('SELECT cl.note FROM closures cl JOIN profiles p ON p.campus = cl.campus WHERE p.username = ? AND cl.day = ?',
                   (username, d.isoformat())).fetchone()
    if cl:
        return {'items': [], 'temp': False, 'closed': True, 'reason': cl['note'] or '公司放假'}
    return _own_day(c, username, d)


def _own_day(c, username, d):
    """那天本人的班，不看公司放假日（schedule_for_day 與排班表草稿共用）。"""
    t = c.execute("SELECT * FROM schedules WHERE username = ? AND kind = 'temp' AND status = 'approved' AND day = ? "
                  "ORDER BY id DESC LIMIT 1", (username, d.isoformat())).fetchone()
    if t:
        return {'items': json.loads(t['items']), 'temp': True, 'reason': t['reason'],
                'leave_type': t['leave_type'] or '', 'leave_hours': t['leave_hours'] or 0,
                'overtime': bool(t['overtime']), 'ot_hours': t['ot_hours'] or 0}
    w = current_weekly(c, username, d)
    if not w:
        return None
    items = [x for x in w['items'] if x['wd'] == d.weekday()]
    return {'items': items, 'temp': False} if items else None


def overtime_hours(c, username, d, items):
    """加班時數＝那天排的時數－固定班表那天的時數（沒排班的日子整天都算），以半小時為單位。"""
    w = current_weekly(c, username, d)
    base = [x for x in (w['items'] if w else []) if x['wd'] == d.weekday()]
    extra = (item_seconds(items) - item_seconds(base)) / 3600
    return max(0, round(extra * 2) / 2)


def overtime_month(c, username, year, month):
    """那個月管理者標成加班的天數與時數：(天數, 時數)。同一天改過多次只算最後一次。"""
    days = {}
    for r in c.execute("SELECT day, overtime, ot_hours FROM schedules WHERE username = ? AND kind = 'temp' AND status = 'approved' "
                       "AND day LIKE ? ORDER BY id", (username, f'{year:04d}-{month:02d}-%')):
        days[r['day']] = r['ot_hours'] if r['overtime'] else 0
    hrs = [h for h in days.values() if h]
    return len(hrs), sum(hrs)


def two_weeks(c, username, start=None, days=14):
    """排班表上標出請假與改班（2026-12 使用者要求「排班表要標示改動、請假」）：
    從這週一起 14 天，每天 {day, items, mark}；mark 是 'leave'（請假）、'overtime'（加班）、'change'（某一天改班）或 ''（照固定班表），
    pending 是那天還在等審核的請假／改班申請。"""
    start = start or today_tw()
    start -= timedelta(days=start.weekday())
    end = start + timedelta(days=days - 1)
    pend = {}
    for r in c.execute("SELECT * FROM schedules WHERE username = ? AND kind = 'temp' AND status = 'pending' "
                       "AND day BETWEEN ? AND ? ORDER BY id", (username, start.isoformat(), end.isoformat())):
        pend[r['day']] = dict(r)
    out = []
    for i in range(days):
        d = start + timedelta(days=i)
        sd = schedule_for_day(c, username, d)
        mark = 'closed' if (sd or {}).get('closed') else ''
        if sd and sd['temp']:
            mark = 'leave' if sd.get('leave_type') else ('overtime' if sd.get('overtime') else 'change')
        out.append(dict(day=d, items=(sd or {}).get('items', []), mark=mark, ot_hours=(sd or {}).get('ot_hours', 0),
                        leave_type=(sd or {}).get('leave_type', ''), leave_hours=(sd or {}).get('leave_hours', 0),
                        reason=(sd or {}).get('reason', ''), pending=pend.get(d.isoformat())))
    return out


def month_days(c, username, year, month):
    """整個月的實際班表（日曆形式，2026-12-10 使用者要求「不只顯示兩週」）：從 1 號那週的星期一到月底那週的星期日，
    格式同 two_weeks，另外回傳上個月、下個月的 'YYYY-MM'。"""
    first = date(year, month, 1)
    last = date(year, month, monthrange(year, month)[1])
    start = first - timedelta(days=first.weekday())
    n = (last - start).days + 1
    n += (7 - n % 7) % 7
    return (two_weeks(c, username, start, n), _add_months(first, -1).strftime('%Y-%m'), _add_months(first, 1).strftime('%Y-%m'))


def requests_of(c, username):
    return [dict(r, items=json.loads(r['items'])) for r in c.execute(
        'SELECT * FROM schedules WHERE username = ? ORDER BY id DESC LIMIT 30', (username,))]


SELF_SCHEDULE = True      # 員工自己改班表直接生效（請假仍要審核）；改成 False 恢復全部要管理者審核
SELF_NOTE = '員工自行修改'


@bp.route('/schedule', methods=['GET', 'POST'])
@profile_required
def schedule():
    u = me()
    c = conn()
    try:
        weekly = current_weekly(c, u['username'])
        year, month = month_arg()
        weeks2, prev_m, next_m = month_days(c, u['username'], year, month)
        # 員工看的日曆式班表（2026-12-29 使用者要求）：預設自己的班，有排班表的校區可切換看全校區。
        # 打卡區管理者在這裡看到的也是公布後的內容、只能看；排班與公布在「打卡管理 → 排班表」
        r_slugs = roster_slugs(u, c)
        see_all = any(request.args.get(k) for k in ('campus', 'view')) or request.args.get('who') == 'all'
        r_slug = request.args.get('campus') if request.args.get('campus') in r_slugs else (r_slugs[0] if r_slugs else None)
        roster_ctx = roster_view(c, u, r_slug, r_slugs, year, month, public=True) if r_slug and see_all and request.method == 'GET' else None
        pending = c.execute("SELECT * FROM schedules WHERE username = ? AND status = 'pending' AND kind IN ('initial', 'change')",
                            (u['username'],)).fetchone()
        if request.method == 'POST':
            kind = request.form.get('kind')
            reason = (request.form.get('reason') or '').strip()[:300]
            if kind == 'cancel':
                c.execute("UPDATE schedules SET status = 'cancelled' WHERE id = ? AND username = ? AND status = 'pending'",
                          (int(request.form.get('id') or 0), u['username']))
                c.commit()
                flash('已撤回申請')
                return redirect(url_for('hr.schedule'))
            if kind not in ('initial', 'change', 'temp'):
                abort(400)
            if kind == 'initial' and (weekly or pending):
                flash('您已填寫過固定班表，如需變更請使用「長期更改固定班表」', 'warn')
                return redirect(url_for('hr.schedule'))
            if kind == 'change' and pending:
                flash('您已有一份更改申請待審核，請待主管審核完成或先行撤回', 'warn')
                return redirect(url_for('hr.schedule'))
            if kind == 'change' and not weekly:
                kind = 'initial'
            error, items = parse_items(weekly=kind != 'temp')
            day = effective = leave_type = ''
            leave_hours = 0
            if not error and kind == 'temp':
                day = request.form.get('day') or ''
                try:
                    if datetime.strptime(day, '%Y-%m-%d').date() < today_tw() - timedelta(days=7):
                        error = '單日變動僅可申請最近一週以後的日期'
                except ValueError:
                    error = '請選擇日期'
                leave_type = (request.form.get('leave_type') or '').strip()
                if not reason and not error and not leave_type:
                    error = '請填寫原因（例如代班、調課）'
                if leave_type and leave_type not in LEAVE_TYPES:
                    error = error or '假別不正確'
                if leave_type and not error:
                    try:
                        leave_hours = round(float(request.form.get('leave_hours') or 0) * 2) / 2
                    except ValueError:
                        leave_hours = 0
                    if not (0.5 <= leave_hours <= 24):
                        error = '請填寫請假時數（以半小時為單位）'
                if ANNUAL_LEAVE_ON and leave_type == '特休' and not error:
                    bal = leave_balance(c, u['username'], profile_of(u['username'], c), date.fromisoformat(day))
                    if not bal:
                        error = '您於該日尚無特休可申請（正職到職滿 6 個月起方有特休）'
                    elif leave_hours > bal['left']:
                        error = '特休時數不足：該年度僅剩 ' + fmt_hours(bal['left'])
            elif not error:
                if not items:
                    error = '請至少填寫一個時段'
                effective = request.form.get('effective') or ''
                if kind == 'initial':
                    effective = (profile_of(u['username'], c) or {}).get('start_date') or today_tw().isoformat()
                else:
                    try:
                        datetime.strptime(effective, '%Y-%m-%d')
                    except ValueError:
                        error = error or '請選擇生效日期'
                    if not reason and not error:
                        error = '請填寫更改原因'
            if error:
                flash(error, 'warn')
                return redirect(url_for('hr.schedule', tab=kind))
            # 2026-12-09 使用者決定「員工自己改，直接生效」：固定班表、長期更改、單日改班送出就是核准狀態，
            # 管理者照樣收到通知信、可以事後在排班審核調整；請假（有假別）仍要管理者審核
            direct = SELF_SCHEDULE and not leave_type
            c.execute('INSERT INTO schedules (username, kind, status, items, day, effective, reason, submitted_at, '
                      'leave_type, leave_hours, reviewed_by, reviewed_at, review_note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                      (u['username'], kind, 'approved' if direct else 'pending', json.dumps(items), day, effective, reason, now_ts(),
                       leave_type, leave_hours, '本人' if direct else '', now_ts() if direct else None, SELF_NOTE if direct else ''))
            if direct and kind == 'temp':      # 同一天之前自己送的單日改班由這一筆取代
                c.execute("UPDATE schedules SET status = 'cancelled' WHERE username = ? AND kind = 'temp' AND day = ? AND status IN ('approved', 'pending') "
                          "AND COALESCE(leave_type, '') = '' AND (status = 'pending' OR review_note = ?) AND id != last_insert_rowid()", (u['username'], day, SELF_NOTE))
            c.commit()
            try:
                prof = profile_of(u['username'], c) or {}
                notify_request(prof.get('name') or u.get('name') or u['username'], kind,
                               dict(items=items, day=day, effective=effective, reason=reason,
                                    leave_type=leave_type, leave_hours=leave_hours))
            except Exception:
                pass        # 通知信出錯不能影響申請
            admin.log_action(('（直接生效）' if direct else '') + {'initial': '送出固定班表', 'change': '申請更改班表', 'temp': f'申請請假／改班（{day}）' + (f'・{leave_type} {leave_hours:g} 小時' if leave_type else '')}[kind],
                             u['username'])
            flash('已儲存，班表立即生效。' if direct else '已送出，待主管審核。審核結果將顯示於本頁。')
            return redirect(url_for('hr.schedule'))
        reqs = requests_of(c, u['username'])
        prof = profile_of(u['username'], c)      # 尚未公布的月份，管理者排的班不能從申請紀錄看到
        reqs = [x for x in reqs if not (x['kind'] == 'temp' and x['review_note'] in MANAGER_NOTES and x['day']
                                        and roster_hidden(c, u, prof, date.fromisoformat(x['day'])))]
        bal = leave_balance(c, u['username'], prof)
        ym = f'{year:04d}-{month:02d}'
        cal = dict(year=year, month=month, ym=ym, prev=prev_m, next=next_m,
                   hidden=prof.get('campus') in ROSTER_CAMPUSES and not roster_published(c, prof['campus'], ym))
    finally:
        c.close()
    return render_template('hr/schedule.html', weekly=weekly, pending=dict(pending, items=json.loads(pending['items'])) if pending else None,
                           reqs=reqs, bal=bal, weeks2=weeks2, roster=roster_ctx, has_roster=bool(r_slugs), cal=cal, today=today_tw(), item_seconds=item_seconds, hm=hm, tab=request.args.get('tab'))


def back_to(username):
    """管理者在排班表點方塊改完後回到原本那頁（只接受打卡區內的網址）。"""
    nxt = request.form.get('next') or ''
    if nxt.startswith('/admin/hr/') and '//' not in nxt and '\\' not in nxt:
        return nxt
    return url_for('hr.manage_schedule_edit', username=username)


# ---------------------------------------------------------------------------
# 排班表（校區共用）
# ---------------------------------------------------------------------------
# 2026-12-10 使用者要求：台北校要一張「排班表」，員工與管理者都看得到每天誰上班、大家都可以直接改、可以排好幾個月。
# 資料沿用 schedules 的單日改班（kind='temp'、核准狀態），所以打卡頁、工時日曆、即時打卡狀態都照這張表。

ROSTER_CAMPUSES = ['taipei']    # 開放排班表的校區代號（其他校區要用時加進來）
ROSTER_NOTE = '排班表修改'
MANAGER_NOTES = (ROSTER_NOTE, '管理者直接調整', '管理者恢復為固定班表')
ROSTER_MONTHS = 12              # 最遠可以排到幾個月後
ROSTER_MAX_CELLS = 400          # 一次最多改幾格


def roster_slugs(u=None, c=None):
    """這個人看得到哪些校區的排班表：打卡區管理者全部，員工看任職與可打卡的校區。"""
    u = u or me()
    if not u:
        return []
    if is_hr_admin(u):
        return list(ROSTER_CAMPUSES)
    prof = profile_of(u['username'], c)
    mine = ([prof.get('campus')] + extra_slugs(prof)) if prof else []
    return [x for x in ROSTER_CAMPUSES if x in mine]


def roster_people(c, slug):
    """那個校區排班表上的人（任職或可在該校區打卡、帳號還能用的建檔員工），依名字排。"""
    alive = set(staff_accounts()) | {admin.owner_name()}
    out = []
    for r in c.execute('SELECT username, name, emp_type, campus, extra_campuses FROM profiles'):
        p = dict(r)
        if p['username'] in alive and (p['campus'] == slug or slug in extra_slugs(p)):
            out.append(p)
    return sorted(out, key=lambda x: x['name'] or x['username'])


# 確認公布（2026-12-29 使用者要求「排班表等管理者確定上傳之後，其他工作人員才看得到」）：
# 管理者在排班表的修改先存成草稿（roster_drafts、roster_draft_closures），按「確認公布」才寫進 schedules／closures。
# schedules 一直是「已生效」的班表，所以打卡頁、工時日曆、即時打卡狀態、加班計算都不用知道草稿的存在。

def roster_published(c, slug, ym):
    """那個月（'YYYY-MM'）公布過沒有：{'at', 'by'}；上線以前的月份 at 是 None；尚未公布回 None。"""
    r = c.execute('SELECT at, by FROM roster_pubs WHERE campus = ? AND month = ?', (slug, ym)).fetchone()
    if r:
        return dict(r)
    return {'at': None, 'by': ''} if ym <= (get_setting('roster_pub_base', '', c) or '') else None


def roster_hidden(c, u, prof, d):
    """這位登入的人看不看得到這位員工那個月的班：任職校區用排班表、那個月尚未公布、又不是打卡區管理者就看不到。"""
    slug = (prof or {}).get('campus')
    return slug in ROSTER_CAMPUSES and not is_hr_admin(u) and not roster_published(c, slug, d.strftime('%Y-%m'))


def my_schedule_for_day(c, u, prof, d):
    """本人頁面（打卡區首頁、後台首頁）顯示的當日班表；尚未公布時只回 unpublished。"""
    if roster_hidden(c, u, prof, d):
        return {'items': [], 'temp': False, 'unpublished': True}
    return schedule_for_day(c, u['username'], d)


def month_drafts(c, slug, ym):
    """那個月的草稿：({(帳號, 日期): 列}, {日期: 放假日的列})。"""
    like = ym + '-%'
    return ({(r['username'], r['day']): dict(r, items=json.loads(r['items'])) for r in c.execute(
                'SELECT * FROM roster_drafts WHERE campus = ? AND day LIKE ?', (slug, like))},
            {r['day']: dict(r) for r in c.execute(
                'SELECT * FROM roster_draft_closures WHERE campus = ? AND day LIKE ?', (slug, like))})


def fixed_items(c, username, d):
    w = current_weekly(c, username, d)
    return sorted((dict(start=x['start'], end=x['end']) for x in (w['items'] if w else []) if x['wd'] == d.weekday()),
                  key=lambda x: x['start'])


def draft_day(c, p, slug, d, cells, closures):
    """管理者看到的那天的班＝已生效的班表再套上草稿，格式同 schedule_for_day（多一個 draft）。"""
    day = d.isoformat()
    cl = closures.get(day) if p['campus'] == slug else None
    if cl and cl['closed']:
        return {'items': [], 'temp': False, 'closed': True, 'reason': cl['note'] or '公司放假', 'draft': True}
    sd = (_own_day(c, p['username'], d) if cl else schedule_for_day(c, p['username'], d)) or {}
    if sd.get('closed') or sd.get('leave_type'):      # 請假以已核准的為準，草稿蓋不過去
        return sd
    dr = cells.get((p['username'], day))
    if not dr:
        return dict(sd, draft=bool(cl))
    base = fixed_items(c, p['username'], d)
    items = base if dr['reset'] else sorted(dr['items'], key=lambda x: x['start'])
    return {'items': items, 'temp': items != base, 'reason': '排班表', 'draft': True}


def roster_draft_set(c, slug, name, d, items, reset, who, ts):
    """管理者改某個人某一天：只存草稿。改回和已公布的一樣就不留草稿。已核准的請假、公司放假日不改，回 False。"""
    day = d.isoformat()
    cells, closures = month_drafts(c, slug, day[:7])
    p = c.execute('SELECT username, campus FROM profiles WHERE username = ?', (name,)).fetchone()
    cur = draft_day(c, p, slug, d, cells, closures)
    if cur.get('leave_type') or cur.get('closed'):
        return False
    live = _own_day(c, name, d) or {}
    base = fixed_items(c, name, d)
    want = base if reset else sorted(items, key=lambda x: x['start'])
    as_is = not live.get('temp') if reset else want == sorted(
        (dict(start=x['start'], end=x['end']) for x in live.get('items', [])), key=lambda x: x['start'])
    if as_is:
        c.execute('DELETE FROM roster_drafts WHERE campus = ? AND username = ? AND day = ?', (slug, name, day))
    else:
        c.execute('INSERT OR REPLACE INTO roster_drafts (campus, username, day, items, reset, by, at) VALUES (?, ?, ?, ?, ?, ?, ?)',
                  (slug, name, day, json.dumps(want), int(reset), who, ts))
    return True


def roster_draft_closure(c, slug, d, closed, note, who, ts):
    """管理者設定／取消公司放假日：只存草稿。"""
    day = d.isoformat()
    live = c.execute('SELECT note FROM closures WHERE campus = ? AND day = ?', (slug, day)).fetchone()
    if bool(live) == closed and (not closed or (live['note'] or '') == note):
        c.execute('DELETE FROM roster_draft_closures WHERE campus = ? AND day = ?', (slug, day))
    else:
        c.execute('INSERT OR REPLACE INTO roster_draft_closures (campus, day, closed, note, by, at) VALUES (?, ?, ?, ?, ?, ?)',
                  (slug, day, int(closed), note, who, ts))


def roster_discard(c, slug, ym):
    for t in ('roster_drafts', 'roster_draft_closures'):
        c.execute(f'DELETE FROM {t} WHERE campus = ? AND day LIKE ?', (slug, ym + '-%'))


def roster_publish(c, slug, ym, who, ts):
    """把那個月的草稿寫成正式班表並標成已公布，回傳更新了幾項。"""
    cells, closures = month_drafts(c, slug, ym)
    n = 0
    for (name, day), x in cells.items():
        n += roster_set(c, name, date.fromisoformat(day), x['items'], bool(x['reset']), who, ts, through_closed=True)
    for day, x in closures.items():
        if x['closed']:
            c.execute('INSERT OR REPLACE INTO closures (campus, day, note, added_by, added_at) VALUES (?, ?, ?, ?, ?)',
                      (slug, day, x['note'], x['by'], ts))
        else:
            c.execute('DELETE FROM closures WHERE campus = ? AND day = ?', (slug, day))
        n += 1
    roster_discard(c, slug, ym)
    c.execute('INSERT OR REPLACE INTO roster_pubs (campus, month, at, by) VALUES (?, ?, ?, ?)', (slug, ym, ts, who))
    return n


ROSTER_REMIND_DAYS = 7      # 月底前幾天開始，在後台首頁提醒管理者公布下個月的排班表


def roster_todos(c):
    """後台首頁待辦（打卡區管理者）：[(文字, 件數, 校區, 'YYYY-MM')]：這個月、快到的下個月尚未公布，或有修改尚未公布。"""
    out, t = [], today_tw()
    near = {t.strftime('%Y-%m'), (t + timedelta(days=ROSTER_REMIND_DAYS)).strftime('%Y-%m')}
    for slug in ROSTER_CAMPUSES:
        months = {r[0] for tb in ('roster_drafts', 'roster_draft_closures') for r in c.execute(
            f'SELECT DISTINCT substr(day, 1, 7) FROM {tb} WHERE campus = ?', (slug,))}
        for ym in sorted(near | months):
            label = f'{int(ym[5:])} 月排班表'
            if not roster_published(c, slug, ym):
                if ym in near:
                    out.append((label + '尚未公布', 1, slug, ym))
            elif ym in months:
                out.append((label + '有修改尚未公布', sum(len(x) for x in month_drafts(c, slug, ym)), slug, ym))
    return out


def roster_month(c, slug, year, month, drafts=False):
    """(日期清單, [{username, name, cells: [{day, items, mark, leave_type, reason, draft}]}], 每天上班人數, 放假日)。
    drafts=True 是管理者看的（含尚未公布的草稿），預設只有已公布的內容。"""
    dr_cells, dr_closures = month_drafts(c, slug, f'{year:04d}-{month:02d}') if drafts else ({}, {})
    days = [date(year, month, i) for i in range(1, monthrange(year, month)[1] + 1)]
    rows = []
    for p in roster_people(c, slug):
        cells = []
        for d in days:
            sd = draft_day(c, p, slug, d, dr_cells, dr_closures) if drafts else (schedule_for_day(c, p['username'], d) or {})
            mark = 'closed' if sd.get('closed') else ''
            if sd.get('temp'):
                mark = 'leave' if sd.get('leave_type') else ('overtime' if sd.get('overtime') else 'change')
            cells.append(dict(day=d, items=sd.get('items', []), mark=mark, leave_type=sd.get('leave_type', ''),
                              reason=sd.get('reason', ''), draft=bool(sd.get('draft'))))
        rows.append(dict(username=p['username'], name=p['name'] or p['username'], emp_type=p['emp_type'], cells=cells))
    counts = [sum(1 for r in rows if r['cells'][i]['items']) for i in range(len(days))]
    closed = {r['day']: r['note'] or '公司放假' for r in c.execute(
        'SELECT day, note FROM closures WHERE campus = ? AND day BETWEEN ? AND ?', (slug, days[0].isoformat(), days[-1].isoformat()))}
    for day, x in dr_closures.items():
        if x['closed']:
            closed[day] = x['note'] or '公司放假'
        else:
            closed.pop(day, None)
    return days, rows, counts, closed


def roster_bounds():
    """排班表可以改的日期範圍：今天～ROSTER_MONTHS 個月後的月底。"""
    t = today_tw()
    last = _add_months(t.replace(day=1), ROSTER_MONTHS)
    return t, last.replace(day=monthrange(last.year, last.month)[1])


def roster_set(c, name, d, items, reset, who, ts, through_closed=False):
    """排班表改某個人某一天的班（items 空的＝休假、reset＝恢復固定班表）。已核准的請假、公司放假日不改，回 False。
    through_closed：公布草稿時，放假日底下原本排好的班照樣寫入，之後取消放假才會恢復。"""
    day = d.isoformat()
    cur = (_own_day(c, name, d) if through_closed else schedule_for_day(c, name, d)) or {}
    if cur.get('leave_type') or cur.get('closed'):       # 已核准的請假（請管理者到「調整班表」處理）、公司放假日不在這裡改
        return False
    w = current_weekly(c, name, d)
    base = [dict(start=x['start'], end=x['end']) for x in (w['items'] if w else []) if x['wd'] == d.weekday()]
    same_as_fixed = reset or sorted(items, key=lambda x: x['start']) == sorted(base, key=lambda x: x['start'])
    # 先把那天之前的單日改班撤掉（留紀錄），再寫新的；和固定班表一樣就不用另外寫一筆
    c.execute("UPDATE schedules SET status = 'cancelled', reviewed_by = ?, reviewed_at = ?, review_note = ? "
              "WHERE username = ? AND kind = 'temp' AND status = 'approved' AND day = ? AND COALESCE(leave_type, '') = ''",
              (who, ts, ROSTER_NOTE, name, day))
    if not same_as_fixed:
        c.execute('INSERT INTO schedules (username, kind, status, items, day, effective, reason, submitted_at, '
                  "reviewed_by, reviewed_at, review_note) VALUES (?, 'temp', 'approved', ?, ?, '', ?, ?, ?, ?, ?)",
                  (name, json.dumps(items), day, '排班表', ts, who, ts, ROSTER_NOTE))
    return True


ROSTER_COLORS = 12      # theme.css 的 --who-1～--who-12


def roster_colors(usernames):
    """排班表上每位員工的顏色編號（2026-12-15 使用者要求「每個員工顏色要不一樣」）。
    依帳號排序配色，誰在看、哪個月份都是同一個顏色；超過 ROSTER_COLORS 人才會重複。"""
    return {x: i % ROSTER_COLORS + 1 for i, x in enumerate(sorted(set(usernames)))}


def roster_view(c, u, slug, slugs, year, month, public=False):
    """排班表畫面要的資料（排班表頁與「我的排班」頁共用）。自己那一列排最上面。
    public=True：管理者在「我的排班」看的，和工作人員看到的一樣（只有公布後的內容），而且只能看。"""
    manage, ym = is_hr_admin(u) and not public, f'{year:04d}-{month:02d}'
    done = roster_published(c, slug, ym)
    hidden = not done and not manage        # 尚未公布：工作人員的頁面完全不帶班表內容
    days, rows, counts, closed = roster_month(c, slug, year, month, drafts=manage)
    if hidden:
        rows, counts, closed = [], [0] * len(days), {}
    dr_cells, dr_closures = month_drafts(c, slug, ym) if manage else ({}, {})
    pub = dict(manage=manage, readonly=public and is_hr_admin(u), done=done, hidden=hidden, n=len(dr_cells) + len(dr_closures), ym=ym,
               days={k[1] for k in dr_cells} | set(dr_closures) if done else set())
    people = roster_people(c, slug)
    colors = roster_colors(p['username'] for p in people)
    for r in rows:
        r['color'] = colors.get(r['username'], 1)
    rows.sort(key=lambda r: r['username'] != u['username'])
    today = today_tw()
    working = []
    today_hidden = not manage and not roster_published(c, slug, today.strftime('%Y-%m'))
    for p in [] if today_hidden else people:
        sd = schedule_for_day(c, p['username'], today)
        if sd and sd['items']:
            working.append(dict(name=p['name'] or p['username'], items=sd['items'], color=colors.get(p['username'], 1)))
    working.sort(key=lambda x: x['items'][0]['start'])
    first, last = roster_bounds()
    cur = date(year, month, 1)
    # 月曆（週一到週日；別的月份的格子留空）與每天的名單（給點開某一天的視窗用）
    grid = [None] * days[0].weekday() + list(range(len(days)))
    grid += [None] * (-len(grid) % 7)
    day_data = {d.isoformat(): [dict(u=r['username'], n=r['name'], s=r['cells'][i]['items'][0]['start'] if r['cells'][i]['items'] else '',
                                     e=r['cells'][i]['items'][-1]['end'] if r['cells'][i]['items'] else '',
                                     t='、'.join(f"{x['start']}–{x['end']}" for x in r['cells'][i]['items']),
                                     m=r['cells'][i]['mark'], l=r['cells'][i]['leave_type'], c=r['color']) for r in rows]
                for i, d in enumerate(days)}
    view = 'table' if request.args.get('view') == 'table' else 'cal'
    pub['today_hidden'] = today_hidden
    return dict(pub=pub, grid=grid, day_data=day_data, view=view, camp=campus_of(slug, c), slug=slug, slugs=[campus_of(x, c) for x in slugs], year=year, month=month,
                days=days, rows=rows, counts=counts, closed=closed, today=today, day_from=first, working=working,
                months=[_add_months(first.replace(day=1), i) for i in range(-1, ROSTER_MONTHS + 1)], cur=cur,
                prev_m=_add_months(cur, -1).strftime('%Y-%m'), next_m=_add_months(cur, 1).strftime('%Y-%m'),
                edit_from=(first.replace(day=1) if manage else first), edit_to=last, me_name=u['username'])


@bp.route('/roster', methods=['GET', 'POST'])
@hr_login
def roster():
    u = me()
    if not is_hr_admin(u) and not profile_of(u['username']):     # 管理者沒建檔也能看；員工要先建檔
        return redirect(url_for('hr.onboarding'))
    slugs = roster_slugs(u)
    if not slugs:
        abort(403, description='您的校區尚未開放排班表')
    slug = request.values.get('campus') or slugs[0]
    if slug not in slugs:
        abort(403, description='您無法查看此校區的排班表')
    year, month = month_arg()
    # 排班表頁在「打卡管理」，工作人員看班表在「我的排班」（2026-12-29 使用者要求）；以前的連結、書籤直接帶過去
    page = {'endpoint': 'hr.roster'} if is_hr_admin(u) else {'endpoint': 'hr.schedule', 'who': 'all'}
    if request.method == 'GET' and not is_hr_admin(u):
        return redirect(url_for(**page, campus=slug, month=request.args.get('month') or None, view=request.args.get('view') or None))
    c = conn()
    try:
        camp = campus_of(slug, c)
        if request.method == 'POST':
            back = url_for(**page, campus=slug, month=request.form.get('month') or None, view='table' if request.form.get('view') == 'table' else None)
            nxt = request.form.get('next') or ''
            if nxt.startswith('/admin/hr/') and '//' not in nxt and '\\' not in nxt:     # 從「我的排班」頁改的，存檔後回那一頁
                back = nxt
            action = request.form.get('action')
            manage = is_hr_admin(u)
            if action in ('publish', 'discard'):
                if not manage:
                    abort(403, description='僅限打卡區管理者公布排班表')
                ym = request.form.get('month') or ''
                try:
                    datetime.strptime(ym, '%Y-%m')
                except ValueError:
                    abort(400)
                label = f"{camp['label'] if camp else slug} {ym}"
                if action == 'publish':
                    n = roster_publish(c, slug, ym, admin.staff_name(), now_ts())
                    flash(f'{int(ym[5:])} 月排班表已公布，工作人員現在可以查看。')
                    admin.log_action(f'公布排班表（{label}，更新 {n} 項）')
                else:
                    roster_discard(c, slug, ym)
                    flash('已捨棄尚未公布的修改。')
                    admin.log_action(f'捨棄排班表尚未公布的修改（{label}）')
                c.commit()
                return redirect(back)

            def locked(d):      # 工作人員不能動尚未公布的月份
                return not manage and not roster_published(c, slug, d.strftime('%Y-%m'))

            def save(name, d, items, reset, who, ts):
                if manage:
                    return roster_draft_set(c, slug, name, d, items, reset, who, ts)
                # 管理者正在調整（有草稿）的那一格，工作人員先不能改，免得公布時互相蓋掉
                if locked(d) or c.execute('SELECT 1 FROM roster_drafts WHERE campus = ? AND username = ? AND day = ?',
                                          (slug, name, d.isoformat())).fetchone():
                    return False
                return roster_set(c, name, d, items, reset, who, ts)
            effect = '確認公布後工作人員才看得到。' if manage else '立即生效。'
            why = '已請假或公司放假' if manage else '已請假、公司放假、尚未公布或管理者調整中'
            if action in ('close', 'open'):
                # 公司放假日（2026-12-10 使用者要求「可以設定哪天公司放假不排班」）：那天整個校區不排班，再按一次取消
                first, last = roster_bounds()
                try:
                    d = datetime.strptime(request.form.get('day') or '', '%Y-%m-%d').date()
                except ValueError:
                    abort(400)
                if not (first <= d <= last):
                    flash('僅能設定今日起至可排班範圍內的日期', 'warn')
                    return redirect(back)
                label = camp['label'] if camp else slug
                note = (request.form.get('note') or '').strip()[:30]
                if manage:
                    roster_draft_closure(c, slug, d, action == 'close', note if action == 'close' else '', admin.staff_name(), now_ts())
                    flash(f"{d.strftime('%m/%d')} 已{'設為' if action == 'close' else '取消'}公司放假，" + effect)
                elif locked(d) or c.execute('SELECT 1 FROM roster_draft_closures WHERE campus = ? AND day = ?', (slug, d.isoformat())).fetchone():
                    flash('該月排班表尚未公布，或管理者正在調整此日期，無法修改', 'warn')
                    return redirect(back)
                elif action == 'close':
                    c.execute('INSERT OR REPLACE INTO closures (campus, day, note, added_by, added_at) VALUES (?, ?, ?, ?, ?)',
                              (slug, d.isoformat(), note, admin.staff_name(), now_ts()))
                    flash(f"{d.strftime('%m/%d')} 已設為公司放假日，當日不排班。")
                else:
                    c.execute('DELETE FROM closures WHERE campus = ? AND day = ?', (slug, d.isoformat()))
                    flash(f"{d.strftime('%m/%d')} 已取消公司放假，恢復原本班表。")
                c.commit()
                admin.log_action(f"排班表{'設定' if action == 'close' else '取消'}公司放假日（{label}，{d.isoformat()}）")
                return redirect(back)
            if action == 'day':
                # 月曆點某一天：一次安排當天誰上班（2026-12-10 使用者要求「做成一般日曆那樣，點進去可以看到跟安排誰上班」）
                try:
                    d = datetime.strptime(request.form.get('day') or '', '%Y-%m-%d').date()
                    plan = [(str(x[0]), bool(x[1]), str(x[2] or ''), str(x[3] or '')) for x in json.loads(request.form.get('plan') or '[]')]
                except (ValueError, TypeError, IndexError):
                    abort(400)
                first, last = roster_bounds()
                if is_hr_admin(u):
                    first = first.replace(day=1)
                if not (first <= d <= last):
                    flash('此日期已過或超出可排班範圍，無法修改', 'warn')
                    return redirect(back)
                if not plan:
                    flash('未修改任何人的班')
                    return redirect(back)
                for name, on, st, en in plan:
                    if on and not (TIME_RE.match(st) and TIME_RE.match(en) and en > st):
                        flash('請確認每位上班人員的時間：須填寫上班與下班時間，且下班時間須晚於上班時間', 'warn')
                        return redirect(back)
                allowed = {p['username'] for p in roster_people(c, slug)}
                ts, who = now_ts(), admin.staff_name()
                done = skipped = 0
                for name, on, st, en in dict((x[0], x) for x in plan).values():
                    if name in allowed and save(name, d, [dict(start=st, end=en)] if on else [], False, who, ts):
                        done += 1
                    else:
                        skipped += 1
                c.commit()
                if done:
                    admin.log_action(f"排班表安排 {d.isoformat()} 的上班人員（{camp['label'] if camp else slug}，修改 {done} 人）")
                flash((f"{d.strftime('%m/%d')} 已更新 {done} 人的班，{effect}" if done else '') +
                      (f'有 {skipped} 人未修改（{why}）。' if skipped else ''), None if done else 'warn')
                return redirect(back)
            if action not in ('work', 'off', 'reset'):
                abort(400)
            try:
                picked = json.loads(request.form.get('cells') or '[]')
                picked = [(str(a), datetime.strptime(str(b), '%Y-%m-%d').date()) for a, b in picked]
            except (ValueError, TypeError):
                abort(400)
            if not picked:
                flash('請先點選要修改的日期', 'warn')
                return redirect(back)
            if len(picked) > ROSTER_MAX_CELLS:
                flash(f'一次最多修改 {ROSTER_MAX_CELLS} 格，請分次儲存', 'warn')
                return redirect(back)
            error, items = (None, [])
            if action == 'work':
                error, items = parse_items(weekly=False)
                if not error and not items:
                    error = '請填寫上班與下班時間'
            if error:
                flash(error, 'warn')
                return redirect(back)
            allowed = {p['username'] for p in roster_people(c, slug)}
            first, last = roster_bounds()
            if is_hr_admin(u):      # 管理者可以補改這個月已經過去的日子
                first = first.replace(day=1)
            ts, who = now_ts(), admin.staff_name()
            done = skipped = 0
            for name, d in dict.fromkeys(picked):
                if name in allowed and first <= d <= last and save(name, d, items, action == 'reset', who, ts):
                    done += 1
                else:
                    skipped += 1
            c.commit()
            if done:
                word = {'work': '上班 ' + '、'.join(f"{x['start']}–{x['end']}" for x in items), 'off': '休假', 'reset': '恢復固定班表'}[action]
                admin.log_action(f"排班表修改 {done} 格（{camp['label'] if camp else slug}，{word}）")
            flash((f'已更新 {done} 格，{effect}' if done else '') +
                  (f'有 {skipped} 格未修改（{why}、日期已過或超出可排範圍）。' if skipped else ''), None if done else 'warn')
            return redirect(back)
        ctx = roster_view(c, u, slug, slugs, year, month)
    finally:
        c.close()
    return render_template('hr/roster.html', **ctx)


def roster_xlsx(camp, year, month, days, rows, counts, closed):
    """排班表匯出成 Excel：第一張是月曆（一天一格、列出上班的人），第二張是一人一列的表格（含上班天數與時數）。"""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    label = camp['label'] if camp else ''
    title = f'{label}排班表　{year} 年 {month} 月'
    thin = Side(style='thin', color='BBBBBB')
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill, off_fill, closed_fill = (PatternFill('solid', fgColor=x) for x in ('EFEAE2', 'F5F5F5', 'FFF1DC'))
    center = Alignment(horizontal='center', vertical='center', wrap_text=True)
    top = Alignment(vertical='top', wrap_text=True)

    def cell_text(x):
        if x['mark'] == 'closed':
            return '放假'
        if x['mark'] == 'leave':
            return x['leave_type'] or '請假'
        return '\n'.join(f"{i['start']}–{i['end']}" for i in x['items']) or '休'

    wb = Workbook()
    ws = wb.active
    ws.title = '月曆'
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=7)
    ws['A1'] = title
    ws['A1'].font = Font(bold=True, size=14)
    ws['A1'].alignment = center
    ws.row_dimensions[1].height = 28
    for i, w in enumerate(WEEKDAYS):
        c = ws.cell(row=2, column=i + 1, value=w)
        c.font, c.alignment, c.fill, c.border = Font(bold=True), center, head_fill, box
        ws.column_dimensions[get_column_letter(i + 1)].width = 22
    r = 3
    for i, d in enumerate(days):
        col = d.weekday() + 1
        if i and col == 1:
            r += 1
        cn = closed.get(d.isoformat())
        lines = [f'{d.month}/{d.day}' + (f'　公司放假：{cn}' if cn else '')]
        for row in rows:
            x = row['cells'][i]
            if x['mark'] == 'leave':
                lines.append(f"{row['name']}　{x['leave_type'] or '請假'}")
            elif x['items']:
                lines.append(f"{row['name']}　" + '、'.join(f"{t['start']}–{t['end']}" for t in x['items']))
        c = ws.cell(row=r, column=col, value='\n'.join(lines))
        c.alignment, c.border = top, box
        if cn:
            c.fill = closed_fill
        ws.row_dimensions[r].height = max(ws.row_dimensions[r].height or 0, 16 * max(len(lines), 3) + 6)
    for rr in range(3, r + 1):
        for cc in range(1, 8):
            ws.cell(row=rr, column=cc).border = box
    ws.page_setup.orientation, ws.page_setup.paperSize, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 'landscape', 9, 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    ws2 = wb.create_sheet('名單')
    ws2.cell(row=1, column=1, value=title).font = Font(bold=True, size=14)
    heads = ['姓名'] + [f'{d.day}\n{WEEKDAYS[d.weekday()]}' for d in days] + ['上班天數', '時數']
    for i, h in enumerate(heads):
        c = ws2.cell(row=2, column=i + 1, value=h)
        c.font, c.alignment, c.fill, c.border = Font(bold=True), center, head_fill, box
        ws2.column_dimensions[get_column_letter(i + 1)].width = 12 if i == 0 else (10 if i > len(days) else 7.5)
    ws2.row_dimensions[2].height = 32
    for n, row in enumerate(rows):
        rr = n + 3
        c = ws2.cell(row=rr, column=1, value=row['name'])
        c.font, c.border, c.alignment = Font(bold=True), box, Alignment(vertical='center')
        secs = worked = 0
        for i, x in enumerate(row['cells']):
            c = ws2.cell(row=rr, column=i + 2, value=cell_text(x))
            c.alignment, c.border = center, box
            if x['mark'] == 'closed':
                c.fill = closed_fill
            elif not x['items'] or x['mark'] == 'leave':
                c.fill = off_fill
            if x['items'] and x['mark'] not in ('leave', 'closed'):
                worked += 1
                secs += item_seconds(x['items'])
        for j, v in enumerate([worked, round(secs / 3600, 1)]):
            c = ws2.cell(row=rr, column=len(days) + 2 + j, value=v)
            c.alignment, c.border = center, box
        ws2.row_dimensions[rr].height = 32
    rr = len(rows) + 3
    c = ws2.cell(row=rr, column=1, value='上班人數')
    c.border, c.fill = box, head_fill
    for i, v in enumerate(counts):
        c = ws2.cell(row=rr, column=i + 2, value=v or None)
        c.alignment, c.border, c.fill = center, box, head_fill
    ws2.freeze_panes = 'B3'
    ws2.page_setup.orientation, ws2.page_setup.paperSize, ws2.page_setup.fitToWidth, ws2.page_setup.fitToHeight = 'landscape', 9, 1, 0
    ws2.sheet_properties.pageSetUpPr.fitToPage = True
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


@bp.route('/roster/export')
@hr_login
def roster_export():
    """排班表匯出 Excel（2026-12-12 使用者要求「排班表要可以匯出跟列印」）。看得到排班表的人才能匯出。"""
    u = me()
    if not is_hr_admin(u) and not profile_of(u['username']):
        return redirect(url_for('hr.onboarding'))
    slugs = roster_slugs(u)
    slug = request.args.get('campus') or (slugs[0] if slugs else '')
    if slug not in slugs:
        abort(403, description='您無法查看此校區的排班表')
    year, month = month_arg()
    c = conn()
    try:
        camp = campus_of(slug, c)
        if not is_hr_admin(u) and not roster_published(c, slug, f'{year:04d}-{month:02d}'):
            flash(f'{month} 月排班表尚未公布', 'warn')
            return redirect(url_for('hr.schedule', who='all', campus=slug, month=f'{year:04d}-{month:02d}'))
        days, rows, counts, closed = roster_month(c, slug, year, month, drafts=is_hr_admin(u))
    finally:
        c.close()
    from urllib.parse import quote
    name = f"排班表_{camp['name'] if camp else slug}_{year}-{month:02d}.xlsx"
    admin.log_action(f"匯出排班表（{camp['label'] if camp else slug}，{year}-{month:02d}）")
    return Response(roster_xlsx(camp, year, month, days, rows, counts, closed),
                    mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': f"attachment; filename=roster_{slug}_{year}-{month:02d}.xlsx; filename*=UTF-8''{quote(name)}",
                             'Cache-Control': 'no-store'})


@bp.route('/manage/schedule/<username>', methods=['GET', 'POST'])
@hr_admin_required
def manage_schedule_edit(username):
    """管理者直接調整員工的班表，不用員工申請、直接生效（2026-12 使用者要求「管理者可以手動調整員工上班時間」）。"""
    prof = profile_of(username)
    if not prof:
        abort(404)
    c = conn()
    try:
        weekly = current_weekly(c, username)
        if request.method == 'POST':
            kind = request.form.get('kind')
            if kind not in ('weekly', 'temp'):
                abort(400)
            reason = (request.form.get('reason') or '').strip()[:300]
            error, items = parse_items(weekly=kind == 'weekly')
            day = effective = leave_type = ''
            leave_hours = ot_hours = 0
            overtime = 0
            if kind == 'temp':
                day = request.form.get('day') or ''
                try:
                    datetime.strptime(day, '%Y-%m-%d')
                except ValueError:
                    error = error or '請選擇日期'
                day_type = request.form.get('day_type') or 'change'
                if day_type == 'reset' and not error:
                    # 恢復照固定班表：那天管理者或員工改過的班、請假都撤掉（留紀錄），等審核的也一併結案
                    ts = now_ts()
                    c.execute('DELETE FROM roster_drafts WHERE username = ? AND day = ?', (username, day))
                    n = c.execute("UPDATE schedules SET status = 'cancelled', reviewed_by = ?, reviewed_at = ?, review_note = ? "
                                  "WHERE username = ? AND kind = 'temp' AND status = 'approved' AND day = ?",
                                  (admin.staff_name(), ts, '管理者恢復為固定班表', username, day)).rowcount
                    c.execute("UPDATE schedules SET status = 'rejected', reviewed_by = ?, reviewed_at = ?, review_note = ? "
                              "WHERE username = ? AND kind = 'temp' AND status = 'pending' AND day = ?",
                              (admin.staff_name(), ts, '管理者已直接調整當日班表', username, day))
                    c.commit()
                    admin.log_action(f'恢復為固定班表（{day}）', username)
                    flash(f'{day} 已恢復為固定班表' if n else f'{day} 原本即依固定班表')
                    return redirect(back_to(username))
                leave_type = (request.form.get('leave_type') or '').strip() if day_type == 'leave' else ''
                if day_type == 'leave' and not leave_type:
                    error = error or '請選擇假別'
                if day_type == 'overtime':
                    overtime = 1
                    if not items:
                        error = error or '加班請填寫當日上班時間'
                    elif not error:
                        ot_hours = overtime_hours(c, username, datetime.strptime(day, '%Y-%m-%d').date(), items)
                        if ot_hours <= 0:
                            error = '此時段未超出固定班表時數，不計為加班；僅調整時段者請選擇「改班」'
                if leave_type and leave_type not in LEAVE_TYPES:
                    error = error or '假別不正確'
                if leave_type and not error:
                    try:
                        leave_hours = round(float(request.form.get('leave_hours') or 0) * 2) / 2
                    except ValueError:
                        leave_hours = 0
                    if not (0.5 <= leave_hours <= 24):
                        error = '請填寫請假時數（以半小時為單位）'
            else:
                effective = request.form.get('effective') or ''
                try:
                    datetime.strptime(effective, '%Y-%m-%d')
                except ValueError:
                    error = error or '請選擇生效日期'
                if not items and not error:
                    error = '請至少填寫一個時段'
            if error:
                flash(error, 'warn')
                return redirect(back_to(username))
            db_kind = 'temp' if kind == 'temp' else ('change' if weekly else 'initial')
            ts = now_ts()
            c.execute('INSERT INTO schedules (username, kind, status, items, day, effective, reason, submitted_at, reviewed_by, '
                      "reviewed_at, review_note, leave_type, leave_hours, overtime, ot_hours) "
                      "VALUES (?, ?, 'approved', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (username, db_kind, json.dumps(items), day, effective, reason, ts, admin.staff_name(), ts,
                       '管理者直接調整', leave_type, leave_hours, overtime, ot_hours))
            # 同一天（或同一份固定班表）還在等審核的申請，已經由管理者決定了，一併結案
            if kind == 'temp':
                c.execute('DELETE FROM roster_drafts WHERE username = ? AND day = ?', (username, day))     # 以這次直接調整的為準
                c.execute("UPDATE schedules SET status = 'rejected', reviewed_by = ?, reviewed_at = ?, review_note = ? "
                          "WHERE username = ? AND kind = 'temp' AND status = 'pending' AND day = ?",
                          (admin.staff_name(), ts, '管理者已直接調整當日班表', username, day))
            else:
                c.execute("UPDATE schedules SET status = 'rejected', reviewed_by = ?, reviewed_at = ?, review_note = ? "
                          "WHERE username = ? AND kind IN ('initial', 'change') AND status = 'pending'",
                          (admin.staff_name(), ts, '管理者已直接調整固定班表', username))
            c.commit()
            admin.log_action((f'直接調整某一天的班（{day}）' + (f'・{leave_type}' if leave_type else '')
                              + (f'・加班 {ot_hours:g} 小時' if overtime else '')) if kind == 'temp'
                             else f'直接調整固定班表（{effective} 起）', username)
            flash('班表已調整，立即生效')
            return redirect(back_to(username))
        year, month = month_arg()
        weeks2, prev_m, next_m = month_days(c, username, year, month)
    finally:
        c.close()
    return render_template('hr/manage_schedule_edit.html', prof=prof, username=username, weekly=weekly, weeks2=weeks2,
                           cal=dict(year=year, month=month, prev=prev_m, next=next_m),
                           today=today_tw(), item_seconds=item_seconds, hm=hm)


@bp.route('/manage/schedules', methods=['GET', 'POST'])
@hr_admin_required
def manage_schedules():
    c = conn()
    try:
        if request.method == 'POST':
            sid = int(request.form.get('id') or 0)
            action = request.form.get('action')
            r = c.execute("SELECT * FROM schedules WHERE id = ? AND status = 'pending'", (sid,)).fetchone()
            if not r:
                flash('此申請已處理完畢', 'warn')
            elif action in ('approve', 'reject'):
                c.execute('UPDATE schedules SET status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ? WHERE id = ?',
                          ('approved' if action == 'approve' else 'rejected', admin.staff_name(), now_ts(),
                           (request.form.get('note') or '').strip()[:200], sid))
                c.commit()
                kind = {'initial': '固定班表', 'change': '班表更改', 'temp': f"請假／改班（{r['day']}）"}[r['kind']]
                admin.log_action(('核准' if action == 'approve' else '退回') + kind, r['username'])
                flash(('已核准' if action == 'approve' else '已退回') + f"{kind}")
            return redirect(url_for('hr.manage_schedules'))
        names = {r['username']: r['name'] for r in c.execute('SELECT username, name FROM profiles')}
        pending = [dict(r, items=json.loads(r['items']), name=names.get(r['username'], r['username']),
                        current=current_weekly(c, r['username']))
                   for r in c.execute("SELECT * FROM schedules WHERE status = 'pending' ORDER BY submitted_at")]
        # 大家的班表：建了檔的人（擁有者建了檔也列）照常顯示，還沒建檔的也列出名字，才不會以為班表不見了
        board = []
        for p in people_list():
            k = p['username']
            if not p['profile']:
                board.append(dict(username=k, name=p['name'], no_profile=True))
                continue
            w = current_weekly(c, k)
            board.append(dict(username=k, name=names.get(k, p['name']), weekly=w,
                              week_sec=item_seconds(w['items']) if w else 0, weeks2=two_weeks(c, k)))
        recent = [dict(r, items=json.loads(r['items']), name=names.get(r['username'], r['username'])) for r in c.execute(
            "SELECT * FROM schedules WHERE status IN ('approved', 'rejected') ORDER BY reviewed_at DESC LIMIT 20")]
    finally:
        c.close()
    return render_template('hr/manage_schedules.html', pending=pending, board=board, recent=recent,
                           item_seconds=item_seconds, hm=hm, today=today_tw())


# ---------------------------------------------------------------------------
# 管理者：員工資料、工時統計、校區設定
# ---------------------------------------------------------------------------

def people_list():
    c = conn()
    try:
        profs = {r['username']: dict(r) for r in c.execute('SELECT username, name, emp_type, campus, start_date, extra_campuses FROM profiles')}
    finally:
        c.close()
    out = []
    for k, u in staff_accounts().items():
        p = profs.get(k)
        out.append(dict(username=k, name=(p or {}).get('name') or u.get('name') or k, profile=p, role=u.get('role')))
    owner = admin.owner_name()
    if owner in profs:
        out.append(dict(username=owner, name=profs[owner]['name'], profile=profs[owner], role='admin'))
    return sorted(out, key=lambda x: (x['profile'] is None, x['name']))


def admin_alerts(c):
    pending = c.execute("SELECT COUNT(*) FROM schedules WHERE status = 'pending'").fetchone()[0]
    long_open = [dict(r) for r in c.execute('SELECT * FROM shifts WHERE end_at IS NULL AND start_at < ?',
                                            (now_ts() - LONG_SHIFT,))]
    staff = staff_accounts()
    profiled = {r['username'] for r in c.execute('SELECT username FROM profiles')}
    no_profile = [u.get('name') or k for k, u in staff.items() if k not in profiled]
    working = [dict(r) for r in c.execute('SELECT * FROM shifts WHERE end_at IS NULL ORDER BY start_at')]
    names = {r['username']: r['name'] for r in c.execute('SELECT username, name FROM profiles')}
    for w in working:
        w['name'] = names.get(w['username'], w['username'])
    camp_unset = [x['label'] for x in campuses(c) if x['lat'] is None]
    return dict(pending=pending, long_open=long_open, no_profile=no_profile, working=working, camp_unset=camp_unset)


LIVE_ORDER = {'break': 0, 'on': 1, 'late': 2, 'wait': 3, 'done': 4, 'leave': 5, 'off': 6}
LIVE_LABEL = {'break': '休息中', 'on': '上班中', 'late': '尚未打卡', 'wait': '尚未到上班時間', 'done': '已下班',
              'leave': '今日請假', 'off': '今日無排班'}


def live_board(c, people=None):
    """今天每位員工的即時打卡狀態（2026-12 使用者要求「管理者要看到員工即時打卡狀態以及休息時間」）。
    每人：狀態、今天的班、上下班時間、每一段休息、休息合計、目前工時；跨夜還沒下班的班也算進來。"""
    today, now = today_tw(), now_ts()
    now_hm = tw(now).strftime('%H:%M')
    camps = {x['slug']: x['label'] for x in campuses(c)}
    rows = []
    for p in (people if people is not None else people_list()):
        if not p['profile']:
            continue
        u = p['username']
        shifts = day_shifts(c, u, today)
        op = open_shift(c, u)
        if op and not any(x['id'] == op['id'] for x in shifts):     # 昨天上班、到現在還沒下班
            op = dict(op)
            op['breaks'] = breaks_of(c, op['id'])
            op['total'], op['rest'], op['work'] = shift_seconds(op, op['breaks'])
            shifts.insert(0, op)
        sched = schedule_for_day(c, u, today)
        items = (sched or {}).get('items') or []
        on_break = next((b for x in shifts if not x['end_at'] for b in x['breaks'] if not b['end_at']), None)
        if on_break:
            status = 'break'
        elif any(not x['end_at'] for x in shifts):
            status = 'on'
        elif shifts:
            status = 'done'
        elif sched and sched.get('leave_type') and not items:
            status = 'leave'
        elif items:
            status = 'late' if now_hm >= min(x['start'] for x in items) else 'wait'
        else:
            status = 'off'
        brks = [dict(start=fmt(b['start_at'], '%H:%M'), end=fmt(b['end_at'], '%H:%M') if b['end_at'] else '',
                     minutes=int(((b['end_at'] or now) - b['start_at']) // 60))
                for x in shifts for b in x['breaks']]
        rows.append(dict(
            username=u, name=p['name'], status=status,
            campus=(camps.get(next((x['campus'] for x in shifts if not x['end_at']), ''), '')     # 上班中：現在在哪個校區
                    or '・'.join(camps[x] for x in [p['profile']['campus']] + extra_slugs(p['profile']) if x in camps)), label=LIVE_LABEL[status],
            sched=[f"{x['start']}–{x['end']}" for x in items], leave_type=(sched or {}).get('leave_type') or '',
            overtime=bool((sched or {}).get('overtime')),
            shifts=[dict(start=fmt(x['start_at'], '%H:%M' if tw(x['start_at']).date() == today else '%m/%d %H:%M'),
                         end=fmt(x['end_at'], '%H:%M') if x['end_at'] else '',
                         manual=x.get('start_lat') is None and u not in HIDE_EDIT_MARKS, net=net_note(x)) for x in shifts],
            breaks=brks, break_since=on_break['start_at'] if on_break else None,
            rest=sum(x['rest'] for x in shifts), work=sum(x['work'] for x in shifts)))
    rows.sort(key=lambda r: (LIVE_ORDER[r['status']], r['name']))
    counts = {k: sum(1 for r in rows if r['status'] == k) for k in LIVE_ORDER}
    return dict(rows=rows, counts=counts, at=fmt(now, '%H:%M:%S'))


@bp.route('/manage/live')
@hr_admin_required
def manage_live():
    """即時狀態那一塊的 HTML，員工與工時頁每 30 秒抓一次換掉。"""
    c = conn()
    try:
        live = live_board(c)
    finally:
        c.close()
    resp = make_response(render_template('hr/_live.html', live=live, hm=hm))
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@bp.route('/manage/people')
@hr_admin_required
def manage_people():
    year, month = month_arg()
    people = people_list()
    c = conn()
    try:
        for p in people:
            if p['profile']:
                days = month_data(c, p['username'], year, month)
                p['month_work'] = sum(v['work'] for v in days.values())
                p['month_days'] = len(days)
                p['ot_days'], p['ot_hours'] = overtime_month(c, p['username'], year, month)
                bal = leave_balance(c, p['username'], p['profile'])
                p['leave_left'] = bal['left'] if bal else 0
        live = live_board(c, people)
    finally:
        c.close()
    camp_names = {x['slug']: x['label'] for x in campuses()}
    for p in people:
        if p['profile']:
            p['campus_label'] = '・'.join(camp_names[x] for x in [p['profile']['campus']] + extra_slugs(p['profile']) if x in camp_names)
    # 篩選校區、身分（2026-12 使用者要求）：校區含「其他可打卡校區」；有篩選時尚未建檔的帳號不列
    f_campus = request.args.get('campus', '')
    f_type = request.args.get('type', '')
    if f_campus not in camp_names:
        f_campus = ''
    if f_type not in EMP_TYPES:
        f_type = ''
    total = len(people)
    if f_campus:
        people = [p for p in people if p['profile'] and f_campus in [p['profile']['campus']] + extra_slugs(p['profile'])]
    if f_type:
        people = [p for p in people if p['profile'] and p['profile']['emp_type'] == f_type]
    return render_template('hr/manage_people.html', people=people, year=year, month=month, camp_names=camp_names,
                           hours=hours, live=live, hm=hm, f_campus=f_campus, f_type=f_type, total=total)


@bp.route('/manage/people/<username>', methods=['GET', 'POST'])
@hr_admin_required
def manage_person(username):
    prof = profile_of(username)
    acct = admin._load_users().get(username)
    if not acct and not prof:
        abort(404)
    error = None
    vals = prof or {}
    if request.method == 'POST':
        error, vals = profile_form(username, prof, by_admin=True)
        if not error:
            admin.log_action('修改員工資料', username)
            flash('員工資料已更新')
            return redirect(url_for('hr.manage_person', username=username))
        vals = dict(prof or {}, **vals)
    if prof:
        admin.log_action('查看員工資料', username)
    return render_template('hr/onboarding.html', vals=vals, existing=prof, error=error, by_admin=True,
                           campuses=campuses(), genders=GENDERS, education=EDUCATION, file_kinds=FILE_KINDS, photo_upload=PHOTO_UPLOAD, new_hire_from=NEW_HIRE_FROM if PHOTO_REQUIRED else '9999-12-31', photo_required=PHOTO_REQUIRED, extra=extra_slugs(vals),
                           target=username, acct=acct)


@bp.route('/manage/file/<int:file_id>')
@hr_admin_required
def manage_file(file_id):
    """證件照片：只有打卡區管理者能看，每次看都記錄。"""
    c = conn()
    try:
        f = c.execute('SELECT * FROM files WHERE id = ?', (file_id,)).fetchone()
    finally:
        c.close()
    if not f:
        abort(404)
    try:
        with open(os.path.join(files_dir(), f['path']), 'rb') as fh:
            data = fernet().decrypt(fh.read())
    except Exception:
        abort(404)
    admin.log_action(f"查看{FILE_KINDS.get(f['kind'], '證件')}照片", f['username'])
    resp = Response(data, mimetype=f['mime'])
    resp.headers['Cache-Control'] = 'no-store, private'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Content-Disposition'] = 'inline'
    return resp


# ---------------------------------------------------------------------------
# 新的排班／請假申請寄信通知管理者（2026-12 使用者要求「有新的請假或排班申請時寄信通知管理者，不用每天上去看」）
# 寄件帳號沿用官網諮詢通知的 instance/mail.json（lead_mail）；收件人在「校區與設定」填，
# 沒填過就不寄（使用者說信箱另外定）。在背景寄，寄失敗不影響申請，結果記在 instance/mail_log.txt
# ---------------------------------------------------------------------------

REQ_KIND_NAMES = {'initial': '首次固定班表', 'change': '長期更改班表', 'temp': '請假／單日改班'}
EMAIL_RE = re.compile(r'^[^@\s,]+@[^@\s,]+\.[^@\s,]+$')


def get_setting(key, default=None, c=None):
    own = c is None
    c = c or conn()
    try:
        r = c.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
    finally:
        if own:
            c.close()
    return r['value'] if r else default


def set_setting(key, value):
    c = conn()
    try:
        c.execute('INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value', (key, value))
        c.commit()
    finally:
        c.close()


def notify_emails(c=None):
    """排班／請假通知要寄給誰（list）。使用者要求「信箱另外定」：沒設定過就不寄。"""
    v = get_setting('notify_email', '', c) or ''
    return [x.strip() for x in v.split(',') if x.strip()]


def request_mail(name, kind, row):
    """組出通知信的主旨與內文（只寫審核需要的內容，不放個資）。"""
    kn = REQ_KIND_NAMES.get(kind, kind)
    lines = [f'申請人：{name}', f'種類：{kn}']
    if kind == 'temp':
        lines.append(f"日期：{row.get('day')}")
        if row.get('leave_type'):
            lines.append(f"假別：{row['leave_type']}　{fmt_hours(row.get('leave_hours') or 0)}")
        segs = '、'.join(f"{x['start']}–{x['end']}" for x in row.get('items') or [])
        lines.append('當日班表：' + (segs or '全天不上班'))
    else:
        if row.get('effective'):
            lines.append(f"生效日期：{row['effective']}")
        by_day = {}
        for x in row.get('items') or []:
            by_day.setdefault(x.get('wd'), []).append(f"{x['start']}–{x['end']}")
        if by_day:
            lines.append('每週班表：' + '；'.join(f"週{WEEKDAYS[int(d)]} {'、'.join(v)}" for d, v in sorted(by_day.items(), key=lambda t: int(t[0]))))
    if row.get('reason'):
        lines.append(f"原因：{row['reason']}")
    import school_site
    link = (school_site.base_url() or 'https://www.tlc.tw').rstrip('/') + '/admin/hr/manage/schedules'
    subject = f"【排班申請】{name} {kn}" + (f"（{row.get('day')}{'・' + row['leave_type'] if row.get('leave_type') else ''}）" if kind == 'temp' else '')
    body = ('打卡區有一筆新的申請待您審核：\n\n' + '\n'.join(lines) +
            f'\n\n審核連結：{link}\n（須先登入工作人員後台）\n\n此信件由打卡區系統自動寄出，請勿直接回覆。')
    return subject, body


def notify_request(name, kind, row):
    """在背景寄通知信；沒設定寄件帳號或收件人就略過（記在 mail_log）。"""
    import lead_mail
    try:
        to = notify_emails()
    except Exception:
        to = []
    cfg = lead_mail.load_config()
    if not to or not cfg:
        lead_mail.log(f"排班申請通知沒寄：{'還沒設定寄件帳號' if not cfg else '沒有收件人'}（{name} {REQ_KIND_NAMES.get(kind, kind)}）")
        return None
    subject, body = request_mail(name, kind, row)

    def run():
        try:
            lead_mail.send(cfg, to, subject, body)
            lead_mail.log(f'排班申請通知已寄給 {len(to)} 人：{subject}')
        except Exception as e:
            lead_mail.log(f'排班申請通知寄送失敗：{subject}：{type(e).__name__}: {e}')
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t



@bp.route('/myip')
def my_ip():
    """查我的網路位址：人在校區、連著辦公室 Wi-Fi 打開這頁，把位址傳給管理者手動登記（2026-12 使用者要求，不用管理者親自跑一趟）。
    不用登入（使用者要求，誰都能幫忙查）；只顯示對方自己的位址，「是哪個校區登記過的」只給登入的工作人員看。"""
    ip = client_ip()
    try:
        ok = ipaddress.ip_address(ip).is_global
    except ValueError:
        ok = False
    hits = []
    c = conn() if me() else None
    try:
        hits = c and [campus_of(r['campus'], c)['label'] for r in c.execute('SELECT DISTINCT campus FROM campus_networks').fetchall()
                if campus_of(r['campus'], c) and any(same_network(ip, n['ip']) for n in campus_networks(c, r['campus']))]
    finally:
        if c:
            c.close()
    resp = make_response(render_template('hr/myip.html', ip=ip, ok=ok, hits=hits or [], logged_in=bool(me())))
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@bp.route('/manage/settings', methods=['GET', 'POST'])
@hr_admin_required
def manage_settings():
    u = me()
    owner = is_hr_full(u)
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'campus':
            slug = request.form.get('slug')
            camp = campus_of(slug)
            if not camp:
                abort(404)
            try:
                lat = float(request.form.get('lat'))
                lng = float(request.form.get('lng'))
                radius = int(request.form.get('radius') or DEFAULT_RADIUS)
                if not (21 <= lat <= 27 and 118 <= lng <= 123) or not (30 <= radius <= 2000):
                    raise ValueError
            except (TypeError, ValueError):
                flash('座標或範圍有誤：座標須位於台灣（例如 25.0445, 121.5148），範圍為 30～2000 公尺', 'warn')
                return redirect(url_for('hr.manage_settings'))
            c = conn()
            c.execute('UPDATE campuses SET lat = ?, lng = ?, radius = ?, updated_by = ?, updated_at = ? WHERE slug = ?',
                      (lat, lng, radius, admin.staff_name(), admin._now(), slug))
            c.commit()
            c.close()
            admin.log_action(f"設定校區打卡位置（{camp['label']}，範圍 {radius} 公尺）")
            flash(f"{camp['label']}的打卡位置已更新")
        elif action in ('net_add', 'net_del'):
            slug = request.form.get('slug')
            camp = campus_of(slug)
            if not camp:
                abort(404)
            c = conn()
            try:
                if action == 'net_add':
                    typed = (request.form.get('ip') or '').strip()
                    ip = typed or client_ip()
                    try:
                        addr = ipaddress.ip_address(ip)
                    except ValueError:
                        flash('網路位址格式不正確，請完整複製「查詢網路位址」頁面顯示的位址後貼上' if typed
                              else '無法取得您目前的網路位址，請重新整理後再試', 'warn')
                        return redirect(url_for('hr.manage_settings'))
                    if typed and not addr.is_global:
                        flash('此為區域網路內部位址（例如 192.168 開頭），無法用於辨識校區；'
                              '請於校區開啟「查詢網路位址」頁面，依頁面顯示的位址填寫', 'warn')
                        return redirect(url_for('hr.manage_settings'))
                    ip = str(addr)
                    if any(same_network(ip, n['ip']) for n in campus_networks(c, slug)):
                        flash(f"您目前的網路已登記於{camp['label']}")
                    else:
                        label = (request.form.get('label') or '').strip()[:40]
                        c.execute('INSERT INTO campus_networks (campus, ip, label, added_by, added_at) VALUES (?, ?, ?, ?, ?)',
                                  (slug, ip, label, admin.staff_name(), admin._now()))
                        c.commit()
                        admin.log_action(f"登記辦公室網路（{camp['label']}：{ip}{'，手動輸入' if typed else ''}）")
                        flash(f"已登記：此後{camp['label']}的員工須連接此網路（{ip}）方可上下班打卡")
                else:
                    nid = int(request.form.get('id') or 0)
                    row = c.execute('SELECT * FROM campus_networks WHERE id = ? AND campus = ?', (nid, slug)).fetchone()
                    if row:
                        c.execute('DELETE FROM campus_networks WHERE id = ?', (nid,))
                        c.commit()
                        admin.log_action(f"移除辦公室網路（{camp['label']}：{row['ip']}）")
                        left = campus_networks(c, slug)
                        flash(f"已移除 {row['ip']}" + ('' if left else f"；{camp['label']}目前不檢查網路，僅檢查定位"))
            finally:
                c.close()
        elif action in ('pc_set', 'pc_del'):
            slug = request.form.get('slug')
            camp = campus_of(slug)
            if not camp:
                abort(404)
            c = conn()
            try:
                if action == 'pc_set' and not OFFICE_PC_ENABLED:
                    abort(404)
                if action == 'pc_set':
                    cookie, err = add_beacon(c, camp, (request.form.get('label') or '').strip()[:40], admin.staff_name())
                    if not cookie:
                        flash(err, 'warn')
                        return redirect(url_for('hr.manage_settings'))
                    flash(f"此電腦已設為{camp['label']}的辦公室電腦：此後開啟本網站時將自動回報辦公室網路位址，"
                          f"{camp['label']}的員工須連接辦公室網路方可上下班打卡")
                    return set_beacon_cookie(redirect(url_for('hr.manage_settings')), cookie)
                else:
                    bid = int(request.form.get('id') or 0)
                    row = c.execute('SELECT * FROM campus_beacons WHERE id = ? AND campus = ?', (bid, slug)).fetchone()
                    if row:
                        c.execute('DELETE FROM campus_beacons WHERE id = ?', (bid,))
                        c.commit()
                        admin.log_action(f"取消辦公室電腦（{camp['label']}）")
                        flash(f"已取消{camp['label']}的一台辦公室電腦")
            finally:
                c.close()
        elif action == 'device_lock':
            on = request.form.get('on') == '1'
            set_setting('device_lock', '1' if on else '0')
            admin.log_action('個人手機打卡限制：' + ('開啟' if on else '關閉'))
            flash('已開啟：上下班打卡僅限已綁定的個人手機' if on else '已關閉個人手機打卡限制')
        elif action == 'device_reset':
            target = request.form.get('username') or ''
            c = conn()
            try:
                n = c.execute('DELETE FROM devices WHERE username = ?', (target,)).rowcount
                c.commit()
            finally:
                c.close()
            if n:
                admin.log_action('重設打卡手機綁定', target)
            flash('已重設綁定，該員工下次打卡成功的手機將成為新的打卡手機' if n else '此員工目前未綁定手機')
        elif action == 'notify':
            raw = request.form.get('notify_email') or ''
            mails = [x.strip() for x in re.split(r'[,，;；\s]+', raw) if x.strip()]
            bad = [m for m in mails if not EMAIL_RE.match(m)]
            if bad or len(mails) > 10:
                flash('電子郵件格式不正確：' + '、'.join(bad[:3]) if bad else '最多 10 個信箱', 'warn')
                return redirect(url_for('hr.manage_settings'))
            set_setting('notify_email', ', '.join(mails))
            admin.log_action('設定排班／請假通知信箱：' + (', '.join(mails) or '不寄'))
            flash('通知信箱已更新' if mails else '已關閉排班／請假通知信')
        elif action == 'notify_test':
            import lead_mail
            to, cfg = notify_emails(), lead_mail.load_config()
            if not cfg:
                flash('系統尚未設定寄件帳號，無法寄送', 'warn')
            elif not to:
                flash('尚未填寫通知信箱', 'warn')
            else:
                try:
                    lead_mail.send(cfg, to, '【排班申請】測試信', '此為打卡區測試信。日後如有新的請假或排班申請，將寄送至此信箱。')
                    lead_mail.log('排班申請通知測試信已寄出')
                    flash('測試信已寄送至：' + ', '.join(to))
                except Exception as e:
                    lead_mail.log(f'排班申請通知測試信失敗：{type(e).__name__}: {e}')
                    flash('寄送失敗，請稍後再試', 'warn')
        elif action in ('hr_on', 'hr_off'):
            if not owner:
                abort(403, description='僅擁有者或 admin 帳號可指定打卡區管理者')
            target = request.form.get('username')

            def change(users):
                if target not in users or target == admin.owner_of(users) or target in HR_FULL_ACCOUNTS:
                    return False
                users[target]['hr_admin'] = action == 'hr_on'
                return True
            if admin._update(change):
                admin.log_action('設為打卡區管理者' if action == 'hr_on' else '取消打卡區管理者', target)
                flash('已更新打卡區管理者')
        return redirect(url_for('hr.manage_settings'))
    accounts = [dict(a, hr=is_hr_admin(a), full=is_hr_full(a)) for a in staff_accounts().values()]
    accounts.sort(key=lambda a: (not a['hr'], a['username']))
    import lead_mail
    c = conn()
    nets = {}
    for n in campus_networks(c):
        nets.setdefault(n['campus'], []).append(n)
    pcs = {}
    for b in campus_beacons(c):
        pcs.setdefault(b['campus'], []).append(dict(b, at=fmt(b['last_at'], '%m/%d %H:%M') if b['last_at'] else '',
                                                    mine=b['token_hash'] == _beacon_hash(request.cookies.get(BEACON_COOKIE) or '')))
    _names = {p['username']: p['name'] for p in people_list()}
    devices = [dict(username=r['username'], name=_names.get(r['username'], r['username']), label=device_label(r['ua']), at=r['bound_at'])
               for r in c.execute('SELECT * FROM devices ORDER BY bound_at DESC')]
    lock_on = device_lock_on(c)
    c.close()
    return render_template('hr/manage_settings.html', device_lock=lock_on, devices=devices, campuses=campuses(), accounts=accounts, owner=owner, nets=nets, pcs=pcs, office_pc=OFFICE_PC_ENABLED,
                           office_links={x['slug']: office_link(x['slug']) for x in campuses()} if OFFICE_PC_ENABLED else {},
                           my_ip=client_ip(), same_network=same_network,
                           owner_name=admin.owner_name(), notify_to=notify_emails(),
                           mail_ready=bool(lead_mail.load_config()))


def register(app):
    """由 app.py 在 admin.register 之後呼叫。"""
    _['app'] = app
    app.register_blueprint(bp)
