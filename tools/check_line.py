"""檢查 LINE 綁定、通知與登入（line_notify.py，2026-12-26 使用者要求）。

用法：python tools/check_line.py

資料庫、設定檔全部用暫存資料夾，連到 LINE 的部分換成假的，不會真的傳訊息。全部通過會印出「全部通過」。
"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
tmp = tempfile.mkdtemp(prefix='line_check_')
src = os.path.join(ROOT, 'instance', 'quiz.db')
if os.path.exists(src):
    shutil.copy(src, os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import staff_hr  # noqa: E402
import classes as K  # noqa: E402
import line_notify as N  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402

staff_hr._fernet = Fernet(Fernet.generate_key())
K.db_path = lambda: os.path.join(tmp, 'classes.db')
N._path = lambda: os.path.join(tmp, 'line.json')

import app as site  # noqa: E402
import accounts  # noqa: E402
import admin  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

app = site.app
app.config['TESTING'] = True
admin._admin_file = lambda: os.path.join(tmp, 'admin.json')
admin.log_action = lambda action, target='': None
failures = []


def check(cond, what):
    print(('  ✓ ' if cond else '  ✗ ') + what)
    if not cond:
        failures.append(what)


def user(role, name, **kw):
    return dict(name=name, role=role, password_hash='x', active=True, version='v-' + name, must_change=False, created_at='2026-12-01', last_login='', **kw)


with open(admin._admin_file(), 'w', encoding='utf-8') as f:
    json.dump({'users': {'boss': user('admin', 'boss', owner=True), 'amy': user('staff', 'amy'), 'ro': user('viewer', 'ro')}}, f)


def staff(name):
    c = app.test_client()
    with c.session_transaction() as s:
        s.update(admin_user=name, admin='v-' + name, admin_at=time.time(), admin_csrf='tok-' + name)
    return c


def body(r):
    return r.get_data(as_text=True)


# 假的 LINE：記下推播、依設定回應
sent, mode = [], dict(push=200, msg='', friends=set(), me=None, tokens=0)
flex = []


def words(x):
    """卡片上的文字與連結接成一串，方便比對內容。"""
    if isinstance(x, list):
        return '｜'.join(filter(None, map(words, x)))
    if not isinstance(x, dict):
        return ''
    if x.get('type') == 'text':
        return x['text']
    act = x.get('action') or {}
    return '｜'.join(filter(None, [act.get('label', ''), act.get('uri', '')] + [words(x.get(k)) for k in ('header', 'body', 'footer', 'contents')]))


def check_flex(m):
    """LINE 的規定：文字不能空白、替代文字 1～1500 字、一張卡片 30 KB 以內、按鈕文字 20 字以內。"""
    def walk(x):
        if isinstance(x, list):
            return all(map(walk, x))
        if not isinstance(x, dict):
            return True
        good = {'text': lambda: isinstance(x['text'], str) and x['text'] != '', 'box': lambda: bool(x['contents']) and x['layout'] in ('vertical', 'horizontal'),
                'button': lambda: len(x['action']['label']) <= 20 and x['action']['uri'].startswith('https://')}.get(x.get('type'), lambda: True)()
        return good and all(walk(v) for v in x.values())
    if not (0 < len(m['altText']) <= 1500 and walk(m['contents']) and len(json.dumps(m['contents']).encode()) < 30000):
        check(False, '卡片格式符合 LINE 的規定')


replies, packs, menus = [], [], {}      # menus：官方帳號的圖文選單
SECRET, SECRET2 = 'a' * 32, 'b' * 32


def fake(method, url, headers=None, data=None):
    form = dict(urllib.parse.parse_qsl(data.decode())) if data and data[:1] not in (b'{', b'\x89') else {}
    if url.endswith('/oauth2/v3/token'):
        mode['tokens'] += 1
        return (200, dict(access_token='T', expires_in=900)) if form['client_secret'] == SECRET else (400, dict(error_description='invalid client'))
    if url.endswith('/message/push'):
        d = json.loads(data)
        if mode['push'] == 200:
            sent.append((d['to'], d['messages'][0]['text'], headers['X-Line-Retry-Key']))
        return mode['push'], dict(message=mode['msg'])
    if '/v2/bot/profile/' in url:
        return (200, {}) if url.rsplit('/', 1)[1] in mode['friends'] else (404, dict(message='Not found'))
    if '/channel/webhook/' in url:
        if method == 'GET':
            return (200, dict(endpoint=mode['hook'], active=True)) if mode.get('hook') else (404, {})
        if method == 'PUT':
            mode['hook'] = json.loads(data)['endpoint']
            return 200, {}
        return 200, dict(success=mode.get('reach', True), statusCode=200, reason='OK')
    if url.endswith('/message/reply'):
        msgs = json.loads(data)['messages']
        if mode.get('noflex') and any(m['type'] == 'flex' for m in msgs):
            return 400, dict(message='invalid flex')
        for m in msgs:
            if m['type'] == 'flex':
                flex.append(m)
                check_flex(m)
        packs.append([m['text'] if m['type'] == 'text' else words(m['contents']) for m in msgs])
        replies.append(packs[-1][0])
        return 200, {}
    if '/richmenu' in url:
        mid = url.rsplit('/', 1)[1]
        if url.endswith('/v2/bot/richmenu') and method == 'POST':
            mode['made'] = mode.get('made', 0) + 1
            menus[f"m{mode['made']}"] = json.loads(data)
            return 200, dict(richMenuId=f"m{mode['made']}")
        if url.startswith('https://api-data.line.me/'):
            check(data[:4] == b'\x89PNG' and len(data) < 1000000 and headers['Content-Type'] == 'image/png', '選單圖片是 1 MB 以內的 PNG')
            return (200, {}) if mode.get('img', True) else (400, dict(message='bad image'))
        if '/user/all/richmenu' in url:
            if method == 'GET':
                return (200, dict(richMenuId=mode['menu'])) if mode.get('menu') else (404, {})
            mode['menu'] = '' if method == 'DELETE' else mid
            return 200, {}
        if method == 'DELETE':
            return (200, {}) if menus.pop(mid, None) else (404, {})
        return (200, menus[mid]) if mid in menus else (404, {})
    if url.endswith('/v2/bot/info'):
        return 200, dict(displayName='驅勢測試', basicId='@test')
    if url.endswith('/quota'):
        return 200, dict(type='limited', value=3000)
    if url.endswith('/consumption'):
        return 200, dict(totalUsage=12)
    if url.endswith('/oauth2/v2.1/token'):
        return 200, dict(id_token='jwt')
    if url.endswith('/oauth2/v2.1/verify'):
        return 200, dict(aud=mode.get('aud', '2000000002'), nonce=form['nonce'], sub=mode['me'], name='小明的 LINE')
    raise AssertionError(url)


N._http = fake
U = ['U' + c * 32 for c in '0123456789']
T = K.today()
boss, amy = staff('boss'), staff('amy')
with K.Tx() as c:
    c.execute("INSERT OR REPLACE INTO settings VALUES ('staff_open','1')")

# 學員、方案、課程
sid = {s['name']: s['id'] for s in K.subjects()}
with K.Tx() as c:
    pid = c.execute("INSERT INTO plans (name, grp, months, active) VALUES ('測試方案','測試',3,1)").lastrowid
    c.execute('INSERT INTO plan_subjects VALUES (?,?,?)', (pid, sid['Conversation'], 5))
    lid = [c.execute("INSERT INTO learners (name, student_no, branch, status, email, created_at) VALUES (?,?,'台北站前校','active',?,?)",
                     (f'學員{i}', f'LN{i}', f'line{i}@example.com', K.now_str())).lastrowid for i in range(4)]
    for x in lid:
        K.give_plan(c, x, pid, T - timedelta(days=30), None)


def mk(day, name):
    with K.Tx() as c:
        cid = c.execute("INSERT INTO courses (name, subject_id, weekday, start, end, deduct, modes, start_date, active) VALUES (?,?,?,'19:00','20:30',1,'[\"線上\"]',?,1)",
                        (name, sid['Conversation'], day.weekday(), (T - timedelta(days=60)).isoformat())).lastrowid
        for x in lid[:3]:
            K.enroll(c, x, cid, '線上', by='測試')
    return K.course(cid)


tomorrow = T + timedelta(days=1)
co, co2 = mk(T, '今日會話'), mk(tomorrow, '明日會話')
box = lambda w='1=1', a=(): K.q('SELECT * FROM line_outbox WHERE ' + w, a)      # noqa: E731


def ready():
    """把等待中的通知當成到時間了，在中午傳送。"""
    with K.Tx() as c:
        c.execute("UPDATE line_outbox SET send_after=0, expires=? WHERE status='new'", (time.time() + 864000,))
    return N.send_due(datetime.now(K.TW).replace(hour=12))


print('設定與權限')
P = '/admin/classes/line'
check('尚未設定' in body(boss.get(P)), '擁有者看得到設定頁')
check('連線設定' not in body(amy.get(P)) and amy.get(P).status_code == 200, '工作人員看得到紀錄、看不到連線設定')
conf = dict(csrf='tok-boss', action='config', bot_id='2000000001', bot_secret=SECRET, login_id='2000000002', login_secret=SECRET2)
check(amy.post(P, data=dict(conf, csrf='tok-amy')).status_code == 403 and staff('ro').post(P, data=dict(conf, csrf='tok-ro')).status_code == 403, '只有擁有者能設定')
boss.post(P, data=dict(csrf='tok-boss', action='switch', kind='charge', on='1'))
check(not N.switch('charge'), '沒有連線設定不能開啟')
boss.post(P, data=conf)
raw = open(N._path(), encoding='utf-8').read()
check(SECRET not in raw and SECRET2 not in raw and N.config()['bot_secret'] == SECRET, 'secret 加密存放')
t = body(boss.get(P))
check('驅勢測試' in t and SECRET not in t and '3000' in t, '顯示已連線的帳號與則數，不顯示 secret')
boss.post(P, data=dict(conf, bot_secret='', login_secret=''))
check(N.config()['bot_secret'] == SECRET, 'secret 留空＝不變')

print('匯入舊系統綁定')
names = f'學號\tLINE\nLN0\t{U[0]}\nLN1\t{U[0]}\nLN2\t{U[2]}\nXX\t{U[3]}\nLN3\tabc'
t = body(boss.post(P, data=dict(csrf='tok-boss', action='import', ids=names)))
check('無法照搬' in t and not K.q('SELECT 1 FROM line_links'), 'LINE 一筆都查不到時不匯入')
mode['friends'] = {U[0], U[2]}
t = body(boss.post(P, data=dict(csrf='tok-boss', action='check', ids=names)))
check('找不到這個學號' in t and '匯入 3 筆' in t and not K.q('SELECT 1 FROM line_links'), '檢查只預覽，列出有問題的行')
for _i in range(2):
    boss.post(P, data=dict(csrf='tok-boss', action='import', ids=names))
check(K.q1('SELECT COUNT(*) n FROM line_links')['n'] == 3, '匯入 3 筆，重複匯入不重複建立')

print('扣課通知')
with K.Tx() as c:
    ok, _m = K.check_in(c, lid[0], co, T, '線上')
check(ok and not box(), '開關關閉時不產生通知，報到照常')
with K.Tx() as c:
    K.cancel_check_in(c, c.execute('SELECT id FROM attendance').fetchone()[0])
check(not box(), '關閉時取消也不通知')
boss.post(P, data=dict(csrf='tok-boss', action='switch', kind='charge', on='1'))
with K.Tx() as c:
    for x in lid:
        K.check_in(c, x, co, T, '線上')
r = box("kind='charge'")
check(len(r) == 3 and all('剩餘 4 堂' in x['text'] for x in r), '已綁定的 3 位各一則，剩餘堂數正確；未綁定的沒有')
a0 = K.q1('SELECT id FROM attendance WHERE learner_id=? AND cancelled_at IS NULL', (lid[0],))['id']
with K.Tx() as c:
    K.cancel_check_in(c, a0)
check(len(box()) == 2, '按錯馬上取消：還沒傳的直接拿掉，不打擾學員')
with K.Tx() as c:
    c.execute('UPDATE line_outbox SET send_after=0')
check(N.send_due(datetime.now(K.TW).replace(hour=3)) == (0, 0) and not sent, '半夜不傳')
check(ready() == (2, 0) and len(sent) == 2, '白天傳送')
check(ready() == (0, 0) and len(sent) == 2, '不重複傳送')
a1 = K.q1('SELECT id FROM attendance WHERE learner_id=? AND cancelled_at IS NULL', (lid[1],))['id']
with K.Tx() as c:
    K.cancel_check_in(c, a1)
ready()
check(len(sent) == 3 and '扣課更正' in sent[-1][1], '已傳送後取消：另外通知更正')
with K.Tx() as c:
    ok, _m = K.mark_absent(c, lid[1], co, T)
check(ok and '缺課' in box("status='new'")[0]['text'], '缺課扣堂也通知')

print('傳送失敗')
mode.update(push=500)
check(ready()[1] == 1 and box("status='new'")[0]['tries'] == 1, '伺服器錯誤會再試')
key = box("status='new'")[0]['retry_key']
mode.update(push=200)
ready()
check(sent[-1][2] == key, '重試沿用同一組 retry key，不會重複送')
with K.Tx() as c:
    N.queue(c, lid[0], 'test', 't1', 'x')
mode.update(push=429, msg='You have reached your monthly limit.')
ready()
check(box("key='t1'")[0]['status'] == 'failed' and '則數已用完' in box("key='t1'")[0]['error'], '則數用完：標示失敗、不再重試')
with K.Tx() as c:
    N.queue(c, lid[0], 'test', 't2', 'x')
mode.update(push=409, msg='')
ready()
check(box("key='t2'")[0]['status'] == 'sent', '409（先前已收下）視為已傳送')
mode.update(push=200)
_orig = N.links_of
N.links_of = lambda *a: 1 / 0
with K.Tx() as c:
    ok, _m = K.check_in(c, lid[0], co, T, '線上')
N.links_of = _orig
check(ok and K.q1('SELECT COUNT(*) n FROM attendance WHERE learner_id=? AND cancelled_at IS NULL', (lid[0],))['n'] == 1, '通知出錯不影響報到扣堂')

print('上課提醒')
n0 = len(sent)
at = lambda h: datetime.now(K.TW).replace(hour=h, minute=5)      # noqa: E731
N.tick(at(19))
check(not box("kind='remind'"), '關閉時不提醒')
boss.post(P, data=dict(csrf='tok-boss', action='switch', kind='remind', on='1'))
N.tick(at(18))
check(not box("kind='remind'"), '晚上 7 點前不提醒')
N.tick(at(19))
N.tick(at(22))      # 用較晚的時間：晚上 8 點後跑檢查時，剛排入的通知也已到傳送時間
r = box("kind='remind'")
check(len(r) == 3 and all('明日會話' in x['text'] and '今日會話' not in x['text'] for x in r), '隔天有課的各一則，不重複；兄弟姊妹共用一個 LINE 各自收到')
check(len([x for x in sent[n0:] if '上課提醒' in x[1]]) == 3, '提醒已傳送')

print('停課通知')
boss.post(P, data=dict(csrf='tok-boss', action='switch', kind='stop', on='1'))
with K.Tx() as c:
    s1, _n = K.suspend_course(c, co2, tomorrow, '老師請假')
check(len(box("kind='stop' AND status='new'")) == 3, '單一課程停課通知選課學員')
with K.Tx() as c:
    K.unsuspend(c, s1)
check(not box("kind='stop'"), '還沒傳就取消停課：不傳')
with K.Tx() as c:
    s1, _n = K.suspend_course(c, co2, tomorrow, '老師請假')
ready()
with K.Tx() as c:
    K.unsuspend(c, s1)
check(len(box("kind='stop' AND status='new' AND text LIKE '%恢復上課%'")) == 3, '已通知後取消停課：通知恢復上課')
with K.Tx() as c:
    c.execute("DELETE FROM line_outbox")
    K.suspend_course(c, co, T - timedelta(days=7), '補登')
check(not box(), '補登過去的停課不通知')
amy.post('/admin/classes/breaks', data=dict(csrf='tok-amy', action='create', name='颱風', first=tomorrow.isoformat(), days='1'))
check(len(box("text LIKE '%颱風%'")) == 3, '全校停課通知那天有課的學員')
check(N.make_reminders(tomorrow) == 0, '全校停課那天不傳上課提醒')
ready()
eid = K.q1('SELECT id FROM extensions WHERE revoked_at IS NULL')['id']
amy.post('/admin/classes/breaks', data=dict(csrf='tok-amy', action='revoke', id=eid))
check(len(box("text LIKE '%恢復上課%'")) == 3, '撤銷全校停課：通知恢復上課')
with K.Tx() as c:
    c.execute("INSERT OR REPLACE INTO settings VALUES ('line_stop','0')")
ready()
check(all(x['status'] == 'skip' for x in box("text LIKE '%恢復上課%'")), '關閉開關後，等待中的不再傳出')

print('全部開放連按')
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
with K.Tx() as c:
    c.execute("INSERT OR REPLACE INTO settings VALUES ('open','0')")
K.purchases_of_learner, _p = lambda x: [dict(course='toeic', exam='toeic', plan='', start='', end='', learner_id=x)], K.purchases_of_learner


def press(_i):
    with app.app_context():
        K.set_open(True)
        return [K.sync_ai_application(x) for x in lid]


with ThreadPoolExecutor(5) as ex:
    list(ex.map(press, range(5)))
K.purchases_of_learner = _p
with app.app_context():
    S0 = accounts._['Student']
    check(all(S0.query.filter_by(email=f'line{i}@example.com').count() == 1 for i in range(4)), '同時按 5 次，每位學員只有一筆申請')
    S0.query.filter(S0.email.like('line_@example.com')).delete()
    accounts._['db'].session.commit()
with K.Tx() as c:
    c.execute('UPDATE learners SET student_id=NULL')

print('綁定連結')
page = body(amy.get(f'/admin/classes/learner/{lid[3]}'))
link = re.search(r'/line/bind/[\w.\-]+', page).group(0)


def oauth(cl, start, me, post=False, state=None):
    r = cl.post(start) if post else cl.get(start)
    qs = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(r.headers.get('Location', '')).query))
    mode['me'] = me
    return cl.get('/line/callback', query_string=dict(code='c', state=state or qs.get('state', '')))


st = app.test_client()
check(st.get(link).status_code == 200, '綁定連結打得開，只是打開不會用掉')
check(oauth(st, link, U[4], True, state='bad').status_code == 400 and not N.links_of(lid[3]), 'state 不符擋下')
mode['aud'] = '999'
check(oauth(st, link, U[4], True).status_code == 502 and not N.links_of(lid[3]), '不是發給本站的 ID token 擋下')
del mode['aud']
check('綁定完成' in body(oauth(st, link, U[4], True)) and N.links_of(lid[3])[0]['line_id'] == U[4], '綁定成功')
check(app.test_client().get(link).status_code == 410 and app.test_client().get('/line/bind/xxx').status_code == 410, '連結只能用一次，亂打的無效')
page = body(amy.get(f'/admin/classes/learner/{lid[3]}'))
check('小明的 LINE' in page and '已綁定 1 個' in page, '學員頁顯示已綁定')
amy.post(f'/admin/classes/learner/{lid[3]}/line', data=dict(csrf='tok-amy', action='test'))
check(len(box("kind='test'")) == 1, '傳送測試訊息')

print('LINE 登入')
S, db = accounts._['Student'], accounts._['db']
with app.app_context():
    ids = []
    for i in range(3):
        s = S(token=f'line{i}', name=f'學員{i}', student_no=f'LN{i}', email=f'line{i}@example.com', password_hash=generate_password_hash('pw123456'), status='active')
        db.session.add(s)
        db.session.commit()
        ids.append(s.id)
with K.Tx() as c:
    for i in (0, 1):
        c.execute('UPDATE learners SET student_id=? WHERE id=?', (ids[i], lid[i]))
    c.execute('UPDATE learners SET student_id=NULL WHERE id=?', (lid[2],))      # 多益方案已自動建立帳號，這裡改測「用信箱對到」
g = app.test_client()
check('LINE 登入' not in body(g.get('/login')) and g.get('/line/login').status_code == 404, '關閉時登入頁沒有按鈕')
boss.post(P, data=dict(csrf='tok-boss', action='switch', kind='login', on='1'))
check('使用 LINE 登入' in body(g.get('/login')), '開啟後登入頁有按鈕')
check('/line/login' in body(amy.get(P)), '工作人員看得到給學員的共用綁定連結')


def who(cl):
    with cl.session_transaction() as s:
        return s.get('student_id')


r = oauth(g, '/line/login', U[0])
check(r.headers['Location'].endswith('/line/pick') and who(g) is None, '一個 LINE 綁兩位學員：先選擇')
tok = re.search(r'name="csrf" value="(\w+)"', body(g.get('/line/pick'))).group(1)
check(g.post('/line/pick', data=dict(csrf=tok, id=ids[2])).status_code == 400 and who(g) is None, '不能選沒綁定的學員')
g.post('/line/pick', data=dict(csrf=tok, id=ids[1]))
check(who(g) == ids[1] and g.get(f'/dashboard/{ids[1]}').status_code == 200, '選擇後登入')
g = app.test_client()
r = oauth(g, '/line/login', U[7])
t = body(g.get('/login'))
check(who(g) is None and '尚未綁定' in t, '尚未綁定的 LINE 不會登入，提示用電子郵件登入一次')
tok = re.search(r'name="csrf" value="(\w+)"', t).group(1)
g.post('/login', data=dict(csrf=tok, account='line2@example.com', password='pw123456'))
check(who(g) == ids[2] and any(x['line_id'] == U[7] for x in N.links_of(lid[2])), '電子郵件登入後自動綁定')
g = app.test_client()
oauth(g, '/line/login', U[7])
check(who(g) == ids[2], '下次用 LINE 直接登入')
with app.app_context():
    db.session.get(S, ids[2]).status = 'disabled'
    db.session.commit()
g = app.test_client()
oauth(g, '/line/login', U[7])
check(who(g) is None, '已停用的帳號不能用 LINE 登入')
k = next(x for x in N.links_of(lid[2]) if x['line_id'] == U[7])
amy.post(f'/admin/classes/learner/{lid[2]}/line', data=dict(csrf='tok-amy', action='unbind', link=k['id']))
check(not any(x['line_id'] == U[7] for x in N.links_of(lid[2])), '工作人員可解除綁定')
check(app.test_client().get('/dashboard/1').status_code == 200, '主管分享連結照常')
check(app.test_client().post('/line/pick').status_code == 302, '沒有登入流程時不能直接選帳號')

print('傳訊息綁定（沒有 LINE Login）')
import base64  # noqa: E402
import hashlib  # noqa: E402
import hmac  # noqa: E402
OLD = 'https://old.example.com/hook'
relayed = []
N._relay = lambda url, raw, h: relayed.append((url, raw, h['X-Line-Signature'])) or 200


class Now:      # 背景工作改成當場做完
    def submit(self, fn, *a):
        fn(*a)


N._pool = Now()
cfg0 = N.config()
N.save_config(dict(cfg0, login_id='', login_secret=''))
with K.Tx() as c:
    c.execute('DELETE FROM line_links')
mode.update(hook=OLD, reach=False)
check('傳訊息綁定' in body(boss.get(P)) and OLD in body(boss.get(P)), '後台顯示目前的 Webhook')
check('/line/bind/' not in body(amy.get(f'/admin/classes/learner/{lid[3]}')), '尚未啟用時沒有綁定連結')
check(amy.post(P, data=dict(csrf='tok-amy', action='hook_on')).status_code == 403 and mode['hook'] == OLD, '只有擁有者能啟用')
boss.post(P, data=dict(csrf='tok-boss', action='hook_on'))
check(mode['hook'] == OLD and not N.hook_ready(), 'LINE 連不到本站時不更動 Webhook')
mode['reach'] = True
for _i in range(2):
    boss.post(P, data=dict(csrf='tok-boss', action='hook_on'))
check(mode['hook'].endswith('/line/webhook') and N._setting('line_forward') == OLD, '啟用後接到本站，重複按仍記得原本的網址')


def hook(*texts, uid=U[8], sign=None):
    ev = [dict(type='message', replyToken='r', source=dict(type='user', userId=uid), message=dict(type='text', text=t)) for t in texts]
    raw = json.dumps(dict(events=ev), ensure_ascii=False).encode()
    sign = sign or base64.b64encode(hmac.new(SECRET.encode(), raw, hashlib.sha256).digest()).decode()
    return app.test_client().post('/line/webhook', data=raw, headers={'X-Line-Signature': sign}).status_code, raw, sign


link = re.search(r'/line/bind/[\w.\-]+', body(amy.get(f'/admin/classes/learner/{lid[3]}'))).group(0)
t = body(app.test_client().get(link))
msg = re.search(r'驅勢綁定碼 [A-Z0-9]{8}', t).group(0)
check('line.me/R/oaMessage/%40test/?' + urllib.parse.quote(msg, safe='') in t, '綁定頁帶出打好的訊息')
check(msg in body(app.test_client().get(link)), '重新整理沿用同一組綁定碼')
check(hook(msg, sign='bad')[0] == 400 and not N.links_of(lid[3]), '簽章不符擋下')
check(hook()[0] == 200 and not relayed, 'LINE 的連線測試（沒有訊息）回 200')
check(hook(msg)[0] == 200 and N.links_of(lid[3])[0]['line_id'] == U[8] and '綁定完成' in replies[-1] and not relayed, '傳綁定碼就完成綁定並回覆，不轉給舊系統')
hook(msg)
check(len(replies) == 1, '同一則重複送來不重複回覆')
hook(msg, uid=U[9])
check('已失效' in replies[-1] and len(N.links_of(lid[3])) == 1, '別人拿同一組碼不能再用')
_s, raw, sign = hook('請問今天有課嗎')
check(relayed == [(OLD, raw, sign)], '一般訊息原封不動轉給舊系統')
check(app.test_client().get(link).status_code == 410, '綁定後連結失效')
hook('驅勢綁定碼 AAAA2222')
check('已失效' in replies[-1], '亂猜的碼無效')
code = N.make_code(lid[2], None)
with K.Tx() as c:
    c.execute('UPDATE line_codes SET expires=1 WHERE code=?', (code,))
hook('綁定碼 ' + code)
check(not N.links_of(lid[2]), '過期的碼無效')
g = app.test_client()
check(g.get('/line/connect').headers['Location'].endswith('/login'), '共用連結：未登入先登入')
tok = re.search(r'name="csrf" value="(\w+)"', body(g.get('/login'))).group(1)
r = g.post('/login', data=dict(csrf=tok, account='line1@example.com', password='pw123456'))
check(r.headers['Location'].endswith('/line/connect'), '登入後帶回綁定頁')
sid1 = K.q1('SELECT student_id s FROM learners WHERE id=?', (lid[1],))['s']
HOME = f'/dashboard/{sid1}'
check('line-row" href="/line/connect"' in body(g.get(HOME)), '尚未綁定的學生：主頁顯示「綁定 LINE」')
h = body(boss.get(HOME))
check('line-row"' in h and 'line-row" href' not in h, '工作人員預覽看得到、不能按')
check('line-row"' not in body(g.get('/dashboard/1')), '示範帳號不顯示')
msg = re.search(r'驅勢綁定碼 [A-Z0-9]{8}', body(g.get('/line/connect'))).group(0)
hook(msg)
check('line-row"' not in body(g.get(HOME)), '綁定後主頁自動消失')
check(N.links_of(lid[1])[0]['line_id'] == U[8], '共用連結綁定成功；一個 LINE 可綁多位學員')
check('/line/connect' in body(amy.get(P)), '工作人員看得到共用綁定連結')

print('查詢選單')


def press_menu(data, uid=U[8]):
    packs.clear()
    raw = json.dumps(dict(events=[dict(type='postback', replyToken='r', source=dict(type='user', userId=uid), postback=dict(data=data))])).encode()
    app.test_client().post('/line/webhook', data=raw, headers={'X-Line-Signature': base64.b64encode(hmac.new(SECRET.encode(), raw, hashlib.sha256).digest()).decode()})
    return packs[-1] if packs else []


menus['old'] = dict(name='舊選單', areas=[dict(action=dict(type='uri', label='官網', uri='https://x'))])
mode['menu'] = 'old'
t = body(boss.get(P))
check('id="menu"' in t and '舊選單' in t and '官網' in t, '後台列出目前其他系統的選單')
check(amy.post(P, data=dict(csrf='tok-amy', action='menu_on')).status_code == 403 and mode['menu'] == 'old', '只有擁有者能開啟')
mode['img'] = False
boss.post(P, data=dict(csrf='tok-boss', action='menu_on'))
check(mode['menu'] == 'old' and list(menus) == ['old'], '圖片上傳失敗：原本的選單不動、不留下半成品')
mode['img'] = True
for _i in range(2):
    boss.post(P, data=dict(csrf='tok-boss', action='menu_on'))
check(mode['menu'] not in ('', 'old') and len(menus) == 2 and N._setting('line_menu_old') == 'old', '開啟後換成查詢選單；重複按不多留、仍記得原本的')
mm = menus[mode['menu']]
check(sum(a['bounds']['width'] for a in mm['areas']) == 2500 and [a['action'].get('data') for a in mm['areas']] == ['tlc:week', 'tlc:left', 'tlc:stop', None], '四個按鈕剛好佔滿整張圖')
check(mm['areas'][3]['action']['uri'].startswith('https://') and mm['areas'][3]['action']['uri'].endswith('/login?openExternalBrowser=1'), '學員登入用手機瀏覽器開登入頁')
check('已開啟' in body(boss.get(P)), '後台顯示已開啟')
n0 = len(relayed)
r = press_menu('tlc:week', U[9])
check(len(r) == 1 and '尚未綁定' in r[0] and '/line/connect' in r[0], '尚未綁定的回綁定連結')
r = press_menu('tlc:week')
check(len(r) == 2 and '學員1' in r[0] and '學員3' in r[1] and '目前沒有選課' in r[1], '綁兩位學員：各回一則')
check(flex and '時間｜課程｜上課地點' in r[0], '回覆是表格卡片')
check('19:00｜至 20:30' in r[0] and '明天' in r[0] and '線上' in r[0], '近期課表列出日期、時間、上課方式')
have = K.cards_of(lid[1])[0]['groups'][0]['left']
r = press_menu('tlc:left')
check('測試方案' in r[0] and f'｜{have}' in r[0] and '總堂數｜已使用｜剩餘' in r[0] and '期限至' in r[0], '剩餘堂數和系統一致，並列出期限')
co = next(x for x in K.enrolled(lid[1]) if K.runs_on(x, tomorrow))
with K.Tx() as c:
    c.execute('DELETE FROM suspensions')
check('沒有停課' in press_menu('tlc:stop')[0], '沒有停課時說明清楚')
with K.Tx() as c:
    c.execute('INSERT INTO suspensions (course_id, day, reason, at) VALUES (?,?,?,?)', (co['id'], tomorrow.isoformat(), '老師請假', K.now_str()))
r = press_menu('tlc:stop')
check(co['name'] in r[0] and '老師請假' in r[0], '停課通知列出課名與原因')
check(co['name'] + '｜停課' in press_menu('tlc:week')[0], '課表上停課的那堂標出停課')
mode['noflex'] = True
r = press_menu('tlc:week')
check(len(r) == 2 and '【近期課表】學員1' in r[0] and '【停課】' in r[0], 'LINE 不收卡片時改傳文字，內容照樣完整')
r = press_menu('tlc:left')
check(f'剩餘 {have}' in r[0] and '期限至' in r[0], '改傳文字的剩餘堂數一致')
mode['noflex'] = False
long = N._bubble('week', dict(name='學員1'), [dict(head='1/1（四）', rows=[[dict(t='19:00', sub='至 20:30'), '很長的課程名稱' * 6, dict(t='台北站前校', sub='A 教室')]] * 9)] * 9, '')
check(len(json.dumps(long).encode()) < 30000, '課很多時卡片仍在 LINE 的大小上限內')
check(len(relayed) == n0, '選單按鈕不轉給舊系統')
check(not press_menu('tlc:xxx') and len(relayed) == n0, '不認得的按鈕不回覆')
press_menu('action=booking')
check(len(relayed) == n0 + 1, '舊系統的按鈕照樣轉過去')
boss.post(P, data=dict(csrf='tok-boss', action='menu_off'))
check(mode['menu'] == 'old' and list(menus) == ['old'], '關閉後還原成原本的選單')
mode['menu'] = ''
boss.post(P, data=dict(csrf='tok-boss', action='menu_on'))
boss.post(P, data=dict(csrf='tok-boss', action='hook_off'))
check(mode['menu'] == '' and list(menus) == ['old'], '停用傳訊息綁定時一併關閉選單')
check(mode['hook'] == OLD and not N.hook_ready(), '停用時還原成原本的網址')
with K.Tx() as c:
    c.execute('UPDATE line_links SET removed_at=?', (K.now_str(),))
check(N.can_bind() or 'line-row"' not in body(g.get(HOME)), '尚未啟用綁定時主頁不顯示')

shutil.rmtree(tmp, ignore_errors=True)
print()
if failures:
    print(f'{len(failures)} 項沒過：')
    for x in failures:
        print('  ✗ ' + x)
    sys.exit(1)
print('全部通過')
