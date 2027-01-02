"""管理員後台：登入與單字的新增、編輯、刪除（題庫的編輯在 admin_bank.py）。

網址一律在 /admin 底下，要先用自己的帳號密碼登入才能進去（2026-12 起每個工作人員一組帳號，管理者可以新增、停用）：
- 網站會透過 share.bat 的公開連結給外面的人看，學生又只靠網址裡的編號辨識，
  所以後台一定要有密碼，不能讓拿到連結的人改資料
- 第一個管理者帳號要「在櫃台電腦本機」（http://127.0.0.1:5000/admin）建立；
  從公開連結進來的人不能建立
- 密碼只存雜湊值在 instance/admin.json（不進 git）；管理者忘記密碼雙擊 reset_admin_password.bat
- 同一個來源連續輸錯 5 次、或同一個帳號連續輸錯 10 次，鎖 10 分鐘

單字的規則（學生的學習紀錄與收藏都綁在單字的編號上）：
- 編輯：直接改那一筆，編號不變，學生紀錄自動跟著
- 刪除：不真的刪，移到「回收區」（課程改成 TRASH:原課程），學生看不到，但紀錄都還在，
  之後可以從回收區救回
- 管理員動過的字會標 admin_locked，並記下它原本在單字檔裡的位置（src_key）。
  run.bat 每次啟動都會重新匯入單字檔，import_sheet.py 遇到這些字會跳過，
  所以後台改的內容、刪掉的字都不會被單字檔蓋回去
"""
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime
from functools import wraps

import bot_check
from flask import (Blueprint, abort, flash, g, has_request_context, redirect, render_template, request, session,
                   url_for)
from sqlalchemy import func, or_
from werkzeug.security import check_password_hash, generate_password_hash

bp = Blueprint('admin', __name__, url_prefix='/admin')
_ = {}   # register() 放進來的主程式物件

TRASH = 'TRASH:'
LEVELS = ['不分級', '基礎級', '中級', '中高級', '進階級', '1級', '2級', '3級', '4級', '5級', '6級',   # 1～6 級：韓檢
          'N5', 'N4', 'N3', 'N2', 'N1']   # 日檢
PAGE_SIZE = 50
MAX_FAILS, LOCK_SECONDS = 5, 600
# 鎖的單位是「來源 IP＋帳號」：搬到雲端後補習班裡所有電腦對外是同一個 IP，
# 以前只看 IP，一個人輸錯 5 次全部員工一起被鎖 10 分鐘（2026-12 員工反映登不進去）。
# 同一個 IP 不分帳號另外有比較寬的上限，擋大量亂猜。
MAX_IP_FAILS = 30
_fails = {}   # 'ip:…'、'ipuser:…'、'user:…' → [連續失敗次數, 鎖到什麼時候]


# ---------------------------------------------------------------------------
# 帳號與登入（2026-12 改成每個人一組帳號密碼）
# ---------------------------------------------------------------------------
# 帳號存在 instance/admin.json（不進 git；quiz.db 有進 git，所以不能放那裡）：
#   {"users": {"帳號": {name, role: admin|staff, password_hash, active, version, must_change,
#                       created_at, created_by, last_login}}}
# - 管理者（admin）：審核開通學生、看諮詢名單，另外可以新增、停用工作人員帳號、幫他們重設密碼
# - 工作人員（staff）：審核開通學生、看諮詢名單
# - 唯讀人員（viewer）：只能瀏覽學生資料與登記學員出席，不能開通、改權限、修改或刪除任何東西，也看不到諮詢名單
#   （2026-12 使用者要求）。擋在伺服器端：login_required 一律拒絕 POST，accounts.guard 擋預覽學生畫面時的寫入
# - 舊版只有一組共用密碼：第一次載入時自動變成帳號 admin（管理者），密碼不變
# - 每個帳號有自己的 version：停用、重設密碼、改密碼時換掉，該帳號在其他裝置的登入就失效
# - 管理者新增帳號或重設密碼時給的是臨時密碼，本人第一次登入要先改成自己的密碼

ROLES = {'admin': '管理者', 'staff': '工作人員', 'viewer': '唯讀人員', 'teacher': '教師'}
# 教師（2026-12-15 使用者要求「老師的功能只能上傳講義」）：排課選課只能開課表（找自己的課）與課程單元（上傳、修改、下架講義），
# 不能點名報到、看出席、看班級學生；打卡區照常使用
TEACHER_ENDPOINTS = ('admin.home', 'admin.change_password', 'admin.logout', 'admin.view_as', 'cls.timetable', 'cls.teach_page', 'cls.course_page',
                     'cls.unit_file_staff')
# 擁有者可以切換的視角
VIEW_ROLES = ('admin', 'staff', 'teacher')
USERNAME_RE = re.compile(r'[a-z0-9][a-z0-9._-]{2,29}')
MIN_PASSWORD = 8
MAX_USER_FAILS = 10          # 同一個帳號（不分來源）連續輸錯 10 次也鎖 10 分鐘
_lock = threading.Lock()
_DUMMY_HASH = generate_password_hash('not-a-real-password')


def _admin_file():
    return os.path.join(_['app'].instance_path, 'admin.json')


def _read_file():
    try:
        with open(_admin_file(), encoding='utf-8') as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_file(data):
    path = _admin_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)   # 整個檔換掉，寫到一半當機也不會壞


def _now():
    return datetime.now().strftime('%Y-%m-%d %H:%M')


def _users_from(data):
    """檔案內容 → {帳號: 資料}。舊版只有一組共用密碼時，轉成帳號 admin（管理者），密碼不變。"""
    users = data.get('users')
    if isinstance(users, dict):
        return users, False
    if data.get('password_hash'):
        return {'admin': dict(name='管理者', role='admin', password_hash=data['password_hash'], active=True,
                              version=secrets.token_hex(8), must_change=False, created_at=_now(),
                              created_by='（原本的共用密碼）', last_login='')}, True
    return {}, False


def _load_users():
    users, migrated = _users_from(_read_file())
    if migrated:
        return _update(lambda u: u)
    return users


def _update(fn):
    """在鎖裡讀出帳號、交給 fn 修改、再寫回去。fn 回傳的東西原樣傳回。"""
    with _lock:
        data = _read_file()
        users, _m = _users_from(data)
        result = fn(users)
        gone = data.get('deleted') or {}
        _write_file({'users': users, **({'deleted': gone} if gone else {})})
        return result


def deleted_users():
    """已刪除的帳號 {帳號: 資料}：不能登入、各處都不列，但資料留著可以復原（2026-12-26）。"""
    return _read_file().get('deleted') or {}


def move_account(username, by=None):
    """刪除帳號（by＝誰刪的）或復原（by 空白）。回傳說明文字代表沒有成功。能不能刪由呼叫的地方先檢查。"""
    with _lock:
        data = _read_file()
        users, _m = _users_from(data)
        gone = data.get('deleted') or {}
        if username not in (users if by else gone):
            return '查無此帳號'
        if by:
            gone[username] = dict(users.pop(username), deleted_at=_now(), deleted_by=by)
        else:
            if find_username(users, username):
                return '已有相同名稱的帳號，無法復原'
            users[username] = {k: v for k, v in gone.pop(username).items() if k not in ('deleted_at', 'deleted_by')}
            users[username].update(active=False, version=secrets.token_hex(8))   # 復原後先停用，要用再按「恢復此帳號」
        _write_file({'users': users, **({'deleted': gone} if gone else {})})


def has_admin():
    return any(u.get('role') == 'admin' and u.get('active') for u in _load_users().values())


def has_password():   # 舊名稱，保留給其他程式用
    return bool(_load_users())


def password_problem(pw, username=''):
    if len(pw) < MIN_PASSWORD:
        return f'密碼至少須 {MIN_PASSWORD} 個字元'
    if len(pw) > 128:
        return '密碼長度過長'
    if username and pw.lower() == username.lower():
        return '密碼不得與帳號相同'
    return None


# 更改登入帳號時可以用的格式（2026-12-09 使用者要求帳號「felicity E.」）：英文大小寫、數字、. _ - 與中間的空格。
# 自己申請、新增帳號仍用上面較嚴格的 USERNAME_RE；登入時不分大小寫、空格多打少打都找得到（find_username）
RENAME_RE = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9._-]| (?! )){1,28}[A-Za-z0-9._-]')


def _fold(name):
    return ' '.join((name or '').split()).lower()


def find_username(users, typed):
    """登入時打的帳號對到實際的帳號：不分大小寫、前後與連續空格不計。找不到回 None。"""
    if typed in users:
        return typed
    t = _fold(typed)
    return next((k for k in users if _fold(k) == t), None)


