"""學生帳號：註冊、登入、每個頁面的權限檢查，以及工作人員審核開通（後台 /admin/students）。

流程：
1. 學生在 /register 填學號、名字、電子郵件（和原本選課報名系統同一個）、電話、校區、報名課程、密碼，
   送出後是「等待開通」（status=pending），還不能用任何功能
2. 校區開通、管理者事後檢查（2026-12-23 使用者要求，取代原本「管理者核准後才能用」）：
   ①校區工作人員登入後台，在「學生審核開通」看申請，依學生買的課勾選要開的功能、等級（韓檢、日檢）、
     開通日期與課程日期，按「開通」就直接開通（status=active，記下 staff_ok_at／staff_ok_by），學生馬上可以用
   ②有開 AI學習系統的列入「待檢查」（check_state=todo），管理者核對報名方案有沒有開對，按「檢查無誤」（ok）；
     開錯可以直接改，或「請校區修正」（fix，學生仍可使用），校區改好存檔後回到待檢查
   ③舊系統搬過來的學生重新綁定（本人註冊或收信設定密碼）且對得到舊資料：不用等開通、直接可用，列入「舊生待檢查」
     （check_state=moved），由校區工作人員複查（2026-12-30 使用者要求，見 open_moved）
3. 學生一律用電子郵件＋密碼登入（/login，2026-12 起不再接受學號）。忘記密碼自己在 /forgot 填電子郵件，
   收信點連結（/reset/<代碼>，1 小時內有效、用過就失效）設新密碼；工作人員在後台照樣可以幫忙重設。網址裡的學生編號一定要是自己的，
   不能改網址看別人的；工作人員登入時可以預覽任何學生的畫面

權限判斷都在 exams.py（access_of、features_for、exams_for、open_levels），這裡的 guard() 在每個請求前檢查：
- 網址或 API 帶的學生編號是不是登入的這個學生（或工作人員、示範帳號）
- 這個功能（背單字、單字測驗、模擬考、學發音）在目前的考試有沒有開通、是不是在課程期間
"""
import json
import re
import secrets
import threading
import time
from datetime import datetime

from flask import (Blueprint, abort, flash, g, jsonify, redirect, render_template, request, session, url_for)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

import admin
import textbook_books
import bot_check
from admin import bp as admin_bp, login_required as staff_required

bp = Blueprint('accounts', __name__)
_ = {}

CAMPUSES = ['台北', '桃園', '中壢', '南崁', '新竹']

# 學生報名的課程 → 對應網站上的考試（托福目前有單字庫與背單字神器）
COURSES = [
    {"key": "toeic", "name": "多益全方位", "exams": ["toeic"]},
    {"key": "ielts", "name": "雅思全方位", "exams": ["ielts"]},
    {"key": "toefl", "name": "托福全方位", "exams": ["toefl"]},
    {"key": "korean", "name": "韓文", "exams": ["topik"]},
    {"key": "japanese", "name": "日文", "exams": ["jlpt"]},
]
COURSE_BY_KEY = {c["key"]: c for c in COURSES}
# 選課系統購課時自動建立的開通申請（還沒有密碼）處於這些狀態時，學生用同一個信箱註冊會接手那一筆
PLACEHOLDER_STATUS = ('pending', 'active')

# 後台每個考試可以開的項目：(項目代碼, 名稱, 對應的功能, 說明)。
# 日檢原本「單字庫與背單字神器」合成一項，2026-12-26 使用者要求分開，和其他科一樣（模擬考見 jlpt_mock.py，N5～N1 每級多回，開哪幾回逐回勾選，存在 mock_open）
OPTIONS = {
    "ielts": [("learn", "單字庫", ["learn"], ""), ("vocab_quiz", "背單字神器", ["vocab_quiz"], ""),
              ("exam", "聽說讀寫模擬考", ["exam"], "")],
    "toeic": [("learn", "單字庫", ["learn"], ""), ("vocab_quiz", "背單字神器", ["vocab_quiz"], ""),
              ("mock", "模擬考", ["mock"], "Part 1～7 各多回，請於下方「模考開放的回數」調整回數")],
    "toefl": [("learn", "單字庫", ["learn"], ""), ("vocab_quiz", "背單字神器", ["vocab_quiz"], ""),
              ("mock", "模擬考", ["mock"], "2026 新制閱讀、聽力，請於下方「模考開放的回數」調整回數")],
    # 韓檢模考：TOPIK I（初級 1～2 級）、TOPIK II（中高級 3～6 級）分開開通，和下面勾的單字等級無關
    "topik": [("learn", "單字庫", ["learn"], ""), ("vocab_quiz", "背單字神器", ["vocab_quiz"], ""),
              ("mock1", "TOPIK I 模考", ["mock1"], "初級（1～2 級）：聽力＋閱讀，滿分 200"),
              ("mock2", "TOPIK II 模考", ["mock2"], "中高級（3～6 級）：聽力＋寫作＋閱讀，滿分 300；寫作由 AI 老師批改")],
    "jlpt": [("learn", "單字庫", ["learn"], ""), ("vocab_quiz", "背單字神器", ["vocab_quiz"], ""),
             ("mock", "模擬考", ["mock"], "N5～N1 模擬考，請於下方「模考開放的回數」調整回數，與單字等級分開設定")],
    "basic": [("phonics", "學發音", ["phonics"], ""), ("learn", "單字庫", ["learn"], ""),
              ("vocab_quiz", "背單字神器", ["vocab_quiz"], "")],
    "general": [("learn", "單字庫", ["learn"], ""), ("vocab_quiz", "背單字神器", ["vocab_quiz"], "")],
}
LEVEL_LABELS = {"topik": lambda n: f"{n}級", "jlpt": lambda n: f"N{n}"}

STATUS_LABELS = {'pending': '待校區設定', 'active': '已開通', 'rejected': '已退回', 'disabled': '已停用',
                 'demo': '示範帳號'}
UNBOUND_LABEL = '尚未綁定'     # 補習班建立或從舊系統搬來、學生本人還沒註冊（沒有密碼）的帳號，不寫「待校區設定」
CHECK_LABELS = {'todo': '待檢查', 'fix': '待校區修正', 'moved': '舊生待檢查'}     # 已開通、還沒檢查完（Student.check_state）；moved 由校區工作人員複查

# 網址開頭 → 功能。進這些頁面前會檢查目前的考試有沒有開這個功能
FEATURE_PATHS = [('/learn/', 'learn'), ('/vocab/', 'learn'), ('/vocab_themes/', 'learn'), ('/profile/', 'learn'),
                 ('/vocab-quiz/', 'vocab_quiz'), ('/api/vocab-quiz/', 'vocab_quiz'),
                 ('/exam/', 'exam'), ('/phonics/', 'phonics'), ('/jlpt-mock/', 'mock'),
                 ('/topik-mock/', ('mock1', 'mock2')), ('/toeic-mock/', 'mock'),
                 ('/toefl-mock/', 'mock'),
                 ('/kana/', 'learn'), ('/hangul/', 'learn')]   # 五十音、40 音跟著單字庫開通（alphabet.py）   # 功能是一組時，開了其中一個就能進（細節在 topik_mock.py 判斷）

