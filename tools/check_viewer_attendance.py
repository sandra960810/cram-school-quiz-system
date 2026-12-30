"""檢查唯讀人員登記學員出席（2026-12-30 使用者要求「唯讀人員可以KEY出席」）。

用法：python tools/check_viewer_attendance.py

- 資料庫、工作人員帳號檔全部用暫存資料夾，不會動到真的資料
- 檢查：唯讀人員可以報到、標記缺課、臨時報到、扣舊系統堂數，扣堂和工作人員相同並記下是誰登記；
  只能取消自己登記的；停課、加入課程、改堂數、改方案等其他修改（含所有後台 POST 網址）照舊被伺服器擋下
全部通過會印出「全部通過」。
"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

tmp = tempfile.mkdtemp(prefix='viewer_att_')
src = os.path.join(ROOT, 'instance', 'quiz.db')
if os.path.exists(src):
    shutil.copy(src, os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import classes  # noqa: E402
_real_register = classes.register


def _register(app, db, deps):     # 在 app 匯入時就把資料庫換到暫存資料夾
    classes.db_path = lambda: os.path.join(tmp, 'classes.db')
    _real_register(app, db, deps)


classes.register = _register

import app as site  # noqa: E402
import admin  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

failures = []


def check(cond, what):
    print(('  ✓ ' if cond else '  ✗ ') + what)
    if not cond:
        failures.append(what)


app = site.app
app.config['TESTING'] = True
admin_file = os.path.join(tmp, 'admin.json')
admin._admin_file = lambda: admin_file
admin.log_action = lambda action, target='': None


def user(role, name):
    return dict(name=name, role=role, password_hash=generate_password_hash('x' * 10), active=True, version='v-' + name,
                must_change=False, created_at='2026-12-01', last_login='')


with open(admin_file, 'w', encoding='utf-8') as f:
    json.dump({'users': {'boss': dict(user('admin', 'boss'), owner=True), 'amy': user('staff', 'amy'), 'ro': user('viewer', 'ro'), 'ro2': user('viewer', 'ro2')}}, f)


def staff(name):
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin_user'] = name
        s['admin'] = 'v-' + name
        s['admin_at'] = time.time()
        s['admin_csrf'] = 'tok-' + name
    return c


def body(r):
    return r.get_data(as_text=True)


q, q1 = classes.q, classes.q1

boss, amy, ro, ro2 = staff('boss'), staff('amy'), staff('ro'), staff('ro2')
boss.post('/admin/classes/settings', data=dict(csrf='tok-boss', kind='open', action='staff'))

sub = q1("SELECT id FROM subjects WHERE name='Conversation'")['id']
T = classes.today()
day = T.isoformat()
with classes.Tx() as c:
    def course_(name, weekday=T.weekday(), modes=('線上', '台北站前校')):
        return c.execute('INSERT INTO courses (name, subject_id, weekday, start, end, deduct, modes, start_date, active) VALUES (?,?,?,?,?,?,?,?,1)',
                         (name, sub, weekday, '00:00', '00:01', 2, json.dumps(list(modes), ensure_ascii=False),
                          (T - timedelta(days=60)).isoformat())).lastrowid
    co, co2 = course_('測試課甲'), course_('測試課乙')
    pid = c.execute("INSERT INTO plans (name, grp, months, active) VALUES ('測試方案', '測試', 3, 1)").lastrowid
    c.execute('INSERT INTO plan_subjects (plan_id, subject_id, quota) VALUES (?,?,20)', (pid, sub))
    L = []
    for i in range(4):
        lid = c.execute("INSERT INTO learners (name, student_no, branch, status) VALUES (?,?,'台北站前校','active')", (f'出席測試{i}', f'VA{i}')).lastrowid
        classes.give_plan(c, lid, pid, T - timedelta(days=10), T + timedelta(days=60))
        if i < 3:
            classes.enroll(c, lid, co, '線上', source='staff', by='x')
        L.append(lid)
    old = c.execute("INSERT INTO legacy_learners (name, lessons_left, active) VALUES ('舊生測試', 5, 1)").lastrowid


def left(lid):
    c = classes.conn()
    try:
        return classes.pool_left(c, c.execute('SELECT id FROM cards WHERE learner_id=?', (lid,)).fetchone()['id'])
    finally:
        c.close()


def att(lid, cid=None):
    return q1('SELECT * FROM attendance WHERE learner_id=? AND course_id=? AND cancelled_at IS NULL', (lid, cid or co))


def send(who, action, cid=None, **kw):
    n = {id(boss): 'boss', id(amy): 'amy', id(ro): 'ro', id(ro2): 'ro2'}[id(who)]
    return who.post(f'/admin/classes/roll/{cid or co}', data=dict(dict(csrf='tok-' + n, day=day, action=action), **kw))


print('唯讀人員可以登記出席')
h = body(ro.get(f'/admin/classes/roll/{co}'))
check('id="go"' in h and '標記缺課' in h and 'id="wk-form"' in h and 'id="lg-go"' in h, '點名頁有報到、缺課、臨時報到、舊系統扣課')
check('value="suspend"' not in h and 'walk_enroll' not in h, '點名頁沒有停課、沒有「同時加入這門課」')
r = send(ro, 'checkin', lid=L[0])
a = att(L[0])
check(r.status_code == 302 and a and a['deducted'] == 2 and left(L[0]) == 18, '報到照課程設定扣 2 堂（20 → 18）')
check(a and a['by'] == 'ro（ro）' and q1("SELECT by FROM logs WHERE learner_id=? AND kind='扣堂' ORDER BY id DESC", (L[0],))['by'] == 'ro（ro）', '出席與異動紀錄都記下登記人')
send(ro, 'checkin', lid=L[0])
check(left(L[0]) == 18, '重複送出不會重複扣堂')
send(ro, 'absent', lid=L[1])
check(att(L[1])['mode'] == '缺課' and left(L[1]) == 18, '可以標記缺課、照扣堂')
send(ro, 'checkin', lid=L[1])
check(att(L[1])['mode'] == '線上' and left(L[1]) == 18, '自己標的缺課可以更正為報到，不再扣堂')
send(ro, 'walkin', walk_lid=L[3], walk_mode='線上')
check(att(L[3]) and left(L[3]) == 18, '臨時報到從該學員自己的方案扣堂')
send(ro, 'legacy', legacy_id=old, legacy_amount=2)
g_ = q1('SELECT * FROM legacy_charges WHERE legacy_id=?', (old,))
check(g_ and g_['by'] == 'ro（ro）' and q1('SELECT lessons_left n FROM legacy_learners WHERE id=?', (old,))['n'] == 3, '可以扣舊系統學員堂數並記下登記人')

print('只能更正自己登記的')
h = body(ro.get(f'/admin/classes/roll/{co}'))
check(h.count('取消報到</button>') == 3 and '取消扣課' in h, '自己登記的有取消按鈕')
h = body(ro2.get(f'/admin/classes/roll/{co}'))
check('取消報到</button>' not in h and '取消扣課' not in h, '別人登記的沒有取消按鈕')
check(send(ro2, 'cancel', att=att(L[0])['id']).status_code == 403 and att(L[0]) and left(L[0]) == 18, '另一位唯讀人員取消別人的報到被擋（403）')
r = ro2.post(f'/admin/classes/roll/{co}', data=dict(csrf='tok-ro2', day=day, action='legacy_cancel', cid=g_['id']))
check(r.status_code == 403 and q1('SELECT lessons_left n FROM legacy_learners WHERE id=?', (old,))['n'] == 3, '取消別人的舊系統扣課被擋')
check(send(ro, 'cancel', cid=co2, att=att(L[0])['id']).status_code == 403 and att(L[0]), '從別門課的網址取消被擋')
send(ro, 'cancel', att=att(L[0])['id'])
check(not att(L[0]) and left(L[0]) == 20, '取消自己登記的報到，堂數補回')
check(q1('SELECT cancelled_by FROM attendance WHERE learner_id=? AND cancelled_at IS NOT NULL', (L[0],))['cancelled_by'] == 'ro（ro）', '記下是誰取消的')
ro.post(f'/admin/classes/roll/{co}', data=dict(csrf='tok-ro', day=day, action='legacy_cancel', cid=g_['id']))
check(q1('SELECT lessons_left n FROM legacy_learners WHERE id=?', (old,))['n'] == 5, '取消自己的舊系統扣課，堂數補回')
send(amy, 'absent', lid=L[2])
b_ = att(L[2])
r = ro.post(f'/admin/classes/roll/{co}', data=dict(csrf='tok-ro', day=day, action='checkin', lid=L[2]), follow_redirects=True)
check(att(L[2])['mode'] == '缺課' and att(L[2])['by'] == b_['by'] and '僅可更正本人登記' in body(r), '工作人員標的缺課，唯讀人員不能改成報到')
send(ro, 'walkin', walk_lid=L[2], walk_mode='線上')
check(att(L[2])['mode'] == '缺課', '改走臨時報到也不行')
h = body(ro.get(f'/admin/classes/roll/{co}'))
check('取消缺課' not in h and re.search(r'name="lid" value="%d" disabled' % L[2], h), '畫面上該學員不能勾選')
send(amy, 'cancel', att=att(L[1])['id'])
check(not att(L[1]) and left(L[1]) == 20, '工作人員照舊可以取消唯讀人員登記的')

print('其他修改照舊擋下')
n0 = q1('SELECT COUNT(*) n FROM enrollments')['n']
check(send(ro, 'walkin', walk_lid=L[3], walk_mode='線上', cid=co2, walk_enroll='1').status_code == 403 and not att(L[3], co2)
      and q1('SELECT COUNT(*) n FROM enrollments')['n'] == n0, '臨時報到夾帶「加入這門課」被擋')
for act in ('suspend', 'unsuspend', '', 'other'):
    check(send(ro, act, cid=co2, reason='x').status_code == 403, f'點名頁動作「{act or "空白"}」403')
check(not q1('SELECT 1 FROM suspensions WHERE course_id=?', (co2,)), '沒有登記到停課')
check(ro.post(f'/admin/classes/roll/{co}', data=dict(csrf='bad', day=day, action='checkin', lid=L[0])).status_code == 400 and not att(L[0]), '沒有正確 csrf 不能登記')
send(amy, 'checkin', lid=L[0])
card = q1('SELECT id FROM cards WHERE learner_id=?', (L[0],))['id']
for act, kw in (('cancel', dict(att=att(L[0])['id'])), ('pool', dict(card=card, left='99', reason='x')), ('add_plan', dict(plan_id=pid)), ('enroll', dict(course=co2, mode='線上'))):
    check(ro.post(f'/admin/classes/learner/{L[0]}', data=dict(csrf='tok-ro', action=act, **kw)).status_code == 403, f'學員頁「{act}」403')
check(left(L[0]) == 18 and att(L[0]), '學員堂數與出席沒有變')

# 所有後台會改資料的網址都送一次，並夾帶點名用的 action：除了點名頁、改密碼、登出、員工自己的打卡區，一律擋下
bad, n = [], 0
for rule in app.url_map.iter_rules():
    if 'POST' not in rule.methods or not rule.rule.startswith('/admin') or rule.endpoint.startswith('hr.'):
        continue
    if rule.endpoint in ('cls.roll_call', 'admin.change_password', 'admin.logout', 'admin.login', 'admin.register_staff', 'admin.setup'):
        continue
    url = re.sub(r'<int:[^>]+>', '1', rule.rule)
    url = re.sub(r'<[^>]+>', 'x', url)
    n += 1
    s_ = staff('ro').post(url, data=dict(csrf='tok-ro', action='checkin', day=day, lid=L[0])).status_code
    paused = not admin.EDITOR_ENABLED and rule.endpoint.startswith(('admin.vocab_', 'admin.bank_')) and s_ == 302   # 單字、題庫編輯暫停中，一律導回
    if s_ != 403 and not paused:
        bad.append((url, rule.endpoint, s_))
check(n > 30 and not bad, f'其餘 {n} 個後台送出網址全部擋下' + (f'：例外 {bad}' if bad else ''))

shutil.rmtree(tmp, ignore_errors=True)
print()
print('全部通過' if not failures else f'失敗 {len(failures)} 項：' + '；'.join(failures))
sys.exit(1 if failures else 0)