def username_problem(name):
    if not USERNAME_RE.fullmatch(name or ''):
        return '帳號請使用 3～30 個英文小寫字母、數字或 . _ -（首字須為英文或數字）'
    return None


def is_local_request():
    """是不是在櫃台電腦本機開的（不是經過 Cloudflare 公開連結進來的）。
    cloudflared 也是從本機連到網站，所以要看它加的標頭來分辨。"""
    if request.remote_addr not in ('127.0.0.1', '::1'):
        return False
    return not any(h in request.headers for h in ('Cf-Connecting-Ip', 'Cf-Ray', 'X-Forwarded-For'))


def client_ip():
    return request.headers.get('Cf-Connecting-Ip') or request.remote_addr or '?'


STAFF_SESSION_SECONDS = 8 * 3600   # 工作人員登入 8 小時後要重新輸入密碼（學生的登入可以維持較久）
# 原本編輯單字、題庫的後台先暫停（2026-11 改成學生審核開通）。程式與資料都保留，改成 True 就恢復
EDITOR_ENABLED = False


def current_user():
    """目前登入的工作人員 dict（多一個 username），沒登入回 None。同一個請求只讀一次檔。"""
    if not has_request_context():
        return None
    if 'staff_user' in g:
        return g.staff_user
    user = None
    name = session.get('admin_user')
    if name and time.time() - session.get('admin_at', 0) < STAFF_SESSION_SECONDS:
        users = _load_users()
        u = users.get(name)
        if u and u.get('active') and u.get('version') and session.get('admin') == u['version']:
            user = dict(u, username=name)
            # 擁有者可以切換「管理者／工作人員／老師」視角（2026-12-15 使用者要求），看各身分的畫面與權限；
            # 擁有者身分不變（諮詢名單、尚未開放的排課選課照樣看得到）
            if name == owner_of(users):
                user['can_switch_view'] = True
                view = session.get('view_as')
                if view in VIEW_ROLES and view != 'admin':
                    user['role'] = view
                    user['view_as'] = view
    g.staff_user = user
    return user


def logged_in():
    return current_user() is not None


def is_admin():
    u = current_user()
    return bool(u and u.get('role') == 'admin')


def is_readonly():
    """唯讀人員：只能看，不能改。"""
    u = current_user()
    return bool(u and u.get('role') == 'viewer')


def is_teacher(u=None):
    u = current_user() if u is None else u
    return bool(u and u.get('role') == 'teacher')


def _teacher_parts(name):
    """老師名稱拆成個人：「Hoho/Hiroshi老師」→ {hoho, hiroshi}；不分大小寫，「老師」兩字有沒有寫都一樣。"""
    return {re.sub(r'\s*老師$', '', x.strip()).casefold() for x in re.split(r'[/／、]', name or '')} - {''}


def own_teacher_ids(u=None):
    """教師帳號只能管理自己課程的講義（2026-12-15 使用者要求「個別老師只能上傳他自己課程的講義」）。
    回 None＝不限制（不是教師，或擁有者切到教師視角預覽）；其他＝課表老師編號的集合，空的＝教師但尚未對應到課表上的老師。
    對應：帳號的 cls_teacher（管理者在帳號管理或開通審核時選），沒設定時用帳號名稱比對課表老師的名稱。
    合授的老師（Hoho/Hiroshi）兩位都算自己的課。"""
    u = current_user() if u is None else u
    if not is_teacher(u) or u.get('view_as'):
        return None
    import classes
    rows = [(t['id'], t['name']) for t in classes.teachers()]
    if u.get('cls_teacher'):
        me = next((_teacher_parts(n) for i, n in rows if i == int(u['cls_teacher'])), set())
    else:
        me = next((_teacher_parts(n) for i, n in rows if n == u.get('username')), None) or _teacher_parts(u.get('name'))
    return {i for i, n in rows if me and me <= _teacher_parts(n)}


def staff_can_write():
    """工作人員以上（不含唯讀人員）。"""
    u = current_user()
    return bool(u and u.get('role') in ('admin', 'staff'))


READONLY_MESSAGE = '唯讀帳號僅可瀏覽，無法修改資料'
# 唯讀人員也能送出的表單：改自己的密碼、登出
READONLY_POST_OK = ('admin.change_password', 'admin.logout')
# 唯讀人員可以登記學員出席（2026-12-30 使用者要求「唯讀人員可以KEY出席」）：只開放點名頁的這幾個動作，停課等其他動作照舊擋下；
# 取消與更正只限本人登記的（classes.roll_call 檢查）
READONLY_POST_ACTIONS = {'cls.roll_call': ('checkin', 'absent', 'walkin', 'cancel', 'part', 'part_off', 'legacy', 'legacy_cancel')}


def staff_name():
    """操作紀錄用：「名字（帳號）」。"""
    u = current_user()
    return f"{u.get('name') or u['username']}（{u['username']}）" if u else ''


def login_required(view):
    @wraps(view)
    def wrapper(*a, **kw):
        u = current_user()
        if not u:
            return redirect(url_for('admin.login', next=request.full_path))
        if request.method == 'POST' and request.form.get('csrf') != session.get('admin_csrf'):
            abort(400, description='表單已過期，請重新整理頁面後再次送出')
        if u.get('must_change') and request.endpoint not in ('admin.change_password', 'admin.logout'):
            flash('首次登入（或密碼已重設），請先改為自訂密碼。', 'warn')
            return redirect(url_for('admin.change_password'))
        if (u.get('role') == 'viewer' and request.method not in ('GET', 'HEAD')
                and request.endpoint not in READONLY_POST_OK
                and request.form.get('action') not in READONLY_POST_ACTIONS.get(request.endpoint, ())):
            abort(403, description=READONLY_MESSAGE)
        ep = request.endpoint or ''
        # 教師不用打卡（2026-12-15 使用者要求）：打卡區也不開放，只能上傳講義
        if u.get('role') == 'teacher' and ep not in TEACHER_ENDPOINTS:
            if request.method not in ('GET', 'HEAD'):
                abort(403, description='教師帳號僅可上傳課程講義')
            flash('教師帳號僅可上傳課程講義。', 'warn')
            return redirect(url_for('admin.home'))
        return view(*a, **kw)
    return wrapper


def owner_of(users):
    """擁有者帳號（補習班經營者本人）：只有擁有者能開放／關閉別人的諮詢名單（2026-12 使用者要求「只有我能設置」）。
    帳號有 owner 標記的那個；沒有標記時是最早建立、還能用的管理者（原本共用密碼轉來的 admin 或櫃台電腦第一次設定的帳號）。"""
    admins = [(k, u) for k, u in users.items() if u.get('role') == 'admin' and u.get('active') and u.get('status') != 'pending']
    marked = [k for k, u in admins if u.get('owner')]
    if marked:
        return marked[0]
    admins.sort(key=lambda kv: (kv[1].get('created_at') or '', kv[0] != 'admin', kv[0]))
    return admins[0][0] if admins else None


def owner_name():
    return owner_of(_load_users())


def is_owner(u=None):
    u = current_user() if u is None else u
    return bool(u and u.get('username') and u['username'] == owner_name())


# 諮詢名單權限管理者（2026-12-21 使用者要求「FELICITY 這位管理者也要可以更改各校區工作人員可以看諮詢名單的地區跟權限」）：
# 除了擁有者，這些帳號也能開放／關閉別人的諮詢名單、設定可看哪些校區。帳號曾改名（felicity.e → felicity E.），比對時不分大小寫與空格。
# 擁有者可在帳號管理另外指定或取消（帳號的 leads_admin；有設定時以設定為準）。
DEFAULT_LEADS_ADMINS = ('felicity.e', 'felicity e.')


def can_manage_leads(u=None):
    """能不能設定別人的諮詢名單權限與可看校區：擁有者，或諮詢名單權限管理者（停用、待開通、唯讀、教師不行）。"""
    u = current_user() if u is None else u
    if not u or not u.get('username') or u.get('view_as'):    # 擁有者切到工作人員／老師視角時照那個身分
        return False
    if is_owner(u):
        return True
    if not u.get('active', True) or u.get('status') == 'pending' or u.get('role') not in ('admin', 'staff'):
        return False
    if 'leads_admin' in u:
        return bool(u['leads_admin'])
    return _fold(u['username']) in DEFAULT_LEADS_ADMINS