MAX_FAILS, LOCK_SECONDS = 8, 600
# 鎖「來源 IP＋電子郵件」：教室、櫃台的電腦對外是同一個 IP，只看 IP 會一個人輸錯就整間一起被鎖。
# 同一個 IP 不分帳號另外有比較寬的上限，擋大量亂猜。
MAX_IP_FAILS = 40
_fails = {}   # (ip, 電子郵件) 或 (ip, '*') → [連續失敗次數, 鎖到什麼時候]


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _json(value, default):
    try:
        data = json.loads(value or '')
    except (TypeError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def courses_of(student):
    return [k for k in _json(getattr(student, 'courses', None), []) if k in COURSE_BY_KEY]


# 排課選課系統（classes.py）的購課紀錄：classes.register 會把 purchase_hook 設成 classes.purchases_for_student，
# 回傳 [{course: COURSES 的 key, exam, plan, start, end, learner_id}]。AI學習系統和選課系統是同一套：
# 審核頁依購課預先勾好開通項目與使用期限，核對方案時也列出購課（2026-12-15 使用者要求「依照購課狀態開通」）
purchase_hook = None
# 審核頁以選課系統為主：classes.register 設成 dict(panel=…, apply=…)（見 classes.approval_panel／approval_apply）
cls_review_hook = None


def cls_panel(student):
    if not cls_review_hook:
        return None
    try:
        return cls_review_hook['panel'](student)
    except Exception:   # 選課系統出錯不能讓審核頁打不開
        return None


def is_moved(student):
    """舊系統搬過來的學生：AI學習系統預設不開，要工作人員自己勾選才開（2026-12-28 使用者要求）。"""
    if not cls_review_hook or not student or getattr(student, 'status', '') == 'demo':
        return False
    return bool(cls_review_hook['moved'](student))


def auto_open_exams(student):
    """審核頁可以先幫忙勾好的考試：報名課程＋購課；舊系統搬過來的學生只看在新系統另外加的方案。"""
    bought = {p['exam'] for p in purchases(student) if not p.get('moved')}
    if is_moved(student):
        return bought
    return bought | {x for k in courses_of(student) for x in COURSE_BY_KEY[k]["exams"]}


def purchases(student):
    if not purchase_hook or not student or getattr(student, 'status', '') == 'demo':
        return []
    try:
        return purchase_hook(student)
    except Exception:   # 選課系統出錯不能讓審核頁打不開
        return []


def course_names(student):
    return [COURSE_BY_KEY[k]["name"] for k in courses_of(student)]


def pw_tag(student):
    """登入時記下密碼雜湊的尾巴：工作人員重設密碼後，其他裝置的登入自動失效。"""
    return (student.password_hash or '')[-12:]


def current_student():
    """這個瀏覽器登入的學生（沒登入回傳 None）。"""
    if 'login_student' in g:
        return g.login_student
    st = None
    sid = session.get('student_id')
    if sid:
        st = _['db'].session.get(_['Student'], sid)
        if st and session.get('student_pw') != pw_tag(st):
            st = None
    g.login_student = st
    return st


def login_match(email, password):
    """用電子郵件＋密碼找學生。同一個信箱有好幾筆（舊資料）時，逐筆比對密碼，
    已開通的優先；都對不上回傳 None。"""
    Student, db = _['Student'], _['db']
    email = _norm_email(email)
    if not email or not password:
        return None
    rows = Student.query.filter(Student.password_hash.isnot(None),
                                db.func.lower(db.func.trim(Student.email)) == email).all()
    rows.sort(key=lambda r: (r.status != 'active', r.status == 'rejected', r.id))
    for st in rows:
        if check_password_hash(st.password_hash, password):
            return st
    return None


def first_login_pending(email):
    """這個信箱只有補習班建立、尚未設定密碼的帳號（櫃台建檔或舊系統移植）：登入時提示改用「忘記密碼」設定。"""
    Student, db = _['Student'], _['db']
    email = _norm_email(email)
    if not email:
        return False
    rows = Student.query.filter(Student.status != 'rejected',
                                db.func.lower(db.func.trim(Student.email)) == email).all()
    return bool(rows) and all(r.password_hash is None for r in rows)


def email_problems():
    """後台提醒用：有密碼（會用登入）卻沒有電子郵件的學生、以及電子郵件重複的學生。
    退回的申請不算。回傳 (沒信箱的學生清單, {信箱: [學生…]})。"""
    Student = _['Student']
    rows = Student.query.filter(Student.password_hash.isnot(None),
                                Student.status.notin_(('rejected',))).all()
    missing = [st for st in rows if not _norm_email(st.email)]
    by_email = {}
    for st in rows:
        e = _norm_email(st.email)
        if e:
            by_email.setdefault(e, []).append(st)
    dupes = {e: v for e, v in by_email.items() if len(v) > 1}
    return missing, dupes


def _csrf():
    if not session.get('form_csrf'):
        session['form_csrf'] = secrets.token_hex(16)
    return session['form_csrf']


def _check_csrf():
    if request.form.get('csrf') != session.get('form_csrf'):
        abort(400, description='表單已過期，請重新整理頁面後再次送出')


def _client_ip():
    return request.headers.get('Cf-Connecting-Ip') or request.remote_addr or '?'


def _norm_email(v):
    return (v or '').strip().lower()


def _clean_phone(v):
    return re.sub(r'[\s\-()]', '', v or '')


def _date_or_blank(v):
    v = (v or '').strip()
    if not v:
        return ''
    try:
        return datetime.strptime(v, '%Y-%m-%d').date().isoformat()
    except ValueError:
        return None


def _fmt_date(v):
    return v.replace('-', '/') if v else ''


def _safe_next(v):
    return v if v and v.startswith('/') and not v.startswith('//') else ''


# ---------------------------------------------------------------------------
# 擋機器人註冊（2026-12 使用者反映常有怪怪的人註冊：名字、學號是亂碼，Gmail 中間插很多點，五個課全勾）
# ---------------------------------------------------------------------------

MIN_FILL_SECONDS = 4          # 打開註冊頁到送出至少要幾秒（真人填完一定超過，機器人通常一秒內送出）
REG_PER_IP = 10               # 同一個來源 IP 一小時最多幾筆申請（補習班裡的電腦對外同一個 IP，不能設太低）
_reg_hits = {}
GMAIL_DOMAINS = ('gmail.com', 'googlemail.com')


def canonical_email(v):
    """比對重複用：Gmail 會忽略帳號裡的點和 +後面的字，a.b.c@gmail.com 和 abc@gmail.com 是同一個信箱。"""
    v = _norm_email(v)
    local, _sep, domain = v.rpartition('@')
    if domain in GMAIL_DOMAINS and local:
        return local.split('+', 1)[0].replace('.', '') + '@gmail.com'
    return v


def _looks_random(s, min_len):
    """一串大小寫亂跳的英文字母（例如 cszYwwMaKpHFoulKbujfG）：真名、學號不會這樣。"""
    s = (s or '').strip()
    if len(s) < min_len or not re.fullmatch(r'[A-Za-z]+', s):
        return False
    switches = sum(1 for a, b in zip(s, s[1:]) if a.isupper() != b.isupper())
    return switches >= 4


def spam_reasons(name, student_no, email):
    """看起來像機器人註冊的原因（空清單＝正常）。註冊時擋下，後台「等待審核」也用它標出舊的垃圾申請。"""
    reasons = []
    if _looks_random(name, 8):
        reasons.append('姓名為亂碼')
    if _looks_random(student_no, 10):
        reasons.append('學號為亂碼')
    local, _sep, domain = _norm_email(email).rpartition('@')
    if domain in GMAIL_DOMAINS and local.count('.') >= 3:
        reasons.append('Gmail 帳號含多個句點')
    return reasons


def _reg_rate_ok(ip):
    now = time.time()
    hits = [t for t in _reg_hits.get(ip, []) if now - t < 3600]
    _reg_hits[ip] = hits
    return len(hits) < REG_PER_IP


def home_url(student):
    return url_for('dashboard', student_id=student.id)


# ---------------------------------------------------------------------------
# 每個請求前的權限檢查
# ---------------------------------------------------------------------------

def _deny(message, api, to):
    if api:
        return jsonify({"ok": False, "success": False, "error": message}), 403
    return redirect(to)


def guard():
    path = request.path
    if path.startswith('/static/') or path.startswith('/admin'):
        return None
    sid = (request.view_args or {}).get('student_id')
    api = path.startswith('/api/')
    if sid is None and api and request.method == 'POST':
        data = request.get_json(silent=True)
        if isinstance(data, dict):
            sid = data.get('student_id')
    if sid is None:
        return None
    try:
        sid = int(sid)
    except (TypeError, ValueError):
        return _deny('資料不正確', api, url_for('accounts.login'))
    student = _['db'].session.get(_['Student'], sid)
    if not student:
        return None   # 交給頁面本身回 404
    staff = admin.logged_in() and not admin.is_teacher()   # 教師帳號不能預覽學生畫面
    if staff and not admin.student_ok(student.campus, student.student_no) and not _['exams'].is_open_account(student):
        me = current_student()
        if not me or me.id != student.id:
            staff = False      # 別校區的學生：校區工作人員不能預覽（當成一般訪客處理）
    # 唯讀人員可以預覽學生畫面，但不能替學生送出任何東西（作答、標熟不熟、呼叫 AI…），以免動到學生紀錄
    if (staff and admin.is_readonly() and request.method not in ('GET', 'HEAD', 'OPTIONS')
            and not _['exams'].is_open_account(student)):
        me = current_student()
        if not me or me.id != student.id:
            return _deny(admin.READONLY_MESSAGE, api, request.path)
    if not staff and not _['exams'].is_open_account(student):
        me = current_student()
        if not me or me.id != student.id:
            return _deny('請先登入', api, url_for('accounts.login', next=request.full_path.rstrip('?')))
        if not cls_usable(student):
            return _deny('帳號尚未開通', api, url_for('accounts.status'))
    # 功能有沒有開通
    feature = next((f for prefix, f in FEATURE_PATHS if path.startswith(prefix)), None)
    if feature:
        exams = _['exams']
        exam = exams.current_exam()
        allowed = exams.features_for(student, exam)
        wanted = feature if isinstance(feature, tuple) else (feature,)
        if not any(f in allowed for f in wanted):
            return _deny('此功能尚未開通', api, url_for('ai_home', student_id=student.id, locked=exam["name"]))
    return None


def has_feature(feature):
    """樣板用：目前這個學生、這個考試有沒有開這個功能（用來藏起沒開通的按鈕）。"""
    sid = (request.view_args or {}).get('student_id')
    student = _['db'].session.get(_['Student'], sid) if sid is not None else None
    if not student:
        return True
    exams = _['exams']
    return feature in exams.features_for(student, exams.current_exam())


# ---------------------------------------------------------------------------
# 選擇考試頁上給學生看的課程資訊
# ---------------------------------------------------------------------------

# 使用期限剩幾天以內要提醒學生（2026-12 使用者要求「AI學習系統學生要看到自己的使用期限」）
EXPIRY_SOON_DAYS = 14


def usage_terms(student, today=None):
    """學生每個可使用的考試的使用期限（＝工作人員在審核頁填的課程結束日），選擇考試頁與各考試選單顯示。

    回傳 {考試 key: {name, start, end, days_left, state}}，state：
    ok（期限內）、soon（剩 EXPIRY_SOON_DAYS 天內，提醒續約）、unlimited（沒填結束日＝不限期）。
    示範帳號、還沒開通或已結束的考試不列（已結束的由 course_notes 說明）。"""
    from datetime import date
    exams = _['exams']
    access = exams.access_of(student)
    if access is None or getattr(student, 'status', None) != 'active':
        return {}
    today = today or exams.today_tw()
    out = {}
    for e in exams.EXAMS:
        entry = access.get(e["key"])
        if not e["ready"] or exams.entry_state(entry, today) != 'open' or not exams.features_for(student, e):
            continue
        end = entry.get('course_end') or ''
        days_left = None
        state = 'unlimited'
        if end:
            try:
                days_left = (date.fromisoformat(end) - today).days
            except ValueError:
                end = ''
            else:
                state = 'soon' if days_left <= EXPIRY_SOON_DAYS else 'ok'
        out[e["key"]] = dict(name=e["name"], start=_fmt_date(entry.get('course_start')), end=_fmt_date(end),
                             days_left=days_left, state=state)
    return out


def cls_usable(student):
    """學生能不能登入使用選課系統：已開通，或校區已開通選課系統、AI學習系統還在重新設定（以前被退回的申請）。"""
    st = getattr(student, 'status', None)
    return st == 'active' or (st == 'pending' and bool(getattr(student, 'cls_ok_at', None)))


def course_notes(student):
    """還不能用的課程，在選擇考試頁用一行字說明原因。"""
    exams = _['exams']
    access = exams.access_of(student)
    if access is None:
        return []
    notes = []
    if student.status != 'active' and cls_usable(student):
        notes.append('AI學習系統：校區完成設定後即可使用（選課系統已可使用）')
    for e in exams.EXAMS:
        entry = access.get(e["key"])
        state = exams.entry_state(entry)
        if state == 'not_yet':
            notes.append(f"{e['name']}：{_fmt_date(entry['open_from'])} 開通")
        elif state == 'expired':
            notes.append(f"{e['name']}：課程已在 {_fmt_date(entry['course_end'])} 結束")
    for k in courses_of(student):
        if COURSE_BY_KEY[k].get('soon'):
            notes.append(f"{COURSE_BY_KEY[k]['name']}：網站內容準備中")
    return notes


# ---------------------------------------------------------------------------
# 學生：登入、註冊、等待開通
# ---------------------------------------------------------------------------

# 網站首頁 / 改成公開官網（school_site.py），已登入的學生在那裡直接轉到選擇考試頁

@bp.route('/login', methods=['GET', 'POST'])
def login():
    Student, db = _['Student'], _['db']
    # 舊的進入方式：補習班系統帶 token 進來（/login?token=…），照樣可以用，順便記住登入
    token = request.args.get('token')
    if token:
        st = Student.query.filter_by(token=token).first()
        if not st:
            return render_template('account_login.html', error='連結無效，請以電子郵件登入。',
                                   csrf=_csrf(), next='', account='')
        if not _['exams'].is_open_account(st):
            session['student_id'], session['student_pw'] = st.id, pw_tag(st)
            session.permanent = True
        return redirect(home_url(st))

    nxt = _safe_next(request.values.get('next'))
    error, account, staff_hint = None, '', False
    if request.method == 'POST':
        _check_csrf()
        account = (request.form.get('account') or '').strip()
        password = request.form.get('password') or ''
        ip = _client_ip()
        email = _norm_email(account)
        pair_key, ip_key = (ip, email), (ip, '*')
        count, until = _fails.get(pair_key, [0, 0])
        ip_count, ip_until = _fails.get(ip_key, [0, 0])
        until = max(until, ip_until)
        st = None
        bot = bot_check.problem()
        if bot:
            error = bot      # 沒完成防機器人驗證：不比對密碼、也不算輸錯
        elif until > time.time():
            error = f'輸入錯誤次數過多，請 {int((until - time.time()) // 60) + 1} 分鐘後再試'
        elif email and '@' not in email:
            # 2026-12 起只能用電子郵件登入；打學號的給明確提示，不算輸錯
            if email in admin._load_users():
                # 工作人員走錯入口（2026-12 員工反映登不進去）：指到工作人員登入
                error, staff_hint = '此為工作人員帳號，請改由下方「工作人員登入」進入', True
            else:
                error = '請改以註冊時填寫的電子郵件登入（學號已無法登入）'
        else:
            st = login_match(email, password)
            if not st and first_login_pending(email):
                error = 'first'
        if error == 'first':
            error = '此電子郵件的帳號已由補習班建立，尚未設定密碼。請點選下方「忘記密碼？」，以電子郵件收信設定密碼後即可登入。'
        elif error:
            pass
        elif st:
            _fails.pop(pair_key, None)
            session['student_id'], session['student_pw'] = st.id, pw_tag(st)
            session.permanent = True
            g.pop('login_student', None)
            open_moved(st)
            import line_notify      # 剛才用 LINE 登入但尚未綁定：電子郵件登入成功後自動綁定
            line_notify.claim_pending(st)
            if line_notify.wants_connect():
                return redirect(url_for('line.connect'))
            if not cls_usable(st):
                return redirect(url_for('accounts.status'))
            if nxt and re.match(rf'^/[\w-]+/{st.id}(/|$|\?)', nxt):
                return redirect(nxt)
            return redirect(home_url(st))
        else:
            count, ip_count = count + 1, ip_count + 1
            _fails[pair_key] = [0, time.time() + LOCK_SECONDS] if count >= MAX_FAILS else [count, 0]
            _fails[ip_key] = [0, time.time() + LOCK_SECONDS] if ip_count >= MAX_IP_FAILS else [ip_count, 0]
            locked = count >= MAX_FAILS or ip_count >= MAX_IP_FAILS
            error = '輸入錯誤次數過多，帳號暫時鎖定 10 分鐘' if locked else '電子郵件或密碼不正確'
    return render_template('account_login.html', error=error, csrf=_csrf(), next=nxt, account=account,
                           staff_hint=staff_hint)


@bp.route('/logout', methods=['POST'])
def logout():
    for k in ('student_id', 'student_pw'):
        session.pop(k, None)
    return redirect(url_for('accounts.login'))


# ---------------------------------------------------------------------------
# 忘記密碼：學生自己收信重設（2026-12 使用者要求「忘記的話學生自己去 MAIL 收信改」）
# 寄件帳號沿用官網諮詢通知的 instance/mail.json（櫃台電腦雙擊 set_mail.bat 設定）
# ---------------------------------------------------------------------------

RESET_SECONDS = 3600                  # 重設連結 1 小時內有效
RESET_PER_IP, RESET_PER_EMAIL = 5, 3  # 一小時內最多寄幾次（同來源／同信箱）
_reset_sent = {}


def _reset_serializer():
    return URLSafeTimedSerializer(_['app'].secret_key, salt='student-password-reset')


def make_reset_token(st):
    # 帶著目前密碼雜湊的尾巴：密碼一改（用過連結、或工作人員重設），舊連結自動失效
    return _reset_serializer().dumps({'sid': st.id, 'pw': pw_tag(st)})


def read_reset_token(token):
    """回傳 (學生, 錯誤訊息)。"""
    try:
        data = _reset_serializer().loads(token, max_age=RESET_SECONDS)
    except SignatureExpired:
        return None, '此連結已逾 1 小時，請重新申請。'
    except BadSignature:
        return None, '此連結不正確，請重新申請。'
    st = _['db'].session.get(_['Student'], data.get('sid')) if isinstance(data, dict) else None
    if not st or st.status == 'rejected' or data.get('pw') != pw_tag(st):
        return None, '此連結已使用或已失效，請重新申請。'
    return st, None


def _rate_ok(key, limit):
    now = time.time()
    hits = [t for t in _reset_sent.get(key, []) if now - t < 3600]
    _reset_sent[key] = hits
    if len(hits) >= limit:
        return False
    hits.append(now)
    return True


def _site_url():
    try:
        import school_site
        return school_site.base_url()
    except Exception:
        return request.url_root.rstrip('/')


def _send_reset_mail(cfg, email, name, link):
    import lead_mail
    body = (f"{name} 您好：\n\n"
            "我們已收到您重設「AI學習系統」密碼的申請。請於 1 小時內點選下方連結，設定新密碼：\n\n"
            f"{link}\n\n"
            "連結僅限使用一次。若非您本人申請，請忽略此信件，您的密碼不會變更。\n\n"
            "驅勢英日韓")
    try:
        lead_mail.send(dict(cfg, sender_name='驅勢英日韓 AI學習系統'), [email], '【AI學習系統】重設密碼', body)
        lead_mail.log(f'已寄出學生重設密碼信 → {email}')
    except Exception as e:
        lead_mail.log(f'學生重設密碼信寄送失敗（{email}）：{e!r}')


@bp.route('/forgot', methods=['GET', 'POST'])
def forgot():
    import lead_mail
    email, sent, error = '', False, None
    if request.method == 'POST':
        _check_csrf()
        email = _norm_email(request.form.get('email'))
        cfg = lead_mail.load_config()
        if request.form.get('website'):          # 隱藏欄位：機器人才會填
            sent = True
        elif bot_check.problem():
            error = bot_check.MESSAGE
        elif not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
            error = '請填寫註冊時使用的電子郵件'
        elif not cfg:
            lead_mail.log('沒有寄學生重設密碼信：還沒設定寄件帳號（雙擊 set_mail.bat）')
            error = '系統暫時無法寄送信件，請洽櫃台協助重設密碼。'
        elif not _rate_ok('ip:' + _client_ip(), RESET_PER_IP) or not _rate_ok('mail:' + email, RESET_PER_EMAIL):
            error = '申請次數過多，請於 1 小時後再試，或洽櫃台。'
        else:
            Student, db = _['Student'], _['db']
            # 尚未設定密碼的帳號（櫃台建檔、舊系統移植）也寄：學生用電子郵件收信設定密碼（2026-12-17 使用者要求）
            rows = Student.query.filter(Student.status != 'rejected',
                                        db.func.lower(db.func.trim(Student.email)) == email).all()
            rows.sort(key=lambda r: (r.password_hash is None, r.status != 'active', r.id))
            if rows:
                st = rows[0]
                link = _site_url() + url_for('accounts.reset_password', token=make_reset_token(st))
                threading.Thread(target=_send_reset_mail, args=(cfg, st.email, st.name, link), daemon=True).start()
            # 不管有沒有這個信箱都顯示一樣的訊息，別人才查不出誰有註冊
            sent = True
    return render_template('account_forgot.html', email=email, sent=sent, error=error, csrf=_csrf())


@bp.route('/reset/<token>', methods=['GET', 'POST'])
def reset_password(token):
    st, error = read_reset_token(token)
    if not st:
        return render_template('account_reset.html', bad=error, csrf=_csrf())
    errors = []
    if request.method == 'POST':
        _check_csrf()
        pw, pw2 = request.form.get('password') or '', request.form.get('password2') or ''
        if len(pw) < 6:
            errors.append('密碼至少須 6 個字元')
        elif pw != pw2:
            errors.append('兩次輸入的密碼不一致')
        else:
            st.password_hash = generate_password_hash(pw)   # 舊連結、其他裝置的登入都跟著失效
            _['db'].session.commit()
            open_moved(st, by_mail=True)      # 收得到信＝本人；舊系統搬來的學生直接開通
            session['student_id'], session['student_pw'] = st.id, pw_tag(st)
            session.permanent = True
            g.pop('login_student', None)
            import line_notify
            line_notify.claim_pending(st)
            if line_notify.wants_connect():
                return redirect(url_for('line.connect'))
            return redirect(url_for('accounts.status') if not cls_usable(st) else home_url(st))
    return render_template('account_reset.html', bad=None, st=st, errors=errors, csrf=_csrf())


NO_COURSE = '請至少勾選一項報名課程'


def _validate(form, student=None, need_password=True):
    """檢查註冊（或工作人員修改）的基本資料。回傳 (資料, 錯誤訊息清單)。"""
    Student, db = _['Student'], _['db']
    v = {
        'student_no': (form.get('student_no') or '').strip(),
        'name': (form.get('name') or '').strip(),
        'email': _norm_email(form.get('email')),
        'phone': _clean_phone(form.get('phone')),
        'campus': form.get('campus') or '',
        'courses': [k for k in form.getlist('courses') if k in COURSE_BY_KEY],
    }
    errors = []
    if not re.fullmatch(r'[A-Za-z0-9\-]{2,30}', v['student_no']):
        errors.append('學號僅可使用英文字母與數字（2～30 個字元）')
    if not v['name'] or len(v['name']) > 50:
        errors.append('請填寫姓名')
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', v['email']) or len(v['email']) > 120:
        errors.append('電子郵件格式不正確')
    if not re.fullmatch(r'\+?\d{8,15}', v['phone']):
        errors.append('電話請填寫 8～15 位數字')
    if v['campus'] not in CAMPUSES:
        errors.append('請選擇校區')
    if not v['courses']:
        errors.append(NO_COURSE)
    others = Student.query.filter(Student.status.notin_(('rejected',)))
    if student is not None:
        others = others.filter(Student.id != student.id)
    else:
        # 選課系統購課時自動建立、還沒設定密碼的申請：學生用同一個信箱註冊時直接接手那一筆（見 register_page）
        others = others.filter(Student.password_hash.isnot(None) | Student.status.notin_(PLACEHOLDER_STATUS))
    if v['student_no'] and others.filter(Student.student_no == v['student_no']).first():
        errors.append('此學號已註冊；忘記密碼請使用登入頁的「忘記密碼」或洽櫃台')
    if v['email'] and others.filter(db.func.lower(Student.email) == v['email']).first():
        errors.append('此電子郵件已註冊；忘記密碼請使用登入頁的「忘記密碼」或洽櫃台')
    elif v['email'].rpartition('@')[2] in GMAIL_DOMAINS:
        # Gmail 加點、加 +xxx 還是同一個信箱，也算重複
        same = canonical_email(v['email'])
        rows = others.filter(Student.email.ilike('%@gmail.com') | Student.email.ilike('%@googlemail.com')).all()
        if any(canonical_email(o.email) == same for o in rows):
            errors.append('此電子郵件已註冊；忘記密碼請使用登入頁的「忘記密碼」或洽櫃台')
    if need_password:
        pw, pw2 = form.get('password') or '', form.get('password2') or ''
        if len(pw) < 6:
            errors.append('密碼至少須 6 個字元')
        elif pw != pw2:
            errors.append('兩次輸入的密碼不一致')
        v['password'] = pw
    return v, errors


@bp.route('/register', methods=['GET', 'POST'])
def register_page():
    Student, db = _['Student'], _['db']
    values, errors, filled = {'courses': []}, [], False
    if request.method == 'GET' and request.args.get('agr', '').isdigit():
        # 剛在線上簽完協議書：填過的資料先帶入，學生可以修改（agreements.register_values）
        import agreements
        got = agreements.register_values(int(request.args['agr']))
        if got:
            values, filled = got, True
    if request.method == 'POST':
        _check_csrf()
        started = session.get('reg_at') or 0
        if request.form.get('website') or time.time() - started < MIN_FILL_SECONDS:
            # 隱藏欄位有填、或打開頁面不到幾秒就送出：機器人。假裝送出成功，不存資料、不給線索
            return render_template('account_register_done.html')
        values, errors = _validate(request.form)
        bot = bot_check.problem()
        if bot:
            errors.append(bot)
        if not errors and spam_reasons(values['name'], values['student_no'], values['email']):
            errors.append('資料疑似有誤：姓名請填寫真實姓名、學號請依本班提供的學號填寫，電子郵件請填寫常用信箱。'
                          '若資料無誤，請洽櫃台協助建立帳號。')
        if not errors and not _reg_rate_ok(_client_ip()):
            errors.append('此網路於一小時內的申請次數過多，請稍後再試或洽櫃台')
        if not errors:
            _reg_hits.setdefault(_client_ip(), []).append(time.time())
            # 被退回過的同學號／同信箱重新申請：沿用那一筆，不會多出重複的學生
            # 選課系統購課時已自動送出的開通申請（還沒有密碼）：接手那一筆，保留校區已設定的開通內容與審核進度
            claim = Student.query.filter(Student.password_hash.is_(None), Student.status.in_(PLACEHOLDER_STATUS),
                                         db.func.lower(Student.email) == values['email']).first()
            st = claim or Student.query.filter(Student.status == 'rejected',
                                               (Student.student_no == values['student_no']) |
                                               (db.func.lower(Student.email) == values['email'])).first()
            if claim and claim.phone and re.sub(r'\D', '', claim.phone) != re.sub(r'\D', '', values['phone']):
                # 只知道信箱的人不能接手別人的帳號：電話要和櫃台登記的一致
                errors.append('此電子郵件已有購課資料，但電話與櫃台登記的不一致，請確認電話或洽櫃台')
                claim = st = None
            if errors:
                pass
            elif claim:
                claim.name, claim.student_no, claim.phone, claim.campus = values['name'], values['student_no'], values['phone'], values['campus']
                claim.courses = json.dumps(list(dict.fromkeys(courses_of(claim) + values['courses'])))
                claim.password_hash = generate_password_hash(values['password'])
                db.session.commit()
                open_moved(claim)
                session['student_id'], session['student_pw'] = claim.id, pw_tag(claim)
                session.permanent = True
                return redirect(url_for('accounts.status'))
            if not errors:
                if not st:
                    st = Student(token=secrets.token_urlsafe(24), name=values['name'])
                    db.session.add(st)
                st.name, st.student_no, st.email = values['name'], values['student_no'], values['email']
                st.phone, st.campus = values['phone'], values['campus']
                st.courses = json.dumps(values['courses'])
                st.password_hash = generate_password_hash(values['password'])
                st.status, st.applied_at, st.access = 'pending', datetime.utcnow(), None
                db.session.commit()
                open_moved(st)
                session['student_id'], session['student_pw'] = st.id, pw_tag(st)
                session.permanent = True
                return redirect(url_for('accounts.status'))
    if request.method == 'GET' or not session.get('reg_at'):
        session['reg_at'] = time.time()
    return render_template('account_register.html', v=values, errors=errors, filled=filled, csrf=_csrf(),
                           campuses=CAMPUSES, course_list=COURSES)


def open_moved(st, by_mail=False):
    """舊系統搬過來的學生重新綁定後直接開通，不用等校區審核；列入「舊生待檢查」由工作人員複查（2026-12-30 使用者要求）。
    是不是本人由 classes.rebind_ok 判斷（by_mail：剛從自己的信箱收信設定密碼），對不起來的照舊等校區開通。
    AI學習系統照舊預設不開，只保留工作人員先勾好的內容。回傳有沒有開通。"""
    if st.status != 'pending' or not st.password_hash or not cls_review_hook:
        return False
    db = _['db']
    try:
        if not cls_review_hook['rebind'](st, by_mail):
            return False
        now = datetime.utcnow()
        st.status, st.access = 'active', st.access or '{}'
        st.approved_at, st.cls_ok_at = st.approved_at or now, st.cls_ok_at or now
        st.staff_ok_at, st.staff_ok_by = now, '舊生重新綁定（' + ('電子郵件驗證' if by_mail else '資料與舊系統相符') + '）'
        st.check_state, st.checked_at, st.checked_by = 'moved', None, None
        db.session.commit()
    except Exception:      # 自動開通出錯不能擋住學生登入、設定密碼：留在待校區設定
        db.session.rollback()
        _['app'].logger.exception('舊生重新綁定自動開通失敗')
        return False
    admin.log_action(st.staff_ok_by + '，直接開通', _log_target(st))
    return True


def open_moved_waiting():
    """這項功能上線前就已重新綁定、還在等開通的舊生，一次開通（classes.register 啟動時做一次）。"""
    return sum(open_moved(st) for st in _['Student'].query.filter(waiting_filter()).all())


@bp.route('/account/status')
def status():
    """註冊後、還沒開通（或被退回、停用）時看到的頁面。"""
    me = current_student()
    if not me:
        return redirect(url_for('accounts.login'))
    open_moved(me)
    if cls_usable(me):
        return redirect(home_url(me))
    return render_template('account_status.html', me=me, courses=course_names(me), csrf=_csrf())


# ---------------------------------------------------------------------------
# 工作人員：審核開通（掛在後台 /admin 底下，用同一組管理員密碼）
# ---------------------------------------------------------------------------

TABS = [('pending', '待校區設定'), ('unbound', UNBOUND_LABEL), ('review', '待檢查'), ('moved', CHECK_LABELS['moved']), ('active', '已開通'), ('other', '退回／停用／示範')]


def needs_check(student):
    """已開通、學生可以使用，但管理者還沒檢查完有沒有開對。"""
    return student.status == 'active' and student.check_state in CHECK_LABELS


def check_filter(states):
    """查詢條件：待檢查的學生（「待檢查」分頁、件數與後台首頁待辦共用）。"""
    Student = _['Student']
    return _['db'].and_(Student.status == 'active', Student.check_state.in_(states))


def check_states():
    """目前登入的人看得到的檢查狀態：只有管理者看得到「待檢查」（2026-12-28 使用者要求），
    其他人只看得到管理者退給校區修正的（要由校區改好）。「舊生待檢查」（moved）每個人都看得到，另外列一個分頁。"""
    return ('todo', 'fix') if admin.is_admin() else ('fix',)


def check_name():
    """上面那些學生的分頁名稱。"""
    return CHECK_LABELS['todo' if admin.is_admin() else 'fix']


def check_visible(student):
    return needs_check(student) and student.check_state in check_states() + ('moved',)


def is_unbound(student):
    """補習班建立（購課、從舊系統搬來）、學生本人還沒註冊設定密碼的帳號。"""
    return student.status == 'pending' and not student.password_hash


def unbound_filter():
    Student, db = _['Student'], _['db']
    return db.and_(Student.status == 'pending', db.or_(Student.password_hash.is_(None), Student.password_hash == ''))


def waiting_filter():
    """查詢條件：學生本人已註冊、等校區設定開通（件數與待辦只算這些，尚未綁定的另外列）。"""
    Student = _['Student']
    return _['db'].and_(Student.status == 'pending', Student.password_hash.isnot(None), Student.password_hash != '')


def account_label(student):
    """帳號狀態名稱（不分有沒有檢查過）。"""
    return UNBOUND_LABEL if is_unbound(student) else STATUS_LABELS.get(student.status, student.status or '')


def status_label(student):
    return CHECK_LABELS[student.check_state] if check_visible(student) else account_label(student)


@admin_bp.route('/students')
@staff_required
def students():
    Student = _['Student']
    tab = request.args.get('tab') or 'pending'
    q = (request.args.get('q') or '').strip()
    missing, dupes = email_problems()
    scope = admin.student_campuses()     # 校區工作人員只看該校區的學生（2026-12-15 使用者要求）
    if scope:
        missing = [st for st in missing if st.campus in scope]
        dupes = {k: [st for st in v if st.campus in scope] for k, v in dupes.items()}
        dupes = {k: v for k, v in dupes.items() if v}
    query = Student.query
    if scope:
        query = query.filter(Student.campus.in_(scope))
    if tab == 'fix':
        # 沒有電子郵件或電子郵件重複的學生：2026-12 起只能用電子郵件登入，要請工作人員補上
        ids = {st.id for st in missing} | {st.id for v in dupes.values() for st in v}
        query = query.filter(Student.id.in_(ids or [0]))
    elif tab == 'pending':
        query = query.filter(waiting_filter())
    elif tab == 'unbound':
        query = query.filter(unbound_filter())
    elif tab == 'review':
        query = query.filter(check_filter(check_states()))
    elif tab == 'moved':
        query = query.filter(check_filter(('moved',)))
    elif tab == 'active':
        query = query.filter(Student.status == 'active')
    else:
        tab = 'other'
        query = query.filter(Student.status.notin_(('pending', 'active')))
    if q:
        like = f'%{q}%'
        query = query.filter(Student.name.like(like) | Student.student_no.like(like) |
                             Student.email.like(like) | Student.phone.like(like))
    rows = query.order_by(Student.applied_at.desc(), Student.id.desc()).all()
    counts = {k: 0 for k, _l in TABS}
    cq = _['db'].session.query(Student.status, Student.check_state)
    if scope:
        cq = cq.filter(Student.campus.in_(scope))
    cq = cq.add_columns(Student.password_hash)
    for st, chk, pw in cq.all():
        counts['unbound' if st == 'pending' and not pw else st if st in ('pending', 'active') else 'other'] += 1
        if st == 'active' and chk in check_states():      # 待檢查的學生已經開通，兩個分頁都列
            counts['review'] += 1
        elif st == 'active' and chk == 'moved':
            counts['moved'] += 1
    # 「待檢查」只給管理者看；其他人這一格是「待校區修正」，有需要修正的才出現
    tabs = [(k, check_name() if k == 'review' else n) for k, n in TABS
            if counts[k] or tab == k or k not in ('review', 'moved') or (k == 'review' and admin.is_admin())]
    exams = _['exams']
    items = []
    buys = cls_review_hook['purchases'](rows) if tab == 'active' and cls_review_hook else {}      # 核對用：買了什麼、期限、金額
    for st in rows:
        access = exams.access_of(st) or {}
        opened = [e["name"] for e in exams.EXAMS if exams.entry_state(access.get(e["key"])) != 'off']
        items.append(dict(st=st, courses=course_names(st), opened=opened, buy=buys.get(st.id),
                          status=status_label(st), checking=check_visible(st),
                          no_email=st.password_hash is not None and st.status != 'rejected' and not _norm_email(st.email),
                          dup_email=_norm_email(st.email) in dupes,
                          spam=spam_reasons(st.name, st.student_no, st.email) if st.status == 'pending' and not is_unbound(st) else []))
    spam_ids = [st.id for st in Student.query.filter(waiting_filter()).all()
                if spam_reasons(st.name, st.student_no, st.email) and admin.campus_ok(st.campus)]
    return render_template('admin/students.html', scope=scope, items=items, tab=tab, tabs=tabs, counts=counts, q=q,
                           spam_ids=spam_ids,
                           missing_count=len(missing), dupe_count=sum(len(v) for v in dupes.values()))


@admin_bp.route('/students/purge', methods=['POST'])
@staff_required
def purge_pending():
    """刪掉垃圾註冊：只刪「等待審核」、從來沒開通過的申請（這種帳號什麼都不能用，沒有學習紀錄）。
    唯讀人員送不了 POST（admin.login_required 擋下）。"""
    Student, db = _['Student'], _['db']
    if request.form.get('mode') == 'spam':
        ids = [st.id for st in Student.query.filter(waiting_filter()).all()
               if spam_reasons(st.name, st.student_no, st.email)]
    else:
        ids = [int(x) for x in request.form.getlist('ids') if x.isdigit()]
    rows = [st for st in Student.query.filter(Student.id.in_(ids or [0]), Student.status == 'pending',
                                              Student.approved_at.is_(None)).all() if admin.campus_ok(st.campus)]
    for st in rows:
        admin.log_action('刪除垃圾註冊', f'{_log_target(st)} {st.name} {st.email or ""}')
        db.session.delete(st)
    db.session.commit()
    flash(f'已刪除 {len(rows)} 筆申請' if rows else '未刪除任何申請')
    return redirect(url_for('admin.students', tab='pending'))


# 模擬考逐回勾選：每列的名稱、這一列要搭配哪個功能、審核頁的提示
MOCK_HINT = {"jlpt": "須勾選「模擬考」方生效；與上方單字等級分開設定",
             "toeic": "須勾選「模擬考」方生效；Part 1～7 回數分別設定",
             "toefl": "須勾選「模擬考」方生效；閱讀、聽力回數分別設定",
             "topik": "TOPIK I 須勾選「TOPIK I 模考」、TOPIK II 須勾選「TOPIK II 模考」方生效；與上方單字等級無關"}


def _mock_tests(exam):
    """模擬考每一列有哪幾回（看題庫檔）：[(列名, 搭配的功能, 等級或 None, ["N5", "N5-2", …]), …]。
    日檢一級一列（功能 mock，沒逐回設定過時照單字等級）；韓檢 TOPIK I、II 各一列（功能 mock1、mock2）。其他考試回傳空清單。"""
    if exam["key"] == "jlpt":
        import jlpt_mock
        return [(LEVEL_LABELS["jlpt"](lv), "mock", lv, [jlpt_mock.tid(lv, r) for r in jlpt_mock.rounds(lv)])
                for lv in exam["levels"]]
    if exam["key"] == "topik":
        import topik_mock
        return [(f"TOPIK {topik_mock.ROMAN[no]}", topik_mock.feature_of(no), None,
                 [topik_mock.tid(no, r) for r in topik_mock.rounds(no)]) for no in topik_mock.TESTS]
    if exam["key"] == "toeic":
        import toeic_mock
        return [(f"Part {p} {info['name']}", "mock", None, [toeic_mock.tid(p, r) for r in toeic_mock.rounds(p)])
                for p, info in toeic_mock.PARTS.items()]
    if exam["key"] == "toefl":
        import toefl_mock
        import toefl_ws
        return [(f"{info['name']} {info['en']}", "mock", None, [mod.tid(s, r) for r in mod.rounds(s)])
                for mod in (toefl_mock, toefl_ws) for s, info in mod.SECTIONS.items()]
    return []


def _mock_rows(exam, entry, fresh):
    """審核頁「模考開放的回數」逐回勾選的表格。還沒逐回設定過的，照舊預先勾（和學生現在看到的一樣）：
    日檢依單字等級，韓檢是有開 TOPIK I／II 模考就全部回數。"""
    chosen = entry.get("mock_open")
    feats = entry.get("features") or []
    rows = []
    for label, feat, lv, ids in _mock_tests(exam):
        cells = []
        for i, t in enumerate(ids, 1):
            if fresh:
                on = True
            elif isinstance(chosen, list):
                on = t in chosen
            else:
                on = feat in feats and (lv is None or lv in (entry.get("levels") or []))
            cells.append(dict(id=t, label=f"第 {i} 回", checked=on))
        if cells:
            rows.append(dict(label=label, cells=cells))
    return rows


def _book_rows(key, entry):
    """「課本單字開放的冊數」逐冊勾選的格子；還沒勾選過冊數的，照學生現在看得到的（跟著級數）先勾好。"""
    on = textbook_books.of_entry(key, entry)
    return [dict(id=i, label=textbook_books.names(key, [i])[0], checked=i in on) for i in textbook_books.published(key)]


def _exam_sections(student, form_access=None):
    """審核頁每個考試的區塊：要開哪些項目、等級、日期。還沒設定過的申請，依報名課程先幫忙勾好。"""
    exams = _['exams']
    access = form_access if form_access is not None else (exams.access_of(student) or {})
    fresh = student.status == 'pending' and not access
    wanted = {x for k in courses_of(student) for x in COURSE_BY_KEY[k]["exams"]}
    bought = {}
    for p in purchases(student):     # 依購課預先填好使用期限：同一考試多張方案取最早開始、最晚結束
        b = bought.setdefault(p['exam'], dict(start=p['start'], end=p['end']))
        b['start'] = min(b['start'] or p['start'], p['start'] or b['start'])
        b['end'] = '' if not b['end'] or not p['end'] else max(b['end'], p['end'])
    wanted |= set(bought)
    preset = auto_open_exams(student) if fresh else set()
    today = exams.today_tw().isoformat()
    sections = []
    for e in exams.EXAMS:
        if e["key"] not in OPTIONS:
            continue
        entry = access.get(e["key"]) if isinstance(access.get(e["key"]), dict) else {}
        if e["key"] in preset:
            entry = {**default_entry(e["key"]), "open_from": today}
            if e["key"] in bought:
                entry.update(open_from=exams.open_from_for(e["key"], bought[e["key"]]['start']),
                             course_start=bought[e["key"]]['start'] or '', course_end=bought[e["key"]]['end'] or '')
        feats = entry.get("features") or []
        options = [dict(key=k, name=n, desc=d, checked=all(f in feats for f in fs))
                   for k, n, fs, d in OPTIONS[e["key"]]]
        levels = [dict(n=n, label=LEVEL_LABELS[e["key"]](n), checked=n in (entry.get("levels") or []))
                  for n in (e.get("levels") or [])]
        sections.append(dict(exam=e, on=bool(entry.get("on")), wanted=e["key"] in wanted, options=options,
                             levels=levels, books=_book_rows(e["key"], entry), mock=_mock_rows(e, entry, e["key"] in preset and "mock_open" not in entry),
                             mock_hint=MOCK_HINT.get(e["key"], ''),
                             open_from=entry.get("open_from", ''),
                             course_start=entry.get("course_start", ''), course_end=entry.get("course_end", ''),
                             state=exams.entry_state(entry)))
    return sections


# 有多益方案的學員預設開通：單字庫＋模考每個 Part 前 10 回，不含背單字神器（2026-12-30 使用者要求
# 「有多益的學員自動開單字庫 模考開10回 沒有背單字神器」）。工作人員要多開時自己勾
TOEIC_ROUNDS = 10


def _toeic_default():
    exam = next(x for x in _['exams'].EXAMS if x['key'] == 'toeic')
    return {"features": ['learn', 'mock'], "levels": [], "mock_open": [t for _l, _f, _lv, ids in _mock_tests(exam) for t in ids[:TOEIC_ROUNDS]]}


def default_entry(key, levels=None):
    """某個考試預設的開通內容：全部功能（多益見 _toeic_default）；levels 有給就只開那些等級（韓檢模考依級數：1～2 級 TOPIK I、3 級以上 TOPIK II）。"""
    exams = _['exams']
    if key == 'toeic':
        return {"on": True, **_toeic_default()}
    e = next((x for x in exams.EXAMS if x['key'] == key), None)
    if not e or key not in OPTIONS:
        return None
    lv = [n for n in (e.get('levels') or []) if not levels or n in levels]
    feats = [f for _k, _n, fs, _d in OPTIONS[key] for f in fs]
    if key == 'topik' and levels:
        feats = [f for f in feats if f not in ('mock1', 'mock2')] + (['mock1'] if any(n <= 2 for n in lv) else []) + (['mock2'] if any(n >= 3 for n in lv) else [])
    out = {"on": True, "features": feats, "levels": lv}
    if textbook_books.published(key):
        out["books"] = textbook_books.by_levels(key, lv)
    return out


def access_sections(access):
    """和審核頁同一組勾選欄位（考試、功能、等級、模考回數），給協議書頁的「AI學習系統開通」用。"""
    exams = _['exams']
    sections = []
    for e in exams.EXAMS:
        if e["key"] not in OPTIONS:
            continue
        entry = access.get(e["key"]) if isinstance(access.get(e["key"]), dict) else {}
        feats = entry.get("features") or []
        sections.append(dict(exam=e, on=bool(entry.get("on")),
                             options=[dict(key=k, name=n, desc=d, checked=all(f in feats for f in fs)) for k, n, fs, d in OPTIONS[e["key"]]],
                             levels=[dict(n=n, label=LEVEL_LABELS[e["key"]](n), checked=n in (entry.get("levels") or [])) for n in (e.get("levels") or [])],
                             books=_book_rows(e["key"], entry), mock=_mock_rows(e, entry, False), mock_hint=MOCK_HINT.get(e["key"], '')))
    return sections


def merge_access(cur, want):
    """把 want 的開通內容加進 cur：只加不減（已開的功能、等級、回數、期限都不會變少）。回 (新的 access, 有變動的考試代號)。"""
    out, changed = dict(cur or {}), []
    for k, w in want.items():
        c = out.get(k) if isinstance(out.get(k), dict) else None
        if not c or not c.get('on'):
            out[k] = dict(w)
            changed.append(k)
            continue
        n = dict(c)
        n['features'] = list(dict.fromkeys((c.get('features') or []) + (w.get('features') or [])))
        e = next(x for x in _['exams'].EXAMS if x['key'] == k)
        both = set(c.get('levels') or []) | set(w.get('levels') or [])
        n['levels'] = [x for x in (e.get('levels') or []) if x in both]
        if isinstance(c.get('books'), list) or isinstance(w.get('books'), list):      # 兩邊都沒勾選過冊數＝照舊跟著級數
            more = {*textbook_books.of_entry(k, c), *textbook_books.of_entry(k, w)}
            n['books'] = [i for i in textbook_books.published(k) if i in more]
        if isinstance(c.get('mock_open'), list):      # 沒有逐回設定過＝依功能全部開放，維持原樣
            add = w.get('mock_open')
            if not isinstance(add, list):      # 協議書沒有逐回設定：新開的模考功能整組回數都開
                add = [t for _l, f, _lv, ids in _mock_tests(e) if f in (w.get('features') or []) and f not in (c.get('features') or []) for t in ids]
            n['mock_open'] = list(dict.fromkeys(c['mock_open'] + add))
        for f in ('open_from', 'course_start'):      # 開始日取較早的；原本空白＝不限，維持
            if c.get(f) and w.get(f) and w[f] < c[f]:
                n[f] = w[f]
        if c.get('course_end') and c['course_end'] < _['exams'].today_tw().isoformat() < (w.get('open_from') or ''):
            n['open_from'] = w['open_from']      # 之前的課程已結束、新的還沒到約定開課日：不提前開
        if c.get('course_end') and w.get('course_end') and w['course_end'] > c['course_end']:      # 結束日只往後延
            n['course_end'] = w['course_end']
        if n != c:
            out[k] = n
            changed.append(k)
    return out, changed


def _prefill_from_purchases(student, access):
    """審核頁剛加入選課方案時：方案對應、但 AI學習系統還沒開通的考試，依預設開好（全部功能與等級，日期帶入方案）。"""
    exams = _['exams']
    access = dict(access or {})
    for p in purchases(student):
        k = p['exam']
        if p.get('moved'):      # 舊系統搬來的方案不自動開
            continue
        if k not in OPTIONS or (isinstance(access.get(k), dict) and access[k].get('on')):
            continue
        e = next((x for x in exams.EXAMS if x['key'] == k), None)
        if not e:
            continue
        access[k] = {**default_entry(k), "open_from": exams.open_from_for(k, p['start']),
                     "course_start": p['start'] or '', "course_end": p['end'] or ''}
    return access


def _access_from_form(form):
    """把審核頁的勾選轉成 Student.access。回傳 (access, 錯誤訊息清單)。"""
    exams = _['exams']
    access, errors = {}, []
    for e in exams.EXAMS:
        key = e["key"]
        if key not in OPTIONS:
            continue
        feats = []
        for k, _n, fs, _d in OPTIONS[key]:
            if form.get(f'{key}__opt__{k}'):
                feats += fs
        if key == 'jlpt' and form.get('jlpt__opt__vocab'):      # 更新前就開著的頁面：單字庫與背單字神器還是合在一起的一格
            feats = ['learn', 'vocab_quiz'] + [f for f in feats if f == 'mock']
        levels = [n for n in (e.get("levels") or []) if form.get(f'{key}__lv__{n}')]
        dates = {}
        for field, label in (('open_from', '開通日期'), ('course_start', '課程開始日'), ('course_end', '課程結束日')):
            d = _date_or_blank(form.get(f'{key}__{field}'))
            if d is None:
                errors.append(f"{e['name']}的{label}格式不正確")
                d = ''
            dates[field] = d
        on = bool(form.get(f'{key}__on'))
        if on and not feats:
            errors.append(f"{e['name']}已開通，但未勾選任何項目")
        if on and e.get("levels") and not levels and any(f in ('learn', 'vocab_quiz') for f in feats):
            errors.append(f"{e['name']}須至少勾選一個等級")
        if dates['course_start'] and dates['course_end'] and dates['course_end'] < dates['course_start']:
            errors.append(f"{e['name']}的課程結束日早於開始日")
        tests = _mock_tests(e)
        mock_open = [t for _l, _f, _lv, ids in tests for t in ids if form.get(f'{key}__mock__{t}')]
        if key == 'topik':      # TOPIK I、II 分開開通，各自要至少勾一回
            for label, feat, _lv, ids in tests:
                if on and ids and feat in feats and not any(t in mock_open for t in ids):
                    errors.append(f"{e['name']}的 {label} 模考須至少開放一回")
        elif on and tests and 'mock' in feats and not mock_open:
            errors.append(f"{e['name']}的模考須至少開放一回")
        if on or feats or any(dates.values()):
            access[key] = dict(on=on, features=feats, levels=levels, **dates)
            if tests:
                access[key]['mock_open'] = mock_open
            if form.get(f'{key}__books'):      # 頁面上有冊數的格子才記（更新前就開著的頁面沒有，照舊跟著級數）
                access[key]['books'] = [i for i in textbook_books.published(key) if form.get(f'{key}__book__{i}')]
    return access, errors


def plan_check(student, access=None):
    """管理者檢查時核對：學生報名的方案（報名課程）和校區設定的開通內容對不對得上。
    回傳 dict：enrolled 報名課程［(課程名稱, [對應考試名稱])］、opened 開通的每個考試摘要、
    missing 報名了卻沒開通的考試、extra 沒報名卻開通的考試（一般英文、零基礎屬加開，不算異常）。"""
    exams = _['exams']
    if access is None:
        access = exams.access_of(student) or {}
    by_key = {e["key"]: e for e in exams.EXAMS}
    enrolled, wanted = [], []
    for k in courses_of(student):
        c = COURSE_BY_KEY[k]
        enrolled.append((c["name"], [by_key[x]["name"] for x in c["exams"] if x in by_key]))
        wanted += [x for x in c["exams"] if x not in wanted]
    for p in purchases(student):
        if p['exam'] not in wanted:
            wanted.append(p['exam'])
    opened = []
    for e in exams.EXAMS:
        entry = access.get(e["key"]) if isinstance(access.get(e["key"]), dict) else None
        if not entry or not entry.get("on"):
            continue
        feats = entry.get("features") or []
        names = [n for k, n, fs, _d in OPTIONS.get(e["key"], []) if all(f in feats for f in fs)]
        levels = [LEVEL_LABELS[e["key"]](n) for n in (entry.get("levels") or []) if e["key"] in LEVEL_LABELS]
        mock = entry.get("mock_open")
        opened.append(dict(key=e["key"], name=e["name"], features=names, levels=levels,
                           books=textbook_books.names(e["key"], textbook_books.of_entry(e["key"], entry)),
                           mock=len(mock) if isinstance(mock, list) and any(f.startswith('mock') for f in feats) else None,
                           open_from=entry.get("open_from", ''), course_start=entry.get("course_start", ''),
                           course_end=entry.get("course_end", ''), enrolled=e["key"] in wanted))
    on_keys = {o["key"] for o in opened}
    need = auto_open_exams(student) if is_moved(student) else set(wanted)      # 舊系統搬過來的學生沒開 AI學習系統是正常的，不提醒
    missing = [by_key[x]["name"] for x in wanted if x in by_key and x not in on_keys and x in need]
    extra = [o["name"] for o in opened if not o["enrolled"] and o["key"] not in ('basic', 'general')]
    return dict(enrolled=enrolled, opened=opened, missing=missing, extra=extra, purchases=purchases(student))


def _staff_label():
    u = admin.current_user() or {}
    name, user = u.get('name') or '', u.get('username') or ''
    return f'{name}（{user}）' if name and name != user else user


def _log_target(st):
    """操作紀錄裡的學生：用編號開頭，改名字也找得到。"""
    return f'學生#{st.id}'


def _history(st):
    """審核頁的處理紀錄；檢查的紀錄只有管理者看得到。"""
    rows = admin.read_log(target=_log_target(st), limit=15)
    if admin.is_admin():
        return rows
    return [dict(r, action=(r.get('action') or '').replace('（待管理者檢查）', '')) for r in rows
            if not (r.get('action') or '').startswith('管理者檢查無誤')]


def _moved_checked(st):
    """舊生複查完成，由呼叫的地方 commit。工作人員另外加開了 AI學習系統的，和一般開通一樣再交給管理者檢查。"""
    has_ai = any(isinstance(v, dict) and v.get('on') and v.get('features') for v in _json(st.access, {}).values())
    if has_ai and not admin.is_admin():
        st.check_state, st.staff_ok_at, st.staff_ok_by = 'todo', datetime.utcnow(), _staff_label()
    else:
        st.check_state, st.checked_at, st.checked_by = 'ok', datetime.utcnow(), _staff_label()


def _back_learner(st):
    """從學員頁的「AI學習系統」按鈕進來（?back=learner）：回學員編號，存好後回到那位學員；其他情況回 None。"""
    if request.args.get('back') != 'learner':
        return None
    panel = cls_panel(st)
    return panel['learner']['id'] if panel and panel['learner'] else None


@admin_bp.route('/students/<int:sid>', methods=['GET', 'POST'])
@staff_required
def student_review(sid):
    Student, db = _['Student'], _['db']
    st = db.session.get(Student, sid)
    if not st or not admin.student_ok(st.campus, st.student_no):     # 別校區的學生：校區工作人員看不到
        abort(404)
    errors, info, form_access = [], None, None
    if request.method == 'POST':
        action = request.form.get('action', 'save')
        if action == 'ask_fix':
            # 管理者檢查後發現開錯：請校區修正（開通內容保留，學生仍可使用），校區存檔後回到待檢查
            if not admin.is_admin() or not needs_check(st):
                abort(403)
            note = (request.form.get('back_reason') or '').strip()[:500]
            st.check_state = 'fix'
            if note:
                st.staff_note = ((st.staff_note or '').rstrip() + f'\n【管理者請校區修正】{note}').strip()[:2000]
            db.session.commit()
            admin.log_action('檢查後請校區修正' + (f'：{note}' if note else ''), _log_target(st))
            flash(f'已請校區修正 {st.name} 的開通內容，學生仍可使用')
            return redirect(url_for('admin.student_review', sid=st.id))
        if action == 'moved_ok':
            # 「舊生待檢查」清單上的「檢查無誤」：不改資料，直接結案
            if st.status != 'active' or st.check_state != 'moved':
                flash(f'{st.name} 已由其他人檢查')
            else:
                _moved_checked(st)
                db.session.commit()
                admin.log_action('舊生檢查無誤', _log_target(st))
                flash(f'{st.name} 已檢查無誤')
            return redirect(url_for('cls.learner_approvals', tab='moved') if cls_panel(st) else url_for('admin.students', tab='moved'))
        if action in ('make_learner', 'link_learner'):
            # 已開通、沒有學員資料的帳號：補建學員，或連結到確認是同一人的學員
            if st.status not in (('active',) if action == 'make_learner' else ('active', 'pending')) or cls_panel(st) is None:
                abort(403)
            lid, err = (cls_review_hook['add'](st, force=True) if action == 'make_learner'
                        else cls_review_hook['link'](st, request.form.get('learner_id', type=int)))
            flash(err or ('已建立學員資料，可接著加入方案' if action == 'make_learner' else '已連結學員'))
            return redirect(url_for('cls.learner_page', lid=lid) if lid else url_for('admin.student_review', sid=st.id) + '#cls')
        if action in ('reject', 'disable', 'reopen', 'demo_off'):
            st.status = {'reject': 'rejected', 'disable': 'disabled', 'demo_off': 'disabled',
                         'reopen': ('demo' if not st.password_hash and not st.applied_at else
                                    'active' if st.approved_at else 'pending')}[action]
            st.staff_note = (request.form.get('staff_note') or '').strip()[:2000] or st.staff_note
            db.session.commit()
            admin.log_action({'reject': '退回申請', 'disable': '停用學生', 'demo_off': '停用示範帳號',
                              'reopen': '恢復學生'}[action], _log_target(st))
            flash({'reject': f'已退回 {st.name} 的申請', 'disable': f'已停用 {st.name}',
                   'demo_off': '示範帳號已停用（分享連結將無法顯示內容）',
                   'reopen': f'{st.name} 已恢復'}[action])
            return redirect(url_for('admin.student_review', sid=st.id))
        is_demo = st.status == 'demo'
        newpw_set = False
        if not is_demo:
            info, errors = _validate(request.form, student=st, need_password=False)
            if not info['courses'] and _back_learner(st):
                # 從學員頁開通沒有購課的舊生：報名課程照勾選的科目帶入，不用再勾一次
                info['courses'] = [c['key'] for c in COURSES if any(request.form.get(f'{x}__on') for x in c['exams'])]
                errors = [e for e in errors if e != NO_COURSE]
            newpw = request.form.get('new_password') or ''
            if newpw and len(newpw) < 6:
                errors.append('新密碼至少須 6 個字元')
        form_access, more = _access_from_form(request.form)
        errors += more
        panel = cls_panel(st) if not is_demo else None
        has_ai = any(v.get('on') and v.get('features') for v in form_access.values())
        if action == 'submit':
            if panel is not None:
                # 選課系統是主要開通項目：要有選課方案（或這次選了班別）；只買 AI學習系統的學生，開通一項 AI 課程也可以
                if not (panel['cards'] or request.form.get('plan_id') or has_ai):
                    errors.append('請先加入選課系統的方案（班別），或至少開通一項 AI學習系統課程')
            elif not has_ai:
                errors.append('須至少開通一項課程')
        if action == 'submit' and st.status != 'pending':
            errors.append('此申請已開通')
        if action == 'checked' and not (needs_check(st) and (admin.is_admin() or st.check_state == 'moved')):
            abort(403)      # 只有管理者能標「檢查無誤」；重新綁定的舊生由校區工作人員複查
        cls_msg = ''
        if not errors and panel is not None:
            # 先更新學生資料再建立學員，學員才會用修改後的姓名、電話、校區
            st.name, st.student_no, st.email = info['name'], info['student_no'], info['email']
            st.phone, st.campus = info['phone'], info['campus']
            cls_msg, more = cls_review_hook['apply'](st, request.form, by=_staff_label())
            errors += more
            if cls_msg:
                # AI學習系統是細項：新方案對應的考試若尚未開通，依方案預設開好（使用期限帶入方案）
                form_access = _prefill_from_purchases(st, form_access)
                has_ai = any(v.get('on') and v.get('features') for v in form_access.values())
        if errors:
            db.session.rollback()
        if not errors:
            if not is_demo:
                st.name, st.student_no, st.email = info['name'], info['student_no'], info['email']
                st.phone, st.campus, st.courses = info['phone'], info['campus'], json.dumps(info['courses'])
                if newpw:
                    st.password_hash = generate_password_hash(newpw)
                    newpw_set = True
                st.access = json.dumps(form_access, ensure_ascii=False)
                if action == 'submit':
                    st.staff_ok_at, st.staff_ok_by = datetime.utcnow(), _staff_label()
                    # 校區開通後學生馬上可以用；有開 AI學習系統的由管理者事後檢查有沒有開對
                    st.status = 'active'
                    st.approved_at = st.approved_at or datetime.utcnow()
                    if panel is not None and (panel['cards'] or request.form.get('plan_id')):
                        st.cls_ok_at = st.cls_ok_at or datetime.utcnow()
                    st.check_state, st.checked_at, st.checked_by = ('todo' if has_ai else None), None, None
                    if not has_ai:
                        action = 'cls_only'
                elif action == 'checked' and st.check_state == 'moved':
                    _moved_checked(st)
                    action = 'moved_checked'
                elif action == 'checked':
                    st.check_state, st.checked_at, st.checked_by = 'ok', datetime.utcnow(), _staff_label()
                elif st.check_state == 'fix' and not admin.is_admin():
                    st.check_state = 'todo'       # 校區修正後存檔：回到待檢查
                    action = 'fixed'
            st.staff_note = (request.form.get('staff_note') or '').strip()[:2000]
            db.session.commit()
            admin.log_action({'checked': '管理者檢查無誤（已核對報名方案）', 'submit': '校區開通學生',
                              'fixed': '校區修正開通內容', 'moved_checked': '舊生檢查無誤',
                              'cls_only': '校區開通選課系統（未開 AI學習系統，無須檢查）'}
                             .get(action, '修改學生') + ('（重設學生密碼）' if newpw_set else ''), _log_target(st))
            if cls_msg:
                flash(cls_msg)
            if action == 'submit' and panel is not None and not panel['learner'] and not cls_msg:
                # 只開 AI學習系統、沒選班別也要有學員資料，學員列表才找得到（2026-12-30）
                err = cls_review_hook['add'](st, by=_staff_label())[1]
                if err:
                    flash('尚未建立學員資料：' + err)
            flash({'checked': f'{st.name} 已檢查無誤', 'submit': f'已開通 {st.name}，學生現在即可登入使用' + ('；已列入待檢查' if admin.is_admin() else ''),
                   'fixed': '已儲存修正', 'moved_checked': f'{st.name} 已檢查無誤',
                   'cls_only': f'已開通 {st.name} 的選課系統，學生現在即可登入選課'}.get(action, '已儲存'))
            back = _back_learner(st)
            return redirect(url_for('cls.learner_page', lid=back) if back else url_for('admin.student_review', sid=st.id))
    v = info or dict(student_no=st.student_no or '', name=st.name, email=st.email or '', phone=st.phone or '',
                     campus=st.campus or '', courses=courses_of(st))
    check = plan_check(st, form_access) if st.status != 'demo' else None
    import agreements
    agr = agreements.pending_notes([st]).get(st.id) if st.status == 'pending' and st.password_hash and cls_panel(st) else None
    return render_template('admin/student_review.html', agr=agr, st=st, v=v, errors=errors, check=check, purchases=purchases(st),
                           cls=cls_panel(st), moved=is_moved(st), from_learner=_back_learner(st),
                           is_admin=admin.is_admin(),
                           sections=_exam_sections(st, form_access), campuses=CAMPUSES, course_list=COURSES,
                           status=status_label(st), to_check=check_visible(st),
                           history=_history(st),
                           wanted_soon=[COURSE_BY_KEY[k]["name"] for k in courses_of(st)
                                        if COURSE_BY_KEY[k].get('soon')])


# ---------------------------------------------------------------------------

def register(app, db, deps):
    """由 app.py 呼叫。deps：Student、get_student、exams。"""
    _.update(deps, app=app, db=db)
    app.before_request(guard)
    app.jinja_env.globals['has_feature'] = has_feature
    app.jinja_env.globals['login_student'] = current_student
    app.register_blueprint(bp)