def can_view_leads(u=None):
    """能不能看官網諮詢名單（2026-12 使用者要求另外開權限）：擁有者一定可以；其他人看帳號的 leads 開關，
    只有擁有者能改。沒設定過時管理者、工作人員預設可以，唯讀人員預設不行。"""
    u = current_user() if u is None else u
    if not u:
        return False
    if is_owner(u) or can_manage_leads(u):
        return True
    if 'leads' in u:
        return bool(u['leads'])
    return u.get('role') in ('admin', 'staff')


def lead_campus_names():
    """官網諮詢表單可以選的校區（site_info.json 的 campuses 的 name，例如「新竹」）。"""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'public_site', 'site_info.json'), encoding='utf-8') as f:
            return [c['name'] for c in json.load(f).get('campuses') or [] if c.get('name')]
    except (OSError, ValueError):
        return []


def leads_campuses(u=None):
    """這個帳號只能看哪些校區的諮詢名單（2026-12-09 使用者要求「BELLA 只能看到新竹的諮詢名單」）。
    回傳 None＝全部校區都看得到；list＝只看這些校區（校區空白的名單也看不到）。擁有者一定全部看得到。"""
    u = current_user() if u is None else u
    if not u or is_owner(u) or can_manage_leads(u):
        return None
    v = u.get('leads_campuses')
    return list(v) if isinstance(v, list) and v else None


def student_campuses(u=None):
    """這個帳號可以看哪些校區的學生（2026-12-15 使用者要求「各校區的工作人員只能看到該校區學生的申請，包含 AI學習系統的開通」）。
    回傳 None＝全部校區；list＝只看這些校區（例如 ['新竹']）。擁有者與管理者預設全部；
    工作人員、唯讀人員預設是申請時填的任職校區；沒填或填線上的，改看打卡區建檔的任職校區（含管理者另外勾的，
    2026-12-31 使用者要求「各分校只看得到各分校資訊」），兩邊都沒有＝全部。管理者可在帳號管理改成別的校區或全部校區。"""
    if u is None and has_request_context():      # 清單逐位學員都會問，同一個請求只算一次
        if 'student_campuses' not in g:
            g.student_campuses = _student_campuses(current_user())
        return g.student_campuses
    return _student_campuses(current_user() if u is None else u)


def _student_campuses(u):
    if not u or is_owner(u):
        return None
    v = u.get('student_campuses')
    if isinstance(v, list):
        return list(v) or None          # [] 是管理者明確設定的「全部校區」
    if u.get('role') in ('staff', 'viewer') and u.get('campus') in lead_campus_names():
        return [u['campus']]
    if u.get('role') in ('staff', 'viewer') and u.get('username'):
        import staff_hr
        names = lead_campus_names()
        return [x for x in staff_hr.work_campuses(u['username']) if x in names] or None
    return None


def campus_ok(campus, u=None):
    """這個校區（學生的 campus，例如「新竹」）目前登入的人看不看得到。"""
    sc = student_campuses(u)
    return sc is None or (campus or '') in sc


def is_neihu(student_no):
    """學號 B 加數字開頭＝以前內湖校的學生（校區已停，現在多半登記在台北）。"""
    return bool(re.match(r'B\d', (student_no or '').strip(), re.I))


def student_ok(campus, student_no, u=None):
    """這位學生目前登入的人看不看得到：自己校區的，或以前內湖校的（2026-12-28 使用者要求「內湖的就全部人都能看到」）。"""
    return campus_ok(campus, u) or is_neihu(student_no)


def leads_required(view):
    """官網諮詢名單：要有「可看諮詢名單」權限。唯讀人員就算開了也只能看（POST 由 login_required 擋）。"""
    @wraps(view)
    @login_required
    def wrapper(*a, **kw):
        if not can_view_leads():
            abort(403, description='您的帳號未開通「官網諮詢名單」權限，請洽管理者開通')
        return view(*a, **kw)
    return wrapper


def admin_required(view):
    """只有管理者能用（工作人員帳號管理）。"""
    @wraps(view)
    @login_required
    def wrapper(*a, **kw):
        if not is_admin():
            abort(403, description='此頁面僅限管理者使用')
        return view(*a, **kw)
    return wrapper


def _start_session(username, version):
    # 只換掉工作人員的登入資料，同一個瀏覽器裡學生的登入不受影響
    for k in ('admin', 'admin_user', 'admin_csrf', 'admin_at'):
        session.pop(k, None)
    g.pop('staff_user', None)
    session.permanent = True
    session['admin'] = version
    session['admin_user'] = username
    session['admin_at'] = time.time()
    session['admin_csrf'] = secrets.token_hex(16)


def log_action(action, target=''):
    """工作人員做了什麼，記在 instance/staff_log.jsonl（不進 git），審核頁與帳號頁看得到。"""
    try:
        path = os.path.join(_['app'].instance_path, 'staff_log.jsonl')
        rec = dict(at=_now(), user=(current_user() or {}).get('username', ''), name=staff_name(),
                   action=action, target=str(target))
        with _lock, open(path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except OSError:
        pass


def read_log(target=None, user=None, limit=20):
    path = os.path.join(_['app'].instance_path, 'staff_log.jsonl')
    try:
        with open(path, encoding='utf-8') as f:
            lines = f.readlines()[-5000:]
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if (target is None or r.get('target') == str(target)) and (user is None or r.get('user') == user):
            out.append(r)
            if len(out) >= limit:
                break
    return out


@bp.app_context_processor
def _inject():
    return {'admin_csrf': session.get('admin_csrf', ''), 'staff_user': current_user, 'staff_roles': ROLES,
            'staff_readonly': is_readonly, 'staff_teacher': is_teacher, 'can_view_leads': can_view_leads, 'can_manage_leads': can_manage_leads, 'leads_campuses': leads_campuses, 'student_campuses': student_campuses, 'lead_campus_names': lead_campus_names, 'is_owner': is_owner, 'owner_name': owner_name,
            'pending_staff_count': lambda: sum(u.get('status') == 'pending' for u in _load_users().values())}


@bp.route('/setup', methods=['GET', 'POST'])
def setup():
    """建立第一個管理者帳號。只有在沒有任何可用的管理者帳號時、而且只能在櫃台電腦本機操作。"""
    if has_admin():
        return redirect(url_for('admin.login'))
    local = is_local_request()
    error = None
    vals = {'username': '', 'name': ''}
    if request.method == 'POST' and local:
        vals = {'username': (request.form.get('username') or '').strip().lower(),
                'name': (request.form.get('name') or '').strip()[:30]}
        pw, pw2 = request.form.get('password', ''), request.form.get('password2', '')
        error = username_problem(vals['username']) or password_problem(pw, vals['username'])
        if not error and pw != pw2:
            error = '兩次輸入的密碼不一致'

        def add(users):
            if has_admin_in(users):
                return None
            u = users.get(vals['username'])
            if u and u.get('role') != 'admin':
                return 'taken'
            users[vals['username']] = dict(name=vals['name'] or vals['username'], role='admin',
                                           password_hash=generate_password_hash(pw), active=True,
                                           version=secrets.token_hex(8), must_change=False,
                                           created_at=_now(), created_by='櫃台電腦第一次設定', last_login=_now(),
                                           owner=not any(v.get('owner') and v.get('role') == 'admin' for v in users.values()))
            return users[vals['username']]['version']
        if not error:
            version = _update(add)
            if version == 'taken':
                error = '此帳號已由工作人員使用，請更換帳號'
            elif version:
                _start_session(vals['username'], version)
                log_action('建立管理者帳號', vals['username'])
                return redirect(url_for('admin.home'))
            else:
                return redirect(url_for('admin.login'))
    return render_template('admin/setup.html', local=local, error=error, vals=vals)


def has_admin_in(users):
    return any(u.get('role') == 'admin' and u.get('active') for u in users.values())


def _locked(key):
    count, until = _fails.get(key, [0, 0])
    return until > time.time() and until


def _fail(key, limit):
    count, _until = _fails.get(key, [0, 0])
    count += 1
    _fails[key] = [0, time.time() + LOCK_SECONDS] if count >= limit else [count, 0]
    return count >= limit


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if not _load_users():
        return redirect(url_for('admin.setup'))
    nxt = request.args.get('next') or ''
    # 回到原本要去的頁面（後台，或工作人員要預覽的學生頁面）；不接受外部網址
    if not nxt.startswith('/') or nxt.startswith('//'):
        nxt = url_for('admin.home')
    error = None
    username = ''
    if request.method == 'GET' and current_user():
        # 已經登入的人開登入頁：直接進後台。原本會在選單下面再顯示登入表單，看起來像「沒登入也看得到後台」（2026-12 使用者反映）
        return redirect(nxt)
    if request.method == 'POST':
        username = (request.form.get('username') or '').strip().lower()[:30]
        bot = bot_check.problem()
        if bot:      # 沒完成防機器人驗證：不比對密碼、也不算輸錯
            return render_template('admin/login.html', username=username, error=bot,
                                   can_setup=not has_admin() and is_local_request())
        if '@' in username:
            # 打電子郵件的多半是學生走錯入口：提示改去學生登入，不算輸錯
            return render_template('admin/login.html', username=username, can_setup=False,
                                   error='工作人員請以帳號登入（非電子郵件）。學生請改至學生登入頁 /login')
        ip = client_ip()
        ip_key, pair_key, user_key = 'ip:' + ip, f'ipuser:{ip}|{username}', 'user:' + username
        until = _locked(ip_key) or _locked(pair_key) or _locked(user_key)
        if until:
            error = f'輸入錯誤次數過多，請 {int((until - time.time()) // 60) + 1} 分鐘後再試'
        else:
            _users = _load_users()
            real = find_username(_users, username)      # 帳號可能有大寫或空格（例如 felicity E.），登入不分大小寫
            u = _users.get(real) if real else None
            ok = check_password_hash(u['password_hash'] if u else _DUMMY_HASH, request.form.get('password', ''))
            if u and ok and u.get('active'):
                _fails.pop(pair_key, None)
                _fails.pop(user_key, None)

                def touch(users):
                    users[real]['last_login'] = _now()
                    return users[real]['version']
                _start_session(real, _update(touch))
                log_action('登入', real)
                return redirect(nxt)
            if u and ok and u.get('status') == 'pending':
                error = '帳號尚待管理者開通，開通後即可登入'
            elif u and ok:
                error = '此帳號已停用，請洽管理者'
            else:
                locked = (_fail(pair_key, MAX_FAILS) | _fail(user_key, MAX_USER_FAILS)
                          | _fail(ip_key, MAX_IP_FAILS))
                error = '輸入錯誤次數過多，帳號暫時鎖定 10 分鐘' if locked else '帳號或密碼不正確'
    return render_template('admin/login.html', error=error, username=username,
                           can_setup=not has_admin() and is_local_request())


@bp.route('/logout', methods=['POST'])
def logout():
    for k in ('admin', 'admin_user', 'admin_csrf', 'admin_at'):
        session.pop(k, None)
    return redirect(url_for('admin.login'))


@bp.route('/password', methods=['GET', 'POST'])
@login_required
def change_password():
    me = current_user()
    error = None
    if request.method == 'POST':
        old, pw, pw2 = (request.form.get(k, '') for k in ('old', 'password', 'password2'))
        if not check_password_hash(me['password_hash'], old):
            error = '目前密碼不正確'
        elif password_problem(pw, me['username']):
            error = password_problem(pw, me['username'])
        elif pw == old:
            error = '新密碼不得與目前密碼相同'
        elif pw != pw2:
            error = '兩次輸入的新密碼不一致'
        else:
            def change(users):
                u = users[me['username']]
                u['password_hash'] = generate_password_hash(pw)
                u['version'] = secrets.token_hex(8)   # 其他裝置的登入失效
                u['must_change'] = False
                return u['version']
            _start_session(me['username'], _update(change))
            log_action('改自己的密碼', me['username'])
            flash('密碼已更新')
            return redirect(url_for('admin.home'))
    return render_template('admin/password.html', error=error, me=me)


REGISTER_PER_HOUR = 5
# 自己申請帳號時可以選的身分（管理者、唯讀人員只能由管理者開通時指定）
APPLY_ROLES = {'staff': '工作人員', 'teacher': '教師'}
# 開通審核頁每種身分的一句說明
ROLE_DESC = {'staff': '打卡區、排課選課（點名、學員、課表）、學員審核開通',
             'teacher': '僅打卡區與上傳課程講義',
             'viewer': '打卡區；可瀏覽學生資料、登記學員出席，無法開通或修改',
             'admin': '全部功能，含核准學生開通與管理人員帳號'}
_register_hits = {}   # 來源 IP → [這一小時的申請時間]


@bp.route('/register', methods=['GET', 'POST'])
def register_staff():
    """工作人員自己申請帳號：填帳號、名字、密碼，送出後是「等待開通」，
    要任何一位管理者在「工作人員帳號」頁開通並指定身分（工作人員或管理者）才能登入。"""
    if not has_admin():
        return redirect(url_for('admin.setup'))
    if not session.get('staff_reg_csrf'):
        session['staff_reg_csrf'] = secrets.token_hex(16)
    error, done = None, False
    vals = {'username': '', 'name': '', 'note': '', 'apply_role': 'staff', 'campus': '', 'phone': ''}
    campuses = lead_campus_names()
    if request.method == 'POST':
        vals = {'username': (request.form.get('username') or '').strip().lower(),
                'name': (request.form.get('name') or '').strip()[:30],
                'note': (request.form.get('note') or '').strip()[:100],
                'apply_role': request.form.get('apply_role') if request.form.get('apply_role') in APPLY_ROLES else '',
                'campus': request.form.get('campus') if request.form.get('campus') in campuses + ['線上'] else '',
                'phone': ''.join(ch for ch in (request.form.get('phone') or '') if ch.isdigit() or ch in '-+ ')[:20].strip()}
        pw, pw2 = request.form.get('password', ''), request.form.get('password2', '')
        ip = client_ip()
        hits = [t for t in _register_hits.get(ip, []) if t > time.time() - 3600]
        if request.form.get('csrf') != session.get('staff_reg_csrf'):
            error = '表單已過期，請重新整理頁面後再次送出'
        elif request.form.get('website'):   # 隱藏欄位：機器人才會填
            error = '送出失敗'
        elif bot_check.problem():
            error = bot_check.MESSAGE
        elif len(hits) >= REGISTER_PER_HOUR:
            error = '申請次數過多，請於一小時後再試'
        else:
            error = (username_problem(vals['username']) or (None if vals['name'] else '請填寫名稱')
                     or (None if vals['apply_role'] else '請選擇申請身分')
                     or (None if vals['campus'] else '請選擇任職校區')
                     or (None if len(''.join(ch for ch in vals['phone'] if ch.isdigit())) >= 8 else '請填寫聯絡電話')
                     or password_problem(pw, vals['username']) or (None if pw == pw2 else '兩次輸入的密碼不一致'))
        if not error:
            def add(users):
                if vals['username'] in users or find_username(deleted_users(), vals['username']):
                    return False
                users[vals['username']] = dict(name=vals['name'], role='staff', status='pending', note=vals['note'],
                                               apply_role=vals['apply_role'], campus=vals['campus'], phone=vals['phone'],
                                               password_hash=generate_password_hash(pw), active=False,
                                               version=secrets.token_hex(8), must_change=False, created_at=_now(),
                                               created_by='自己註冊', last_login='')
                return True
            if _update(add):
                _register_hits[ip] = hits + [time.time()]
                log_action(f"申請{APPLY_ROLES[vals['apply_role']]}帳號", vals['username'])
                done = True
            else:
                error = '此帳號已有人使用，請更換帳號'
    return render_template('admin/register.html', error=error, vals=vals, done=done, campuses=campuses, apply_roles=APPLY_ROLES,
                           reg_csrf=session['staff_reg_csrf'], min_pw=MIN_PASSWORD)


# ---------------------------------------------------------------------------
# 工作人員帳號管理（只有管理者）
# ---------------------------------------------------------------------------

def staff_page_required(view):
    """人員管理頁：管理者，或諮詢名單權限管理者（非管理者只能設定諮詢名單權限與校區）。"""
    @wraps(view)
    @login_required
    def wrapper(*a, **kw):
        if not (is_admin() or can_manage_leads()):
            abort(403, description='此頁面僅限管理者使用')
        return view(*a, **kw)
    return wrapper


LEADS_ACTIONS = ('leads_on', 'leads_off', 'leads_scope')


@bp.route('/staff', methods=['GET', 'POST'])
@staff_page_required
def staff():
    error, vals = None, {'username': '', 'name': '', 'role': 'staff'}
    if request.method == 'POST' and not is_admin():
        abort(403, description='僅管理者可新增帳號')
    if request.method == 'POST':
        vals = {'username': (request.form.get('username') or '').strip().lower(),
                'name': (request.form.get('name') or '').strip()[:30],
                'role': request.form.get('role') if request.form.get('role') in ROLES else 'staff'}
        pw = request.form.get('password', '')
        error = (username_problem(vals['username']) or (None if vals['name'] else '請填寫名稱')
                 or password_problem(pw, vals['username']))

        def add(users):
            if vals['username'] in users or find_username(deleted_users(), vals['username']):
                return False
            users[vals['username']] = dict(name=vals['name'], role=vals['role'],
                                           password_hash=generate_password_hash(pw), active=True,
                                           version=secrets.token_hex(8), must_change=True, created_at=_now(),
                                           created_by=current_user()['username'], last_login='')
            return True
        if not error:
            if _update(add):
                log_action(f"新增{ROLES[vals['role']]}帳號", vals['username'])
                flash(f"已新增 {vals['name']} 的帳號「{vals['username']}」。請將帳號與臨時密碼當面或以私訊交付本人，"
                      f"首次登入時須修改密碼。")
                return redirect(url_for('admin.staff'))
            error = '此帳號已有人使用，請更換帳號'
    users = _load_users()
    rows = sorted(({**u, 'username': k} for k, u in users.items() if u.get('status') != 'pending'),
                  key=lambda u: (not u.get('active'), u.get('role') != 'admin', u['username']))
    pending = sorted(({**u, 'username': k} for k, u in users.items() if u.get('status') == 'pending'),
                     key=lambda u: u.get('created_at', ''))
    return render_template('admin/staff.html', rows=rows, pending=pending, gone=deleted_users(), error=error, vals=vals, my_name=current_user()['username'],
                           cls_teachers=_cls_teachers(),
                           log=read_log(limit=30), min_pw=MIN_PASSWORD)


APPROVE_ROLE = {'approve_staff': 'staff', 'approve_admin': 'admin', 'approve_viewer': 'viewer', 'approve_teacher': 'teacher'}


@bp.route('/staff/<username>', methods=['POST'])
@staff_page_required
def staff_update(username):
    me = current_user()['username']
    action = request.form.get('action')
    if not is_admin() and action not in LEADS_ACTIONS:
        abort(403, description='僅可設定諮詢名單權限與校區')
    pw = request.form.get('password', '')
    new_name = ' '.join((request.form.get('name') or '').split())[:30]
    new_user = ' '.join((request.form.get('new_username') or '').split())
    review_role = request.form.get('role') or ''
    reason = ' '.join((request.form.get('reason') or '').split())[:100]
    if action == 'rename_user':
        problem = None if RENAME_RE.fullmatch(new_user) else '帳號請使用 3～30 個英文字母、數字或 . _ -，中間可含空格（首字須為英文或數字）'
        if problem:
            flash(problem, 'warn')
            return redirect(url_for('admin.staff'))
    if action == 'reset':
        problem = password_problem(pw, username)
        if problem:
            flash(problem, 'warn')
            return redirect(url_for('admin.staff'))

    if action in ('delete', 'undelete'):
        users = _load_users()
        u = users.get(username) or {}
        if action == 'delete' and username == me:
            problem = '不得刪除本人帳號'
        elif action == 'delete' and username == owner_of(users):
            problem = '擁有者帳號不得刪除'
        elif action == 'delete' and u.get('status') == 'pending':
            problem = '尚未開通的申請請使用「退回」'
        else:
            problem = move_account(username, me if action == 'delete' else None)
        if problem:
            flash(problem, 'warn')
        else:
            log_action('刪除帳號' if action == 'delete' else '復原已刪除的帳號', username)
            flash(f'「{username}」已刪除，如需復原請至下方「已刪除的帳號」' if action == 'delete'
                  else f'「{username}」已復原，目前為停用狀態，請按「恢復此帳號」後使用')
        return redirect(url_for('admin.staff'))

    def change(users):
        u = users.get(username)
        if not u:
            return '查無此帳號'
        others_admin = any(k != username and v.get('role') == 'admin' and v.get('active') for k, v in users.items())
        owner = owner_of(users)
        if username == owner and username != me and action in ('disable', 'make_staff', 'make_viewer', 'make_teacher', 'reset', 'rename', 'rename_user'):
            return '擁有者帳號僅限本人管理（不得停用、降級或重設密碼）'
        if action in ('disable', 'make_staff', 'make_viewer', 'make_teacher') and username == me:
            return '不得停用或降級本人帳號'
        if action in ('disable', 'make_staff', 'make_viewer', 'make_teacher') and u.get('role') == 'admin' and not others_admin:
            return '須至少保留一個可用的管理者帳號'
        if (u.get('status') == 'pending') != (action in APPROVE_ROLE or action in ('approve', 'reject')):
            return '此帳號的狀態已變更，請重新整理頁面'
        if action == 'approve':
            if review_role not in ROLES:
                return '請選擇開通身分'
            if not request.form.get('confirm'):
                return '請先勾選「已確認為本班人員」'
            u.pop('status', None)
            u['active'] = True
            u['role'] = review_role
            if review_role == 'teacher' and request.form.get('cls_teacher', type=int):
                u['cls_teacher'] = request.form.get('cls_teacher', type=int)
            u['approved_by'] = me
            u['approved_at'] = _now()
        elif action in APPROVE_ROLE:
            u.pop('status', None)
            u['active'] = True
            u['role'] = APPROVE_ROLE[action]
            u['approved_by'] = me
            u['approved_at'] = _now()
        elif action == 'reject':
            del users[username]   # 退回就刪掉申請，帳號名稱可以再用
            return None
        elif action == 'disable':
            u['active'] = False
        elif action == 'enable':
            u['active'] = True
        elif action == 'make_admin':
            u['role'] = 'admin'
        elif action == 'make_staff':
            u['role'] = 'staff'
        elif action == 'make_viewer':
            u['role'] = 'viewer'
        elif action == 'make_teacher':
            u['role'] = 'teacher'
        elif action == 'link_teacher':
            tid = request.form.get('cls_teacher', type=int)
            if tid:
                u['cls_teacher'] = tid
            else:
                u.pop('cls_teacher', None)
            return None
        elif action in LEADS_ACTIONS and (username == owner or username == me):
            return '擁有者固定可查看諮詢名單；本人的諮詢名單權限亦無須設定'
        elif action in LEADS_ACTIONS and can_manage_leads({**u, 'username': username}):
            return '諮詢名單權限管理者固定可查看全部校區；如需限制，請先由擁有者取消其管理者身分'
        elif action in ('leads_admin_on', 'leads_admin_off'):
            if me != owner:
                return '僅擁有者可指定諮詢名單權限管理者'
            if username == me:
                return '擁有者固定可設定諮詢名單權限'
            u['leads_admin'] = action == 'leads_admin_on'
            return None
        elif action in ('leads_on', 'leads_off'):
            if not can_manage_leads():
                return '僅擁有者或諮詢名單權限管理者可開放或關閉諮詢名單'
            u['leads'] = action == 'leads_on'
            return None   # 只改權限，不用讓對方重新登入
        elif action == 'leads_scope':
            if not can_manage_leads():
                return '僅擁有者或諮詢名單權限管理者可設定可查看的諮詢名單校區'
            names = lead_campus_names()
            pick = [x for x in names if x in request.form.getlist('campus')]
            if pick and len(pick) < len(names):
                u['leads_campuses'] = pick
            else:
                u.pop('leads_campuses', None)     # 都不勾或全勾＝全部校區
            return None
        elif action == 'student_scope':
            # 學生校區：AI學習系統審核開通、排課選課學員只列這些校區（2026-12-15 使用者要求）
            if username == owner:
                return '擁有者固定可查看全部校區'
            pick = request.form.get('campus', '')
            if pick in lead_campus_names():
                u['student_campuses'] = [pick]
            elif pick == 'auto':
                u.pop('student_campuses', None)     # 未指定：協議書依任職校區（agreements.my_campuses）
            else:
                u['student_campuses'] = []     # 明確設定為全部校區
            return None
        elif action == 'rename':
            # 只改畫面上顯示的名稱；登入帳號不變，所以登入、打卡紀錄、權限都不受影響
            if not new_name:
                return '請填寫名稱'
            u['name'] = new_name
            return None
        elif action == 'rename_user':
            # 更改登入帳號：帳號資料整筆搬到新帳號底下，打卡區的資料在存檔後由 staff_hr.rename_user 轉過去
            if username == me:
                return '不得更改本人的登入帳號'
            if new_user == username:
                return '新帳號與目前帳號相同'
            if any(k != username and _fold(k) == _fold(new_user) for k in [*users, *deleted_users()]):
                return '此帳號已有人使用，請更換帳號'
            import staff_hr
            if staff_hr.has_user_data(new_user):
                return '此帳號名稱留有先前的打卡區資料，請更換帳號'
            if 'hr_admin' not in u and username in staff_hr.DEFAULT_HR_ADMINS:
                u['hr_admin'] = True          # 原本靠預設名單當打卡區管理者的，換帳號後照樣是
            u['version'] = secrets.token_hex(8)   # 本人要用新帳號重新登入
            users[new_user] = users.pop(username)
            return None
        elif action == 'reset':
            if username == me:
                return '本人密碼請使用「修改密碼」'
            u['password_hash'] = generate_password_hash(pw)
            u['must_change'] = True
        else:
            return '無法辨識的操作'
        if action in ('disable', 'reset'):
            # 只有停用、重設密碼才把對方登出。改身分、開通、恢復不登出：身分每個請求都重新讀，馬上生效；
            # 以前改身分也登出，員工建檔填到一半被改身分，按確認就跳回登入頁、填的資料全沒了（2026-12-09 使用者反映）
            u['version'] = secrets.token_hex(8)
        elif not u.get('version'):
            u['version'] = secrets.token_hex(8)
        return None
    problem = _update(change)
    if problem:
        flash(problem, 'warn')
    else:
        label = {'approve_staff': '開通為工作人員', 'approve_admin': '開通為管理者', 'approve_viewer': '開通為唯讀人員',
                 'approve_teacher': '開通為教師', 'make_teacher': '變更為教師',
                 'approve': '開通為' + ROLES.get(review_role, ''),
                 'reject': '退回帳號申請', 'disable': '停用帳號', 'enable': '恢復帳號', 'make_admin': '變更為管理者',
                 'make_staff': '變更為工作人員', 'make_viewer': '變更為唯讀人員', 'reset': '重設密碼',
                 'leads_on': '開放查看官網諮詢名單', 'leads_off': '關閉查看官網諮詢名單',
                 'leads_admin_on': '設為諮詢名單權限管理者', 'leads_admin_off': '取消諮詢名單權限管理者',
                 'leads_scope': '設定可查看諮詢名單的校區', 'student_scope': '設定可查看學生的校區', 'link_teacher': '設定對應的課表老師', 'rename': '修改名稱', 'rename_user': '更改登入帳號'}[action]
        if action == 'reject' and reason:
            label += '（' + reason + '）'
        if action == 'rename':
            label += '為「' + new_name + '」'
        if action == 'rename_user':
            import staff_hr
            staff_hr.rename_user(username, new_user)
            label += '為「' + new_user + '」'
        if action == 'leads_scope':
            scope = leads_campuses(_load_users().get(username) or {})
            label += '：' + ('、'.join(scope) if scope else '全部校區')
        log_action(label, username)
        flash(f'「{username}」已{label}' + ('，請通知本人改以新帳號登入（密碼不變）' if action == 'rename_user' else '') + ('，請將臨時密碼私下交付本人，登入後須修改密碼' if action == 'reset' else ''))
    if action in ('approve', 'reject'):
        if problem and username in _load_users():
            return redirect(url_for('admin.staff_review', username=username))
        nxt = next_pending_staff()
        return redirect(url_for('admin.staff_review', username=nxt) if nxt else url_for('admin.staff'))
    return redirect(url_for('admin.staff'))


def next_pending_staff():
    """最早申請、還在等待開通的人員帳號（沒有就回 None）。"""
    rows = sorted((u.get('created_at', ''), k) for k, u in _load_users().items() if u.get('status') == 'pending')
    return rows[0][1] if rows else None


@bp.route('/staff/review/<username>')
@admin_required
def staff_review(username):
    """人員帳號開通審核（比照 AI學習系統學生審核頁）：看申請資料、選身分、確認後核准或退回。"""
    users = _load_users()
    u = users.get(username)
    if not u or u.get('status') != 'pending':
        flash('此申請已處理或不存在', 'warn')
        return redirect(url_for('admin.staff'))
    pending = sorted(({**v, 'username': k} for k, v in users.items() if v.get('status') == 'pending'),
                     key=lambda v: v.get('created_at', ''))
    return render_template('admin/staff_review.html', u={**u, 'username': username}, pending=pending,
                           role_desc=ROLE_DESC, apply_roles=APPLY_ROLES, cls_teachers=_cls_teachers())


def _cls_teachers():
    """排課選課的老師名單（教師帳號對應用）。"""
    try:
        import classes
        return [dict(id=t['id'], name=t['name']) for t in classes.teachers(True)]
    except Exception:
        return []


@bp.route('/view-as', methods=['POST'])
@login_required
def view_as():
    """擁有者切換視角：管理者、工作人員、老師。只換畫面與權限，不換帳號。"""
    u = current_user()
    role = request.form.get('role')
    if not u.get('can_switch_view') or role not in VIEW_ROLES:
        abort(403)
    if role == 'admin':
        session.pop('view_as', None)
    else:
        session['view_as'] = role
    g.pop('staff_user', None)
    flash(f'已切換為{ROLES[role]}視角')
    return redirect(url_for('admin.home'))


# ---------------------------------------------------------------------------
# 後台首頁
# ---------------------------------------------------------------------------

def courses():
    """[(課程代碼, 考試名稱, 考試 key)]，依考試選擇頁的順序。"""
    return [(e['course'], e['name'], e['key']) for e in _['exams'].EXAMS if e['ready']]


def course_name(code):
    return next((n for c, n, _k in courses() if c == code), code)


@bp.route('/')
@login_required
def home():
    """後台首頁＝今日總覽（2026-12-15 使用者看了原本三張區塊卡片說「首頁內容無意義」；區塊入口已在側邊選單）：
    我的打卡狀態與今天的班、待辦事項（點了直接去處理）、今日員工打卡、今日課程。只列看得到、有權限的項目。"""
    import staff_hr
    from datetime import datetime, timedelta, timezone
    me = current_user()
    teacher = is_teacher(me)
    import classes
    if teacher and classes.can_see():     # 教師只有上傳講義一頁（2026-12-30 使用者要求）
        return redirect(url_for('cls.teach_page'))
    todos = []          # (圖示, 文字, 數量, 網址)
    waiting = []        # 本人已註冊、等校區開通的學生
    c = staff_hr.conn()
    try:
        prof = staff_hr.profile_of(me['username'], c)
        st = staff_hr.state_of(c, me['username']) if prof else {'on': False}
        sched = staff_hr.my_schedule_for_day(c, me, prof, staff_hr.today_tw()) if prof else None
        unsigned = len(staff_hr.unsigned_announcements(c, me['username'])) if prof else 0
        hr_admin = staff_hr.is_hr_admin(me)
        live = staff_hr.live_board(c) if hr_admin else None
        hr_pending = (c.execute("SELECT COUNT(*) FROM schedules WHERE status = 'pending'").fetchone()[0] if hr_admin else 0)
        rosters = staff_hr.roster_todos(c) if hr_admin else []
    finally:
        c.close()
    if unsigned and not teacher:
        todos.append(('megaphone', '公告待簽名', unsigned, url_for('hr.announcements')))
    if hr_pending and not teacher:
        todos.append(('check-circle', '請假／排班待審核', hr_pending, url_for('hr.manage_schedules')))
    for label, n, slug, ym in [] if teacher else rosters:      # 排班表要管理者確認公布，工作人員才看得到
        todos.append(('calendar', label, n, url_for('hr.roster', campus=slug, month=ym)))
    if not teacher:
        import accounts
        Student = accounts._['Student']
        sq = Student.query
        if student_campuses():
            sq = sq.filter(Student.campus.in_(student_campuses()))
        import classes
        waiting = classes.waiting_students()      # 首頁最上面直接列出姓名，不再另列一項待辦；尚未綁定的不算
        review_url = url_for('cls.learner_approvals' if classes.can_see() else 'admin.students', tab='review')
        n = sq.filter(accounts.check_filter(('fix',))).count()
        if n:
            todos.append(('users', '學生開通待修正', n, review_url))
        n = sq.filter(accounts.check_filter(('moved',))).count()      # 重新綁定、已直接開通的舊生（2026-12-30 使用者要求工作人員複查）
        if n:
            todos.append(('users', '舊生綁定待檢查', n, url_for('cls.learner_approvals' if classes.can_see() else 'admin.students', tab='moved')))
        if me.get('role') == 'admin':
            n = sq.filter(accounts.check_filter(('todo',))).count()
            if n:
                todos.append(('shield', '學生開通待檢查', n, review_url))
            n = sum(u.get('status') == 'pending' for u in _load_users().values())
            if n:
                todos.append(('user', '員工帳號待開通', n, url_for('admin.staff_review', username=next_pending_staff())))
        if can_view_leads(me):
            try:
                import school_site
                n = len(school_site.lead_rows('new'))
            except Exception:
                n = 0
            if n:
                todos.append(('clipboard', '官網諮詢待聯絡', n, url_for('admin.leads')))
    classes_today = None
    try:
        import classes
        if classes.can_see() and not teacher:
            n = classes.nav_counts().get('leaves', 0)
            if n:
                todos.append(('clipboard', '學員請假待審核', n, url_for('cls.leaves_page')))
            n = classes.nav_counts().get('agr', 0)
            if n:
                todos.append(('file', '新簽署協議書', n, url_for('cls.agreements', tab='signed')))
            # 方案快到期、還有停課影響紀錄待處理（2026-12-21 使用者要求到期前由工作人員手動判斷延期）
            n = len(classes.stop_due_list(classes.learner_ok, due_only=True))
            if n:
                todos.append(('calendar', '停課延期待判斷', n, url_for('cls.stop_records_page')))
            # 舊系統停課自動延長的期限還沒判斷、學生端顯示的期限快到了（2026-12-28 使用者要求）
            n = sum(1 for x in classes.old_ext_list() if x['due'])
            if n:
                todos.append(('calendar', '舊系統延期待判斷', n, url_for('cls.stop_records_page', tab='old')))
            # 舊系統搬來的方案還沒設定補課日期（2026-12-26 使用者要求提醒工作人員設定）
            n = len(classes.makeup_todo(classes.learner_ok))
            if n:
                todos.append(('calendar', '補課日期待設定', n, url_for('cls.makeup_dates')))
            # 拿了講義沒報到、月底要核對的（2027-01-02 使用者要求月底盤點）
            for mon, n in classes.handout_due(classes.learner_ok):
                todos.append(('file', f'{int(mon[5:])} 月講義盤點待核對', n, url_for('cls.handout_audit', month=mon)))
            ss = [x for x in classes.sessions_on(classes.today()) if not x.get('suspended')]
            classes_today = dict(n=len(ss), checked=sum(x['checked'] for x in ss), size=sum(x['size'] for x in ss),
                                 next=[x for x in sorted(ss, key=lambda x: x['start'])
                                       if x['end'] >= datetime.now(timezone(timedelta(hours=8))).strftime('%H:%M')][:4])
    except Exception:
        classes_today = None
    now = datetime.now(timezone(timedelta(hours=8)))
    hello = '早安' if now.hour < 11 else ('午安' if now.hour < 18 else '晚安')
    return render_template('admin/hub.html', prof=prof, st=st, sched=sched, todos=todos, waiting=waiting, live=live,
                           classes_today=classes_today, hello=hello, now=now, teacher=teacher, fmt=staff_hr.fmt)


@bp.route('/ai-guide')
@login_required
def ai_guide():
    """給各校區專員看的 AI學習系統功能介紹（2026-12-23 使用者要求）；次數限制直接讀設定，改了會跟著變。"""
    import accounts
    import ai_tutor
    return render_template('admin/ai_guide.html', daily=ai_tutor.DAILY_LIMIT, monthly=ai_tutor.MONTHLY_LIMIT,
                           practice=ai_tutor.PRACTICE_SIZE, soon=accounts.EXPIRY_SOON_DAYS)


@bp.route('/class-guide')
@login_required
def class_guide():
    """給專員看的學生端選課、上課、雲端課程介紹（2026-12-23 使用者要求「學生端的其他功能另外寫一個」）；數字直接讀 classes.py 的設定。"""
    import classes
    return render_template('admin/class_guide.html', opened=classes.is_open(),
                           free=classes.FREE_PREVIEW_SEC // 60, hours=classes.CLOUD_HOURS, cost=1, cost_jk=classes.CLOUD_COST_BY_GROUP['日文'])


@bp.route('/taoyuan-guide')
@login_required
def taoyuan_guide():
    """給桃園校專員看的操作說明（2026-12-31 使用者要求「給桃園校專員簡單圖文系統使用說明」）；不放選單入口。"""
    import classes
    return render_template('admin/taoyuan_guide.html', lo=classes.TIMED_LEAVE_MIN, hi=classes.TIMED_LEAVE_MAX)


@bp.before_request
def _editor_paused():
    """單字、題庫編輯先暫停：進去一律回到學生審核頁。"""
    ep = request.endpoint or ''
    if not EDITOR_ENABLED and (ep.startswith('admin.vocab') or ep.startswith('admin.bank')):
        flash('編輯單字、題目的後台目前暫停使用，後台改成學員審核開通。', 'warn')
        return redirect(url_for('admin.students'))


@bp.route('/vocab/')
@login_required
def vocab_home():
    V = _['Vocabulary']
    counts = dict(_['db'].session.query(V.category, func.count(V.id)).group_by(V.category).all())
    cards = [{'course': c, 'name': n, 'exam': k, 'count': counts.get(c, 0),
              'trash': counts.get(TRASH + c, 0)} for c, n, k in courses()]
    return render_template('admin/home.html', cards=cards)


# ---------------------------------------------------------------------------
# 單字
# ---------------------------------------------------------------------------

def themes_of(course):
    """這個課程可以選的主題：官方主題，加上資料庫裡實際有、但不在官方清單的主題。"""
    V = _['Vocabulary']
    out = [(f"{t['id']} {t['name']}", f"{t['id']} {t['name']}")
           for t in _['OFFICIAL_THEMES'] if t['course'] == course]
    known = {k for k, _l in out}
    for (name,) in _['db'].session.query(V.theme).filter(V.category == course).distinct():
        oid = _['official_id_of'](name)
        if oid is None and name not in known:
            out.append((name, name))
            known.add(name)
    return out


def normalize_theme(course, value):
    """'02'、'02 環境' 都轉成官方名稱 '02 環境與自然生態'。"""
    code = (value or '').split(' ', 1)[0]
    for t in _['OFFICIAL_THEMES']:
        if t['course'] == course and t['id'] == code:
            return f"{t['id']} {t['name']}"
    return value


def src_key_of(v):
    course = v.category[len(TRASH):] if v.category.startswith(TRASH) else v.category
    return f"{course}|{v.theme}|{v.word.strip().lower()}"


def lock(v):
    """標成管理員改過：之後匯入單字檔時跳過這個字，不會被蓋回去。"""
    if not v.src_key:
        v.src_key = src_key_of(v)
    v.admin_locked = True


def usage_of(v):
    db, LP, Fav = _['db'], _['LearningProgress'], _['Favorite']
    learned = db.session.query(func.count(func.distinct(LP.student_id))).filter(LP.vocab_id == v.id).scalar()
    fav = db.session.query(func.count(Fav.id)).filter(Fav.vocab_id == v.id).scalar()
    return learned or 0, fav or 0


def duplicate_of(course, word, exclude_id=None):
    V = _['Vocabulary']
    q = V.query.filter(V.category == course, func.lower(func.trim(V.word)) == word.strip().lower())
    if exclude_id:
        q = q.filter(V.id != exclude_id)
    return q.first()


def safe_back(value):
    """「回上一頁」只接受後台裡的網址，避免被拿來導到別的網站。"""
    value = value or ''
    return value if value.startswith('/admin/') and not value.startswith('//') else ''


def _course_or_404(course):
    if course not in {c for c, _n, _k in courses()}:
        abort(404, description='沒有這個課程')
    return course


@bp.route('/vocab/<course>')
@login_required
def vocab_list(course):
    V, db = _['Vocabulary'], _['db']
    trash = request.args.get('trash') == '1'
    if not trash:
        _course_or_404(course)
    cat = TRASH + course if trash else course
    theme = request.args.get('theme', '')
    q = (request.args.get('q') or '').strip()
    page = max(1, request.args.get('page', 1, type=int))

    query = V.query.filter(V.category == cat)
    if theme:
        query = query.filter(_['theme_condition'](theme.split(' ', 1)[0]
                                                 if _['official_id_of'](theme) else theme))
    if q:
        like = f"%{q}%"
        query = query.filter(or_(V.word.ilike(like), V.meaning.ilike(like), V.meaning_en.ilike(like),
                                 V.reading.ilike(like)))
    total = query.count()
    rows = (query.order_by(func.lower(V.word), V.id)
            .offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE).all())
    learned = {}
    if rows:
        LP = _['LearningProgress']
        learned = dict(db.session.query(LP.vocab_id, func.count(func.distinct(LP.student_id)))
                       .filter(LP.vocab_id.in_([r.id for r in rows])).group_by(LP.vocab_id).all())
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    return render_template('admin/vocab_list.html', course=course, course_label=course_name(course),
                           courses=courses(), themes=themes_of(course), theme=theme, q=q, rows=rows,
                           total=total, page=page, pages=pages, learned=learned, trash=trash,
                           trash_count=V.query.filter(V.category == TRASH + course).count())


def _form_values(course):
    f = request.form
    vals = {k: (f.get(k) or '').strip() for k in
            ('word', 'pos', 'meaning_zh', 'meaning_en', 'sentence', 'sentence_zh', 'theme', 'level', 'reading')}
    vals['theme'] = normalize_theme(course, vals['theme'])
    vals['is_ja'] = course == 'JLPT'
    errors = []
    if not vals['word']:
        errors.append('請填單字')
    if not (vals['meaning_zh'] or vals['meaning_en']):
        errors.append('中文意思和英文解釋至少要填一個')
    if not vals['theme']:
        errors.append('請選主題')
    if vals['level'] not in LEVELS:
        vals['level'] = '不分級'
    if course == 'JLPT' and vals['reading'] and not JA_READING.fullmatch(vals['reading']):
        errors.append('「讀音」請只填假名（平假名或片假名），兩種讀法用「／」隔開，例如 あした／あす')
    for k, limit in (('word', 100), ('pos', 20), ('meaning_zh', 200), ('meaning_en', 500), ('reading', 100),
                     ('sentence', 500), ('sentence_zh', 500), ('theme', 50)):
        if len(vals[k]) > limit:
            errors.append(f'「{FIELD_NAMES[k]}」太長了（最多 {limit} 個字）')
    return vals, errors


JA_READING = re.compile(r'[ぁ-ゖァ-ヺー・／]+')
FIELD_NAMES = {'word': '單字', 'pos': '詞性', 'meaning_zh': '中文意思', 'meaning_en': '英文解釋', 'reading': '讀音',
               'sentence': '例句', 'sentence_zh': '例句中譯', 'theme': '主題'}


def _apply(v, vals):
    v.word = vals['word']
    v.pos = vals['pos'] or None
    v.meaning = vals['meaning_zh'] or vals['meaning_en']
    v.meaning_en = vals['meaning_en'] or None
    v.sentence = vals['sentence'] or None
    v.sentence_zh = vals['sentence_zh'] or None
    v.theme = vals['theme']
    v.level = vals['level']
    if v.category == 'JLPT':
        v.reading = vals.get('reading') or None
        # 日文例句要用 [寫法|讀音] 標出例句填空挖掉的地方；沒標而且例句裡有原字時自動標上
        s = v.sentence or ''
        if s and '[' not in s and v.word in s:
            mark = f'[{v.word}|{v.reading.split("／")[0]}]' if v.reading and v.reading != v.word else f'[{v.word}]'
            v.sentence = s.replace(v.word, mark, 1)


def _hints(vals):
    """不擋存檔、但提醒管理員的事。"""
    hints = []
    if vals.get('sentence') and vals.get('is_ja'):
        if '[' not in vals['sentence'] and vals['word'] not in vals['sentence']:
            hints.append('日文例句請用 [寫法|讀音] 標出「例句填空」要挖掉的地方，例如：毎朝コーヒーを[飲みます|のみます]。'
                         '沒標的話，單字測驗不會出這個字的例句填空題（其他題型照常）。')
    elif vals.get('sentence') and not _['find_cloze'](vals['word'], vals['sentence']):
        hints.append('例句裡找不到這個單字，單字測驗不會出這個字的「例句填空」題（其他題型照常）。')
    return hints


def _edit_values(v):
    zh = v.meaning if v.meaning != (v.meaning_en or '') else ''
    sentence = v.sentence or ''
    if sentence.startswith('無例句'):
        sentence = ''
    return dict(word=v.word, pos=v.pos or '', meaning_zh=zh, meaning_en=v.meaning_en or '',
                sentence=sentence, sentence_zh=v.sentence_zh or '', theme=v.theme, level=v.level,
                reading=v.reading or '', is_ja=v.category == 'JLPT')


@bp.route('/vocab/<course>/new', methods=['GET', 'POST'])
@login_required
def vocab_new(course):
    _course_or_404(course)
    V, db = _['Vocabulary'], _['db']
    vals = {'theme': request.args.get('theme', ''), 'level': '不分級'}
    errors = []
    if request.method == 'POST':
        vals, errors = _form_values(course)
        dup = vals['word'] and duplicate_of(course, vals['word'])
        if dup:
            errors.append(f'「{dup.word}」已經在這個課程裡了（主題：{dup.theme}），同一個課程不能有重複的字。')
        if not errors:
            v = V(category=course, level='不分級', theme='', word='', meaning='')
            _apply(v, vals)
            lock(v)
            db.session.add(v)
            db.session.commit()
            flash(f'已新增「{v.word}」')
            for h in _hints(vals):
                flash(h, 'warn')
            if request.form.get('again'):
                return redirect(url_for('admin.vocab_new', course=course, theme=v.theme))
            return redirect(url_for('admin.vocab_list', course=course, theme=v.theme, q=v.word))
    return render_template('admin/vocab_edit.html', course=course, course_label=course_name(course),
                           themes=themes_of(course), levels=LEVELS, vals=vals, errors=errors, v=None)


@bp.route('/vocab/<course>/<int:vocab_id>', methods=['GET', 'POST'])
@login_required
def vocab_edit(course, vocab_id):
    V, db = _['Vocabulary'], _['db']
    v = db.session.get(V, vocab_id)
    if not v or v.category != course:
        abort(404, description='找不到這個單字（可能已經在回收區）')
    errors = []
    vals = _edit_values(v)
    if request.method == 'POST':
        vals, errors = _form_values(course)
        dup = vals['word'] and duplicate_of(course, vals['word'], exclude_id=v.id)
        if dup:
            errors.append(f'「{dup.word}」已經在這個課程裡了（主題：{dup.theme}），同一個課程不能有重複的字。')
        if not errors:
            lock(v)            # 先記下原本在單字檔裡的位置，再改內容
            _apply(v, vals)
            db.session.commit()
            flash(f'已儲存「{v.word}」')
            for h in _hints(vals):
                flash(h, 'warn')
            return redirect(safe_back(request.form.get('back')) or url_for('admin.vocab_list', course=course))
    learned, fav = usage_of(v)
    return render_template('admin/vocab_edit.html', course=course, course_label=course_name(course),
                           themes=themes_of(course), levels=LEVELS, vals=vals, errors=errors, v=v,
                           learned=learned, fav=fav, hints=_hints(vals) if request.method == 'GET' else [],
                           back=safe_back(request.args.get('back') or request.form.get('back')))


@bp.route('/vocab/<course>/<int:vocab_id>/delete', methods=['POST'])
@login_required
def vocab_delete(course, vocab_id):
    V, db = _['Vocabulary'], _['db']
    v = db.session.get(V, vocab_id)
    if not v or v.category != course:
        abort(404)
    lock(v)
    v.category = TRASH + course
    db.session.commit()
    flash(f'已把「{v.word}」移到回收區（學生的紀錄都保留，隨時可以救回）')
    return redirect(safe_back(request.form.get('back')) or url_for('admin.vocab_list', course=course))


@bp.route('/vocab/<course>/<int:vocab_id>/restore', methods=['POST'])
@login_required
def vocab_restore(course, vocab_id):
    V, db = _['Vocabulary'], _['db']
    v = db.session.get(V, vocab_id)
    if not v or v.category != TRASH + course:
        abort(404)
    dup = duplicate_of(course, v.word)
    if dup:
        flash(f'不能救回：課程裡已經有「{dup.word}」了（主題：{dup.theme}）。要救回請先刪掉那一筆。', 'warn')
    else:
        v.category = course
        db.session.commit()
        flash(f'已救回「{v.word}」')
    return redirect(url_for('admin.vocab_list', course=course, trash=1))


def register(app, db, deps):
    """由 app.py 最後面呼叫。deps：Vocabulary、LearningProgress、Favorite、exams、OFFICIAL_THEMES…"""
    _.update(deps, app=app, db=db)
    if not app.secret_key:
        path = os.path.join(app.instance_path, 'secret_key.txt')
        try:
            with open(path, encoding='utf-8') as f:
                key = f.read().strip()
        except OSError:
            key = ''
        if not key:
            key = secrets.token_hex(32)
            os.makedirs(app.instance_path, exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(key)
        app.secret_key = key
    # 學生登入維持 30 天；工作人員另外在 logged_in() 限 8 小時
    app.config.setdefault('PERMANENT_SESSION_LIFETIME', 30 * 24 * 3600)
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
    app.config['SESSION_COOKIE_HTTPONLY'] = True
    import admin_bank  # noqa: F401  題庫編輯的路由掛在同一個 bp 上，要在註冊前載入
    import accounts  # noqa: F401  學生審核開通的路由也掛在同一個 bp 上
    app.register_blueprint(bp)
