"""檢查排課選課扣課系統（classes.py，2026-12 使用者要求取代舊的 BrainBox）。

用法：python tools/check_classes.py

- 資料庫（quiz.db 複本、classes.db、工作人員帳號檔）全部用暫存資料夾，不會動到真的資料
- 檢查：從舊系統搬來的科目、方案（每科堂數）、課表有匯入；後台每一頁打得開（電腦、唯讀人員）；
  建學員 → 加方案 → 選課 → 點名報到扣堂（1 堂、2 堂、不限的只累計）→ 堂數不足擋下 → 取消報到補回；
  學生用電子郵件自動連結、看我的課程、自己選課與退選（櫃台排的不能退）；
  缺課改看雲端補課（自動扣堂、不用工作人員）、還沒上的課不能先改、以前預先改好的可取消（補回堂數）、停課的那天不能改；
  停課延期試算／套用／撤銷；請假申請與核准延長期限；CSV 匯入（先檢查再匯入、重複匯入不重複建立）；
  唯讀人員只能登記出席；沒有 csrf 的送出被擋；示範帳號 /dashboard/1、/classes/1 照常並有示範資料，但不會出現在點名單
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

tmp = tempfile.mkdtemp(prefix='classes_check_')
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
    json.dump({'users': {'boss': dict(user('admin', 'boss'), owner=True), 'amy': user('staff', 'amy'), 'ro': user('viewer', 'ro')}}, f)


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
T = classes.today()
classes.STOP_RATE_FROM = '9999-12'      # 先照「當月滿 3 次」檢查；前兩個月出席率另有一段

print('從舊系統搬來的資料')
check(q1('SELECT COUNT(*) n FROM subjects')['n'] >= 26, '科目已匯入')
check(q1('SELECT COUNT(*) n FROM plans')['n'] >= 100, '方案已匯入（含每科堂數）')
p = q1("SELECT * FROM plans WHERE name='TE全方位96堂(6M)*'")
check(p and p['months'] == 6 and q1('SELECT COUNT(*) n FROM plan_subjects WHERE plan_id=? AND quota=12', (p['id'],))['n'] == 8,
      'TE全方位96堂(6M)*：6 個月、8 科各 12 堂')
check(q1("SELECT COUNT(*) n FROM courses")['n'] >= 150, '課表已匯入（線上＋實體合併）')
co_mixed = q1("SELECT * FROM courses WHERE modes LIKE '%線上%' AND modes LIKE '%校%' LIMIT 1")
check(bool(co_mixed), '同一門課可同時開線上與校區')
check(not q1("SELECT 1 FROM courses WHERE name LIKE '%已結束%'"), '舊系統標示已結束的課沒有搬過來')

boss, amy, ro = staff('boss'), staff('amy'), staff('ro')

print('開放開關（尚未開放時只有擁有者看得到）')
check(not classes.is_open(), '預設尚未開放')
r = amy.get('/admin/classes')
check(r.status_code == 302 and '/admin' in r.headers.get('Location', ''), '尚未開放：其他工作人員進排課選課導回後台首頁')
check('href="/admin/classes"' not in body(amy.get('/admin/')), '尚未開放：其他工作人員的後台首頁沒有排課選課')
check(boss.get('/admin/classes').status_code == 200, '尚未開放：擁有者照常可以使用')
check('尚未開放' in body(boss.get('/admin/')), '尚未開放：擁有者的後台首頁標示尚未開放')
r = app.test_client().get('/dashboard/1')
check(r.status_code == 200 and 'class="app-tabs"' not in body(r), '尚未開放：主管分享連結 /dashboard/1 照常、沒有分頁列')
check(app.test_client().get('/classes/1').status_code == 404, '尚未開放：學生端 /classes/1 打不開')
amy.post('/admin/classes/settings', data=dict(csrf='tok-amy', kind='open', action='staff'))
check(not classes.staff_open(), '其他工作人員不能開放後台')
boss.post('/admin/classes/settings', data=dict(csrf='tok-boss', kind='open', action='staff'))
check(classes.staff_open() and not classes.is_open(), '擁有者開放後台給工作人員')
check(amy.get('/admin/classes').status_code == 200 and 'href="/admin/classes"' in body(amy.get('/admin/')), '僅後台開放：工作人員看得到排課選課')
_r = app.test_client().get('/dashboard/1')
check('class="app-tabs"' not in body(_r) and app.test_client().get('/classes/1').status_code == 404, '僅後台開放：學生端仍關閉、主管分享連結不變')
check('僅後台開放' in body(boss.get('/admin/classes/settings')), '設定頁標示僅後台開放')
boss.post('/admin/classes/settings', data=dict(csrf='tok-boss', kind='open', action='staff_off'))
check(not classes.staff_open() and amy.get('/admin/classes').status_code == 302, '後台改回僅擁有者')
amy.post('/admin/classes/settings', data=dict(csrf='tok-amy', kind='open', action='on'))
check(not classes.is_open(), '其他工作人員不能開放')
r = boss.post('/admin/classes/settings', data=dict(csrf='tok-boss', kind='open', action='on'))
check(r.status_code == 302 and classes.is_open(), '擁有者按「開放」後開放')
check(amy.get('/admin/classes').status_code == 200 and 'app-tabs' in body(app.test_client().get('/dashboard/1')), '開放後工作人員與學生都看得到')

print('後台各頁')
pages = ['/admin/', '/admin/classes', '/admin/classes/timetable', '/admin/classes/learners', '/admin/classes/plans',
         '/admin/classes/plan/new', '/admin/classes/plan/%d' % p['id'], '/admin/classes/course/new',
         '/admin/classes/course/%d' % co_mixed['id'], '/admin/classes/course/%d/edit' % co_mixed['id'],
         '/admin/classes/roll/%d' % co_mixed['id'], '/admin/classes/learner/new', '/admin/classes/learners/import',
         '/admin/classes/learners/import/template.csv', '/admin/classes/settings', '/admin/classes/breaks', '/admin/classes/leaves',
         '/admin/classes?day=' + (T + timedelta(days=1)).isoformat(), '/admin/classes/timetable?state=all&branch=線上']
for u in pages:
    r = amy.get(u, follow_redirects=True)
    check(r.status_code == 200, '工作人員開 ' + u)
r = ro.get('/admin/classes/timetable', follow_redirects=True)
check(r.status_code == 200 and '新增課程' not in body(r), '唯讀人員看得到課表、沒有新增按鈕')
check('排課選課' in body(amy.get('/admin/')), '後台首頁有「排課選課」區塊')
check(app.test_client().get('/admin/classes').status_code in (302, 401, 403), '沒登入不能進排課選課後台')

print('方案建立：分類卡片 → 清單')
t = body(amy.get('/admin/classes/plans'))
grps = [r['grp'] for r in q('SELECT DISTINCT grp FROM plans')]
check(t.count('class="pl-card"') == len(grps) and 'class="pl-r' not in t, '首頁每個分類一張卡片，不列方案')
t = body(amy.get('/admin/classes/plans', query_string=dict(grp='韓文')))
n_ko = q1("SELECT COUNT(*) n FROM plans WHERE grp='韓文' AND active=1")['n']
check(n_ko and t.count('class="pl-r') == n_ko and 'class="pl-card"' not in t, '點韓文卡片只列韓文的方案')
t = body(amy.get('/admin/classes/plans', query_string=dict(q='96堂')))
check('TE全方位96堂(6M)*' in t, '首頁搜尋跨分類找得到方案')
check('value="韓文"' in body(amy.get('/admin/classes/plan/new', query_string=dict(grp='韓文'))), '從清單按新增：分類已帶好')

print('建學員、加方案、選課')
r = amy.post('/admin/classes/learner/new', data=dict(csrf='tok-amy', name='測試學員甲', student_no='T001', email='cls-test@example.com',
                                                     phone='0911000111', branch='台北站前校', status='active'))
check(r.status_code == 302, '新增學員')
L = q1("SELECT * FROM learners WHERE email='cls-test@example.com'")
lid = L['id']
# 自己建一個測試方案：Conversation 3 堂、Reading 不限、Grammar 4 堂
sid = {s['name']: s['id'] for s in classes.subjects()}
r = amy.post('/admin/classes/plan/new', data={'csrf': 'tok-amy', 'name': '測試方案', 'grp': '測試', 'unit': 'm', 'length': '3', 'active': '1',
                                              'can_leave': '1', f"s_{sid['Conversation']}": '1', f"q_{sid['Conversation']}": '3',
                                              f"s_{sid['Reading']}": '1', f"q_{sid['Reading']}": '',
                                              f"s_{sid['Grammar']}": '1', f"q_{sid['Grammar']}": '4'})
tp = q1("SELECT * FROM plans WHERE name='測試方案'")
check(r.status_code == 302 and tp, '新增方案')
check('測試方案' in body(amy.get(r.headers['Location'])), '儲存後回到該分類的清單')
start = T - timedelta(days=20)
amy.post(f'/admin/classes/learner/{lid}', data=dict(csrf='tok-amy', action='add_plan', plan_id=tp['id'], start=start.isoformat()))
card = q1('SELECT * FROM cards WHERE learner_id=?', (lid,))
check(card and card['end_date'] == (classes.add_months(start, 3) - timedelta(days=1)).isoformat(), '加方案：結束日依方案 3 個月')


def mk_course(name, subject, weekday, deduct, sd=None, modes=('線上', '台北站前校')):
    with classes.Tx() as c:
        return c.execute('INSERT INTO courses (name, subject_id, weekday, start, end, deduct, modes, start_date, active, replay_url) '
                         'VALUES (?,?,?,?,?,?,?,?,1,?)', (name, sid[subject], weekday, '00:00', '00:01', deduct,
                                                          json.dumps(list(modes), ensure_ascii=False),
                                                          (sd or T - timedelta(days=60)).isoformat(), 'https://example.com/rec')).lastrowid


wd = T.weekday()
c_conv = mk_course('測試會話', 'Conversation', wd, 1)
c_kor = mk_course('測試文法', 'Grammar', wd, 2)
c_read = mk_course('測試閱讀', 'Reading', wd, 1)
c_jp = mk_course('測試日文', 'N5日文初級班初級一', wd, 2)
for cid in (c_conv, c_kor, c_read, c_jp):
    amy.post(f'/admin/classes/learner/{lid}', data=dict(csrf='tok-amy', action='enroll', course=cid, mode='線上'))
check(q1('SELECT COUNT(*) n FROM enrollments WHERE learner_id=? AND removed_at IS NULL', (lid,))['n'] == 4, '櫃台幫學員選 4 門課')
r = amy.get(f'/admin/classes/learner/{lid}')
check(r.status_code == 200 and '方案不含此科' in body(r), '學員頁標出方案不含的科目')


def left(subject):
    """這一科報到會扣的總堂數池還剩幾堂（不限堂數的科目回 None）。"""
    r = q1('SELECT quota FROM card_subjects WHERE card_id=? AND subject_id=?', (card['id'], sid[subject]))
    if r['quota'] is None:
        return None
    c = classes.conn()
    try:
        return classes.pool_left(c, card['id'])
    finally:
        c.close()


def used(subject):
    return q1('SELECT used FROM card_subjects WHERE card_id=? AND subject_id=?', (card['id'], sid[subject]))['used']


print('點名報到扣堂')
day = T.isoformat()
for cid in (c_conv, c_kor, c_read):
    amy.post(f'/admin/classes/roll/{cid}', data=dict(csrf='tok-amy', action='checkin', lid=lid, day=day))
check(left('Conversation') == 7 - 3, '總堂數池 = Conversation 3 ＋ 韓文 4 = 7 堂，兩科報到共扣 3 堂（7 → 4）')
check(used('Conversation') == 1 and used('Grammar') == 2, '各科記下已上幾堂（Conversation 1、3 小時文法課 2）')
check(left('Conversation') == left('Grammar'), '兩科看到的是同一個總堂數池')
check(left('Reading') is None and q1('SELECT deducted FROM attendance WHERE course_id=?', (c_read,))['deducted'] == 1 and used('Reading') == 1,
      'Reading 不限堂數：有出席紀錄、照樣扣堂累計，總堂數池不動')
r = amy.post(f'/admin/classes/roll/{c_jp}', data=dict(csrf='tok-amy', action='checkin', lid=lid, day=day), follow_redirects=True)
check(not q1('SELECT 1 FROM attendance WHERE course_id=?', (c_jp,)) and '沒有含這一科的有效方案' in body(r), '方案沒有的科目報到被擋下並說明原因')
r = amy.post(f'/admin/classes/roll/{c_conv}', data=dict(csrf='tok-amy', action='checkin', lid=lid, day=day))
check(q1('SELECT COUNT(*) n FROM attendance WHERE course_id=? AND cancelled_at IS NULL', (c_conv,))['n'] == 1, '同一堂不會重複報到')
att = q1('SELECT id FROM attendance WHERE course_id=? AND cancelled_at IS NULL', (c_kor,))
amy.post(f'/admin/classes/roll/{c_kor}', data=dict(csrf='tok-amy', action='cancel', att=att['id'], day=day))
check(left('Grammar') == 6, '取消報到補回 2 堂（總堂數 4 → 6）')
print('總堂數池：科目之間互補')
with classes.Tx() as c:
    c.execute('UPDATE card_subjects SET used=5 WHERE card_id=? AND subject_id=?', (card['id'], sid['Conversation']))
    ok_id, _info = classes.usable_card(c, lid, sid['Conversation'], T, 1)
    check(ok_id == card['id'] and classes.pool_left(c, card['id']) == 2,
          'Conversation 已上 5 堂（超過方案原本給的 3 堂）仍可用同方案 Grammar 的堂數繼續上（同語言共用）')
    c.execute('UPDATE card_subjects SET used=7 WHERE card_id=? AND subject_id=?', (card['id'], sid['Conversation']))
    bad, why = classes.usable_card(c, lid, sid['Grammar'], T, 2)
    check(bad is None and why == '堂數不足', '總堂數用完時，任一科都不能再扣')
    c.execute('UPDATE card_subjects SET used=1 WHERE card_id=? AND subject_id=?', (card['id'], sid['Conversation']))
print('合併方案拆成兩張方案（2026-12-17）')
with classes.Tx() as c:
    pj = c.execute("SELECT id FROM plans WHERE name='TE全方位192堂+JPN5-N3'").fetchone()
    lidj = c.execute("INSERT INTO learners (name, phone, created_at) VALUES ('雙修測試', '0900000006', ?)", (classes.now_str(),)).lastrowid
    cardj = classes.give_plan(c, lidj, pj['id'], T - timedelta(days=1), T + timedelta(days=300), gift=3)
_cs = {x['plan_name']: x for x in classes.cards_of(lidj)}
check(set(_cs) == {'TE全方位192堂', 'JPN5-N3'}, '加合併方案時自動拆成兩張方案（英文、日文各一張，名稱照「+」拆開）')
check(_cs['TE全方位192堂']['total_quota'] == 195 and _cs['JPN5-N3']['total_quota'] == 174 and _cs['TE全方位192堂']['gift'] == 3,
      '英文 192 堂（含贈課 3）、日文 174 堂各在自己的方案')
_ej, _jj = _cs['TE全方位192堂']['id'], _cs['JPN5-N3']['id']
with classes.Tx() as c:
    c.execute('UPDATE card_subjects SET used=195 WHERE card_id=? AND subject_id=?', (_ej, sid['Conversation']))
    bad, why = classes.usable_card(c, lidj, sid['Grammar'], T, 1)
    check(bad is None and why == '堂數不足', '英文用完時不能借日文方案的堂數')
    got, _u = classes.usable_card(c, lidj, sid['N5日文初級班初級一'], T, 1)
    check(got == _jj, '日文照樣從日文方案扣')
_b = body(amy.get(f'/admin/classes/learner/{lidj}/card/{_jj}'))
check('JPN5-N3' in _b and '合併方案' not in _b, '拆開後每張方案可單獨編輯')
# 已經存在的合併方案（拆分功能上線前加的）：編輯頁按「拆成 2 張方案」
with classes.Tx() as c:
    old = c.execute('INSERT INTO cards (learner_id, plan_id, plan_name, start_date, end_date, active, created_at) VALUES (?,?,?,?,?,1,?)',
                    (lidj, pj['id'], 'TE全方位192堂+JPN5-N3', (T - timedelta(days=30)).isoformat(), (T + timedelta(days=300)).isoformat(), classes.now_str())).lastrowid
    for r in c.execute('SELECT * FROM plan_subjects WHERE plan_id=?', (pj['id'],)).fetchall():
        c.execute('INSERT INTO card_subjects (card_id, subject_id, quota, used) VALUES (?,?,?,0)', (old, r['subject_id'], r['quota']))
    c.execute('UPDATE card_subjects SET used=4 WHERE card_id=? AND subject_id=?', (old, sid['N5日文初級班初級一']))
    _att = c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, card_id, subject_id, deducted, at) VALUES (?,?,?,?,?,?,1,?)",
                     (lidj, 1, (T - timedelta(days=3)).isoformat(), '線上', old, sid['N5日文初級班初級一'], classes.now_str())).lastrowid
    classes.set_group_total(c, c.execute('SELECT * FROM cards WHERE id=?', (old,)).fetchone(), '日文', 50)
check('合併方案・可拆分' in body(amy.get(f'/admin/classes/learner/{lidj}')) and '拆成 2 張方案' in body(amy.get(f'/admin/classes/learner/{lidj}/card/{old}')),
      '舊的合併方案在學員頁標示、編輯頁有「拆成 2 張方案」')
amy.post(f'/admin/classes/learner/{lidj}/card/{old}', data=dict(csrf='tok-amy', action='split'))
_new = q1('SELECT * FROM cards WHERE learner_id=? AND plan_name=? AND id<>?', (lidj, 'JPN5-N3', _jj))
_o = next(x for x in classes.cards_of(lidj) if x['id'] == old)
_n = next(x for x in classes.cards_of(lidj) if x['id'] == _new['id'])
check(_o['plan_name'] == 'TE全方位192堂' and len(_o['groups']) == 1 and _o['total_quota'] == 192, '拆分後原方案只剩英文')
check(_n['total_quota'] == 50 and _n['total_used'] == 4 and _n['start_date'] == _o['start_date'] and _n['end_date'] == _o['end_date'],
      '日文方案帶走調整過的剩餘堂數、已上堂數與期間')
check(q1('SELECT card_id FROM attendance WHERE id=?', (_att,))['card_id'] == _new['id'], '日文的上課紀錄跟著搬到日文方案（取消報到會退回正確的方案）')
check(q1("SELECT 1 FROM logs WHERE learner_id=? AND text LIKE '%拆成%'", (lidj,)), '拆分記在學員紀錄')
with classes.Tx() as c:
    check(classes.split_card(c, old) == [], '單一語言的方案不會再拆')
    for cid in [r['id'] for r in c.execute('SELECT id FROM cards WHERE learner_id=?', (lidj,))]:
        c.execute('DELETE FROM card_subjects WHERE card_id=?', (cid,))
        c.execute('DELETE FROM card_group_pools WHERE card_id=?', (cid,))
    for tb in ('cards', 'attendance', 'logs'):
        c.execute(f'DELETE FROM {tb} WHERE learner_id=?', (lidj,))
    c.execute('DELETE FROM learners WHERE id=?', (lidj,))
print('不同方案不共用堂數（2026-12-16 使用者更正）')
with classes.Tx() as c:
    p2 = c.execute("SELECT p.id FROM plans p WHERE p.active=1 AND NOT EXISTS (SELECT 1 FROM plan_subjects ps WHERE ps.plan_id=p.id AND ps.subject_id IN (?,?)) "
                   "AND EXISTS (SELECT 1 FROM plan_subjects ps WHERE ps.plan_id=p.id AND ps.quota > 0) LIMIT 1",
                   (sid['Conversation'], sid['Grammar'])).fetchone()['id']
    card2 = classes.give_plan(c, lid, p2, T - timedelta(days=1), T + timedelta(days=400))
    left2 = classes.pool_left(c, card2)
    c.execute('UPDATE card_subjects SET used=7 WHERE card_id=? AND subject_id=?', (card['id'], sid['Conversation']))
    got, why = classes.usable_card(c, lid, sid['Conversation'], T, 1)
    check(got is None and why == '堂數不足' and classes.pool_left(c, card2) == left2,
          '原方案堂數用完時擋下，不會改扣學員另一個方案的堂數')
    other = c.execute("SELECT id FROM subjects WHERE name IN ('IELTS','TOEFL') AND id NOT IN (SELECT subject_id FROM card_subjects cs JOIN cards ON cards.id=cs.card_id WHERE cards.learner_id=?) LIMIT 1", (lid,)).fetchone()['id']
    bad, why = classes.usable_card(c, lid, other, T, 1)
    check(bad is None and '沒有含這一科' in why, '沒有買的科目不能扣')
    c.execute('UPDATE card_subjects SET used=1 WHERE card_id=? AND subject_id=?', (card['id'], sid['Conversation']))
print('日韓文：買高級數可以上低級數的課（2026-12-16）')
_sm = classes.subject_map()
_lv = {n: classes.subject_level(_sm[i]) for n, i in sid.items() if i in _sm}
check(_lv.get('N5日文初級班初級一') < _lv.get('N4日文進階班進階二') < _lv.get('N3讀解聽解導入') < _lv.get('N1自律學習與應用')
      and _lv.get('韓語發音') < _lv.get('韓文初級班(1級)') < _lv.get('韓文中級班(3級)') and _lv.get('Conversation') is None, '日韓文科目依級數排序，英文不算')
check(sid['N5日文初級班初級一'] in classes.lower_level_ids({sid['N3讀解聽解導入']}) and sid['N1自律學習與應用'] not in classes.lower_level_ids({sid['N3讀解聽解導入']})
      and not (classes.lower_level_ids({sid['N3讀解聽解導入']}) & {sid['韓文初級班(1級)']}), '買 N3 可上 N5、N4，不能上 N1，也不跨到韓文')
with classes.Tx() as c:
    p3 = c.execute("SELECT p.id FROM plans p JOIN plan_subjects ps ON ps.plan_id=p.id WHERE p.active=1 AND ps.subject_id=? AND ps.quota > 0 "
                   "AND (SELECT COUNT(*) FROM plan_subjects x WHERE x.plan_id=p.id)=1 LIMIT 1", (sid['N3讀解聽解導入'],)).fetchone()['id']
    lid3 = c.execute("INSERT INTO learners (name, phone, created_at) VALUES ('級數測試', '0900000003', ?)", (classes.now_str(),)).lastrowid
    card3 = classes.give_plan(c, lid3, p3, T - timedelta(days=1), T + timedelta(days=100))
    left3 = classes.pool_left(c, card3)
    got, unl = classes.usable_card(c, lid3, sid['N5日文初級班初級一'], T, 1)
    check(got == card3 and not unl, '只買 N3 的方案可以上 N5 的課，從 N3 方案扣堂')
    classes.charge(c, got, sid['N5日文初級班初級一'], 1)
    check(classes.pool_left(c, card3) == left3 - 1, '上低級數的課扣該方案的堂數')
    bad, why = classes.usable_card(c, lid3, sid['N1自律學習與應用'], T, 1)
    check(bad is None and '沒有含這一科' in why, '不能上比方案更高級數的課')
check(sid['N4日文進階班進階一'] in classes.subject_ids_of_learner(lid3) and sid['N2學習策略使用'] not in classes.subject_ids_of_learner(lid3),
      '選課時列出低級數的課、不列高級數的課')
with classes.Tx() as c:
    for tb in ('card_subjects WHERE card_id=?', 'cards WHERE id=?'):
        c.execute('DELETE FROM ' + tb, (card3,))
    c.execute('DELETE FROM learners WHERE id=?', (lid3,))
print('補課期間：方案結束後再給方案期間的一半（2026-12-16）')
check(classes.makeup_until('2026-01-01', '2026-12-31') == date(2026, 12, 31) + timedelta(days=182) and classes.makeup_until('2026-01-01', None) is None,
      '一年方案的補課期間約半年，沒有結束日不算')
with classes.Tx() as c:
    p3 = c.execute("SELECT p.id FROM plans p JOIN plan_subjects ps ON ps.plan_id=p.id WHERE p.active=1 AND ps.subject_id=? AND ps.quota > 0 "
                   "AND (SELECT COUNT(*) FROM plan_subjects x WHERE x.plan_id=p.id)=1 LIMIT 1", (sid['N3讀解聽解導入'],)).fetchone()['id']
    lidm = c.execute("INSERT INTO learners (name, phone, created_at) VALUES ('補課期間測試', '0900000004', ?)", (classes.now_str(),)).lastrowid
    cardm = classes.give_plan(c, lidm, p3, T - timedelta(days=100), T - timedelta(days=10))   # 日文一個級數，補課期間 3 個月
    got, _u = classes.usable_card(c, lidm, sid['N3讀解聽解導入'], T, 1)
    check(got == cardm, '方案結束後的補課期間內照樣可以報到扣堂')
    got, why = classes.usable_card(c, lidm, sid['N3讀解聽解導入'], T + timedelta(days=90), 1)
    check(got is None, '補課期間結束後不能再扣堂')
_cm = next(x for x in classes.cards_of(lidm) if x['id'] == cardm)
check(_cm['state'] == 'makeup' and _cm['makeup_until'] == classes.add_months(T - timedelta(days=10), 3).isoformat(), '方案卡狀態自動變成補課期間並算出最後一天')
check(sid['N3讀解聽解導入'] in classes.subject_ids_of_learner(lidm), '補課期間仍可選該方案的課')
_b = body(amy.get(f'/admin/classes/learner/{lidm}'))
check('補課期間・至' in _b, '後台學員頁標出補課期間')
with classes.Tx() as c:
    for tb in ('card_subjects WHERE card_id=?', 'cards WHERE id=?'):
        c.execute('DELETE FROM ' + tb, (cardm,))
    c.execute('DELETE FROM learners WHERE id=?', (lidm,))
print('日韓文方案補課期間看級數：兩級以下 3 個月、三級以上 6 個月（2026-12-24）')
_ms, _me0 = date(2026, 1, 1), date(2026, 11, 30)
_half = _me0 + timedelta(days=int((_me0 - _ms).days * 0.5))
_want = {'N5初級': 3, 'N5-N4': 3, 'N3-N2': 3, 'N5-N3': 6, 'N5-N1*': 6, 'N5日文初級班初級一': 3, '韓文初級班(1級)': 3, 'KOR1+2級': 3,
         'KOR1-3級': 6, 'KOR3+4級': 3, 'KOR1+6級*': 6, '韓語發音': None, '贈課-JP': None, 'TE全方位12M不限': 0, '贈課-TE全方位': None}
with classes.Tx() as c:
    lidj = c.execute("INSERT INTO learners (name, phone, created_at) VALUES ('級數補課測試', '0900000005', ?)", (classes.now_str(),)).lastrowid
    for _n, _mo in _want.items():
        _p = c.execute('SELECT id FROM plans WHERE name=?', (_n,)).fetchone()
        _cid = classes.give_plan(c, lidj, _p['id'], _ms, _me0)
        _u = c.execute('SELECT ' + classes.CARD_UNTIL + ' AS u FROM cards WHERE id=?', (_cid,)).fetchone()['u']
        check(_u == (classes.add_months(_me0, _mo) if _mo is not None else _half).isoformat(), f'{_n}：補課期間' + (f' {_mo} 個月' if _mo is not None else '照方案期間的一半'))
    _p = c.execute("SELECT id FROM plans WHERE name='TE全方位192堂+JPN5-N3'").fetchone()
    classes.give_plan(c, lidj, _p['id'], _ms, _me0)
_got = {x['plan_name']: x['makeup_until'] for x in classes.cards_of(lidj)}
check(_got['JPN5-N3'] == '2027-05-30' and _got['TE全方位192堂'] == '2027-11-30', '合併方案拆開後，日文 6 個月、英文 192 堂一年')
check(_got['N5-N4'] == '2027-02-28', '月底結束的方案，三個月後落在當月最後一天')
print('舊系統搬來的方案先不顯示補課期間（2026-12-26）')
with classes.Tx() as c:
    _pid = c.execute("SELECT id FROM plans WHERE name='TE全方位192堂+JPN5-N3'").fetchone()['id']
    lido = c.execute("INSERT INTO learners (name, phone, created_at) VALUES ('舊系統補課測試', '0900000006', ?)", (classes.now_str(),)).lastrowid
    _cid = c.execute('INSERT INTO cards (learner_id, plan_id, plan_name, start_date, end_date, active, created_at, created_by) VALUES (?,?,?,?,?,1,?,?)',
                     (lido, _pid, 'TE全方位192堂+JPN5-N3', '2026-01-01', (T - timedelta(days=3)).isoformat(), classes.now_str(), classes.MOVED_BY)).lastrowid
    c.execute('INSERT INTO card_subjects (card_id, subject_id, quota, used) SELECT ?, subject_id, quota, 0 FROM plan_subjects WHERE plan_id=?', (_cid, _pid))
    c.execute('ALTER TABLE cards DROP COLUMN makeup_off')
    _others = c.execute("SELECT COUNT(*) n FROM cards WHERE COALESCE(created_by,'')<>?", (classes.MOVED_BY,)).fetchone()['n']
classes.init_db()      # 更新程式後第一次啟動：只標記搬來的方案
check(q1('SELECT COUNT(*) n FROM cards WHERE makeup_off=1')['n'] == 1 and q1('SELECT COUNT(*) n FROM cards WHERE makeup_off=0')['n'] == _others, '只有舊系統搬來的方案標成不算補課期間')
with classes.Tx() as c:
    classes.split_card(c, _cid)
_co = classes.cards_of(lido)
check(len(_co) == 2 and all(x['hide_makeup'] and x['state'] == 'makeup' for x in _co), '搬來的方案（含拆開的）標成不顯示補課期間')
with classes.Tx() as c:
    check(classes.usable_card(c, lido, _co[0]['subjects'][0]['subject_id'], T, 1) is not None, '結束日已過的搬來方案仍可報到扣堂')
_h = amy.get(f'/admin/classes/learner/{lido}').get_data(as_text=True)
check('補課期間至' not in _h and '補課期間・至' not in _h and '結束日已過・仍可報到' in _h and '～ ' + _co[0]['end_date'] in _h, '學員頁只顯示課程起訖日')
check('請設定補課日期' in amy.get(f'/admin/classes/learner/{lido}/card/{_cid}').get_data(as_text=True), '編輯方案頁提醒設定補課日期')
_td = [x for x in classes.makeup_todo() if x['learner_id'] == lido]
_pg = body(amy.get('/admin/classes/makeup-dates'))
check(len(_td) == 2 and '舊系統補課測試' in _pg and _td[0]['auto'] in _pg and '尚未設定補課日期' in _h, '列出待設定補課日期的方案並帶入建議日期')
check('補課日期待設定' in body(amy.get('/admin/')), '後台首頁待辦提醒設定補課日期')
_o2 = next(x['id'] for x in _td if x['id'] != _cid)
amy.post('/admin/classes/makeup-dates', data={'csrf': 'tok-amy', 'one': _cid, f'd_{_cid}': '2020-01-01'})
check(q1('SELECT makeup_end FROM cards WHERE id=?', (_cid,))['makeup_end'] is None, '補課日期早於結束日不儲存')
amy.post('/admin/classes/makeup-dates', data={'csrf': 'tok-amy', 'act': 'none', 'id': _o2})
check(next(x for x in classes.cards_of(lido) if x['id'] == _o2)['state'] == 'expired', '不另給補課期間：結束日就是最後一天')
amy.post('/admin/classes/makeup-dates', data={'csrf': 'tok-amy', 'one': _cid, f'd_{_cid}': (T + timedelta(days=9)).isoformat(), 'id': _o2, f'd_{_o2}': '2030-01-01'})
check(not [x for x in classes.makeup_todo() if x['learner_id'] == lido] and q1('SELECT makeup_end FROM cards WHERE id=?', (_o2,))['makeup_end'] < T.isoformat(),
      '設定後不再提醒，已設定過的不會被蓋掉')
_x = next(x for x in classes.cards_of(lido) if x['id'] == _cid)
check(_x['state'] == 'makeup' and not _x['hide_makeup'] and _x['makeup_until'] == (T + timedelta(days=9)).isoformat(), '工作人員單獨填的補課期限照樣有效並顯示')
print('英文堂數制：補課期間和上課期間一樣長，從開課日起算（2026-12-24）')
with classes.Tx() as c:
    for _n, _s, _want in (('TE全方位96堂', '2026-01-01', '2026-12-31'), ('TE全方位48堂(3M)*', '2026-03-15', '2026-09-14'),
                          ('TE全方位192堂', '2026-08-31', '2028-08-30'), ('英日(堂數制)', '2026-01-01', '2026-12-31'),
                          ('TE全方位288堂', '2026-01-01', '2028-12-31'), ('TE全方位288堂(18M)*', '2026-01-01', '2028-06-30'),
                          ('TE全方位192堂+IELTS一期', '2026-01-01', '2027-12-31')):
        _cid = classes.give_plan(c, lidj, c.execute('SELECT id FROM plans WHERE name=?', (_n,)).fetchone()['id'], date.fromisoformat(_s))
        _u = c.execute('SELECT ' + classes.CARD_UNTIL + ' AS u FROM cards WHERE id=?', (_cid,)).fetchone()['u']
        check(_u == _want, f'{_n}：{_s} 開課，可補課到 {_want}（{_u}）')
with classes.Tx() as c:
    _cid = classes.give_plan(c, lidj, c.execute("SELECT id FROM plans WHERE name='TE全方位288堂'").fetchone()['id'], date(2026, 1, 1))
    c.execute('UPDATE card_subjects SET quota=5 WHERE card_id=?', (_cid,))
    check(c.execute('SELECT ' + classes.CARD_UNTIL + ' AS u FROM cards WHERE id=?', (_cid,)).fetchone()['u'] == '2028-12-31',
          '匯入時只記剩餘堂數的 288 堂方案，仍照原方案堂數給一年')
check(classes.same_again(date(2026, 9, 1), date(2027, 3, 1)) == date(2027, 9, 1), '結束日填成同一日（9/1～3/1）也照 6 個月算')
check(classes.same_again(date(2026, 1, 1), date(2026, 1, 10)) == date(2026, 1, 20), '不是整月的方案照天數算')
with classes.Tx() as c:
    c.execute('DELETE FROM card_subjects WHERE card_id IN (SELECT id FROM cards WHERE learner_id=?)', (lidj,))
    c.execute('DELETE FROM cards WHERE learner_id=?', (lidj,))
    c.execute('DELETE FROM learners WHERE id=?', (lidj,))
print('缺課：照扣堂、可補堂數、雲端補課另外扣（2026-12-30）')
print('英文多益方案互選英文科目、不限堂數照樣扣堂（2026-12-24）')
_gen = {sid[n] for n in ('Conversation', 'Listening', 'Vocabulary', 'Reading', 'Writing', 'Grammar', 'Idioms', 'TE', 'Biz')}
_ex = {sid['IELTS'], sid['TOEFL']}
check(_gen <= classes.english_ids('TE全方位25堂', {sid['Reading']}) | {sid['Reading']} and not _ex & classes.english_ids('TE全方位25堂', {sid['Reading']}),
      '英文多益方案可以選全部英文科目，雅思、托福除外')
check(not classes.english_ids('IELTS 2M密集班', {sid['Reading'], sid['IELTS']}) and not classes.english_ids('TF3M保證班', {sid['Reading'], sid['TOEFL']})
      and sid['Biz'] in classes.english_ids('TE全方位192堂+IELTS一期', {sid['Reading'], sid['IELTS']})
      and not classes.english_ids('N3', {sid['N3讀解聽解導入']}), '雅思、托福、日文方案不套用；TE＋IELTS 的方案套用')
c_biz = mk_course('測試商英', 'Biz', T.weekday(), 1)
c_iel = mk_course('測試雅思', 'IELTS', T.weekday(), 1)


def _give(name, plan):
    with classes.Tx() as c:
        x = c.execute('INSERT INTO learners (name, phone, created_at) VALUES (?,?,?)', (name, '0900000009', classes.now_str())).lastrowid
        k = classes.give_plan(c, x, q1('SELECT id FROM plans WHERE name=?', (plan,))['id'], T - timedelta(days=3), T + timedelta(days=100))
        for co_ in (c_biz, c_iel, c_read):
            classes.enroll(c, x, co_, '線上', 'staff', by='測試')
    return x, k


def _card(x):
    return classes.cards_of(x)[0]


lim, limc = _give('互選限堂', 'TE全方位96堂')
unl, unlc = _give('互選不限', 'TE全方位12M不限')
check(sid['Biz'] in classes.subject_ids_of_learner(lim) and not _ex & classes.subject_ids_of_learner(lim), '選課頁列出 Biz、不列雅思托福')
for x in (lim, unl):
    for co_ in (c_biz, c_iel):
        amy.post(f'/admin/classes/roll/{co_}', data=dict(csrf='tok-amy', action='checkin', lid=x, day=T.isoformat()))
check(_card(lim)['total_left'] == 95 and _card(lim)['total_quota'] == 96, '限堂方案上方案外的英文課，從同一張方案扣 1 堂')
check(not q1('SELECT 1 FROM attendance WHERE course_id=? AND learner_id IN (?,?)', (c_iel, lim, unl)), '雅思課報到被擋下')
_a = q1('SELECT * FROM attendance WHERE course_id=? AND learner_id=?', (c_biz, unl))
_u = _card(unl)
check(_a and _a['deducted'] == 1 and not _u['has_pool'] and _u['free_used'] == 1, '不限堂數上互選的課：有出席紀錄、扣 1 堂、仍是不限')
amy.post(f'/admin/classes/roll/{c_read}', data=dict(csrf='tok-amy', action='absent', lid=unl, day=T.isoformat()))
_u = _card(unl)
check(_u['free_used'] == 2 and _u['free_absent'] == 1 and _u['can_makeup'] == 1 and _u['attended'] == 0, '不限堂數標缺課也扣堂、可補課')
check('不限堂數：已上 <b>1</b> 堂・缺課 <b>1</b> 堂' in body(amy.get(f'/admin/classes/learner/{unl}')), '學員頁顯示不限堂數的已上與缺課')
amy.post(f'/admin/classes/roll/{c_biz}', data=dict(csrf='tok-amy', action='cancel', att=_a['id'], day=T.isoformat()))
check(_card(unl)['free_used'] == 1, '取消報到退回累計的 1 堂')
with classes.Tx() as c:      # 方案外科目在不限與限堂之間改變時，剩餘堂數不受影響
    classes.charge(c, limc, sid['Biz'], 1, True)
    check(classes.pool_left(c, limc) == 95, '改成不限後不再動總堂數')
    classes.charge(c, limc, sid['Biz'], 1)
    check(classes.pool_left(c, limc) == 94, '改回限堂後照常扣')
    # 含這一科的方案用完時，改由另一張涵蓋的多益方案扣
    g = c.execute("SELECT id FROM plans WHERE name='贈課-TE全方位'").fetchone()['id']
    gc = classes.give_plan(c, lim, g, T - timedelta(days=1), T + timedelta(days=5))
    c.execute('UPDATE card_subjects SET used=9 WHERE card_id=? AND subject_id=?', (gc, sid['TE']))
    check(classes.usable_card(c, lim, sid['Biz'], T, 1) == (limc, False), '贈課方案用完，Biz 改從可互選的多益方案扣')
    check(classes.usable_card(c, lim, sid['IELTS'], T, 1)[0] is None, '沒買雅思不能上雅思')
    for x in (lim, unl):
        for r_ in c.execute('SELECT id FROM cards WHERE learner_id=?', (x,)).fetchall():
            c.execute('DELETE FROM card_subjects WHERE card_id=?', (r_['id'],))
        for tb in ('cards', 'attendance', 'enrollments', 'logs'):
            c.execute(f'DELETE FROM {tb} WHERE learner_id=?', (x,))
        c.execute('DELETE FROM learners WHERE id=?', (x,))
    c.execute('DELETE FROM courses WHERE id IN (?,?)', (c_biz, c_iel))
_kr = {sid['韓文中級班(3級)']}
check(classes.extra_ids('韓文中級班(3級)', _kr) == {sid['韓語發音'], sid['韓文初級班(1級)'], sid['韓文初級班(2級)']}, '韓文 3 級方案只能往下選 1、2 級與發音，不能選 4 級以上')
check(not {sid['N2學習策略使用'], sid['N1自律學習與應用']} & classes.extra_ids('N3讀解聽解導入', {sid['N3讀解聽解導入']}), '日文 N3 方案不能往上選 N2、N1')
c_ab = mk_course('測試缺課', 'N3讀解聽解導入', T.weekday(), 1)
with classes.Tx() as c:
    lida = c.execute("INSERT INTO learners (name, phone, created_at) VALUES ('缺課測試', '0900000005', ?)", (classes.now_str(),)).lastrowid
    carda = classes.give_plan(c, lida, p3, T - timedelta(days=10), T + timedelta(days=100))
    classes.enroll(c, lida, c_ab, '線上', 'staff', by='測試')
    c.execute("UPDATE enrollments SET created_at=? WHERE learner_id=? AND course_id=?", ((T - timedelta(days=20)).isoformat() + ' 00:00', lida, c_ab))
    left0 = classes.pool_left(c, carda)
amy.post(f'/admin/classes/roll/{c_ab}', data=dict(csrf='tok-amy', action='absent', lid=lida, day=day))
with classes.Tx() as c:
    check(classes.pool_left(c, carda) == left0 - 1 and classes.absence_numbers(c, carda) == (1, 1), '點名單標缺課：照扣堂，記一堂可補')
_ca = next(x for x in classes.cards_of(lida) if x['id'] == carda)
check(_ca['absent'] == 1 and _ca['can_makeup'] == 1 and _ca['attended'] == 0 and _ca['total_left'] == _ca['total_quota'] - 1,
      '剩餘＝總堂數－已上－缺課，旁邊顯示可補課堂數')
_b = body(amy.get(f'/admin/classes/learner/{lida}'))
check('缺課 <b>1</b> 堂' in _b and '可補課 1 堂' in _b, '學員頁顯示缺課堂數與可補課堂數')
_b = body(amy.get(f'/admin/classes/roll/{c_ab}?day={day}'))
check('取消缺課' in _b and '0 / 1 人已報到' in _b, '點名單標出缺課、不算報到人數')
_missed = classes.makeup_options(lida)
check(any(x['id'] == c_ab and x['day'] == T and x.get('absent') for x in _missed), '缺課的那一堂出現在雲端補課清單')
with classes.Tx() as c:
    ok, _w = classes.check_in(c, lida, classes.course(c_ab), T, classes.MAKEUP_MODE)
    check(ok and classes.pool_left(c, carda) == left0 - 2 and classes.absence_numbers(c, carda) == (1, 0), '缺課後雲端補課另外再扣 1 堂，可補堂數歸零')
    ok, _w = classes.check_in(c, lida, classes.course(c_ab), T, classes.MAKEUP_MODE)
    check(not ok and classes.pool_left(c, carda) == left0 - 2, '同一堂補過了，再按一次不重複扣')
    a, _m = [c.execute('SELECT id FROM attendance WHERE learner_id=? AND course_id=? AND mode=? AND cancelled_at IS NULL', (lida, c_ab, m)).fetchone()['id']
             for m in (classes.ABSENT_MODE, classes.MAKEUP_MODE)]
_b = body(amy.get(f'/admin/classes/roll/{c_ab}?day={day}'))
check('雲端補課' in _b and '1 / 1 人已報到' in _b, '缺課後補看：點名單顯示雲端補課，只算一人')
check(not any(x['id'] == c_ab and x['day'] == T for x in classes.makeup_options(lida)), '補過的那一堂不再列出')
_b = body(amy.get(f'/admin/classes/learner/{lida}'))
_qs = classes.q('SELECT subject_id, quota FROM card_subjects WHERE card_id=?', (carda,))
check('缺課後補看' in _b and '已上 1 堂' in _b, '學員頁分開列缺課與補看兩筆')
with classes.Tx() as c:
    _wk = classes.week_used(c, carda, T)
    c.execute('UPDATE card_subjects SET quota=NULL WHERE card_id=?', (carda,))
    check(_wk == 0 and classes.week_used(c, carda, T) == 1, '有每週堂數的方案：缺課後補看不再占那一週的堂數')
    for _s in _qs:
        c.execute('UPDATE card_subjects SET quota=? WHERE card_id=? AND subject_id=?', (_s['quota'], carda, _s['subject_id']))
    classes.cancel_check_in(c, _m)
    check(classes.pool_left(c, carda) == left0 - 1 and classes.absence_numbers(c, carda) == (1, 1), '取消補看只補回補看那 1 堂，缺課照舊、可以再補')
    c.execute('UPDATE cards SET pool=(SELECT SUM(used) FROM card_subjects WHERE card_id=?) WHERE id=?', (carda, carda))
    ok, _w = classes.check_in(c, lida, classes.course(c_ab), T, classes.MAKEUP_MODE)
    check(not ok and '堂數不足' in _w and classes.absence_numbers(c, carda) == (1, 1), '堂數用完時補看被擋下，不多記紀錄')
    c.execute('UPDATE cards SET pool=NULL WHERE id=?', (carda,))
    ok, _w = classes.check_in(c, lida, classes.course(c_ab), T, '線上')
    check(ok and classes.pool_left(c, carda) == left0 - 1, '標缺課後補報到不重複扣堂')
    classes.cancel_check_in(c, a)
    check(classes.pool_left(c, carda) == left0, '取消紀錄補回堂數')
    c.execute("INSERT INTO leaves (learner_id, start, end, status) VALUES (?,?,?,'approved')", (lida, day, day))
    ok, why = classes.mark_absent(c, lida, classes.course(c_ab), T)
    check(not ok and '請假' in why, '已核准請假的日子不能標缺課')
    ok, why = classes.mark_absent(c, lida, classes.course(c_ab), T + timedelta(days=7))
    check(not ok, '未來的課不能標缺課')
with classes.Tx() as c:
    for tb in ('attendance WHERE learner_id=?', 'enrollments WHERE learner_id=?', 'leaves WHERE learner_id=?', 'logs WHERE learner_id=?'):
        c.execute('DELETE FROM ' + tb, (lida,))
    for tb in ('card_subjects WHERE card_id=?', 'cards WHERE id=?'):
        c.execute('DELETE FROM ' + tb, (carda,))
    c.execute('DELETE FROM learners WHERE id=?', (lida,))
    c.execute('DELETE FROM courses WHERE id=?', (c_ab,))
html = body(amy.get(f'/admin/classes/learner/{lid}'))
check('cx-pool-all' in html and '個方案合計' in html, '學員頁最上面顯示各方案加總')
with classes.Tx() as c:
    c.execute('DELETE FROM card_subjects WHERE card_id=?', (card2,)); c.execute('DELETE FROM cards WHERE id=?', (card2,))
html = body(amy.get(f'/admin/classes/learner/{lid}'))
check('總堂數' in html and '剩 <b>6</b> / 7 堂' in html and '已上 1' in html, '學員頁顯示總剩餘堂數與各科已上堂數')
check('<details class="cx-subs"><summary>堂數明細' in html and '堂－已上' in html.split('<details class="cx-subs">')[0], '贈課用量與各科已上堂數預設收合，總堂數與剩餘照常顯示')
check(all(f'data-open="{k}"' in html and re.search(rf'<dialog class="cx-card lr-dlg" id="{k}"', html) for k in ('courses', 'hist', 'agreements')) and html.index('id="plans"') < html.index('class="lr-tiles"') < html.index('id="courses"'), '右欄是功能方塊（選課、上課紀錄、協議書），點了開視窗')
check(all(f'id="{k}"' in html for k in re.findall(r'data-open="(\w+)"', html)) and re.search(r'<b>選課</b><span>(\d+ 門|有課程不在方案內)</span>', html), '每個方塊都有對應的視窗，選課方塊顯示門數')
r = amy.get(f'/admin/classes/roll/{c_conv}?day={day}')
check(r.status_code == 200 and '測試學員甲' in body(r) and '已報到' in body(r), '點名單顯示已報到')
check('data-q="測試學員甲' in body(r) and 'cx-gnone' in body(r), '點名單每列帶姓名、學號供名單搜尋')
print('線上與實體同時上課的報到')
html = body(amy.get(f'/admin/classes/roll/{c_read}?day={day}'))
check('cx-group' in html and '全選本組' not in html and '台北站前校' in html and '線上' in html, '同時開線上與實體的課，點名單依上課方式分組')
r_att = q1('SELECT id FROM attendance WHERE course_id=? AND cancelled_at IS NULL', (c_read,))
amy.post(f'/admin/classes/roll/{c_read}', data=dict(csrf='tok-amy', action='cancel', att=r_att['id'], day=day))
html = body(amy.get(f'/admin/classes/roll/{c_read}?day={day}'))
check(f'name="mode_{lid}"' in html and '全選本組' in html, '尚未報到的學員可選本堂上課方式、每組可全選')
amy.post(f'/admin/classes/roll/{c_read}', data={'csrf': 'tok-amy', 'action': 'checkin', 'lid': lid, 'day': day, f'mode_{lid}': '台北站前校'})
a2 = q1('SELECT mode FROM attendance WHERE course_id=? AND cancelled_at IS NULL', (c_read,))
check(a2 and a2['mode'] == '台北站前校', '原選線上、本堂改到台北站前校上課，報到照當天方式記')
check('本堂改台北站前校' in body(amy.get(f'/admin/classes/roll/{c_read}?day={day}')), '點名單標出本堂改用的方式')
check(q1("SELECT 1 FROM logs WHERE learner_id=? AND text LIKE '%原選線上、本堂改台北站前校%'", (lid,)) is not None, '學員紀錄寫下原選與本堂方式')
r_att = q1('SELECT id FROM attendance WHERE course_id=? AND cancelled_at IS NULL', (c_read,))
amy.post(f'/admin/classes/roll/{c_read}', data=dict(csrf='tok-amy', action='cancel', att=r_att['id'], day=day))
amy.post(f'/admin/classes/roll/{c_read}', data={'csrf': 'tok-amy', 'action': 'checkin', 'lid': lid, 'day': day, f'mode_{lid}': '火星校'})
a2 = q1('SELECT mode FROM attendance WHERE course_id=? AND cancelled_at IS NULL', (c_read,))
check(a2 and a2['mode'] == '線上', '課程沒開的上課方式不收，照選課方式記')
check('線上 1/1' in body(amy.get(f'/admin/classes?day={day}')), '課程報到總覽列出各上課方式的報到人數')
print('課程報到搜尋與篩選')
co_r, co_k = classes.course(c_read), classes.course(c_kor)
def shown(qs):
    h = body(amy.get(f'/admin/classes?day={day}&' + qs))
    return {x for x in (c_conv, c_kor, c_read, c_jp) if f'/admin/classes/roll/{x}?' in h}
allc = shown('')
check(c_read in allc and c_kor in allc, '沒篩選時當天的課都列出')
check(shown('q=' + co_r['name']) == {c_read} or co_r['name'] in classes.course(c_conv)['name'], '關鍵字搜尋課程名稱')
check(all(classes.course(x)['teacher'] == co_k['teacher'] for x in shown(f"teacher={co_k['teacher_id']}")) and c_kor in shown(f"teacher={co_k['teacher_id']}"), '依老師篩選')
check(shown(f"subject={co_k['subject_id']}") == {x for x in allc if classes.course(x)['subject_id'] == co_k['subject_id']}, '依科目篩選')
check(c_read in shown('status=done') and c_kor not in shown('status=done'), '報到狀態：已全部報到')
check(c_kor in shown('status=none') and c_read not in shown('status=none'), '報到狀態：尚無人報到')
check(not shown('q=不存在的課zzz') and '沒有符合條件的課程' in body(amy.get(f'/admin/classes?day={day}&q=不存在的課zzz')), '查無結果時說明並可清除篩選')
h = body(amy.get(f"/admin/classes?day={day}&teacher={co_k['teacher_id']}"))
check(f"teacher={co_k['teacher_id']}" in h.split('aria-label="後一天"')[0].rsplit('<a', 1)[-1] and '清除篩選' in h, '換日期、換校區時保留篩選條件')
h = body(amy.get(f"/admin/classes?day={day}&branch=線上&teacher={co_k['teacher_id']}"))
rf = h.split('id="rf"')[1].split('</form>')[0]
check('<select name="branch"' in rf and '<option value="線上" selected>' in rf and 'type="hidden" name="branch"' not in rf and 'cx-pill' not in h,
      '校區是下拉選單，和老師、科目等篩選同一排')
# 改剩餘堂數要原因
amy.post(f'/admin/classes/learner/{lid}', data=dict(csrf='tok-amy', action='pool', card=card['id'], left='3', reason=''))
check(left('Conversation') == 6, '改總剩餘堂數沒填原因不會改')
amy.post(f'/admin/classes/learner/{lid}', data=dict(csrf='tok-amy', action='pool', card=card['id'], left='3', reason='測試'))
check(left('Conversation') == 3 and left('Grammar') == 3, '改總剩餘堂數（填原因），各科共用')
check(q1("SELECT 1 FROM logs WHERE learner_id=? AND text LIKE '%總剩餘 6 → 3 堂%'", (lid,)) is not None, '學員紀錄寫下總堂數調整')
amy.post(f'/admin/classes/learner/{lid}', data=dict(csrf='tok-amy', action='unlimit', card=card['id'], subject=sid['Reading'], to='pool', reason='測試'))
check(left('Reading') == 3, '不限堂數的科目改為從總堂數扣，總剩餘不變')
amy.post(f'/admin/classes/learner/{lid}', data=dict(csrf='tok-amy', action='unlimit', card=card['id'], subject=sid['Reading'], to='unlimited', reason='測試'))
check(left('Reading') is None and left('Conversation') == 3, '再改回不限堂數，總剩餘不變')

print('唯讀人員、csrf')
r = ro.post(f'/admin/classes/roll/{c_kor}', data=dict(csrf='tok-ro', action='checkin', lid=lid, day=day))
_ra = q1('SELECT * FROM attendance WHERE course_id=? AND cancelled_at IS NULL', (c_kor,))
check(_ra and '（ro）' in _ra['by'] and left('Conversation') == 1, '唯讀人員可以登記出席、照樣扣堂（詳細見 check_viewer_attendance.py）')
ro.post(f'/admin/classes/roll/{c_kor}', data=dict(csrf='tok-ro', action='cancel', att=_ra['id'] if _ra else 0, day=day))
check(left('Conversation') == 3, '唯讀人員取消自己登記的報到，堂數補回')
amy.post(f'/admin/classes/roll/{c_kor}', data=dict(csrf='wrong', action='checkin', lid=lid, day=day))
check(not q1('SELECT 1 FROM attendance WHERE course_id=? AND cancelled_at IS NULL', (c_kor,)), '沒有正確 csrf 不能點名')

print('和 AI學習系統合成一套：購課自動送出開通申請')
Student, db = site.Student, site.db
with app.app_context():
    st = Student.query.filter(db.func.lower(Student.email) == 'cls-test@example.com').first()
    check(st is not None and st.status == 'active' and st.password_hash is None, '加多益方案後自動建立帳號並開通，不用等校區設定')
    check(st is not None and set(json.loads(st.courses)) == {'toeic'}, '依購課帶入報名課程（英文科目→多益全方位）')
    st_id = st.id
check(q1('SELECT student_id FROM learners WHERE id=?', (lid,))['student_id'] == st_id, '學員記下 AI學習系統帳號')
r = amy.get(f'/admin/students/{st_id}')
html = body(r)
check(r.status_code == 200 and '選課系統開通' in html and '測試方案' in html and 'AI學習系統開通細項' in html, '開通審核頁以選課系統為主、列出方案，AI學習系統為細項')
end_card = q1('SELECT end_date FROM cards WHERE id=?', (card['id'],))['end_date']
check(end_card in html, '開通項目預先帶入方案的結束日')
check('>已自動開通</span></a>' in body(amy.get(f'/admin/classes/learner/{lid}')), '學員頁顯示已自動開通')
# 學生用同一個信箱註冊 → 接手這一筆（電話要和櫃台登記一致）
reg = app.test_client()
reg.get('/register')
with reg.session_transaction() as s:
    s['reg_at'] = time.time() - 60
    rtok = s.get('form_csrf')
form = dict(csrf=rtok, name='測試學員甲', student_no='T001', email='cls-test@example.com', phone='0999999999', campus='台北',
            courses='toeic', password='abcdef12', password2='abcdef12')
r = reg.post('/register', data=form)
with app.app_context():
    check(db.session.get(Student, st_id).password_hash is None and '電話與櫃台登記的不一致' in body(r), '電話不符不能接手別人的申請')
form['phone'] = '0911000111'
reg.post('/register', data=form)
with app.app_context():
    st = db.session.get(Student, st_id)
    check(st.password_hash is not None and Student.query.filter(db.func.lower(Student.email) == 'cls-test@example.com').count() == 1,
          '學生註冊時接手自動送出的申請，不會多一筆')
    st.status = 'active'           # 開通流程（校區設定→管理者核准）由 check_two_step_approval.py 檢查
    db.session.commit()
    from accounts import pw_tag
    tag = pw_tag(st)

print('學生端')
stu = app.test_client()
with stu.session_transaction() as s:
    s['student_id'] = st_id
    s['student_pw'] = tag
r = stu.get(f'/classes/{st_id}')
check(r.status_code == 200 and 'class="wk-cal"' in body(r) and 'class="fl"' not in body(r).split('class="wk-cal"')[1].split('</ol>')[0] and 'data-pane="makeup"' not in body(r) and '測試會話' in body(r), '學生「課程」頁看到週日曆（日期上沒有火焰）')
check(all('class="wv ' in x for x in body(r).split('class="wk-cal"')[1].split('</ol>')[0].split('<li ')[1:]), '週日曆只列有課的日期')
INFO = ('plans', 'weekly', 'hist', 'leave', 'agreements', 'me')


def prof():
    """個人資料與底下每一個資訊頁的內容（2026-12-30 起點進去才看內容，一項一頁）。"""
    return ''.join(body(stu.get(f'/classes/{st_id}/profile' + p)) for p in ('', *('/' + x for x in INFO)))


r = stu.get(f'/classes/{st_id}/profile')
check(r.status_code == 200 and 'class="sa-plans' not in body(r) and 'cx-log' not in body(r) and 'class="cx-card' not in body(r), '學生「個人資料」只放入口，內容不展開')
for pane in ('plans', 'weekly', 'hist'):      # 2026-12-30 使用者要求三個數字「都要可以點進去」「點進去後跳轉到資訊頁」
    h = body(stu.get(f'/classes/{st_id}/profile/{pane}'))
    check(f'<a href="/classes/{st_id}/profile/{pane}"><span>' in body(r) and re.search(rf'<section [^>]*id="{pane}"', h) and f'href="/classes/{st_id}/profile" aria-label="返回"' in h, f'個人資料上方的數字點得進去，可返回（{pane}）')
check('剩' in body(stu.get(f'/classes/{st_id}/profile/plans')) and re.search(r'\d+ 筆', body(stu.get(f'/classes/{st_id}/profile/hist'))) and stu.get(f'/classes/{st_id}/profile/xx').status_code == 404, '方案頁有剩餘堂數、扣課紀錄頁有筆數')
r = amy.get(f'/admin/classes/learner/{lid}')
check(bool(re.search(r'<b>上課紀錄</b><span>(最近 )?\d+ 筆</span>', body(r))) and '<dialog class="cx-card lr-dlg" id="hist"' in body(r), '後台學員頁的上課紀錄收在方塊裡，方塊有筆數')
r = stu.get(f'/classes/{st_id}/pick')
check('上課方式' in body(r) and 'class="sp-cal"' in body(r) and 'id="wd"' not in body(r) and 'id="view"' not in body(r) and body(r).count('sp-day" data-day') == len({x['weekday'] for x in classes.all_courses() if re.search(rf'name="c_{x["id"]}"', body(r))}) and 'name="c_' in body(r) and '可選：線上課' in body(r) and '方案與堂數' not in body(r), '選課頁是週日曆：一個畫面列出整週，沒有課的星期不列，點格子就選')
def zones(week=''):
    """主頁的內容：實體課與線上課在同一頁（2026-12-31 使用者要求「主頁要跟線上課合併」）。"""
    return body(stu.get(f'/classes/{st_id}/onsite{week}'))


_nav = lambda h: re.findall(r'<span>([^<]+)</span>', re.search(r'<nav class="app-tabs".*?</nav>', h, re.S).group(0))  # noqa: E731
for path in (f'/dashboard/{st_id}', f'/classes/{st_id}/onsite', f'/classes/{st_id}/cloud', f'/classes/{st_id}/profile'):
    check(_nav(body(stu.get(path))) == ['主頁', '錄影課', 'AI學習系統', '個人資料'], f'學生選單是主頁、錄影課、AI學習系統、個人資料，沒有「線上課」（{path}）')
_cur = lambda path: re.search(r'class="on" aria-current=page>.*?<span>([^<]+)', body(stu.get(path)), re.S).group(1)  # noqa: E731
check([_cur(f'/classes/{st_id}/{p}') for p in ('onsite', 'pick?zone=onsite', 'pick?zone=online', 'month', 'month?branch=線上', 'cloud', 'profile')]
      == ['主頁'] * 5 + ['錄影課', '個人資料'] and _cur(f'/dashboard/{st_id}') == '主頁' and _cur(f'/dashboard/{st_id}/ai') == 'AI學習系統', '每一頁標對目前在哪一區')
_home = body(stu.get(f'/dashboard/{st_id}'))
check('class="sa-zone"' in _home and 'class="exam-grid' not in _home and 'class="exam-grid' in body(stu.get(f'/dashboard/{st_id}/ai')), '主頁是我的課程，AI學習系統的科目另外一頁')
_r = stu.get(f'/dashboard/{st_id}?locked=雅思')
check(_r.status_code == 302 and _r.headers['Location'].split('?')[0].endswith(f'/dashboard/{st_id}/ai'), '功能沒開通的說明顯示在 AI學習系統頁')
check('class="sa-plans' not in zones() and 'class="sa-plans' in prof(), '方案與堂數只放在個人資料')
check(app.test_client().get(f'/classes/{st_id}').status_code == 302, '沒登入不能看別人的課程')
with stu.session_transaction() as s:
    tok = s.get('cls_csrf')
r = stu.get(f'/classes/{st_id}/pick')
check(r.status_code == 200 and '櫃台已為您安排' not in body(r) and '轉區請洽櫃台' in body(r), '選課頁：所有課程學生都能自己加退選')
with stu.session_transaction() as s:
    tok = s.get('cls_csrf')
# 學生自己選一門閱讀課（另一個時段）
c_read2 = mk_course('測試閱讀二', 'Reading', (wd + 1) % 7, 1)
form = {'csrf': tok, f'c_{c_read2}': '台北站前校', f'c_{c_conv}': '線上', f'c_{c_kor}': '線上', f'c_{c_read}': '線上', f'c_{c_jp}': '線上'}
stu.post(f'/classes/{st_id}/pick', data=form)
check(q1('SELECT mode, source FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (lid, c_read2))['source'] == 'student',
      '學生自己選課')
keep = [r['id'] for r in classes.q('SELECT id FROM enrollments WHERE learner_id=? AND removed_at IS NULL AND course_id<>?', (lid, c_read2))]
stu.post(f'/classes/{st_id}/pick', data={'csrf': tok, f'c_{c_read2}': ''})
check(not q1('SELECT 1 FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (lid, c_read2)), '學生自己選的可以退選')
check(q1('SELECT COUNT(*) n FROM enrollments WHERE learner_id=? AND removed_at IS NULL', (lid,))['n'] == 0, '櫃台排的課學生也能自己退選')
with classes.Tx() as c:     # 還原櫃台排的課，後面的測試要用
    for eid in keep:
        c.execute('UPDATE enrollments SET removed_at=NULL, removed_by=NULL WHERE id=?', (eid,))
check(q1('SELECT COUNT(*) n FROM enrollments WHERE learner_id=? AND removed_at IS NULL', (lid,))['n'] == 4, '還原櫃台排的課')
# 第一次（從沒選過課）進「課程」頁直接帶到選課系統
with classes.Tx() as c:
    c.execute('UPDATE enrollments SET learner_id=-learner_id WHERE learner_id=?', (lid,))
r = stu.get(f'/classes/{st_id}')
check(r.status_code == 302 and '/pick' in r.headers.get('Location', ''), '第一次進課程頁先帶到選課系統')
check('第一次選課' in body(stu.get(f'/classes/{st_id}/pick')), '選課頁有第一次選課說明')
with classes.Tx() as c:
    c.execute('UPDATE enrollments SET learner_id=-learner_id WHERE learner_id=?', (-lid,))
check(stu.get(f'/classes/{st_id}').status_code == 200, '選過課之後課程頁照常顯示')
r = stu.post(f'/classes/{st_id}/pick', data={f'c_{c_read2}': '線上'})
check(r.status_code == 400, '學生頁沒有 csrf 的送出被擋')

base = {k: v for k, v in form.items() if k != f'c_{c_read2}'}     # 選課頁整份送出，沒列的課會退選
print('線上上課資訊（選線上的學生自動看到上課連結與會議號碼）')
with classes.Tx() as c:
    c.execute("UPDATE courses SET live_url='https://zoom.us/j/9988776655', meeting='會議 ID 998 877 6655 密碼 rd2' WHERE id=?", (c_read2,))
check(q1('SELECT live_url FROM courses WHERE id=?', (c_read2,))['live_url'] == 'https://zoom.us/j/9988776655', '後台設定課程的上課連結與會議號碼')
check('998 877 6655' not in body(stu.get(f'/classes/{st_id}')), '還沒選這門課看不到會議號碼')
stu.post(f'/classes/{st_id}/pick', data=dict(base, **{f'c_{c_read2}': '台北站前校'}))
check('998 877 6655' not in zones(), '選實體上課看不到線上會議號碼')
_on = body(stu.get(f'/dashboard/{st_id}'))
_unit = lambda h: h[h.index('id="units"'):]  # noqa: E731
_wv = lambda h, name: re.search(r'<a class="wv [^>]*>(?:(?!</a>).)*' + name + r'.*?</a>', h, re.S).group(0)  # noqa: E731
_wk2 = '?week=' + (T + timedelta(days=7)).isoformat()      # 下週：選課當天以前的日子不受影響，兩種課都會列
_on2 = body(stu.get(f'/classes/{st_id}/onsite{_wk2}'))
check('測試閱讀二' in _unit(_on) and '測試會話' in _unit(_on), '主頁同時列出實體課與線上課')
check('>線上</span>' in _wv(_on2, '測試會話') and '>線上</span>' not in _wv(_on2, '測試閱讀二'), '週日曆裡線上課標「線上」，實體課不標')
check('id="campus"' in _on and 'data-t="線上教室"' in _on, '校區課表、線上教室都在主頁')
for _q in ('', _wk2):
    _r = stu.get(f'/classes/{st_id}/online{_q}')
    check(_r.status_code == 302 and _r.headers['Location'].endswith(f'/classes/{st_id}/onsite{_q}'), f'以前的線上課網址轉到主頁（{_q or "本週"}）')
check('測試閱讀二' in _unit(body(stu.get(f'/classes/{st_id}'))), '舊網址 /classes/<id> 照樣能用')
with classes.Tx() as c:      # 只有實體課、只有線上課的學生
    _hid = lambda cond: c.execute(f"UPDATE enrollments SET learner_id=-learner_id WHERE learner_id=? AND mode{cond}'線上'", (lid,))  # noqa: E731
    _hid('=')
_h1 = body(stu.get(f'/dashboard/{st_id}'))
with classes.Tx() as c:
    c.execute('UPDATE enrollments SET learner_id=-learner_id WHERE learner_id=?', (-lid,))
    c.execute("UPDATE enrollments SET learner_id=-learner_id WHERE learner_id=? AND mode<>'線上'", (lid,))
_h2 = body(stu.get(f'/dashboard/{st_id}'))
with classes.Tx() as c:
    c.execute('UPDATE enrollments SET learner_id=-learner_id WHERE learner_id=?', (-lid,))
check('測試閱讀二' in _unit(_h1) and '測試會話' not in _unit(_h1) and 'data-t="線上教室"' not in _h1 and 'class="ol"' not in _h1, '只有實體課：不出現線上教室與「線上」標示')
check('測試會話' in _unit(_h2) and '測試閱讀二' not in _unit(_h2) and 'data-t="線上教室"' in _h2 and '/pick?zone=online' in _h2 and '/month?way=online' in _h2, '只有線上課：只列線上課，選課、月課表先列線上課')
_z = stu.post(f'/classes/{st_id}/pick', data=dict(base, zone='onsite', **{f'c_{c_read2}': '台北站前校'}))
check(_z.headers['Location'].endswith(f'/classes/{st_id}/onsite') and q1('SELECT COUNT(*) n FROM enrollments WHERE learner_id=? AND removed_at IS NULL', (lid,))['n'] == 5,
      '選課儲存後回到主頁，線上課的選課都還在')
_z = stu.post(f'/classes/{st_id}/pick?zone=online', data=dict(base, zone='onsite', **{f'c_{c_read2}': '台北站前校'}))
check(_z.headers['Location'].endswith('/onsite'), '從哪一種課進選課頁，儲存後都回到主頁')
_n0 = classes.q1('SELECT COUNT(*) n FROM enrollments WHERE removed_at IS NULL')['n']
_z = stu.post(f'/classes/{st_id}/pick', data=dict(base, pop='1', zone='onsite', **{f'c_{c_read2}': '台北站前校'}))
check(_z.status_code == 200 and 'parent.popDone' in body(_z) and f'/classes/{st_id}/onsite' in body(_z)
      and classes.q1('SELECT COUNT(*) n FROM enrollments WHERE removed_at IS NULL')['n'] == _n0, '主頁小視窗裡存選課：請外面那一頁更新，選課內容不變')
check(stu.get(f'/classes/{st_id}/pick?zone=亂填').status_code == 200, '選課頁網址亂填不會出錯')
r = stu.post(f'/classes/{st_id}/pick', data=dict(base, **{f'c_{c_read2}': '線上'}))
check(r.status_code == 302 and r.headers['Location'].endswith('/onsite'), '選課儲存後回到主頁')
h = body(stu.get(f'/classes/{st_id}'))
check('id="pk-ok"' in h and '已更改上課方式 1 門' in h and '測試閱讀二' in h.split('id="pk-ok"')[1].split('</dialog>')[0] and '線上教室」' in h, '儲存後主頁跳出選課成功，列出改了哪門課')
check('id="pk-ok"' not in body(stu.get(f'/classes/{st_id}')), '選課成功的說明只顯示一次')
_x = {'X-Pick': '1'}
r = stu.post(f'/classes/{st_id}/pick', data=dict(base, **{f'c_{c_read2}': ''}), headers=_x)
_h = body(stu.get(f'/classes/{st_id}'))
check(r.get_json()['url'].endswith('/onsite') and '已取消選課' in _h and '已取消 1 門' in _h, '取消選課也有說明')
stu.post(f'/classes/{st_id}/pick', data=dict(base, **{f'c_{c_read2}': '不存在的校區'}), headers=_x)
_h = body(stu.get(f'/classes/{st_id}'))
check('沒有選成 1 門' in _h and '選課成功' not in _h, '沒有選成的課不會寫成選課成功')
stu.post(f'/classes/{st_id}/pick', data=dict(base, **{f'c_{c_read2}': '線上'}), headers=_x)
check('已加選 1 門' in body(stu.get(f'/classes/{st_id}')), '加選後寫出已加選的課')
stu.post(f'/classes/{st_id}/pick', data=dict(base, **{f'c_{c_read2}': '線上'}), headers=_x)
_pl = lambda lv, subj, grp, name='': classes.pick_level(dict(level=lv, subject=subj, name=name), grp)[:2]
check([_pl(x, '會話', '英文')[0] for x in ('F-B1', 'B1', 'B2-I1', 'I1-I2', 'I-A', 'I2', 'A', '基礎', '', None)] == [1, 2, 3, 4, 4, 5, 6, 1, 0, 0]
      and _pl('', '日語N3', '日文') == (3, 'N3') and _pl('5-6級', '韓語5級', '韓文') == (5, '5-6級') and _pl('', '韓語發音', '韓文')[0] == 1, '選課頁依程度分色：英日韓由淺到深，沒填的英文課不猜')
check('選課沒有變動' in body(stu.get(f'/classes/{st_id}')), '沒有改就儲存：寫選課沒有變動')
check(stu.post(f'/classes/{st_id}/pick', data={'csrf': 'x'}, headers=_x).status_code == 400, '頁面過期時不會儲存')
h = body(stu.get(f'/classes/{st_id}'))
check('data-t="線上教室"' in h and 'https://zoom.us/j/9988776655' in h and '998 877 6655' in h and '進入教室' in h, '學生看到上課連結、會議號碼與「進入教室」')
check('上課連結尚未提供' in h, '尚未設定連結的線上課提示櫃台設定後顯示')
print('學生看月課表（2026-12-21 使用者要求「學生也要可以看到這張表，但不能看到會議密碼」）')
check(f'/classes/{st_id}/month' in h, '學生課程頁有「本月月課表」入口')
_r = stu.get(f'/classes/{st_id}/month/print')
_h = body(_r)
check(_r.status_code == 200 and '月課表' in _h and q1('SELECT name FROM courses WHERE id=?', (c_read2,))['name'] in _h, '學生打得開所屬校區的月課表')
check('998 877 6655' not in _h and '密碼' not in _h and 'zoom.us' not in _h and '線上會議室' not in _h, '學生的月課表沒有會議 ID、密碼與上課連結')
check('window.print(); }, 300)' not in _h, '學生打開月課表不會自動跳出列印')
check('998 877 6655' in body(amy.get('/admin/classes/month?branch=台北站前校')), '工作人員的月課表畫面照舊看得到會議 ID 與密碼')
check('998 877 6655' not in body(amy.get('/admin/classes/month?branch=台北站前校&print=1')), '工作人員列印的月課表不印會議 ID 與密碼')
check(app.test_client().get(f'/classes/{st_id}/month').status_code == 302, '沒登入不能看學生的月課表')
print('學生端月課表分頁（2026-12-26 使用者要求「讓學員可以篩選校區跟課程」）')
_mon = lambda **a: stu.get(f'/classes/{st_id}/month', query_string=a)
_h = body(_mon())
_c2 = q1('SELECT name, subject_id FROM courses WHERE id=?', (c_read2,))
_row = lambda name: f'<td class="nm">{name}'
check('<b>台北站前校</b></div>' in _h and _row(_c2['name']) in _h and '已選</span>' in _h, '預設所屬校區，已選的課標「已選」')
check('<select name="branch">' not in _h and 'name="branch" value="線上"' in body(_mon(branch='線上')), '只有一個校區時不放校區選單，以前線上課的月課表網址照樣只列線上課')
# 線上課一起列（2026-12-31 使用者要求「學生端月課表也要看到線上課」）
with classes.Tx() as c:
    _oc = c.execute("INSERT INTO courses (name, subject_id, weekday, start, end, modes, active) SELECT '測試純線上班', subject_id, weekday, start, end, ?, 1 FROM courses WHERE id=?", (json.dumps(['線上']), c_read2)).lastrowid
_h = body(_mon())
_both = [r['co']['id'] for x in classes.month_sheet('線上', (T.year, T.month)) for r in x['rows']]
check(_row('測試純線上班') in _h and _h.count('<td class="rm ol">') and '實體課＋線上課' in _h, '月課表選校區時線上課一起列，並標「線上」')
_ids = [r['co']['id'] for x in classes.month_sheet('台北站前校', (T.year, T.month)) for r in x['rows']]
check(_h.count('<td class="nm">') == len(set(_ids) | set(_both)), '實體與線上同步的課只列一次')
check(_row('測試純線上班') not in body(_mon(way='onsite')) and body(_mon(way='onsite')).count('<td class="nm">') == len(_ids), '上課方式選實體課：和原本一樣只列校區的課')
check(body(_mon(way='online')).count('<td class="nm">') == len(_both), '上課方式選線上課：只列線上課')
_p = body(stu.get(f'/classes/{st_id}/month/print'))
_tel = classes.campus_info('台北站前校')
check(_tel['phone'] and all(_tel['phone'] not in x and _tel['address'] in x for x in (_p, body(stu.get(f'/classes/{st_id}/month')))), '學生課表底下只寫校名與地址，不放電話（含 A4 版）')
check(_tel['phone'] in body(amy.get('/admin/classes/month', query_string={'branch': '台北站前校', 'print': 1})), '後台列印的課表照舊有電話')
check(_p.count('<td class="nm">') == len(set(_ids) | set(_both)) and _row('測試純線上班') in _p and '線上課 ' in _p, 'A4 版內容一致')
check(_row('測試純線上班') not in body(stu.get(f'/classes/{st_id}/month/print?way=onsite')), 'A4 版沿用上課方式')
with classes.Tx() as c:
    c.execute('DELETE FROM courses WHERE id=?', (_oc,))
check(f'href="/classes/{st_id}/month"' in body(stu.get(f'/classes/{st_id}/onsite')), '主頁有「月課表」入口')
_sec = classes.month_sheet('台北站前校', (T.year, T.month))
_other = next(r['co']['name'] for x in _sec for r in x['rows'] if r['co']['subject_id'] != _c2['subject_id'])
_h = body(_mon(s=_c2['subject_id']))
check(_row(_c2['name']) in _h and _row(_other) not in _h, '篩選課程：只列那一科')
_h = body(_mon(s='g:韓文'))
check('value="g:韓文" selected' in _h and _row(_c2['name']) not in _h, '篩選課程：可以選整個語言')
_ob = next(b['name'] for b in classes.branches() if b['name'] != '台北站前校' and classes.month_sheet(b['name'], (T.year, T.month)))
_h = body(_mon(branch=_ob))
# 只能看自己的校區（2026-12-31 使用者要求「只能看該學生的校區」）
_own = body(_mon())
_oname = next(r['co']['name'] for x in classes.month_sheet(_ob, (T.year, T.month)) for r in x['rows'] if _row(r['co']['name']) not in _own.replace('&amp;', '&'))
_pr = lambda **a: body(stu.get(f'/classes/{st_id}/month/print', query_string=a))
check(_h == _own and _ob not in _own, '網址改成別的校區：照樣只看得到自己的校區')
check(_pr(branch=_ob) == _pr() and _row(_oname) not in _pr(branch=_ob).replace('&amp;', '&'), 'A4 版改網址也看不到別的校區')
_lx = q1('SELECT id, branch, extra_branches FROM learners WHERE student_id=?', (st_id,))
def _setb(b, x):
    with classes.Tx() as c:
        c.execute('UPDATE learners SET branch=?, extra_branches=? WHERE id=?', (b, x, _lx['id']))
_setb(_lx['branch'], json.dumps([_ob]))
_h = body(_mon(branch=_ob))
check(f'value="{_ob}" selected' in _h and _h.count('<option value="台北站前校"') == 1 and _row(_oname) in _h.replace('&amp;', '&')
      and not any(f'value="{b["name"]}"' in _h for b in classes.branches() if b['name'] not in ('台北站前校', _ob)), '轉區另外開放的校區可以切換，選單只列這幾個校區')
_a4 = _pr(branch=_ob, s='g:英文')
_on = body(_mon(branch='線上'))
check(not any(f'>{classes.campus_short(b["name"])}</span>' in _on for b in classes.branches() if b['name'] not in ('台北站前校', _ob)), '線上課的同步教室不列別的校區')
with app.app_context():
    _acc = db.session.get(Student, st_id); _ocamp = _acc.campus; _acc.campus = ''; db.session.commit()
_setb('', '[]')
_h = body(_mon(branch='台北站前校'))
check('所屬校區尚未設定' in _h and 'name="branch" value="線上"' in _h and _row(_oname) not in _h.replace('&amp;', '&'), '沒有校區的學員只看得到線上課')
with app.app_context():
    _acc = db.session.get(Student, st_id); _acc.campus = _ocamp; db.session.commit()
_setb(_lx['branch'], _lx['extra_branches'])
check(_mon(branch='沒有這個校區').status_code == 200 and _mon(s='abc').status_code == 200 and _mon(s='²').status_code == 200 and _mon(month='x').status_code == 200, '網址亂填不會出錯')
_hs = ''.join(body(stu.get(f'/classes/{st_id}/month{p}', query_string={'branch': b})) for p in ('', '/print') for b in ('台北站前校', '線上'))
check('998 877 6655' not in _hs and '密碼' not in _hs and 'zoom.us' not in _hs, '各校區與線上的月課表都沒有會議 ID、密碼與上課連結')
check(f'{_ob}・線上課' in _a4 and '（英文）' in _a4, 'A4 版沿用選的校區與課程')
check('尚未設定上課連結' in body(amy.get(f'/admin/classes/course/{c_conv}')), '後台課程頁提醒線上課尚未設定上課連結')
print('課堂資訊（學生從課表點進去）')
check(f'/classes/{st_id}/course/{c_read2}' in h, '課表與線上教室的課程可以點進課堂資訊')
r = stu.get(f'/classes/{st_id}/course/{c_read2}')
hb = body(r)
check(r.status_code == 200 and '課堂資訊' in hb and '測試閱讀二' in hb and '998 877 6655' in hb and '進入教室' in hb and '接下來的上課日' in hb, '課堂資訊：時間、線上教室、接下來的上課日')
check(stu.get(f'/classes/{st_id}/course/{c_read2}?day=bad').status_code == 200, '日期參數錯誤時改顯示下一次上課日')
stu.post(f'/classes/{st_id}/pick', data=dict(base, **{f'c_{c_read2}': '台北站前校'}))
hb = body(stu.get(f'/classes/{st_id}/course/{c_read2}'))
check('998 877 6655' not in hb and '上課地點' in hb and '館前路' in hb, '選實體上課：顯示校區地址，不顯示線上會議號碼')
stu.post(f'/classes/{st_id}/pick', data=dict(base, **{f'c_{c_read2}': ''}))
check(stu.get(f'/classes/{st_id}/course/{c_read2}').status_code == 404, '沒選的課看不到課堂資訊')

print('校區課表與停課公告')
with classes.Tx() as c:
    c.execute("UPDATE learners SET branch='台北站前校' WHERE id=?", (lid,))
c_tc = mk_course('測試中壢專班', 'Reading', wd, 2)
with classes.Tx() as c:
    c.execute("UPDATE courses SET modes=? WHERE id=?", (json.dumps(['中壢站前校']), c_tc))
h = zones()
check('校區課表' in h and '台北站前校課表' in h and '測試會話' in h, '學生看得到自己校區的課表')
check('測試中壢專班' not in h, '看不到別的校區的課')
print('選課只能選線上課與所屬校區（轉區另外開放）')
c_mix = mk_course('測試三地同步', 'Reading', wd, 1, modes=('線上', '台北站前校', '中壢站前校'))
hp = body(stu.get(f'/classes/{st_id}/pick'))
check('測試中壢專班' not in hp, '選課頁不列只開別校區實體課的課程')
check('測試三地同步' in hp and f'name="c_{c_mix}"' in hp and '>中壢站前校</option>' not in hp, '同時開多校區的課只列線上與所屬校區')
check('可選：線上課、台北站前校的實體課' in hp, '選課頁說明可選的範圍')
_mine = {k: v for k, v in base.items()}
stu.post(f'/classes/{st_id}/pick', data=dict(_mine, **{f'c_{c_tc}': '中壢站前校', f'c_{c_mix}': '中壢站前校'}))
check(not q1('SELECT 1 FROM enrollments WHERE learner_id=? AND course_id IN (?,?) AND removed_at IS NULL', (lid, c_tc, c_mix)),
      '伺服器也擋：不能選別校區的實體課')
lr = classes.learner(lid)
_lf = dict(csrf='tok-amy', name=lr['name'], student_no=lr['student_no'], email=lr['email'], phone=lr['phone'], branch=lr['branch'],
           specialist='', class_note='', note='', status=lr['status'])
check('另外開放選課的校區' in body(amy.get(f'/admin/classes/learner/{lid}/edit')), '學員資料有轉區・另外開放選課的校區')
amy.post(f'/admin/classes/learner/{lid}/edit', data=dict(_lf, extra_branches=['中壢站前校', '台北站前校', '不存在校']))
check(json.loads(classes.learner(lid)['extra_branches']) == ['中壢站前校'], '轉區開放的校區只存有效、非所屬的校區')
check('另開放選課：中壢站前校' in body(amy.get(f'/admin/classes/learner/{lid}')), '學員頁標出另外開放的校區')
hp = body(stu.get(f'/classes/{st_id}/pick'))
check('測試中壢專班' in hp and '台北站前校、中壢站前校的實體課' in hp, '轉區開放後選課頁列出新校區的課')
stu.post(f'/classes/{st_id}/pick', data=dict(_mine, **{f'c_{c_tc}': '中壢站前校'}))
check(q1('SELECT mode FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (lid, c_tc))['mode'] == '中壢站前校',
      '轉區開放後可以選新校區的課')
amy.post(f'/admin/classes/learner/{lid}/edit', data=_lf)
check(json.loads(classes.learner(lid)['extra_branches']) == [], '取消另外開放的校區')
hp = body(stu.get(f'/classes/{st_id}/pick'))
check('測試中壢專班' in hp, '已經選好的別校區課照樣列出（儲存時不會被自動退選）')
stu.post(f'/classes/{st_id}/pick', data=dict(_mine, **{f'c_{c_tc}': '中壢站前校'}))
check(q1('SELECT 1 FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (lid, c_tc)), '原本選的別校區課可以保留')
stu.post(f'/classes/{st_id}/pick', data=_mine)
with classes.Tx() as c:
    c.execute('UPDATE courses SET active=0 WHERE id=?', (c_mix,))
with classes.Tx() as c:
    c.execute('INSERT INTO suspensions (course_id, day, reason, at) VALUES (?,?,?,?)', (c_conv, (T + timedelta(days=7)).isoformat(), '老師請假', classes.now_str()))
for path in (f'/classes/{st_id}/onsite', f'/dashboard/{st_id}'):
    hb = body(stu.get(path))
    check('停課公告' in hb and '老師請假' in hb and 'sa-next' in hb.split('停課公告')[0], f'停課公告接在下一堂課下面（{path}）')
check(all('停課公告' not in body(stu.get(p)) for p in (f'/classes/{st_id}/pick', f'/classes/{st_id}/profile', f'/classes/{st_id}/cloud', f'/dashboard/{st_id}/ai')), '其他頁不再重複顯示停課公告')
with classes.Tx() as c:
    for _d in (0, 1, 9):
        c.execute('INSERT INTO extensions (name, first_day, days, at) VALUES (?,?,1,?)', (f'測試停課{_d}', (T + timedelta(days=_d)).isoformat(), classes.now_str()))
_sm = re.search(r'<details class="stop-notice".*?<summary>(.*?)</summary>', body(stu.get(f'/dashboard/{st_id}')), re.S).group(1)
check('今天' in _sm and '測試停課0' in _sm and '明天' in _sm and '測試停課1' in _sm and '測試停課9' not in _sm and re.search(r'還有 \d+ 則', _sm), '今天、明天停課不用點開就看得到，其他收合')
with classes.Tx() as c:
    c.execute("DELETE FROM extensions WHERE name LIKE '測試停課%'")
with classes.Tx() as c:
    c.execute("UPDATE suspensions SET cancelled_at=? WHERE course_id=? AND reason='老師請假'", (classes.now_str(), c_conv))
    c.execute('UPDATE courses SET active=0 WHERE id=?', (c_tc,))
check('停課公告' not in body(stu.get(f'/classes/{st_id}')), '取消停課後公告消失')

print('雲端補課')
missed = classes.makeup_options(lid)
past = [x for x in missed if x['id'] == c_kor]
check(any(x['day'] == T for x in past) and all(x['day'] <= T for x in missed), '今天已下課、沒報到的韓文課可以補看，之後的課不列')
with classes.Tx() as c:
    c.execute("UPDATE courses SET end='23:59' WHERE id=?", (c_kor,))
check(classes.today() != T or not any(x['id'] == c_kor and x['day'] == T for x in classes.makeup_options(lid)), '當天的課還沒下課不能補')
stu.post(f'/classes/{st_id}/makeup', data=dict(csrf=tok, course=c_kor, day=day))
check(not q1('SELECT 1 FROM attendance WHERE course_id=? AND learner_id=? AND cancelled_at IS NULL', (c_kor, lid)), '還沒下課直接送出也擋下')
with classes.Tx() as c:
    c.execute("UPDATE courses SET end='00:01' WHERE id=?", (c_kor,))
before = left('Grammar')
r = stu.post(f'/classes/{st_id}/makeup', data=dict(csrf=tok, course=c_kor, day=day), follow_redirects=True)
a = q1('SELECT * FROM attendance WHERE course_id=? AND learner_id=? AND cancelled_at IS NULL', (c_kor, lid))
check(a and a['mode'] == '雲端補課' and before == 3 and left('Grammar') == before - 2, '學生自己改雲端補課：記成上課並扣 2 堂，不用工作人員')
r = amy.get(f'/admin/classes/roll/{c_kor}?day={day}')
check('雲端補課' in body(r), '老師的點名單顯示這位學生改雲端補課')
# 2027-01-02 使用者要求刪掉學生主頁的「雲端補課」按鈕：沒有入口、也不提示可以補看；以前補看過的錄影改從扣課紀錄打開
with classes.Tx() as c:
    c.execute("UPDATE courses SET replay_url='https://example.com/replay' WHERE id=?", (c_kor,))
_hm, _hi = body(stu.get(f'/dashboard/{st_id}')), body(stu.get(f'/classes/{st_id}/profile/hist'))
check('sa-zone' in _hm and 'makeup' not in _hm.split('sa-zone')[1].split('</nav>')[0] and 'id="makeup"' not in _hm and '改看雲端補課' not in _hm, '學生主頁沒有「雲端補課」按鈕與小視窗')
check('#makeup' not in body(stu.get(f'/classes/{st_id}/course/{c_kor}?day={day}')) and '可雲端補課' not in _hi, '課堂資訊、扣課紀錄不再提示雲端補課')
check('https://example.com/replay' in _hi and '觀看錄影' in _hi, '以前補看過的課，扣課紀錄仍可觀看錄影')
r = stu.post(f'/classes/{st_id}/makeup', data=dict(csrf=tok, action='undo', att=a['id']), follow_redirects=True)
check(q1('SELECT cancelled_at FROM attendance WHERE id=?', (a['id'],))['cancelled_at'] is None, '課已開始，學生不能自己取消雲端補課')
# 下週的課不能先改；以前改好的可以取消
nxt = T + timedelta(days=7)
stu.post(f'/classes/{st_id}/makeup', data=dict(csrf=tok, course=c_conv, day=nxt.isoformat()))
check(not q1('SELECT 1 FROM attendance WHERE course_id=? AND day=? AND cancelled_at IS NULL', (c_conv, nxt.isoformat())) and left('Conversation') == 1, '還沒上的課不能先改雲端補課，不扣堂')
with classes.Tx() as c:      # 改規則以前就預先改好的紀錄
    classes.check_in(c, lid, classes.course(c_conv), nxt, classes.MAKEUP_MODE)
b = q1('SELECT * FROM attendance WHERE course_id=? AND day=? AND cancelled_at IS NULL', (c_conv, nxt.isoformat()))
check(b and left('Conversation') == 0 , '以前預先改好的照舊生效')
stu.post(f'/classes/{st_id}/makeup', data=dict(csrf=tok, action='undo', att=b['id']))
check(q1('SELECT cancelled_at FROM attendance WHERE id=?', (b['id'],))['cancelled_at'] and left('Conversation') == 1, '上課前取消雲端補課，堂數補回')
# 停課的那天不能改
with classes.Tx() as c:
    c.execute('INSERT INTO suspensions (course_id, day, reason, at) VALUES (?,?,?,?)', (c_conv, nxt.isoformat(), '測試停課', classes.now_str()))
stu.post(f'/classes/{st_id}/makeup', data=dict(csrf=tok, course=c_conv, day=nxt.isoformat()))
check(not q1('SELECT 1 FROM attendance WHERE course_id=? AND day=? AND cancelled_at IS NULL', (c_conv, nxt.isoformat())), '停課的那天不能改雲端補課')
old = (T - timedelta(days=classes.MAKEUP_BACK + 7)).isoformat()
stu.post(f'/classes/{st_id}/makeup', data=dict(csrf=tok, course=c_conv, day=old))
check(not q1('SELECT 1 FROM attendance WHERE course_id=? AND day=?', (c_conv, old)), '超過補課期限不能改')
# 堂數用完不能改（選課日期往前調，前兩週的課才算缺課）
with classes.Tx() as c:
    c.execute('UPDATE enrollments SET created_at=? WHERE learner_id=?', ((T - timedelta(days=30)).isoformat() + ' 10:00', lid))
stu.post(f'/classes/{st_id}/makeup', data=dict(csrf=tok, course=c_conv, day=(T - timedelta(days=7)).isoformat()))
r = stu.post(f'/classes/{st_id}/makeup', data=dict(csrf=tok, course=c_conv, day=(T - timedelta(days=14)).isoformat()), follow_redirects=True)
check(left('Conversation') == 0 and '堂數不足' in body(r), '堂數用完時改雲端補課被擋下並說明')

print('單獨編輯方案')
_cd = q1('SELECT * FROM cards WHERE id=?', (card['id'],))
r = amy.get(f"/admin/classes/learner/{lid}/card/{card['id']}")
check(r.status_code == 200 and '編輯方案' in body(r) and '補課期限' in body(r), '每張方案有單獨的編輯頁')
check(f"/admin/classes/learner/{lid}/card/{card['id']}" in body(amy.get(f'/admin/classes/learner/{lid}')), '學員頁每張方案有「編輯方案」')
r = amy.post(f"/admin/classes/learner/{lid}/card/{card['id']}", data=dict(csrf='tok-amy', plan_name=_cd['plan_name'], start=_cd['start_date'],
             end=_cd['end_date'] or '', makeup_end=(classes.pdate(_cd['end_date']) + timedelta(days=200)).isoformat(), active='1', reason=''), follow_redirects=True)
check(q1('SELECT makeup_end FROM cards WHERE id=?', (card['id'],))['makeup_end'] is None and '請填原因' in body(r), '改補課期限沒寫原因被擋下')
_me = (classes.pdate(_cd['end_date']) + timedelta(days=200)).isoformat()
amy.post(f"/admin/classes/learner/{lid}/card/{card['id']}", data=dict(csrf='tok-amy', plan_name=_cd['plan_name'] + '（加贈）', start=_cd['start_date'],
         end=_cd['end_date'] or '', makeup_end=_me, active='1', can_leave='1' if _cd['can_leave'] else '', leave_max=str(_cd['leave_max'] or ''),
         note='贈送補課', reason='主管核准'))
_cd2 = q1('SELECT * FROM cards WHERE id=?', (card['id'],))
check(_cd2['makeup_end'] == _me and _cd2['plan_name'].endswith('（加贈）') and _cd2['note'] == '贈送補課', '單獨修改這張方案的名稱、補課期限、備註')
check(next(x for x in classes.cards_of(lid, True) if x['id'] == card['id'])['makeup_until'] == _me, '補課期限採用單獨設定的日期')
check(q1("SELECT 1 FROM logs WHERE learner_id=? AND text LIKE '%編輯方案%主管核准%'", (lid,)), '編輯方案記在學員紀錄')
check(ro.post(f"/admin/classes/learner/{lid}/card/{card['id']}", data=dict(csrf='tok-ro', plan_name='x', start=_cd['start_date'], active='1')).status_code in (302, 403)
      and q1('SELECT plan_name FROM cards WHERE id=?', (card['id'],))['plan_name'] != 'x', '唯讀人員不能編輯方案')
with classes.Tx() as c:
    c.execute('UPDATE cards SET plan_name=?, makeup_end=NULL, note=? WHERE id=?', (_cd['plan_name'], '', card['id']))
print('請假與停課延期')
end0 = q1('SELECT end_date FROM cards WHERE id=?', (card['id'],))['end_date']
amy.post(f'/admin/classes/learner/{lid}', data=dict(csrf='tok-amy', action='card_leave_max', card=card['id'], leave_max='7'))
check(q1('SELECT leave_max FROM cards WHERE id=?', (card['id'],))['leave_max'] == 7, '工作人員設定這張方案請假最多 7 天')
# 只有時間制、不限堂數方案的學生可以自己請假（2026-12-30 使用者要求）；堂數制勾了「可請假」也只能由工作人員登記
with classes.Tx() as c:
    c.execute("INSERT INTO leaves (learner_id, start, end, reason, at) VALUES (?,'2026-01-01','2026-01-02','舊紀錄',?)", (lid, classes.now_str()))
check([x['leave_ok'] for x in classes.cards_of(lid) if x['id'] == card['id']] == [True], '這張堂數制方案有勾可請假')
_pg, _hm = prof(), body(stu.get(f'/classes/{st_id}'))
check('id="leave"' not in _pg and 'profile/leave' not in _pg and '申請請假' not in _pg and 'profile/leave' not in _hm and '#units' in _hm, '堂數制學生：主頁、個人資料、選單都沒有請假（有舊紀錄也一樣）')
check(stu.get(f'/classes/{st_id}/profile/leave').status_code == 302, '堂數制學生用網址也進不了請假頁')
stu.post(f'/classes/{st_id}/leave', data=dict(csrf=tok, start=(T + timedelta(days=30)).isoformat(), end=(T + timedelta(days=36)).isoformat(), reason='堂數制'))
check(not q1("SELECT 1 FROM leaves WHERE reason='堂數制'"), '堂數制學生直接送出請假申請被擋下')
check(classes.leave_error(lid, T + timedelta(days=30), T + timedelta(days=36)) == '', '工作人員照舊可以替有勾可請假的堂數制方案登記')
with classes.Tx() as c:
    c.execute("DELETE FROM leaves WHERE reason='舊紀錄'")
    _cq = [(r['id'], r['quota']) for r in c.execute('SELECT rowid AS id, quota FROM card_subjects WHERE card_id=?', (card['id'],))]
    c.execute('UPDATE card_subjects SET quota=NULL WHERE card_id=?', (card['id'],))      # 換成不限堂數
_pg, _hm = prof(), body(stu.get(f'/classes/{st_id}'))
check('id="leave"' in _pg and '送出申請' in _pg and 'profile/leave' in _hm and '合計最多 7 天' in _pg and '剩餘 7 天' in _pg, '不限堂數的學生：請假頁與按鈕照常顯示，寫出剩餘天數')
def _deducts(html):
    import re as _re
    return _re.findall(r'(?:不扣|扣 \d+ 堂|扣堂)[^<]{0,12}', _re.sub(r'<script.*?</script>|停課不扣堂', '', html, flags=_re.S))
_sd = q1('SELECT start_date FROM cards WHERE id=?', (card['id'],))['start_date']
with classes.Tx() as c:      # 讓前兩週的課都在方案期間內
    c.execute('UPDATE cards SET start_date=? WHERE id=?', ((T - timedelta(days=60)).isoformat(), card['id']))
_pages = {u: _deducts(body(stu.get(f'/classes/{st_id}{u}'))) for u in ('/pick', '/profile/hist', '/profile/plans', f'/course/{c_conv}')}
check(not any(_pages.values()), f'不限堂數的學生：各頁不寫「不扣堂」「扣 N 堂」 {_pages}')
_mk = [x for x in classes.makeup_options(lid) if not x['hint'].startswith('沒有含')]      # 方案沒有的科目照舊寫原因
check(_mk and all(x['free'] for x in _mk), '不限堂數的雲端補課不算扣堂')
with classes.Tx() as c:
    c.execute('UPDATE cards SET start_date=? WHERE id=?', (_sd, card['id']))
_rc = body(amy.get(f'/admin/classes/learner/{lid}'))
check('>扣 1 堂<' not in _rc, '後台學員頁的不限堂數上課紀錄不寫扣幾堂')
r = stu.post(f'/classes/{st_id}/leave', data=dict(csrf=tok, start=(T + timedelta(days=30)).isoformat(), end=(T + timedelta(days=39)).isoformat(), reason='太長'), follow_redirects=True)
check(not q1("SELECT 1 FROM leaves WHERE reason='太長'") and '最多 7 天' in body(r), '超過請假天數上限被擋下')
amy.post(f'/admin/classes/learner/{lid}', data=dict(csrf='tok-amy', action='card_leave_max', card=card['id'], leave_max='30'))
stu.post(f'/classes/{st_id}/leave', data=dict(csrf=tok, start=(T + timedelta(days=30)).isoformat(), end=(T + timedelta(days=39)).isoformat(), reason='出國'))
lv = q1('SELECT * FROM leaves WHERE learner_id=?', (lid,))
check(lv and lv['status'] == 'pending', '學生申請請假')
check('1' in body(amy.get('/admin/classes/leaves')) and '出國' in body(amy.get('/admin/classes/leaves')), '請假審核頁看得到申請')
check('/admin/classes/leaves' in body(amy.get('/admin/classes')) and '學員請假待審核' in body(amy.get('/admin/classes/plans')),
      '有請假待審核時，課程報到頁有審核連結、選單標件數')
amy.post('/admin/classes/leaves', data=dict(csrf='tok-amy', id=lv['id'], action='approve'))
end1 = q1('SELECT end_date FROM cards WHERE id=?', (card['id'],))['end_date']
check(classes.pdate(end1) - classes.pdate(end0) == timedelta(days=10), '核准請假，方案延長 10 天')
with classes.Tx() as c:
    for _i, _q in _cq:
        c.execute('UPDATE card_subjects SET quota=? WHERE rowid=?', (_q, _i))
first = T + timedelta(days=1)
r = amy.post('/admin/classes/breaks', data=dict(csrf='tok-amy', action='preview', name='測試停課', first=first.isoformat(), days='7'))
check(r.status_code == 200 and '測試學員甲' in body(r) and '1 堂' in body(r), '全校停課試算列出學員與停到幾堂')
amy.post('/admin/classes/breaks', data=dict(csrf='tok-amy', action='create', name='測試停課', first=first.isoformat(), days='7'))
end2 = q1('SELECT end_date FROM cards WHERE id=?', (card['id'],))['end_date']
check(end2 == end1, '全校停課只記錄，方案結束日不變（2026-12-21 使用者要求）')
check(not q1('SELECT 1 FROM extension_items'), '全校停課不再寫自動延長紀錄')
check(q1("SELECT 1 FROM logs WHERE learner_id=? AND kind='停課紀錄' AND text LIKE '%測試停課%'", (lid,)), '全校停課寫進學員紀錄')
ext = q1('SELECT id FROM extensions ORDER BY id DESC')
amy.post('/admin/classes/breaks', data=dict(csrf='tok-amy', action='revoke', id=ext['id']))
check(q1('SELECT revoked_at FROM extensions WHERE id=?', (ext['id'],))['revoked_at'] and
      q1('SELECT end_date FROM cards WHERE id=?', (card['id'],))['end_date'] == end1, '撤銷全校停課，期限照舊')

print('停課：工作人員都能登記（2026-12-28）')
_bf = body(amy.get('/admin/classes/breaks'))
check('value="create"' in _bf and 'value="add"' in body(amy.get('/admin/classes/suspensions')), '工作人員看得到兩種停課的登記按鈕')
check('value="create"' not in body(ro.get('/admin/classes/breaks')), '唯讀人員沒有登記按鈕')
_far = (T + timedelta(days=3000)).isoformat()
check('value="create"' in body(amy.post('/admin/classes/breaks', data=dict(csrf='tok-amy', action='preview', name='直接登記', first=_far, days='2'))).split('受影響學員：')[-1], '沒有學員受影響也能登記')
ro.post('/admin/classes/breaks', data=dict(csrf='tok-ro', action='create', name='直接登記', first=_far, days='2'))
check(not q1("SELECT 1 FROM extensions WHERE name='直接登記'"), '唯讀人員不能登記全校停課')
amy.post('/admin/classes/breaks', data=dict(csrf='tok-amy', action='create', name='直接登記', first=_far, days='2'))
_ex = q1("SELECT * FROM extensions WHERE name='直接登記'")
check(_ex and 'amy' in _ex['by'], '工作人員不用先試算，直接登記全校停課')
with classes.Tx() as c:
    c.execute("DELETE FROM extensions WHERE name='直接登記'")
print('請假專區：非扣堂制方案、工作人員代為登記（2026-12-28）')
with classes.Tx() as c:
    _pid = c.execute("INSERT INTO plans (name, grp, months, active) VALUES ('英語密集測試6M','英文',6,1)").lastrowid
    c.execute('INSERT INTO plan_subjects VALUES (?,?,NULL)', (_pid, sid['Reading']))
    _dp = c.execute("INSERT INTO plans (name, grp, months, active) VALUES ('扣堂測試6M','英文',6,1)").lastrowid
    c.execute('INSERT INTO plan_subjects VALUES (?,?,10)', (_dp, sid['Reading']))
    _new = lambda n, no, br: c.execute("INSERT INTO learners (name, student_no, branch, status, created_at) VALUES (?,?,?,'active',?)", (n, no, br, classes.now_str())).lastrowid
    _nl, _dl = _new('請假學員', 'LV001', '台北站前校'), _new('扣堂學員', 'LV002', '台北站前校')
    _nc = classes.give_plan(c, _nl, _pid, T - timedelta(days=20), by='x')
    _dc = classes.give_plan(c, _dl, _dp, T - timedelta(days=20), by='x')
    c.execute("INSERT INTO cards (learner_id, plan_name, start_date, end_date, active) VALUES (?,'英語密集之後續約',?,?,1)",
              (_nl, (T + timedelta(days=100)).isoformat(), (T + timedelta(days=200)).isoformat()))
    _fut = c.execute('SELECT MAX(id) n FROM cards').fetchone()['n']
    c.execute('INSERT INTO card_subjects (card_id, subject_id, quota, used) VALUES (?,?,NULL,0)', (_fut, sid['Reading']))
_x = next(k for k in classes.cards_of(_nl) if k['id'] == _nc)
check(_x['leave_ok'] and (_x['leave_min'], _x['leave_cap']) == (7, 90) and not _x['by_time'], '科目全部不限堂數的方案一律可請假 7～90 天，停課規則不變')
check(classes.leave_rule('英韓(堂數制)（韓文）', [('韓文1級', None)], 180) == (True, 7, 90) and not classes.no_deduct('英韓(堂數制)', [('韓文1級', None), ('韓文4級', 0)]),
      '名稱寫堂數制、科目全部不限堂數的可以請假；有任何一科限堂數的不套用')
check(not classes.no_deduct('贈課(發音)', [('發音', None)]) and not classes.no_deduct('x', [('N5', None), ('N4', 3)]) and not classes.leave_rule('日文終身班', [('N5', None)], None)[0],
      '贈課、部分限堂數、沒有結束日的方案不套用')
_ppl = {p['id']: p for p in classes.leave_people()}
check(_nl in _ppl and _dl not in _ppl and (_ppl[_nl]['min'], _ppl[_nl]['max']) == (7, 90), '請假專區只列可請假的學員')
def _key(who_, a, n, lid_=None, why='電話請假'):
    s_ = T + timedelta(days=a)
    return body(who_.post('/admin/classes/leaves', data=dict(csrf='tok-ro' if who_ is ro else 'tok-amy', action='add', learner=lid_ or _nl, start=s_.isoformat(),
                                                             end=(s_ + timedelta(days=n - 1)).isoformat(), reason=why), follow_redirects=True))
_end = lambda i: classes.pdate(q1('SELECT end_date FROM cards WHERE id=?', (i,))['end_date'])
_e0, _f0 = _end(_nc), _end(_fut)
check('最少 7 天' in _key(amy, 1, 6) and '最多 90 天' in _key(amy, 1, 91) and '未開放請假' in _key(amy, 1, 7, _dl) and _end(_nc) == _e0, '天數不符、扣堂方案的登記擋下')
_key(ro, 1, 7)
check(not q1('SELECT 1 FROM leaves WHERE learner_id=?', (_nl,)), '唯讀人員不能登記')
check('已登記 請假學員' in _key(amy, 1, 10) and _end(_nc) - _e0 == timedelta(days=10), '工作人員登記後立即生效，結束日延後 10 天')
check(_end(_fut) == _f0, '請假期間還沒開始的續約方案不跟著延長')
check('已申請過請假' in _key(amy, 5, 7) and _end(_nc) - _e0 == timedelta(days=10), '日期重疊擋下')
_rec = body(amy.get('/admin/classes/stop-records?tab=leave'))
check('請假學員' in _rec and '電話請假' in _rec and '即將請假' in _rec, '請假紀錄列在影響紀錄裡')
check('請假學員' not in body(amy.get('/admin/classes/stop-records?tab=leave&st=已結束')) and '請假學員' in body(amy.get('/admin/classes/stop-records?tab=leave&q=LV001')), '請假紀錄可搜尋、篩選')
_lpg = body(amy.get(f'/admin/classes/learner/{_nl}'))
check('請假紀錄' in _lpg and '電話請假' in _lpg and f'/admin/classes/leaves?learner={_nl}' in _lpg, '學員頁的影響紀錄有請假紀錄與登記請假')
_lv = q1('SELECT * FROM leaves WHERE learner_id=?', (_nl,))
ro.post('/admin/classes/leaves', data=dict(csrf='tok-ro', action='cancel', id=_lv['id']))
check(_end(_nc) - _e0 == timedelta(days=10), '唯讀人員不能取消')
for _i in range(2):
    amy.post('/admin/classes/leaves', data=dict(csrf='tok-amy', action='cancel', id=_lv['id']))
check(_end(_nc) == _e0 and q1('SELECT status FROM leaves WHERE id=?', (_lv['id'],))['status'] == 'cancelled', '取消請假扣回天數，重複按不會多扣')
_bo = classes.branch_ok
classes.branch_ok = lambda b: '台北' not in (b or '')
check('請假學員' not in body(amy.get('/admin/classes/leaves')) and '請假學員' not in body(amy.get('/admin/classes/stop-records?tab=leave')) and '請先從清單選擇學員' in _key(amy, 1, 7), '別校區的學員看不到、不能登記')
classes.branch_ok = _bo
with classes.Tx() as c:
    for _i in (_nl, _dl):
        for tb in ('card_subjects WHERE card_id IN (SELECT id FROM cards WHERE learner_id=?)', 'cards WHERE learner_id=?', 'leaves WHERE learner_id=?', 'logs WHERE learner_id=?', 'learners WHERE id=?'):
            c.execute('DELETE FROM ' + tb, (_i,))
    for _i in (_pid, _dp):
        c.execute('DELETE FROM plan_subjects WHERE plan_id=?', (_i,))
        c.execute('DELETE FROM plans WHERE id=?', (_i,))
print('雙語密集班：時間制、請假 7～90 天（2026-12-24）')
with classes.Tx() as c:
    _pt = c.execute("SELECT id FROM plans WHERE name='日韓雙語密集班(24M)'").fetchone()['id']
    _old = [r['id'] for r in c.execute('SELECT id FROM cards WHERE learner_id=? AND active=1', (lid,))]
    c.execute('UPDATE cards SET active=0 WHERE learner_id=?', (lid,))
    classes.give_plan(c, lid, _pt, T - timedelta(days=10), T + timedelta(days=300))
_tc = classes.cards_of(lid)
check(len(_tc) == 2 and all(x['timed'] and not x['has_pool'] and x['leave_ok'] and (x['leave_min'], x['leave_cap']) == (7, 90) for x in _tc),
      '拆成日文、韓文兩張，都是時間制、可請假 7～90 天')
with classes.Tx() as c:
    _tj = next(x for x in _tc if any('日文' in s['name'] for s in x['subjects']))
    _ts = _tj['subjects'][0]['subject_id']
    check(classes.usable_card(c, lid, _ts, T, 500) == (_tj['id'], True), '時間制報到不會因堂數擋下')
    classes.charge(c, _tj['id'], _ts, 3, True)
check(next(x for x in classes.cards_of(lid) if x['id'] == _tj['id'])['free_used'] == 3, '出席照樣累計已上堂數')

print('不限堂數、時間制：每週最多上幾堂（2026-12-28）')
_wu = f"/admin/classes/learner/{lid}/card/{_tj['id']}"
_wrow = lambda: q1('SELECT * FROM cards WHERE id=?', (_tj['id'],))
_wf = lambda n: dict(csrf='tok-amy', plan_name=_tj['plan_name'], start=_wrow()['start_date'], end=_wrow()['end_date'], active='1', week_max=n)
check('每週最多上幾堂' in body(amy.get(_wu)), '方案編輯頁可設定每週堂數')
amy.post(_wu, data=_wf('2'))
check(_wrow()['week_max'] == 2 and '每週最多上 2 堂' in q1("SELECT text FROM logs WHERE learner_id=? AND kind='方案' ORDER BY id DESC", (lid,))['text'], '工作人員設定每週 2 堂，記在異動紀錄')
ro.post(_wu, data=dict(_wf('9'), csrf='tok-ro'))
check(_wrow()['week_max'] == 2, '唯讀人員不能設定')
_mon = T - timedelta(days=T.weekday())
with classes.Tx() as c:
    _wa = [c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, card_id, subject_id, deducted, at) VALUES (?,-9,?,?,?,?,1,'')",
                     (lid, (_mon + timedelta(days=k)).isoformat(), md, _tj['id'], _ts)).lastrowid for k, md in ((0, '線上'), (6, classes.ABSENT_MODE), (7, '線上'))]
    check(classes.week_used(c, _tj['id'], T) == 2 and classes.usable_card(c, lid, _ts, T, 1) == (None, '已達每週 2 堂上限'), '週一到週日算一週、缺課也算，上滿擋下')
    check(classes.usable_card(c, lid, _ts, T + timedelta(days=7), 1) == (_tj['id'], True) and classes.usable_card(c, lid, _ts, T + timedelta(days=7), 2)[0] is None, '下一週重新計算')
    check(classes.usable_card(c, lid, _ts, T, 1, weekly=False)[0] == _tj['id'], '看雲端課程不受每週堂數限制')
    c.execute("UPDATE attendance SET cancelled_at='x' WHERE id=?", (_wa[0],))
    check(classes.usable_card(c, lid, _ts, T, 1) == (_tj['id'], True), '取消報到後可再上')
check('每週最多上 2 堂，本週已上 1 堂' in prof() and '本週已上 1 堂' in body(amy.get(f'/admin/classes/learner/{lid}')), '學生頁與學員頁都看得到')
amy.post(_wu, data=_wf(''))
check(_wrow()['week_max'] is None, '清空＝不限制')
with classes.Tx() as c:
    c.execute('DELETE FROM attendance WHERE course_id=-9')
    _wp = c.execute("INSERT INTO plans (name, grp, months, active, week_max) VALUES ('日韓雙語密集每週3堂','雙修／多科',6,1,3)").lastrowid
    for _s in (sid['N5日文初級班初級一'], next(v for k, v in sid.items() if '韓文' in k)):
        c.execute('INSERT INTO plan_subjects VALUES (?,?,NULL)', (_wp, _s))
    _wl = c.execute("INSERT INTO learners (name, status, created_at) VALUES ('每週學員','active',?)", (classes.now_str(),)).lastrowid
    classes.give_plan(c, _wl, _wp, T, by='x')
check([x['week_max'] for x in classes.cards_of(_wl)] == [3, 3], '方案設定的每週堂數帶到方案卡，拆成兩張各自計算')
with classes.Tx() as c:      # 收回測試資料，不影響後面的檢查
    c.execute('DELETE FROM card_subjects WHERE card_id IN (SELECT id FROM cards WHERE learner_id=?)', (_wl,))
    c.execute('DELETE FROM cards WHERE learner_id=?', (_wl,))
    c.execute('DELETE FROM learners WHERE id=?', (_wl,))
    c.execute('DELETE FROM plan_subjects WHERE plan_id=?', (_wp,))
    c.execute('DELETE FROM plans WHERE id=?', (_wp,))
_pg = prof()
check('一次最少 7 天' in _pg and '剩餘 90 天' in _pg and '時間制' in _pg, '學生頁寫出請假天數與時間制')
check('時間制' in body(amy.get(f'/admin/classes/learner/{lid}')) and '一律開放' in body(amy.get(f"/admin/classes/learner/{lid}/card/{_tj['id']}"))
      and '時間制' in body(amy.get('/admin/classes/plans?q=雙語密集')), '後台學員頁、方案編輯、方案清單標時間制')
def _ask(a, n, why):
    r = stu.post(f'/classes/{st_id}/leave', data=dict(csrf=tok, start=(T + timedelta(days=a)).isoformat(),
                 end=(T + timedelta(days=a + n - 1)).isoformat(), reason=why), follow_redirects=True)
    return q1('SELECT * FROM leaves WHERE reason=?', (why,)), body(r)
_l, _b = _ask(100, 6, '六天')
check(not _l and '最少 7 天' in _b, '請 6 天擋下')
_l, _b = _ask(100, 91, '九十一天')
check(not _l and '最多 90 天' in _b, '請 91 天擋下')
check(_ask(200, 90, '九十天')[0], '請 90 天可以')
check(not _ask(100, 7, '超過合計')[0], '合計已滿 90 天，再請 7 天擋下')
with classes.Tx() as c:
    c.execute("DELETE FROM leaves WHERE reason='九十天'")
_l, _b = _ask(100, 7, '七天')
check(_l, '請 7 天可以')
check(not _ask(103, 7, '重疊')[0], '日期重疊的請假擋下')
amy.post('/admin/classes/leaves', data=dict(csrf='tok-amy', id=_l['id'], action='approve'))
_new = {x['id']: x for x in classes.cards_of(lid)}
check(all(classes.pdate(_new[x['id']]['end_date']) - classes.pdate(x['end_date']) == timedelta(days=7) and _new[x['id']]['makeup_until'] > x['makeup_until']
          for x in _tc), '核准 7 天，日文、韓文兩張結束日都延後 7 天、補課期限跟著往後')
print('算時間的方案停課補課：延一週、停的課一次扣幾堂就補幾堂，到期後不另給補課期間（2026-12-24）')
def _tcard():
    return next(x for x in classes.cards_of(lid) if x['id'] == _tj['id'])
_t0 = _tcard()
check(_t0['by_time'] and _t0['makeup_until'] == _t0['end_date'], '算時間的方案到期後沒有另外的補課期間')
_tco = q1('SELECT id FROM courses WHERE subject_id=? LIMIT 1', (_ts,)) or q1('SELECT id FROM courses LIMIT 1')
_tk = f"{_tco['id']}|{(T - timedelta(days=3)).isoformat()}"
_real = classes.owed_sessions
_fake = dict(learner_id=lid, course=dict(classes.course(_tco['id']), subject_id=_ts, deduct=1), day=(T - timedelta(days=3)).isoformat(), reason='國定假日', kind='全校停課',
             status='owed', month_n=3, counted=True, status_label='待處理', note='', by='', future=False)
classes.owed_sessions = lambda l=None, *a, **k: [dict(_fake)] if l in (None, lid) else []
_tg = next(g for g in classes.stop_records(lid) if g['card'] and g['card']['id'] == _tj['id'])
check(_tg['suggest'] == 7 and _tg['suggest_n'] == 1, '停課一週：建議延 7 天，一次扣 1 堂的課補 1 堂')
_two = dict(_fake, course=dict(_fake['course'], id=99999, deduct=2))
_tg = lambda *rows: next(g for g in classes.stop_records(lid, [dict(x) for x in rows]) if g['card'] and g['card']['id'] == _tj['id'])
check([(x['suggest'], x['suggest_n']) for x in (_tg(_two), _tg(_fake, _two), _tg(_fake, dict(_two, counted=False)), _tg(dict(_fake, status='extended'), _two))] == [(7, 2), (7, 3), (7, 1), (0, 2)],
      '扣 2 堂的課補 2 堂；同一週兩門課堂數相加、天數不重複；不符合的不算；那週已延過的只補堂數')
_fake['course']['deduct'] = 2
_lp = body(amy.get(f'/admin/classes/learner/{lid}'))
check('延長期間可上 <b>2 堂</b>' in _lp and 'name="lessons" value="2"' in _lp, '學員頁先填好天數與堂數')
_te = q1('SELECT end_date FROM cards WHERE id=?', (_tj['id'],))['end_date']
with classes.Tx() as c:      # 總表只列快到期的方案
    c.execute('UPDATE cards SET end_date=? WHERE id=?', ((T + timedelta(days=10)).isoformat(), _tj['id']))
check('延長期間可上 2 堂' in body(amy.get('/admin/classes/stop-records')), '總表列出可上堂數')
with classes.Tx() as c:
    c.execute('UPDATE cards SET end_date=? WHERE id=?', (_te, _tj['id']))
_z = zones()
check('>確認中</span>' in _z and '將補課' not in _z and '停課一週，期限延長 7 天，並補回停掉的堂數' in _z and '一次扣 1 堂的英文課補 1 堂' in _z, '學生端：判斷前標「確認中」、不寫這一筆補幾堂幾天，上方說明規則')
_fake.update(status='extended', note='延長 7 天、可上 2 堂（內部原因）')
check('>可以補課</span>' in zones() and '延長 7 天、可上 2 堂' in zones() and '內部原因' not in zones(), '學生端：同意後寫實際延長天數與堂數')
_fake.update(status='waived', note='內部備註不外流', month_n=1, counted=False)
check('不延期原因：當月出席 1 次，未滿 3 次' in zones() and '內部備註不外流' not in zones(), '學生端：不延期寫明原因，工作人員的備註不顯示')
classes.owed_sessions = _real
amy.post(f'/admin/classes/learner/{lid}', data=dict(csrf='tok-amy', action='stop_extend', card=_tj['id'], rec=_tk, days='7', lessons='2'))
_t1 = _tcard()
_oe = classes.pdate(_t0['end_date'])
check(classes.pdate(_t1['end_date']) == _oe + timedelta(days=7) and _t1['stop_from'] == _t0['end_date'] and _t1['stop_n'] == 2 and _t1['stop_left'] == 2
      and _t1['makeup_until'] == _t1['end_date'], '確認後結束日延 7 天、延長期間可上 2 堂、沒有多出補課期間')
with classes.Tx() as c:
    check(classes.usable_card(c, lid, _ts, _oe, 500) == (_tj['id'], True), '原本的期間內照舊不限堂數')
    check(classes.usable_card(c, lid, _ts, _oe + timedelta(days=3), 2)[1] is True and classes.usable_card(c, lid, _ts, _oe + timedelta(days=3), 3) == (None, '停課補課堂數不足'),
          '延長的那一週只能上 2 堂')
    check(classes.usable_card(c, lid, _ts, _oe + timedelta(days=8), 1)[0] is None, '延長期間過了就結束')
_dco = dict(classes.course(_tco['id']), subject_id=_ts, deduct=1)
with classes.Tx() as c:
    _r = [classes.check_in(c, lid, _dco, _oe + timedelta(days=i), '線上') for i in (1, 2, 3)]
check([x[0] for x in _r] == [True, True, False] and _tcard()['stop_left'] == 0, '補課那週報到 2 堂後，第 3 堂擋下')
check(q1("SELECT 1 FROM logs WHERE learner_id=? AND text LIKE '%停課補課，剩 0 堂%'", (lid,)), '扣堂紀錄寫出停課補課剩幾堂')
check('停課補課：' in prof() and body(amy.get(f"/admin/classes/learner/{lid}/card/{_tj['id']}")).count('停課補課'), '學生頁、方案編輯頁顯示停課補課堂數')
with classes.Tx() as c:
    for a_ in c.execute('SELECT id FROM attendance WHERE card_id=? AND day>? AND cancelled_at IS NULL', (_tj['id'], _t0['end_date'])).fetchall():
        classes.cancel_check_in(c, a_['id'])
check(_tcard()['stop_left'] == 2, '取消報到後補課堂數回來')
with classes.Tx() as c:
    classes.shift_card_end(c, _tj['id'], 7)
check(_tcard()['stop_from'] == (_oe + timedelta(days=7)).isoformat(), '還沒進入延長期間就請假：不限堂數的時間跟著往後')
_ce = _tcard()
_form = dict(csrf='tok-amy', plan_name=_ce['plan_name'], start=_ce['start_date'], end=_ce['end_date'], makeup_end='', active='1', reason='測試')
amy.post(f"/admin/classes/learner/{lid}/card/{_tj['id']}", data=dict(_form, stop_from=_ce['stop_from'], stop_n='4'))
check(_tcard()['stop_n'] == 4 and _tcard()['stop_from'] == _ce['stop_from'], '方案編輯頁可改補課堂數')
amy.post(f"/admin/classes/learner/{lid}/card/{_tj['id']}", data=dict(_form, stop_from='', stop_n='4'))
check(_tcard()['stop_from'] is None and _tcard()['stop_left'] is None, '清空日期＝取消停課補課堂數')
with classes.Tx() as c:
    c.execute('UPDATE cards SET end_date=? WHERE id=?', (_t0['end_date'], _tj['id']))
    c.execute('DELETE FROM owed_marks WHERE learner_id=?', (lid,))
check(not classes.is_timed('英/韓密集班9H/W(6M)') and not classes.is_timed('日文密集班1W/6堂(6M)'), '其他密集班照舊')
print('多益、雅思、托福不限堂數：3 個月請假 7～30 天，6、12 個月 7～90 天（2026-12-24）')
def _only(name, days):
    with classes.Tx() as c:
        c.execute('UPDATE cards SET active=0 WHERE learner_id=?', (lid,))
        pid = c.execute('SELECT id FROM plans WHERE name=?', (name,)).fetchone()['id']
        cid = classes.give_plan(c, lid, pid, T - timedelta(days=5), T + timedelta(days=days - 6))
    x = next(x for x in classes.cards_of(lid) if x['id'] == cid)
    _tc.append(x)
    return x, classes.leave_range(classes.cards_of(lid))
check(_only('IELTS 6M保證班', 181)[1] == (7, 90) and _only('IELTS 6M保證班', 365)[1] == (7, 90), '6 個月、12 個月雅思 7～90 天')
check(_only('TF3M保證班', 91)[1] == (7, 30), '3 個月托福 7～30 天')
check(_only('IELTS3M', 91)[1] == (0, 0) and _only('TE全方位192堂+IELTS一期', 365)[1] == (0, 0),
      '限堂數的雅思、多益方案附雅思不套用')
check(_only('英日韓3修(限內部點選使用)', 365)[1] == (7, 90) and not _tc[-1]['by_time'], '三修不限堂數：可請假 7～90 天，停課補課規則不變（2026-12-28 非扣堂制都可請假）')
check(_only('TE全方位3M(不限)', 91)[1] == (7, 30), '3 個月多益不限堂數 7～30 天')
check(_only('TE全方位6M不限', 181)[1] == (7, 90) and _only('TE全方位12M不限', 365)[1] == (7, 90), '6、12 個月多益不限堂數 7～90 天')
_only('TE/JP雙修(24M)', 730)
check(all(x['leave_always'] and x['leave_cap'] == 90 for x in classes.cards_of(lid)) and len(classes.cards_of(lid)) == 2, 'TE/JP 雙修兩張一起算')
check(_only('TE全方位96堂', 181)[1] == (0, 0), '多益堂數制不套用')
_x, _rg = _only('IELTS 3M保證班', 91)
check(_rg == (7, 30), '3 個月雅思 7～30 天')
check('一次最少 7 天' in prof() and '合計最多 30 天' in prof() and '剩餘 30 天' in prof(), '學生有申請請假區並寫出天數')
_l, _b = _ask(45, 31, '雅思三十一天')
check(not _l and '最多 30 天' in _b, '3 個月方案請 31 天擋下')
_l, _b = _ask(45, 30, '雅思三十天')
check(_l and _l['status'] == 'pending' and '雅思三十天' in body(amy.get('/admin/classes/leaves')), '申請後待審核，工作人員看得到')
check(q1('SELECT end_date FROM cards WHERE id=?', (_x['id'],))['end_date'] == _x['end_date'], '核准前結束日不變')
amy.post('/admin/classes/leaves', data=dict(csrf='tok-amy', id=_l['id'], action='approve'))
_y = next(x for x in classes.cards_of(lid) if x['id'] == _x['id'])
check(classes.pdate(_y['end_date']) - classes.pdate(_x['end_date']) == timedelta(days=30), '核准 30 天，結束日延後 30 天')
_l2, _b = _ask(110, 25, '雅思第二次')
check(not _l2 and '請假天數已用完（合計最多 30 天）' in _b and '送出申請' not in prof(), '3 個月方案合計 30 天，用完不能再請')
check(classes.leave_range(classes.cards_of(lid)) == (7, 30), '請假延長後仍算 3 個月方案')
check('合計最多 30 天' in body(amy.get('/admin/classes/plans?q=IELTS 3M')), '方案清單標請假天數')

print('請假合計：最多 90 天、剩餘天數、核准後自動延長（2026-12-30）')
_card = lambda: next(x for x in classes.cards_of(lid) if x['id'] == _six['id'])
_num = lambda: (_card()['leave_used'], _card()['leave_wait'], _card()['leave_left'])
_do = lambda lv, act, **k: body(amy.post('/admin/classes/leaves', data=dict(dict(csrf='tok-amy', id=lv['id'], action=act), **k), follow_redirects=True))
_edate = lambda: classes.pdate(_card()['end_date'])
with classes.Tx() as c:
    c.execute("DELETE FROM leaves WHERE reason='雅思三十天'")
    _hold = [r['id'] for r in c.execute("SELECT id FROM leaves WHERE learner_id=? AND status='approved'", (lid,))]      # 前面其他方案的請假先收起來，日期才不會重疊
    c.executemany("UPDATE leaves SET status='cancelled' WHERE id=?", [(i,) for i in _hold])
_six = _only('TE全方位6M不限', 181)[0]
_e0 = _edate()
check(_num() == (0, 0, 90) and '剩餘 90 天' in prof(), '還沒請過：剩餘 90 天')
check(not _ask(10, 6, '合計六天')[0] and not _ask(10, 91, '合計九十一天')[0], '少於 7 天、超過 90 天都擋下')
_a, _ = _ask(10, 60, '合計甲')
check(_a and _num() == (0, 60, 30) and _edate() == _e0 and '待審核 60 天' in prof(), '送出後先保留天數，核准前期限不變')
_adm = body(amy.get('/admin/classes/leaves'))
check('合計甲' in _adm and (_e0 + timedelta(days=60)).isoformat() in _adm, '審核頁列出核准後的結束日')
_x31, _b = _ask(80, 31, '合計乙太長')
check(not _x31 and '剩餘可請假 30 天' in _b, '待審核加上新申請超過 90 天擋下')
_do(_a, 'reject', reply='日期有誤')
check(_num() == (0, 0, 90) and _edate() == _e0, '退回：不延長、天數退回')
_a, _ = _ask(10, 60, '合計丙')
_b = _do(_a, 'approve')
check('方案期限已自動延長' in _b and _num() == (60, 0, 30) and _edate() - _e0 == timedelta(days=60), '核准後自動延長 60 天、剩餘 30 天')
_do(_a, 'approve')
check(_edate() - _e0 == timedelta(days=60), '重複按核准不會再延長')
_lp = body(amy.get(f'/admin/classes/learner/{lid}'))
check('剩餘 30 天' in _lp and '已請 60 天' in _lp and '剩餘 30 天' in prof(), '後台學員頁與學生請假頁都顯示剩餘天數')
check([(p['left'], p['short']) for p in classes.leave_people() if p['id'] == lid] == [(30, '')], '請假專區的剩餘天數相同')
_b = _key(amy, 80, 31, lid, '合計代請')
check('剩餘可請假 30 天' in _b and _num() == (60, 0, 30), '工作人員代請一樣算合計')
_key(amy, 80, 25, lid, '合計代請')
check(_num() == (85, 0, 5) and '剩餘可請假 5 天，不足一次最少 7 天' in prof(), '剩 5 天：說明不足最少天數、不能再請')
check('不足一次最少 7 天' in _key(amy, 120, 7, lid, '合計再請'), '剩餘不足時工作人員也擋下')
_do(q1("SELECT * FROM leaves WHERE reason='合計代請' AND status='approved'"), 'cancel')
check(_num() == (60, 0, 30) and _edate() - _e0 == timedelta(days=60), '取消請假：天數退回、期限扣回')
with classes.Tx() as c:
    c.execute("INSERT INTO old_extends (learner_id, card_id, old_id, kind, days, status) VALUES (?,?,'t1','leave',10,'extended')", (lid, _six['id']))
    c.execute("INSERT INTO old_extends (learner_id, card_id, old_id, kind, days, status) VALUES (?,?,'t2','auto',5,'pending')", (lid, _six['id']))
_sc = lambda: next(x for x in classes.student_cards(lid) if x['id'] == _six['id'])['end_date']
check(_num() == (70, 0, 20), '舊系統請過的假也算進合計')
_s0 = classes.pdate(_sc())
_a, _ = _ask(80, 7, '合計丁')
_do(_a, 'approve')
check(classes.pdate(_sc()) - _s0 == timedelta(days=7) and _edate() - classes.pdate(_sc()) == timedelta(days=5), '學生端期限一起延長，舊系統待判斷的天數不放行')
with classes.Tx() as c:      # 上線前就待審核、超過剩餘天數的：只延到剩餘天數
    c.execute("INSERT INTO leaves (learner_id, start, end, reason, at) VALUES (?,?,?,'合計舊申請',?)", (lid, (T + timedelta(days=100)).isoformat(), (T + timedelta(days=139)).isoformat(), classes.now_str()))
import leave_over_limit  # noqa: E402
check([x[0] for x in leave_over_limit.run(classes, out=lambda *_: None)] == [lid], '核對程式列得出超過合計上限的學員')
check('僅延長 13 天' in body(amy.get('/admin/classes/leaves')), '超過剩餘天數的舊申請標出來')
_e1 = _edate()
_do(q1("SELECT * FROM leaves WHERE reason='合計舊申請'"), 'approve')
check(_edate() - _e1 == timedelta(days=13) and _num()[2] == 0 and '請假天數已用完（合計最多 90 天）' in prof(), '核准時最多延到合計 90 天')
with classes.Tx() as c:
    c.execute("DELETE FROM old_extends WHERE old_id IN ('t1','t2')")
    c.execute("DELETE FROM leaves WHERE reason LIKE '合計%'")
    c.executemany("UPDATE leaves SET status='approved' WHERE id=?", [(i,) for i in _hold])
with classes.Tx() as c:
    for x in _tc:
        c.execute('DELETE FROM card_subjects WHERE card_id=?', (x['id'],))
        c.execute('DELETE FROM cards WHERE id=?', (x['id'],))
    c.execute("DELETE FROM leaves WHERE reason IN ('七天','九十天','雅思三十天','雅思第二次')")
    for i in _old:
        c.execute('UPDATE cards SET active=1 WHERE id=?', (i,))
print('CSV 匯入')
csv_text = ('學號,姓名,電子郵件,手機,校區,負責專員,報名班別,方案,方案開始日,方案結束日,各科剩餘堂數\n'
            'T900,匯入學員,imp@example.com,0900,台北,小美,TE,TE全方位96堂(6M)*,2026-11-01,2027-04-30,"Conversation 5、Writng 7"\n'
            'T901,錯誤學員,,,火星校,,,不存在方案,2026-11-01,,\n')
r = amy.post('/admin/classes/learners/import', data=dict(csrf='tok-amy', text=csv_text, commit='0'))
check(r.status_code == 200 and '可匯入' in body(r) and '不存在' in body(r), '先檢查：正確的可匯入、錯的列出原因')
check(not q1("SELECT 1 FROM learners WHERE email='imp@example.com'"), '檢查時不寫入')
amy.post('/admin/classes/learners/import', data=dict(csrf='tok-amy', text=csv_text, commit='1'))
il = q1("SELECT * FROM learners WHERE email='imp@example.com'")
ic = il and q1('SELECT * FROM cards WHERE learner_id=?', (il['id'],))
check(il and il['branch'] == '台北站前校' and ic and ic['end_date'] == '2027-04-30', '匯入學員與方案（校區簡稱轉全名）')
check(ic and q1('SELECT quota FROM card_subjects WHERE card_id=? AND subject_id=?', (ic['id'], sid['Writing']))['quota'] == 7,
      '匯入各科剩餘堂數（舊系統的 Writng 拼法也認得）')
icards = [x for x in classes.cards_of(il['id']) if x['id'] == ic['id']] if ic else []
check(icards and icards[0]['has_pool'] and icards[0]['total_left'] >= 12, '匯入的各科堂數加總成總堂數池')
amy.post('/admin/classes/learners/import', data=dict(csrf='tok-amy', text=csv_text, commit='1'))
check(q1("SELECT COUNT(*) n FROM learners WHERE email='imp@example.com'")['n'] == 1 and
      q1('SELECT COUNT(*) n FROM cards WHERE learner_id=?', (il['id'],))['n'] == 1, '重複匯入不會重複建立學員與方案')
csv_raw = ('學號,姓名,電子郵件,手機,校區,負責專員,報名班別,方案,方案開始日,方案結束日,各科剩餘堂數,來源系統,舊系統編號,原購買堂數\n'
           'T902,原始資料學員,raw@example.com,0911,台北,,TE,TE全方位96堂(6M)*,2026-11-01,,"Conversation 3、Grammar 4",BrainBox,BB-777,96\n')
amy.post('/admin/classes/learners/import', data=dict(csrf='tok-amy', text=csv_raw, commit='0'))
check(not q1("SELECT 1 FROM import_records WHERE legacy_no='BB-777'"), '先檢查時不寫匯入紀錄')
amy.post('/admin/classes/learners/import', data=dict(csrf='tok-amy', text=csv_raw, commit='1'))
irw = q1("SELECT * FROM import_records WHERE legacy_no='BB-777'")
check(irw and irw['bought'] == '96' and irw['left_total'] == 7 and irw['origin'] == 'BrainBox' and irw['card_id']
      and json.loads(irw['raw'])['原購買堂數'] == '96', '匯入時記下舊系統編號、原購買堂數、匯入時剩餘堂數與整列原文')
lp = body(amy.get(f"/admin/classes/learner/{irw['learner_id']}")) if irw else ''
check('舊系統匯入紀錄' in lp and 'BB-777' in lp and '共 7 堂' in lp, '學員頁顯示舊系統匯入紀錄')
check(bool(re.search(r'<b>舊系統匯入</b><span>\d+ 筆</span>', lp)) and '<dialog class="cx-card lr-dlg" id="imports"' in lp, '舊系統匯入紀錄收在方塊裡，方塊有筆數')
check(q1("SELECT COUNT(*) n FROM import_records WHERE learner_id=?", (il['id'],))['n'] == 2, '沒有新欄位的舊格式照樣匯入，每次匯入各記一筆')

print('兩個舊系統的學員整合（來源系統、臨時報到、列印點名單）')
csv2 = ('學號,姓名,電子郵件,手機,校區,負責專員,報名班別,方案,方案開始日,方案結束日,各科剩餘堂數,來源系統\n'
        'T900,匯入學員,imp@example.com,0900,台北,小美,TE,,,,,BrainBox\n')
amy.post('/admin/classes/learners/import', data=dict(csrf='tok-amy', text=csv2, commit='1'))
csv3 = csv2.replace('BrainBox', '舊系統')
r = amy.post('/admin/classes/learners/import', data=dict(csrf='tok-amy', text=csv3, commit='0'))
check('自動合併成同一人' in body(r), '另一個舊系統也有同一位學員：檢查時說明會合併')
amy.post('/admin/classes/learners/import', data=dict(csrf='tok-amy', text=csv3, commit='1'))
check(q1("SELECT origin FROM learners WHERE email='imp@example.com'")['origin'] == 'BrainBox＋舊系統'
      and q1("SELECT COUNT(*) n FROM learners WHERE email='imp@example.com'")['n'] == 1, '兩個系統都有的學員合併成一人，來源記成兩個系統')
check('BrainBox＋舊系統' in body(amy.get(f"/admin/classes/learner/{il['id']}")), '學員頁顯示資料來源')
check(not q1('SELECT 1 FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (il['id'], c_conv)), '（前提）匯入學員沒有選 Conversation 課')
check(any(x['id'] == il['id'] and x['origin'] for x in amy.get('/admin/classes/api/learners?q=T900').get_json()), '點名頁搜尋學員找得到匯入的學員')
r = amy.post(f'/admin/classes/roll/{c_conv}', data=dict(csrf='tok-amy', action='walkin', walk_lid=il['id'], walk_mode='線上', day=day), follow_redirects=True)
wa = q1('SELECT * FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND cancelled_at IS NULL', (il['id'], c_conv, day))
check(wa and wa['deducted'] == 1 and '已為 匯入學員 報到' in body(r), '名單上找不到的學員：搜尋後臨時報到並從自己的方案扣堂')
check('臨時報到' in body(r) and not q1('SELECT 1 FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (il['id'], c_conv)),
      '臨時報到列在點名頁，未勾選時不會加入這門課')
pr = body(amy.get(f'/admin/classes/roll/{c_conv}/print?day={day}'))
check('點名單' in pr and '匯入學員' in pr and '臨時報到' in pr and '簽到' in pr, '列印點名單：選課學員＋臨時報到在同一份名單')
amy.post(f'/admin/classes/roll/{c_conv}', data=dict(csrf='tok-amy', action='cancel', att=wa['id'], day=day))
check(not q1('SELECT 1 FROM attendance WHERE id=? AND cancelled_at IS NULL', (wa['id'],)), '臨時報到可以取消')
amy.post(f'/admin/classes/roll/{c_conv}', data=dict(csrf='tok-amy', action='walkin', walk_lid=il['id'], walk_mode='線上', walk_enroll='1', day=day))
check(q1('SELECT 1 FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (il['id'], c_conv)), '勾選「同時加入這門課」後，學員加入課程')

print('舊系統學員（只轉移資料、點名頁專門扣舊系統堂數）')
lcsv = ('學號,姓名,手機,電子郵件,校區,方案,剩餘堂數,到期日,備註,來源系統\n'
        'OLD01,舊系統小華,0911222333,,台北站前校,多益 48 堂,3,2099-12-31,,最舊系統\n'
        'OLD02,舊系統過期,0911222444,,台北站前校,,5,2020-01-01,,最舊系統\n'
        ',缺名字列,,,,,abc,,,最舊系統\n')
r = amy.post('/admin/classes/legacy', data=dict(csrf='tok-amy', text=lcsv, commit='0'))
check(r.status_code == 200 and '不是數字' in body(r) and not q1("SELECT 1 FROM legacy_learners WHERE student_no='OLD01'"),
      '先檢查：列出有問題的列，檢查時不寫入')
amy.post('/admin/classes/legacy', data=dict(csrf='tok-amy', text=lcsv, commit='1'))
og = q1("SELECT * FROM legacy_learners WHERE student_no='OLD01'")
ox = q1("SELECT * FROM legacy_learners WHERE student_no='OLD02'")
check(og and og['lessons_left'] == 3 and ox, '匯入舊系統學員與剩餘堂數')
amy.post('/admin/classes/legacy', data=dict(csrf='tok-amy', text=lcsv, commit='1'))
check(q1("SELECT COUNT(*) n FROM legacy_learners WHERE student_no='OLD01'")['n'] == 1, '重複匯入不會多一筆')
check(not q1("SELECT 1 FROM learners WHERE name='舊系統小華'"), '舊系統學員不會變成新系統學員（不用選課）')
check('舊系統小華' in body(amy.get('/admin/classes/legacy')) and '舊系統小華' in body(amy.get(f"/admin/classes/legacy/{og['id']}")),
      '舊系統學員列表與個人頁')
js = amy.get('/admin/classes/api/legacy?q=OLD01').get_json()
check(js and js[0]['id'] == og['id'] and js[0]['phone'] == '333' and js[0]['left'] == 3, '點名頁搜尋舊系統學員（電話只露末三碼）')
check('舊系統學員扣課' in body(amy.get(f'/admin/classes/roll/{c_conv}?day={day}')), '點名頁有「舊系統學員扣課」區')
check('href="/admin/classes/legacy"' in body(amy.get(f'/admin/classes/roll/{c_conv}?day={day}')), '點名頁可進入舊系統學員名單')
r = amy.post(f'/admin/classes/roll/{c_conv}', data=dict(csrf='tok-amy', action='legacy', legacy_id=og['id'], legacy_amount='1', day=day),
             follow_redirects=True)
check(q1('SELECT lessons_left FROM legacy_learners WHERE id=?', (og['id'],))['lessons_left'] == 2 and '舊系統小華' in body(r),
      '扣舊系統學員一堂（3 → 2），點名頁列出今日已扣')
amy.post(f'/admin/classes/roll/{c_conv}', data=dict(csrf='tok-amy', action='legacy', legacy_id=og['id'], legacy_amount='1', day=day))
check(q1('SELECT lessons_left FROM legacy_learners WHERE id=?', (og['id'],))['lessons_left'] == 2, '同一堂不會重複扣')
amy.post(f'/admin/classes/roll/{c_conv}', data=dict(csrf='tok-amy', action='legacy', legacy_id=ox['id'], legacy_amount='1', day=day))
check(q1('SELECT lessons_left FROM legacy_learners WHERE id=?', (ox['id'],))['lessons_left'] == 5, '已到期的舊系統學員擋下不扣')
check(not q1('SELECT 1 FROM attendance WHERE course_id=? AND day=? AND cancelled_at IS NULL AND learner_id NOT IN (SELECT id FROM learners)',
             (c_conv, day)), '舊系統扣課不會寫進新系統出席')

print('實體簽到表（依選課與近期出席抓名單，可即時增刪後列印）')
past = (T - timedelta(days=7)).isoformat()
with classes.Tx() as cx:
    cx.execute('INSERT INTO attendance (learner_id, course_id, day, mode, deducted, at, by) VALUES (?,?,?,?,0,?,?)',
               (lid, c_conv, past, '台北站前校', classes.now_str(), 'test'))
r = amy.get(f'/admin/classes/signsheets?day={day}')
check(r.status_code == 200 and '測試會話' in body(r), '實體簽到表頁列出當天有實體上課的課程')
check('實體簽到表' in body(amy.get('/admin/classes/timetable', follow_redirects=True)), '課表有「實體簽到表」入口')
co_ = classes.course(c_conv)
names = [x['name'] for x in classes.sign_default(co_, T)]
lname = q1('SELECT name FROM learners WHERE id=?', (lid,))['name']
check(lname in names and '舊系統小華' in names, '自動名單：近期來上實體課的學員＋今天扣過的舊系統學員')
r = amy.get(f'/admin/classes/sign/{c_conv}?day={day}')
check(r.status_code == 200 and '舊系統小華' in body(r), '簽到表編輯頁')
items = [dict(kind='o', ref=og['id'], name='舊系統小華', sub='OLD01', why='舊系統'), dict(kind='f', name='現場來的同學', sub='', why='')]
amy.post(f'/admin/classes/sign/{c_conv}?day={day}', data=dict(csrf='tok-amy', action='save', items=json.dumps(items, ensure_ascii=False)))
pr = body(amy.get(f'/admin/classes/sign/{c_conv}/print?day={day}'))
check('現場來的同學' in pr and '舊系統小華' in pr and lname not in pr and '簽名' in pr, '刪掉、加人後存檔，列印照修改後的名單')
amy.post(f'/admin/classes/sign/{c_conv}?day={day}', data=dict(csrf='tok-amy', action='reset'))
check(lname in body(amy.get(f'/admin/classes/sign/{c_conv}/print?day={day}')), '重新抓名單回到自動名單')
r = amy.post(f'/admin/classes/roll/{c_conv}', data=dict(csrf='tok-amy', action='legacy_cancel',
             cid=q1("SELECT id FROM legacy_charges WHERE legacy_id=? AND kind='charge' AND cancelled_at IS NULL", (og['id'],))['id'], day=day))
check(q1('SELECT lessons_left FROM legacy_learners WHERE id=?', (og['id'],))['lessons_left'] == 3, '取消舊系統扣課，堂數補回')

print('測試學員（一鍵建立、刪除）')
real = q1("SELECT COUNT(*) n FROM learners WHERE created_by<>'測試資料'")['n']
amy.post('/admin/classes/settings', data=dict(csrf='tok-amy', kind='test', action='make'))
check(q1("SELECT COUNT(*) n FROM learners WHERE created_by='測試資料'")['n'] == 0, '一般工作人員不能建立測試學員（限管理者）')
r = boss.post('/admin/classes/settings', data=dict(csrf='tok-boss', kind='test', action='make'), follow_redirects=True)
tl = q('SELECT * FROM learners WHERE created_by=?', ('測試資料',))
check(len(tl) == 5 and '已建立 5 位測試學員' in body(r), '建立 5 位測試學員')
check(all(classes.cards_of(x['id']) and classes.cards_of(x['id'])[0]['state'] == 'on' for x in tl), '每位測試學員都有一張使用中的方案')
check(sum(q1('SELECT COUNT(*) n FROM enrollments WHERE learner_id=?', (x['id'],))['n'] for x in tl) >= 5, '測試學員已選課')
check(all(not x['email'] for x in tl), '測試學員沒有電子郵件，不會送 AI學習系統開通申請')
html = body(amy.get('/admin/classes/learners'))
check('測試學員A' in html and '>測試<' in html, '學員列表標出測試學員')
boss.post('/admin/classes/settings', data=dict(csrf='tok-boss', kind='test', action='make'))
check(q1("SELECT COUNT(*) n FROM learners WHERE created_by='測試資料'")['n'] == 5, '再按一次不會重複建立')
ro.post('/admin/classes/settings', data=dict(csrf='tok-ro', kind='test', action='remove'))
check(q1("SELECT COUNT(*) n FROM learners WHERE created_by='測試資料'")['n'] == 5, '唯讀人員不能刪除測試學員')
# 試點名一位測試學員再刪除
tco = q1('SELECT course_id FROM enrollments WHERE learner_id=?', (tl[0]['id'],))
boss.post('/admin/classes/settings', data=dict(csrf='tok-boss', kind='test', action='remove'))
check(q1("SELECT COUNT(*) n FROM learners WHERE created_by='測試資料'")['n'] == 0 and
      q1('SELECT COUNT(*) n FROM cards WHERE learner_id=?', (tl[0]['id'],))['n'] == 0 and
      q1('SELECT COUNT(*) n FROM enrollments WHERE learner_id=?', (tl[0]['id'],))['n'] == 0, '一鍵刪除測試學員與方案、選課')
check(q1("SELECT COUNT(*) n FROM learners WHERE created_by<>'測試資料'")['n'] == real, '真實學員不受影響')

print('示範帳號（給主管的分享連結）')
anon = app.test_client()
check(anon.get('/dashboard/1').status_code == 200, '/dashboard/1 照常')
r = anon.get('/classes/1')
check(r.status_code == 200 and '測試帳號' in body(r), '/classes/1 有示範資料')
demo = q1('SELECT * FROM learners WHERE student_id=1')
if demo:
    dc = q1('SELECT course_id FROM enrollments WHERE learner_id=? LIMIT 1', (demo['id'],))
    check(demo['status'] == 'demo', '示範學員標成 demo')
    if dc:
        check('測試帳號' not in body(amy.get(f"/admin/classes/roll/{dc['course_id']}")), '示範學員不會出現在點名單')
    check('測試帳號' not in body(amy.get('/admin/classes/learners?status=')), '示範學員不會出現在學員列表')

print('報名班別用選的、週數可調整')
r = amy.get('/admin/classes/learner/new')
check('name="plan_id"' in body(r) and 'name="unit"' in body(r), '新增學員頁可以選班別與期間')
r = amy.post('/admin/classes/learner/new', data=dict(csrf='tok-amy', name='週數學員', email='weeks@example.com', status='active',
                                                     plan_id=tp['id'], start=T.isoformat(), len='10', unit='w'))
wl = q1("SELECT * FROM learners WHERE email='weeks@example.com'")
wc = wl and q1('SELECT * FROM cards WHERE learner_id=?', (wl['id'],))
check(r.status_code == 302 and wc and wc['end_date'] == (T + timedelta(days=69)).isoformat() and wl['class_note'] == '測試方案',
      '建立學員時選班別、期間 10 週：結束日＝開始日＋70 天－1，班別記在學員資料')
amy.post(f"/admin/classes/learner/{wl['id']}", data=dict(csrf='tok-amy', action='add_plan', plan_id=tp['id'], start=T.isoformat(), len='', end=''))
cs2 = q('SELECT * FROM cards WHERE learner_id=? ORDER BY id', (wl['id'],))
check(len(cs2) == 2 and cs2[1]['end_date'] == (classes.add_months(T, 3) - timedelta(days=1)).isoformat(), '期間留空＝依班別設定（3 個月）')
amy.post(f"/admin/classes/learner/{wl['id']}", data=dict(csrf='tok-amy', action='add_plan', plan_id=tp['id'], start=T.isoformat(), len='5', unit='w',
                                                         end=(T + timedelta(days=40)).isoformat()))
cs3 = q('SELECT * FROM cards WHERE learner_id=? ORDER BY id', (wl['id'],))
check(cs3[-1]['end_date'] == (T + timedelta(days=40)).isoformat(), '結束日有填時以結束日為準')
r = amy.post('/admin/classes/learner/new', data=dict(csrf='tok-amy', name='未選班別', status='active'))
check(r.status_code == 302 and not q1("SELECT 1 FROM cards c JOIN learners l ON l.id=c.learner_id WHERE l.name='未選班別'"), '不選班別也能建立學員')

print('雲端課程（依科目、第幾回；每回第一次觀看扣 1 堂）')
import io  # noqa: E402
import re  # noqa: E402
classes.unit_dir = lambda: os.makedirs(os.path.join(tmp, 'class_files'), exist_ok=True) or os.path.join(tmp, 'class_files')
classes.cloud_dir = lambda: os.makedirs(os.path.join(tmp, 'cloud_videos'), exist_ok=True) or os.path.join(tmp, 'cloud_videos')
# 雲端硬碟影片存入系統：不連網，換掉 _drive_open（DRIVE 是硬碟上的檔案：代碼 → (檔名, 內容)；沒有的回登入頁）
DRIVE, _dlog = {}, []


class _DR(io.BytesIO):
    def __init__(self, data, status=200, **h):
        super().__init__(data)
        self.status, self.headers = status, {k.replace('_', '-'): v for k, v in h.items()}


def _drive_fake(url, start=0):
    k = classes.drive_id(url)
    _dlog.append((k, start))
    if k not in DRIVE:
        return _DR(b'<html>Sign in</html>', Content_Type='text/html; charset=utf-8')
    name, data = DRIVE[k]
    cut = data[start:start + 3000] if len(_dlog) < 100 else data[start:]      # 每次只給一段就斷線：檢查接續下載
    return _DR(cut, 206 if start else 200, Content_Type='video/mp4', Content_Length=str(len(data) - start),
               Content_Disposition=f'attachment; filename="{name}"'.encode().decode('latin-1'))


def _drive_wait(vid):
    import time as _tm
    for _i in range(200):
        r = q1('SELECT * FROM cloud_videos WHERE id=?', (vid,))
        if not (r['pull'] or '').startswith('ing:'):
            return r
        _tm.sleep(.05)
    return r


classes._drive_open = _drive_fake
check(amy.get('/admin/classes/cloud').status_code == 200, '工作人員開雲端課程後台')
r = ro.get('/admin/classes/cloud')
check(r.status_code == 200 and 'name="action" value="add"' not in body(r), '唯讀人員看得到、沒有新增表單')
ro.post('/admin/classes/cloud', data=dict(csrf='tok-ro', action='add', subject_id=sid['Conversation'], ep='9', url='https://youtu.be/abcdefghijk'))
check(not q1('SELECT 1 FROM cloud_videos WHERE ep=9'), '唯讀人員不能新增影片')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='add', subject_id=sid['Conversation'], ep='1', title='開場白',
                                           url='https://www.youtube.com/watch?v=abcdefghijk'))
amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'add', 'subject_id': str(sid['Conversation']), 'ep': '2', 'title': '上傳的影片',
                                       'file': (io.BytesIO(b'\x00\x00\x00\x18ftypmp42' + b'0' * 2000), 'lesson.mp4'),
                                       'handout': (io.BytesIO(b'%PDF-1.4 handout'), '第2回講義.pdf')},
         content_type='multipart/form-data')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='add', subject_id=sid['Reading'], ep='1', url='https://drive.google.com/file/d/1AbCdEf123GhIjKl456MnOpQr/view'))
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='add', subject_id=sid['Reading'], ep='2', url='http://bad.example.com/x'))
amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'add', 'subject_id': str(sid['Reading']), 'ep': '3',
                                       'file': (io.BytesIO(b'MZ'), 'virus.exe')}, content_type='multipart/form-data')
hnames = lambda vid: [h['name'] for h in q('SELECT name FROM cloud_handouts WHERE video_id=? ORDER BY id', (vid,))]
hfiles = lambda vid: {h['file'] for h in q('SELECT file FROM cloud_handouts WHERE video_id=?', (vid,))}
v1 = q1("SELECT * FROM cloud_videos WHERE title='開場白'")
v2 = q1("SELECT * FROM cloud_videos WHERE title='上傳的影片'")
vr = q1('SELECT * FROM cloud_videos WHERE subject_id=? AND ep=1', (sid['Reading'],))
check(v1 and v1['kind'] == 'link' and v2 and v2['kind'] == 'file' and v2['size'] > 2000 and os.path.exists(os.path.join(classes.cloud_dir(), v2['file'])),
      '新增影片：貼連結、上傳影片檔')
check(not q1('SELECT 1 FROM cloud_videos WHERE subject_id=? AND ep IN (2, 3)', (sid['Reading'],)), '不是 https 的連結、不是影片的檔案被擋下')
check(classes.embed_of(dict(v1)).startswith('https://www.youtube-nocookie.com/embed/abcdefghijk') and '1AbCdEf123GhIjKl456MnOpQr/preview' in classes.embed_of(dict(vr)),
      'YouTube、Google 雲端硬碟連結轉成內嵌播放')
r = ''.join(body(amy.get(f"/admin/classes/cloud?series={x['series_id']}")) for x in (v1, v2))
check('開場白' in r and '上傳的影片' in r and '雲端課程' in r, '後台列出影片，分頁有「雲端課程」')
check(amy.get(f"/admin/classes/cloud/{v2['id']}/file").status_code == 200, '工作人員可以預覽上傳的影片')
r = stu.get(f'/classes/{st_id}/cloud')
check(r.status_code == 200 and '開場白' in body(r) and '未包含錄影課' not in body(r), '方案沒有勾「可看雲端課程」也看得到方案買的科目')
check(stu.get(f"/classes/{st_id}/cloud/{v1['id']}").status_code == 200, '方案沒有勾「可看雲端課程」也能開影片頁（觀看時扣堂）')
# 依檔名判斷科目與第幾回
subs_ = [dict(id=1, name='N4 進階一'), dict(id=2, name='N4 進階二'), dict(id=3, name='TOEIC Listening')]
check(classes.guess_from_filename('N4進階二_第3回_て形.mp4', subs_)[:2] == (2, 3), '檔名「N4進階二_第3回」判斷科目與回數')
check(classes.guess_from_filename('toeic listening EP05.mp4', subs_)[:2] == (3, 5), '檔名「EP05」不分大小寫判斷')
check(classes.guess_from_filename('N4 進階一 12.mov', subs_)[:2] == (1, 12), '科目名稱後面的數字當第幾回')
check(classes.guess_from_filename('random.mp4', subs_)[:2] == (None, None), '判斷不出來回 None')
r = amy.get('/admin/classes/cloud/guess?name=' + 'Conversation 第7回 自我介紹.mp4')
check(r.get_json()['subject_id'] == sid['Conversation'] and r.get_json()['ep'] == 7, '後台選檔時依檔名帶入科目與回數')
amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'add', 'subject_id': '', 'ep': '',
                                       'file': (io.BytesIO(b'\x00' * 3000), 'Conversation_第8回_問路.mp4')}, content_type='multipart/form-data')
v8 = q1('SELECT * FROM cloud_videos WHERE subject_id=? AND ep=8', (sid['Conversation'],))
check(v8 and v8['fname'] == 'Conversation_第8回_問路.mp4' and '問路' in v8['title'], '沒選科目時依上傳檔名自動上架並記下原始檔名')
_c8 = q1("SELECT series_id FROM cloud_videos WHERE fname='Conversation_第8回_問路.mp4'")['series_id']
_h = body(amy.get(f'/admin/classes/cloud?series={_c8}'))
check('Conversation_第8回_問路.mp4' in _h and 'cl-q' in _h, '後台課程頁列出檔名並有搜尋框')
check('cl-q' in body(stu.get(f'/classes/{st_id}/cloud')), '學生雲端課程有檔名搜尋框')
_ch, _cg = body(stu.get(f'/classes/{st_id}/cloud')), body(stu.get(f'/classes/{st_id}/cloud?grp=英文'))      # 2026-12-30 使用者要求「改成字卡 課程不要直接展開 點進字卡才看得到」
check('class="cl-langs tile-set tk"' in _ch and '<section class="cc-sec">' not in _ch and '<section class="cc-sec" hidden>' in _ch, '錄影課首頁只列語言字卡')
check('class="cl-langs tile-set"' not in _cg and '<section class="cc-sec">' in _cg and 'aria-label="返回"' in _cg and stu.get(f'/classes/{st_id}/cloud?grp=沒有').status_code == 302, '點字卡才列該語言的課程，可返回')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='toggle', id=v8['id']))
with classes.Tx() as c:
    c.execute('UPDATE plans SET can_cloud=1 WHERE id=?', (tp['id'],))
r = stu.get(f'/classes/{st_id}/cloud')
check(r.status_code == 200 and 'cc-card' in body(r) and 'Conversation' in body(r) and 'Reading' in body(r) and '個單元' in body(r),
      '可看雲端課程：一門課一張卡片（以前的影片自動依科目建立課程）')
_ser = q1('SELECT * FROM cloud_series WHERE id=?', (v1['series_id'],))
check(_ser is not None and _ser['subject_id'] == sid['Conversation'] and q1('SELECT series_id FROM cloud_videos WHERE id=?', (v2['id'],))['series_id'] == _ser['id'],
      '同科目沒選課程的單元放進同一門課')
r = stu.get(f"/classes/{st_id}/cloud/c/{_ser['id']}")
check(r.status_code == 200 and '課程內容' in body(r) and '開場白' in body(r) and '第 1 單元' in body(r), '課程頁：右邊列出各單元')
r = stu.get(f"/classes/{st_id}/cloud/{v1['id']}")
check(r.status_code == 200 and 'data-preview="240"' in body(r) and 'data-play=' in body(r) and 'abcdefghijk' not in body(r) and 'cp-gate' in body(r)
      and '免費試看' in body(r) and 'cp-charge' in body(r) and not q1('SELECT 1 FROM cloud_views WHERE video_id=?', (v1['id'],)),
      '還沒看過的 YouTube 單元：前 4 分鐘免費試看（不扣堂），超過時詢問再扣')
with stu.session_transaction() as s:
    _key = s.get('cls_csrf')
_play = f"/classes/{st_id}/cloud/{v1['id']}/play"
r = stu.get(_play, headers={'X-Play': _key})
check(r.status_code == 200 and r.get_json() == dict(video='abcdefghijk', list='') and 'no-store' in r.headers.get('Cache-Control', ''), '按下播放才拿得到 YouTube 影片代碼，不留快取')
check(stu.get(_play).status_code == 403 and stu.get(_play, headers={'X-Play': 'x'}).status_code == 403, '直接打開索取影片代碼的網址：拿不到')
with stu.session_transaction() as s:
    _pv_keep = s.pop('cloud_preview')
check(stu.get(_play, headers={'X-Play': _key}).status_code == 403, '沒開過試看頁、也還沒扣堂：拿不到影片代碼')
with stu.session_transaction() as s:
    s['cloud_preview'] = _pv_keep
check('abcdefghijk' not in app.test_client().get(_play, headers={'X-Play': _key}).get_data(as_text=True), '沒有登入：拿不到影片代碼')
check(stu.get(f"/classes/{st_id}/cloud/{v2['id']}/file").status_code == 403, '沒開過試看頁、也還沒扣堂：不能直接拿影片檔')
check(hnames(v2['id']) == ['第2回講義.pdf'] and stu.get(f"/classes/{st_id}/cloud/{v2['id']}/handout").status_code == 403, '雲端課程講義：還沒開始觀看不能下載')
r = stu.get(f"/classes/{st_id}/cloud/{v2['id']}")
check('本單元講義' in body(r) and '開始觀看後即可下載' in body(r), '影片頁標示本單元講義，開始觀看後才能下載')
check('data-preview="240"' in body(r) and stu.get(f"/classes/{st_id}/cloud/{v2['id']}/file").status_code == 200
      and not q1('SELECT 1 FROM cloud_views WHERE video_id=?', (v2['id'],)), '影片檔單元也能試看：開過試看頁才拿得到影片檔，且不扣堂')
check(stu.get(f"/classes/{st_id}/cloud/{v1['id']}/handout").status_code in (403, 404), '沒有講義的一回下載不到')
with stu.session_transaction() as s:
    tok = s.get('cls_csrf')
check(left('Conversation') == 0, '（Conversation 堂數目前用完）')
r = stu.post(f"/classes/{st_id}/cloud/{v1['id']}", data=dict(csrf=tok), follow_redirects=True)
check(not q1('SELECT 1 FROM cloud_views WHERE video_id=?', (v1['id'],)) and '堂數不足' in body(r), '堂數用完不能看新的一回並說明')
with classes.Tx() as c:
    c.execute('UPDATE cards SET pool=pool+2 WHERE id=?', (card['id'],))
check(stu.post(f"/classes/{st_id}/cloud/{v1['id']}", data=dict()).status_code == 400, '沒有 csrf 的送出被擋')
check('的方案堂數（方案剩餘' in body(stu.get(f"/classes/{st_id}/cloud/{v1['id']}")), '扣堂前的提示寫明會扣哪一個方案、剩幾堂')
r = stu.post(f"/classes/{st_id}/cloud/{v1['id']}", data=dict(csrf=tok, t='240'))
check(r.status_code == 302 and 't=240' in r.headers.get('Location', ''), '試看後確定扣堂：回到同一頁從 4 分鐘接著播')
r = stu.get(r.headers['Location'])
check(left('Conversation') == 1 and 'data-play=' in body(r) and 'abcdefghijk' not in body(r) and 'data-start="240"' in body(r) and 'data-preview="0"' in body(r),
      '確定後扣 1 堂並從試看停下處接著播，不再限制')
_b = body(r)
check('cp-shield' in _b and 'cp-wm' in _b and 'cloud_player.js' in _b and 'youtube.com/watch' not in _b and '<iframe' not in _b,
      '播放器加遮罩與浮水印：頁面不放 YouTube 網址與 YouTube 自己的播放器（防止學生點標誌複製連結）')
check('data-d="-10"' in _b and 'data-d="10"' in _b, '錄影課播放器有倒退、快進 10 秒按鈕')
stu.post(f"/classes/{st_id}/cloud/{v1['id']}", data=dict(csrf=tok))
stu.get(f"/classes/{st_id}/cloud/{v1['id']}")
check(left('Conversation') == 1 and q1('SELECT COUNT(*) n FROM cloud_views WHERE video_id=?', (v1['id'],))['n'] == 1, '同一回重看不再扣堂')
stu.post(f"/classes/{st_id}/cloud/{v2['id']}", data=dict(csrf=tok))
r = stu.get(f"/classes/{st_id}/cloud/{v2['id']}/file")
check(left('Conversation') == 0 and r.status_code == 200 and r.headers.get('Cache-Control', '').find('no-store') >= 0, '看第 2 回再扣 1 堂，影片檔可以播放')
r = stu.get(f"/classes/{st_id}/cloud/{v2['id']}/handout")
check(r.status_code == 200 and r.data.startswith(b'%PDF') and 'no-store' in r.headers.get('Cache-Control', ''), '開始觀看後可以下載雲端課程講義')
check(q1("SELECT 1 FROM logs WHERE kind='講義下載' AND text LIKE '%雲端課程%'"), '下載雲端課程講義記在學員紀錄')
check('下載講義' in body(stu.get(f"/classes/{st_id}/cloud/{v2['id']}")) and '附講義' in body(stu.get(f'/classes/{st_id}/cloud')), '影片頁有「下載講義」，列表標示附講義')
check(amy.get(f"/admin/classes/cloud/{v2['id']}/handout").status_code == 200 and '第2回講義.pdf' in body(amy.get('/admin/classes/cloud')), '後台列出並可下載講義')
_b = body(stu.get(f"/classes/{st_id}/cloud/{vr['id']}"))
check('不扣' not in _b and '免費試看' not in _b and '按下播放即可觀看' in _b, '不限堂數的科目：錄影課直接播放，不寫扣不扣堂')
stu.post(f"/classes/{st_id}/cloud/{vr['id']}", data=dict(csrf=tok))
check(left('Reading') is None and q1('SELECT counted FROM cloud_views WHERE video_id=?', (vr['id'],))['counted'] == 0, '不限堂數的科目觀看不扣')
check(' 單元</p>' in body(stu.get(f"/classes/{st_id}/cloud/{vr['id']}")), '課程頁列出已看幾個單元')
check('雲端課程' in body(amy.get(f'/admin/classes/learner/{lid}')), '學員頁的紀錄看得到雲端課程觀看')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='toggle', id=vr['id']))
# 課程（封面卡片）與拖曳上傳（2026-12-17）
amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'series_add', 'title': '1000句會話', 'subject_id': str(sid['Conversation']),
                                       'teacher': 'Jen老師', 'level': 'B1', 'category': 'Conversation',
                                       'cover': (io.BytesIO(b'\x89PNG\r\n\x1a\n' + b'0' * 100), 'cover.png')}, content_type='multipart/form-data')
_s2 = q1("SELECT * FROM cloud_series WHERE title='1000句會話'")
check(_s2 and _s2['teacher'] == 'Jen老師' and _s2['cover'], '新增課程（老師、程度、封面）')
r = amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'add', 'series_id': str(_s2['id']),
                                           'file': (io.BytesIO(b'\x00' * 3000), '形容詞與動詞.mp4')}, content_type='multipart/form-data', headers={'X-Drop': '1'})
_u1 = q1('SELECT * FROM cloud_videos WHERE series_id=?', (_s2['id'],))
check(r.get_json()['ok'] and _u1 and _u1['ep'] == 1 and _u1['subject_id'] == sid['Conversation'], '拖曳影片檔：新增為下一個單元並回 JSON')
amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'add', 'series_id': str(_s2['id']),
                                       'file': (io.BytesIO(b'\x00' * 3000), '現在進行式.mp4')}, content_type='multipart/form-data', headers={'X-Drop': '1'})
check(q1('SELECT MAX(ep) m FROM cloud_videos WHERE series_id=?', (_s2['id'],))['m'] == 2, '再拖一個是第 2 單元')
r = amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'handout', 'id': str(_u1['id']),
                                           'handout': (io.BytesIO(b'%PDF-1.4 x'), '單元一講義.pdf')}, content_type='multipart/form-data', headers={'X-Drop': '1'})
check(r.get_json()['ok'] and hnames(_u1['id']) == ['單元一講義.pdf'], '拖曳講義到單元：加入講義')
r = amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'handout', 'id': str(_u1['id']),
                                           'handout': (io.BytesIO(b'x'), 'bad.exe')}, content_type='multipart/form-data', headers={'X-Drop': '1'})
check(not r.get_json()['ok'] and '講義檔僅接受' in r.get_json()['msg'], '不合格的講義檔回錯誤訊息')
_b = body(amy.get(f"/admin/classes/cloud?series={_s2['id']}"))
check('講義：把檔案直接拖到下方的單元上' in _b and '形容詞與動詞' in _b, '後台課程頁有拖曳區與單元')
check(amy.get(f"/admin/classes/cloud/cover/{_s2['id']}").status_code == 200 and stu.get(f"/classes/{st_id}/cloud/cover/{_s2['id']}").status_code == 200, '封面圖片')
_b = body(stu.get(f'/classes/{st_id}/cloud'))
check('1000句會話' in _b and 'Jen老師' in _b and 'B1' in _b, '學生端課程卡片顯示老師與程度')
amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'add', 'series_id': str(_s2['id']), 'teacher': 'Kate老師',
                                       'url': 'https://youtu.be/zyxwvutsrqp', 'handout_pick': [f"h{h['id']}" for h in q('SELECT id FROM cloud_handouts WHERE video_id=?', (_u1['id'],))]})
_u3 = q1('SELECT * FROM cloud_videos WHERE series_id=? AND ep=3', (_s2['id'],))
check(_u3 and _u3['teacher'] == 'Kate老師' and hnames(_u3['id']) == hnames(_u1['id']) and not hfiles(_u3['id']) & hfiles(_u1['id']),
      '新增單元：老師欄位、從講義庫選講義（複製一份）')
# 一個單元多份講義、一次上傳多個（2026-12-23 使用者要求）
_f = lambda n, d=b'%PDF-1.4 x': (io.BytesIO(d), n)
_send = lambda act, files, **kw: amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': act, 'handout': files, **kw},
                                          content_type='multipart/form-data', headers={'X-Drop': '1'}).get_json()
r = _send('handout', [_f('A.pdf'), _f('B.docx'), _f('C.mp3')], id=str(_u3['id']))
check(r['ok'] and hnames(_u3['id']) == ['單元一講義.pdf', 'A.pdf', 'B.docx', 'C.mp3'], '一次上傳 3 份講義：全部加入，原有的保留')
_n = len(os.listdir(classes.unit_dir()))
r = _send('handout', [_f('D.pdf'), _f('bad.exe')], id=str(_u3['id']))
check(not r['ok'] and 'bad.exe' in r['msg'] and len(hnames(_u3['id'])) == 4 and len(os.listdir(classes.unit_dir())) == _n, '其中一份不合格：說明是哪一份、全部不收、不留檔案')
r = _send('handout', [_f('A.pdf', b'%PDF-new')], id=str(_u3['id']))
_ha = q1("SELECT * FROM cloud_handouts WHERE video_id=? AND name='A.pdf'", (_u3['id'],))
check(len(hnames(_u3['id'])) == 4 and len(os.listdir(classes.unit_dir())) == _n
      and amy.get(f"/admin/classes/cloud/{_u3['id']}/handout/{_ha['id']}").data == b'%PDF-new', '同檔名再上傳＝換成新版，不重複')
check(amy.get(f"/admin/classes/cloud/{_u1['id']}/handout/{_ha['id']}").status_code == 404, '講義只能從所屬單元下載')
_b = body(stu.get(f"/classes/{st_id}/cloud/{_u3['id']}"))
check(all(n in _b for n in hnames(_u3['id'])) and '講義 4 份' in _b and stu.get(f"/classes/{st_id}/cloud/{_u3['id']}/handout/{_ha['id']}").status_code == 403,
      '學生端列出全部講義，開始觀看前不能下載')
with classes.Tx() as c:
    c.execute('INSERT INTO cloud_views (learner_id, video_id, counted, at) SELECT id, ?, 0, ? FROM learners WHERE student_id=?', (_u3['id'], '2026-12-23 10:00', st_id))
check(all(stu.get(f"/classes/{st_id}/cloud/{_u3['id']}/handout/{h['id']}").status_code == 200 for h in q('SELECT id FROM cloud_handouts WHERE video_id=?', (_u3['id'],)))
      and q1("SELECT 1 FROM logs WHERE kind='講義下載' AND text LIKE '%C.mp3%'"), '開始觀看後每一份都能下載，紀錄寫明是哪一份')
_send('edit', [_f('E.pdf'), _f('F.pdf')], id=str(_u3['id']), series_id=str(_s2['id']), ep='3', teacher='Kate老師', url='https://youtu.be/zyxwvutsrqp',
      drop_handout=[str(h['id']) for h in q("SELECT id FROM cloud_handouts WHERE video_id=? AND name IN ('A.pdf', 'B.docx')", (_u3['id'],))])
check(hnames(_u3['id']) == ['單元一講義.pdf', 'C.mp3', 'E.pdf', 'F.pdf'] and len(os.listdir(classes.unit_dir())) == _n, '修改單元：可同時移除多份、加入多份')
with classes.Tx() as c:
    c.execute("UPDATE cloud_videos SET hfile='old.pdf', hname='舊講義.pdf', hsize=9 WHERE id=?", (_u1['id'],))
    c.execute('DELETE FROM cloud_handouts WHERE video_id=?', (_u1['id'],))
    c.execute("DELETE FROM settings WHERE key='cloud_handouts_v1'")
    c.execute("UPDATE cloud_videos SET hfile='' WHERE id<>?", (_u1['id'],))
classes.init_db()
classes.init_db()
check(hnames(_u1['id']) == ['舊講義.pdf'], '以前上傳的單份講義自動搬到新的清單，只搬一次')
_b = body(amy.get(f"/admin/classes/cloud?series={_s2['id']}"))
check('講義庫' in _b and 'handout_pick' in _b and 'name="teacher"' in _b, '後台有講義庫（可下載）與老師欄位')
_hm, _lb = body(amy.get('/admin/classes/cloud')), body(amy.get('/admin/classes/cloud?tab=lib'))
check('tab=lib' in _hm and 'class="lb-card ' not in _hm and 'class="lb-card ' in _lb and '舊講義.pdf' in _lb and '>PDF</b>' in _lb
      and 'id="add-form"' not in _lb and 'ca-card' not in _lb and 'class="lb-card ' not in _b, '講義庫是雲端課程上方的分頁，以檔案卡片列出')
check('Kate老師' in body(stu.get(f"/classes/{st_id}/cloud/{_u3['id']}")), '學生端單元顯示和課程不同的老師')
# 自動排序、同類放一起、篩選（2026-12-24 使用者要求）
_so = {g: q1('SELECT id FROM subjects WHERE grp=? ORDER BY sort DESC LIMIT 1', (g,))['id'] for g in ('日文', '韓文')}
_want = ['日語發音', 'N5初級一', 'N5初級2', '日語N3', '日語N1', '韓語發音', '韓語初級1級', '初級韓語1-1', '初級韓語1-2', '韓語初級2-1', '中級韓語3-1']
with classes.Tx() as c:
    for _i, _t in enumerate(sorted(_want, key=lambda t: t[::-1]) + ['韓語初級2-1']):
        _g = '韓文' if '韓' in _t else '日文'
        _id = c.execute('INSERT INTO cloud_series (subject_id, title, teacher) VALUES (?,?,?)', (_so[_g], _t, 'Hiroshi' if _i % 2 else 'Hiroshi老師')).lastrowid
        for _e in (10, 2):
            _v = c.execute("INSERT INTO cloud_videos (subject_id, ep, title, kind, url, series_id) VALUES (?,?,?,'link','https://youtu.be/zyxwvutsrqp',?)", (_so[_g], _e, '排序', _id)).lastrowid
            c.execute("INSERT INTO cloud_handouts (video_id, file, name, size) VALUES (?, 'x.pdf', ?, 1)", (_v, f'{_t} 第{_e}課.pdf'))
_hm, _lb = body(amy.get('/admin/classes/cloud')), body(amy.get('/admin/classes/cloud?tab=lib'))
_got = [t for t in re.findall(r'<b class="cc-t">([^<]*)', _hm) if t in _want]
check(_got == _want[:-1] + ['韓語初級2-1', _want[-1]], '課程卡片：同語言放一起，發音→N5→N1、發音→1 級→3 級，1-1 在 1-2 前面')
_cs = re.findall(r'<h2 class="cc-h">([^ <]*)', _hm)
check(len(_cs) == len(set(_cs)) and _cs.index('英文') < _cs.index('日文') < _cs.index('韓文'), '分類各一段：英文、日文、韓文')
_nm = [n for n in re.findall(r'<b class="lb-t" title="([^"]*)"', _lb) if '課.pdf' in n and n.split(' 第')[0] in _want]
check(list(dict.fromkeys(n.split(' 第')[0] for n in _nm)) == _want and _nm[:2] == ['日語發音 第2課.pdf', '日語發音 第10課.pdf'], '講義庫：和課程同樣順序，同一門課放一起，第 2 單元在第 10 單元前面')
check(all(x in _lb for x in ('data-f="cat"', 'data-f="lv"', 'data-f="tch"', 'data-f="co"', 'data-f="ext"')) and 'data-f="co"' not in _hm
      and '<option>Hiroshi</option>' in _hm and '<option>Hiroshi老師</option>' not in _hm and '日文 N3' in _hm, '可依分類、程度、老師篩選，講義庫多課程、檔案種類；同一位老師只列一次')
_st = [t for t in re.findall(r'<b class="cc-t">([^<]*)', body(anon.get('/classes/1/cloud'))) if t in _want]
check(list(dict.fromkeys(_st)) == _want, '學生端課程卡片也是同樣順序')
# 只看得到方案買的科目與級數（2026-12-26 使用者要求：只買韓文 1、2 級的學生只能看到韓文 1、2 級的影片）
with classes.Tx() as c:
    _k = {n: c.execute('SELECT id FROM subjects WHERE name=?', (n,)).fetchone()['id'] for n in ('韓語發音', '韓文初級班(1級)', '韓文初級班(2級)', '韓文中級班(3級)')}
    _kid = {}
    for _n, _s in _k.items():
        _kser = c.execute("INSERT INTO cloud_series (subject_id, title, teacher) VALUES (?,?,'Hiroshi')", (_s, '級數測試' + _n)).lastrowid
        _kid[_n] = (_kser, c.execute("INSERT INTO cloud_videos (subject_id, ep, title, kind, url, series_id) VALUES (?,1,'排序','link','https://youtu.be/zyxwvutsrqp',?)", (_s, _kser)).lastrowid)
    _kl = c.execute("INSERT INTO learners (name, status, student_id, created_at) VALUES ('韓文測試', 'active', ?, ?)", (-st_id, classes.now_str())).lastrowid
    _kc = c.execute("INSERT INTO cards (learner_id, plan_name, start_date, end_date, active) VALUES (?, 'KOR1+2級*', ?, ?, 1)",
                    (_kl, T.isoformat(), (T + timedelta(days=90)).isoformat())).lastrowid
    for _n in ('韓語發音', '韓文初級班(1級)', '韓文初級班(2級)'):
        c.execute('INSERT INTO card_subjects (card_id, subject_id, quota, used) VALUES (?,?,42,0)', (_kc, _k[_n]))
check(classes.cloud_subjects_for(_kl) == {_k['韓語發音'], _k['韓文初級班(1級)'], _k['韓文初級班(2級)']}, '買韓文 1、2 級：雲端課程範圍只有韓語發音、1 級、2 級')
_mine = q1('SELECT id FROM learners WHERE student_id=?', (st_id,))['id']
with classes.Tx() as c:      # 暫時把登入中的學生換成這位只買韓文 1、2 級的學員，實際開網頁檢查
    c.execute('UPDATE learners SET student_id=NULL WHERE id=?', (_mine,))
    c.execute('UPDATE learners SET student_id=? WHERE id=?', (st_id, _kl))
_kt = re.findall(r'<b class="cc-t">([^<]*)', body(stu.get(f'/classes/{st_id}/cloud')))
check(sorted(_kt) == sorted('級數測試' + n for n in ('韓語發音', '韓文初級班(1級)', '韓文初級班(2級)')), '學生頁只列韓語發音、1 級、2 級，沒有 3 級、日文、英文' + str(_kt))
check(all(stu.get(f'/classes/{st_id}/cloud/c/{_kid[n][0]}').status_code == stu.get(f'/classes/{st_id}/cloud/{_kid[n][1]}').status_code == want
          for n, want in (('韓文初級班(1級)', 200), ('韓文初級班(2級)', 200), ('韓文中級班(3級)', 404))), '沒買的級數直接輸入網址也打不開')
with classes.Tx() as c:
    c.execute('UPDATE cards SET active=0 WHERE id=?', (_kc,))
_b = body(stu.get(f'/classes/{st_id}/cloud'))
check('class="cc-card"' not in _b and '未包含錄影課' in _b, '沒有有效方案：不列課程並說明')
with classes.Tx() as c:
    c.execute('DELETE FROM card_subjects WHERE card_id=?', (_kc,))
    c.execute('DELETE FROM cards WHERE id=?', (_kc,))
    c.execute('DELETE FROM learners WHERE id=?', (_kl,))
    c.execute('UPDATE learners SET student_id=? WHERE id=?', (st_id, _mine))
with classes.Tx() as c:
    c.execute("DELETE FROM cloud_handouts WHERE file='x.pdf'")
    c.execute("DELETE FROM cloud_videos WHERE title='排序'")
    c.execute("DELETE FROM cloud_series WHERE teacher IN ('Hiroshi', 'Hiroshi老師')")
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='series_toggle', id=_s2['id']))
check('Jen老師' not in body(stu.get(f'/classes/{st_id}/cloud')) and stu.get(f"/classes/{st_id}/cloud/{_u1['id']}").status_code == 404, '整門課下架後學生看不到')
check(stu.get(f"/classes/{st_id}/cloud/{vr['id']}").status_code == 404 and '1 人看過' in body(amy.get(f"/admin/classes/cloud?series={vr['series_id']}")), '下架後學生看不到，後台照樣列出')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='edit', id=v1['id'], subject_id=sid['Conversation'], ep='1', title='開場白（新版）',
                                           url='https://youtu.be/zyxwvutsrqp'))
check(q1('SELECT title, url FROM cloud_videos WHERE id=?', (v1['id'],))['url'] == 'https://youtu.be/zyxwvutsrqp', '修改影片標題與連結')
amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'edit', 'id': str(v2['id']), 'subject_id': str(sid['Conversation']), 'ep': '2',
                                       'handout': (io.BytesIO(b'MZ'), 'bad.exe')}, content_type='multipart/form-data')
check(hnames(v2['id']) == ['第2回講義.pdf'], '講義不接受執行檔，原本的講義保留')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='edit', id=v2['id'], subject_id=sid['Conversation'], ep='2',
                                           drop_handout=q1('SELECT id FROM cloud_handouts WHERE video_id=?', (v2['id'],))['id']))
check(not hnames(v2['id']), '移除雲端課程講義')
r = anon.get('/classes/1/cloud')
check(r.status_code == 200 and '開場白' in body(r), '示範帳號看得到雲端課程')
r = anon.get(f"/classes/1/cloud/{v1['id']}")
check(r.status_code == 200 and 'data-play=' in body(r) and '測試帳號' in body(r), '示範帳號不用扣堂就能播放（浮水印顯示測試帳號）')

# 扣堂後只能看 48 小時（2026-12-23 使用者要求）
_vw = lambda: q1('SELECT * FROM cloud_views WHERE video_id=? AND learner_id=(SELECT id FROM learners WHERE student_id=?)', (v2['id'], st_id))
_past = lambda h: (classes.datetime.now(classes.TW) - timedelta(hours=h)).strftime('%Y-%m-%d %H:%M')
_nlog = lambda: q1("SELECT COUNT(*) n FROM logs WHERE kind='雲端課程'")['n']
with classes.Tx() as c:
    c.execute('UPDATE cards SET pool=pool+3 WHERE id=?', (card['id'],))
_l0, _n0, _w = left('Conversation'), _nlog(), _vw()
check(abs((classes.datetime.strptime(_w['until'], '%Y-%m-%d %H:%M') - classes.datetime.strptime(_w['at'], '%Y-%m-%d %H:%M')).total_seconds() - 48 * 3600) <= 60, '扣堂後記下 48 小時期限')
_b = body(stu.get(f"/classes/{st_id}/cloud/{v2['id']}"))
check('前</b>可重複觀看' in _b and 'data-preview="0"' in _b, '期限內：可重看並寫明看到什麼時候')
stu.post(f"/classes/{st_id}/cloud/{v2['id']}", data=dict(csrf=tok))
check(left('Conversation') == _l0, '期限內重看不扣堂')
with classes.Tx() as c:
    c.execute('UPDATE cloud_views SET until=? WHERE id=?', (_past(1), _w['id']))
_b = body(stu.get(f"/classes/{st_id}/cloud/{v2['id']}"))
check('觀看期限已於' in _b and 'data-preview="240"' in _b and '（已到期）' in _b and left('Conversation') == _l0, '到期後：說明已到期、重新詢問，還沒確定前不扣堂')
stu.post(f"/classes/{st_id}/cloud/{v2['id']}", data=dict(csrf=tok))
stu.post(f"/classes/{st_id}/cloud/{v2['id']}", data=dict(csrf=tok))
check(left('Conversation') == _l0 - 1 and _nlog() == _n0 + 1 and _vw()['until'] > _past(0) and q1("SELECT 1 FROM logs WHERE kind='雲端課程' AND text LIKE '重看%'"),
      '到期後重看：再扣 1 堂（連按兩次只扣一次）、重新算 48 小時、記在學員紀錄')
with stu.session_transaction() as s:
    s.pop('cloud_preview', None)
with classes.Tx() as c:
    c.execute('UPDATE cloud_views SET until=? WHERE id=?', (_past(1), _w['id']))
check(stu.get(f"/classes/{st_id}/cloud/{v2['id']}/file").status_code == 200, '影片檔看到一半剛好到期：不會中斷')
with classes.Tx() as c:
    c.execute('UPDATE cloud_views SET until=? WHERE id=?', (_past(30), _w['id']))
check(stu.get(f"/classes/{st_id}/cloud/{v2['id']}/file").status_code == 403, '到期後拿不到影片檔')
with classes.Tx() as c:
    c.execute('UPDATE cards SET pool=pool-? WHERE id=?', (left('Conversation'), card['id']))
stu.post(f"/classes/{st_id}/cloud/{v2['id']}", data=dict(csrf=tok))
check(not classes.view_active(_vw()), '到期後堂數不足：不能重看')
check(q1('SELECT until FROM cloud_views WHERE video_id=?', (vr['id'],))['until'] == '', '不限堂數的科目沒有觀看期限')

# 只播影片的一段，填到秒（2026-12-23 使用者反映 YouTube 剪輯剪不到 5 分 23 秒）
check([classes.parse_tc(x) for x in ('5:23', '5：23', '1:05:23', '5分23秒', '323', '90:00', '', 'abc', '5:75')] == [323, 323, 3923, 323, 323, 5400, 0, None, None],
      '時間格式：5:23、全形冒號、1:05:23、5分23秒都看得懂，寫錯擋下')
_cut = lambda **kw: body(amy.post('/admin/classes/cloud', data=dict(dict(csrf='tok-amy', action='edit', id=v1['id'], series_id=v1['series_id'], ep='1', title='開場白（新版）',
                                                                    url='https://youtu.be/zyxwvutsrqp'), **kw), follow_redirects=True))
_t = lambda: tuple(q1('SELECT t0, t1 FROM cloud_videos WHERE id=?', (v1['id'],)))
_b = _cut(t0='5:23', t1='48:10')
check(_t() == (323, 2890) and '播放 5:23～48:10' in _b, '後台設定從 5:23 播到 48:10')
_b = body(stu.get(f"/classes/{st_id}/cloud/{v1['id']}"))
check('data-t0="323"' in _b and 'data-t1="2890"' in _b, '學生端播放器只播那一段')
check('須晚於' in _cut(t0='9:00', t1='5:00') and '這種格式' in _cut(t0='九分') and '只有 YouTube' in _cut(t0='5', url='https://example.com/a')
      and _t() == (323, 2890), '時間不合理、不能裁切的連結擋下，原設定保留')
_cut()
check(_t() == (0, 0), '清空時間＝播整支')

# 雲端硬碟影片存入系統（2026-12-24 使用者要求雲端硬碟的影片也能剪輯、試看、防複製）
import time as _time  # noqa: E402
_dk, _durl = 'DRIVEabcdefghijklmnopq', 'https://drive.google.com/file/d/DRIVEabcdefghijklmnopq/view?usp=sharing'
_data = bytes(range(256)) * 40
_real_sleep, _time.sleep = _time.sleep, lambda s: _real_sleep(min(s, .02))
DRIVE[_dk] = ('第一課 錄影.mp4', _data)
check([classes.drive_id(x) for x in (_durl, f'https://drive.google.com/open?id={_dk}', f'https://drive.google.com/file/u/1/d/{_dk}/view', 'https://drive.google.com/drive/folders/' + _dk)] == [_dk, _dk, _dk, None],
      '各種雲端硬碟影片連結都認得，資料夾不算')
_nv = lambda: q1('SELECT * FROM cloud_videos ORDER BY id DESC LIMIT 1')
_dadd = lambda **kw: body(amy.post('/admin/classes/cloud', data=dict(dict(csrf='tok-amy', action='add', ptype='video', series_id=v1['series_id'], title='硬碟影片', url=_durl), **kw), follow_redirects=True))
_b = _dadd(t0='0:05')
_dv = _drive_wait(_nv()['id'])
check('存入系統' in _b and _dv['kind'] == 'file' and _dv['fname'] == '第一課 錄影.mp4' and _dv['size'] == len(_data) and _dv['src'] == _durl and _dv['t0'] == 5
      and open(os.path.join(classes.cloud_dir(), _dv['file']), 'rb').read() == _data, '貼雲端硬碟連結：影片存入系統，斷線會接著下載、內容一致，保留起訖設定')
check(amy.get(f"/admin/classes/cloud/{_dv['id']}/cut").status_code == 200, '存入後可以剪輯')
_b = body(stu.get(f"/classes/{st_id}/cloud/{_dv['id']}"))
check('data-preview="240"' in _b and 'cp-wm' in _b and 'drive.google' not in _b, '學生端：可試看、有浮水印，頁面上沒有雲端硬碟連結')
_r = stu.get(f"/classes/{st_id}/cloud/{_dv['id']}/file", headers={'Range': 'bytes=100-'})
check(_r.status_code == 206 and _r.data == _data[100:], '影片可以從中間開始播')
_big = os.path.join(classes.cloud_dir(), _dv['file'])
open(_big, 'ab').write(b'\0' * (9 << 20))
_r = stu.get(f"/classes/{st_id}/cloud/{_dv['id']}/file", headers={'Range': 'bytes=0-'})
check(_r.status_code == 206 and len(_r.data) == 4 << 20 and _r.headers['Content-Range'].endswith('/%d' % (len(_data) + (9 << 20))), '影片分段給，不會一個人占住一條連線')
_dadd(url='https://drive.google.com/file/d/PRIVATEabcdefghijklmnop/view')
_pv = _drive_wait(_nv()['id'])
check(_pv['kind'] == 'link' and '知道連結的任何人' in _pv['pull'] and '重試' in body(amy.get(f"/admin/classes/cloud?series={v1['series_id']}")), '沒有開共用：說明原因，可以重試')
DRIVE['PRIVATEabcdefghijklmnop'] = ('第二課.mov', _data)
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='drive_pull', id=_pv['id']))
check(_drive_wait(_pv['id'])['kind'] == 'file', '開共用後按重試就存入')
DRIVE['WORDabcdefghijklmnopqrs'] = ('講義.docx', _data)
_dadd(url='https://drive.google.com/file/d/WORDabcdefghijklmnopqrs/view')
check('不是可播放的影片檔' in _drive_wait(_nv()['id'])['pull'], '不是影片的檔案不存入')
check('資料夾' in _dadd(url='https://drive.google.com/drive/folders/' + _dk), '資料夾連結擋下')
with classes.Tx() as c:
    c.execute("UPDATE cloud_videos SET kind='link', url=?, pull='ing:stopped' WHERE id=?", (_durl, _pv['id']))
_b = body(stu.get(f"/classes/{st_id}/cloud/{_pv['id']}"))
_n1 = q1('SELECT COUNT(*) n FROM cloud_views')['n']
stu.post(f"/classes/{st_id}/cloud/{_pv['id']}", data=dict(csrf='tok-stu'))
check('影片準備中' in _b and q1('SELECT COUNT(*) n FROM cloud_views')['n'] == _n1, '存入途中學生看到「影片準備中」，不扣堂')
classes._.pop('pulls_checked')
amy.get('/admin/classes/cloud')
check(_drive_wait(_pv['id'])['kind'] == 'file', '網站重啟後接著存入')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='edit', id=_dv['id'], series_id=v1['series_id'], ep=_dv['ep'], title='硬碟影片', url='https://youtu.be/zyxwvutsrqp'))
check(not os.path.exists(_big) and not q1('SELECT src FROM cloud_videos WHERE id=?', (_dv['id'],))['src'], '改貼 YouTube 連結後，系統裡的影片檔刪除，不占空間')
with classes.Tx() as c:
    c.execute("DELETE FROM cloud_videos WHERE title='硬碟影片'")
_time.sleep = _real_sleep

# 後台剪輯頁（2026-12-23 使用者要求「做一個類剪輯系統在後台」）
_ec = f"/admin/classes/cloud/{v1['id']}/cut"
_row = lambda i=v1['id']: q1('SELECT * FROM cloud_videos WHERE id=?', (i,))
def _clip(segs, mode='one', dur=1800):
    return body(amy.post(_ec, data=dict(csrf='tok-amy', mode=mode, dur=dur, segs=json.dumps([dict(s=a, e=b, title=t) for a, b, t in segs])), follow_redirects=True))
check('智慧剪輯' in body(amy.get(_ec)) and 'id="ec-auto"' in body(amy.get(_ec)) and 'id="ec-auto"' in body(amy.get(f"/admin/classes/cloud/{v2['id']}/cut")), '智慧剪輯：YouTube 單元與影片檔單元都直接偵測，不用選檔案')
_h, _h1 = body(amy.get('/admin/classes/cloud')), body(amy.get(f"/admin/classes/cloud?series={v1['series_id']}"))
check('ca-card' in _h and 'data-vid="' not in _h and 'data-vid="' in _h1 and '全部課程' in _h1 and 'ca-card' not in _h1, '雲端課程後台：首頁只列課程卡片，點進去才列該課程的單元')
check('id="cur-pen"' in _h1 and 'id="cur-edit" hidden' in _h1 and _h1.index('id="cur-edit"') < _h1.index('value="series_toggle"') and 'id="cur-edit"' not in _h, '課程頁的編輯區按筆的圖示才展開，首頁沒有')
check('id="ec-found"' in body(amy.get(_ec)), '智慧剪輯：列出每個需要剪的位置供確認')
check('<option value="30">30 秒</option>' in body(amy.get(_ec)) and 'value="180" selected' in body(amy.get(_ec)), '智慧剪輯：最短可以找 30 秒的空白，預設仍是 3 分鐘')
_clip([(i * 20, i * 20 + 10, '') for i in range(90)])
check(len(classes.cuts_of(_row())) == 89, '剪出 60 段以上也能存成一個單元')
_n = q1('SELECT COUNT(*) n FROM cloud_videos')['n']
check('剪輯內容有誤' in _clip([(i * 20, i * 20 + 10, '') for i in range(90)], 'many') and q1('SELECT COUNT(*) n FROM cloud_videos')['n'] == _n, '每段各存成一個單元仍最多 60 段')
check('在這裡切開' in body(amy.get(_ec)) and _ec in body(amy.get(f"/admin/classes/cloud?series={v1['series_id']}")), '每個單元有「剪輯」，剪輯頁打得開')
_b = _clip([(0, 100, ''), (160, 300, ''), (400, 1800, '')])
check((_row()['t0'], _row()['t1'], classes.cuts_of(_row())) == (0, 0, [[100, 160], [300, 400]]) and '中間剪掉 2 段' in _b, '刪掉中間兩段存成一個單元')
check('data-cuts="[[100, 160], [300, 400]]"' in body(stu.get(f"/classes/{st_id}/cloud/{v1['id']}")), '學生端播放器拿到要跳過的段落')
_cut(t0='2:00', t1='5:30')
check(classes.cuts_of(_row()) == [[120, 160], [300, 330]], '之後改起訖時間：剪掉的段落只留範圍內的')
_clip([(0, 100, ''), (160, 1800, '')])
for _bad in ([(0, 100, ''), (50, 200, '')], [(9, 9, '')], [(0, 9999, '')], []):
    _clip(_bad)
check(classes.cuts_of(_row()) == [[100, 160]], '段落重疊、長度 0、超過影片長度的擋下，原剪輯保留')
_cut(url='https://youtu.be/abcdefghijk')
check(classes.cuts_of(_row()) == [], '換了影片就清掉剪輯')
with classes.Tx() as c:
    c.execute('UPDATE cloud_views SET until=? WHERE video_id=?', (classes.cloud_until(), v1['id']))
_n0 = q1('SELECT COUNT(*) n FROM cloud_videos WHERE series_id=?', (v1['series_id'],))['n']
_old = {r['id']: r['ep'] for r in q('SELECT id, ep FROM cloud_videos WHERE series_id=?', (v1['series_id'],))}
_clip([(10, 600, '上集'), (700, 1200, ''), (1200, 1800, '下集')], 'many')
_us = [dict(r) for r in q('SELECT * FROM cloud_videos WHERE series_id=? ORDER BY ep, id', (v1['series_id'],))]
_i = next(k for k, r in enumerate(_us) if r['id'] == v1['id'])
check(len(_us) == _n0 + 2 and [(r['t0'], r['t1'], r['title']) for r in _us[_i:_i + 3]] == [(10, 600, '上集'), (700, 1200, '開場白（新版）（2）'), (1200, 0, '下集')]
      and all(r['ep'] == _old[r['id']] + (2 if _old[r['id']] > _old[v1['id']] else 0) for r in _us if r['id'] in _old), '一支影片分成三個單元，依序接著、後面的單元往後移')
_own = lambda i: {(r['learner_id'], r['until']) for r in q('SELECT * FROM cloud_views WHERE video_id=?', (i,)) if classes.view_active(r)}
check(_own(v1['id']) and all(_own(r['id']) == _own(v1['id']) for r in _us[_i + 1:_i + 3]), '分段前已扣堂、還在 48 小時內的學員，分出來的單元不用再扣')
with classes.Tx() as c:      # 還原，後面的檢查照原本的單元
    for r in _us[_i + 1:_i + 3]:
        c.execute('DELETE FROM cloud_videos WHERE id=?', (r['id'],)); c.execute('DELETE FROM cloud_views WHERE video_id=?', (r['id'],))
    for k, ep in _old.items():
        c.execute('UPDATE cloud_videos SET ep=? WHERE id=?', (ep, k))
_cut()

# 後台看得出哪個單元剪過（2026-12-23 使用者反映剪輯後看起來跟原本一樣）
with classes.Tx() as c:
    c.execute("UPDATE cloud_videos SET t0=1076, t1=11568, cuts='[[2000, 2300]]' WHERE id=?", (v1['id'],))
_a, _b = body(amy.get(_ec)), body(amy.get(f"/admin/classes/cloud?series={v1['series_id']}"))
check('已剪輯' in _a and '17:56～3:12:48' in _a and '中間剪掉 1 段' in _a and '尚未剪輯' not in _a, '剪輯頁：標出已剪輯與學生看到的範圍')
check('已剪輯' in _b and _ec + '?view=1' in _b and 'data-view="1"' in body(amy.get(_ec + '?view=1')), '單元清單標「已剪輯」，預覽播的是剪輯結果')
with classes.Tx() as c:
    c.execute("UPDATE cloud_videos SET t0=0, t1=0, cuts='' WHERE id=?", (v1['id'],))
check('尚未剪輯' in body(amy.get(_ec)), '剪輯頁：沒剪過的標「尚未剪輯」')

# 先剪輯，再上架（2026-12-23 使用者要求）
_sid = v1['series_id']
_new = lambda **kw: amy.post('/admin/classes/cloud', data=dict(dict(csrf='tok-amy', action='add', series_id=_sid, ep='90', title='待剪輯影片', url='https://youtu.be/draft000001'), **kw))
_stu_sees = lambda t: t in body(stu.get(f'/classes/{st_id}/cloud/c/{_sid}'))
_r = _new(draft='1')
_d = dict(q1("SELECT * FROM cloud_videos WHERE title='待剪輯影片'"))
_dc = f"/admin/classes/cloud/{_d['id']}/cut"
check((_d['active'], _d['draft']) == (0, 1) and _r.headers['Location'].endswith(_dc), '先不上架：存成尚未上架，直接進剪輯頁')
check(not _stu_sees('待剪輯影片') and stu.get(f"/classes/{st_id}/cloud/{_d['id']}").status_code == 404, '尚未上架的單元學生看不到、打不開')
check('儲存並上架' in body(amy.get(_dc)) and '儲存並上架' not in body(amy.get(_ec)) and '尚未上架' in body(amy.get(f'/admin/classes/cloud?series={_sid}')), '尚未上架的單元才有「儲存並上架」')
_dp = lambda **kw: amy.post(_dc, data=dict(dict(csrf='tok-amy', mode='one', dur=1800, segs=json.dumps([dict(s=323, e=900), dict(s=1000, e=1800)])), **kw))
_dp()
check(_row(_d['id'])['active'] == 0 and _row(_d['id'])['t0'] == 323, '僅儲存：剪輯記下來，仍未上架')
_dp(mode='many', publish='1')
_ds = q("SELECT * FROM cloud_videos WHERE title LIKE '待剪輯影片%'")
check(len(_ds) == 2 and all((r['active'], r['draft']) == (1, 0) for r in _ds) and _stu_sees('待剪輯影片（2）'), '儲存並上架：分出來的單元一起上架，學生看得到')
_new(draft='1', title='第二支待剪輯', url='https://youtu.be/draft000002')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='toggle', id=_ds[0]['id'], series_id=_sid))
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='publish_drafts', series_id=_sid))
check(q1("SELECT active FROM cloud_videos WHERE title='第二支待剪輯'")['active'] == 1 and _row(_ds[0]['id'])['active'] == 0, '全部上架：只上架尚未上架的，自己下架的不動')
_new(title='直接上架影片', url='https://youtu.be/draft000003')
check(q1("SELECT active FROM cloud_videos WHERE title='直接上架影片'")['active'] == 1, '直接上架照舊')
_keep_yt, classes.youtube_playlist = classes.youtube_playlist, lambda _l: ('清單', [('draft000004', '清單待剪輯')])
_new(draft='1', url='https://www.youtube.com/playlist?list=PLabcdefghijklmnop')
classes.youtube_playlist = _keep_yt
check(tuple(q1("SELECT active, draft FROM cloud_videos WHERE title='清單待剪輯'")) == (0, 1), '播放清單也能先不上架')
with classes.Tx() as c:      # 還原，後面的檢查照原本的單元
    c.execute("DELETE FROM cloud_videos WHERE url LIKE '%draft00000%'")
    for k, ep in _old.items():
        c.execute('UPDATE cloud_videos SET ep=? WHERE id=?', (ep, k))

print('舊系統的選單：教務設定、學員管理、出缺管理、系統設定')
r = amy.get('/admin/classes')
# 停課管理把「補課建立」（全校停課・延長期限）併進來，兩種情況都有說明（2026-12-15 使用者要求）
for path in ('/admin/classes/suspensions', '/admin/classes/breaks'):
    t = amy.get(path).get_data(as_text=True)
    check('單一課程停課' in t and '全校停課' in t and '老師請假' in t and '春節' in t and '不自動延長' in t, f'{path} 有兩種停課情況的說明')
check('補課建立' not in amy.get('/admin/classes/suspensions').get_data(as_text=True), '側邊選單不再有「補課建立」')
for g in ('教務設定', '學員管理', '出缺管理', '系統設定', '課程報到', '停課管理'):
    check(g in body(r), f'後台選單有「{g}」')
r = amy.get('/admin/classes/timetable', follow_redirects=True)
for g in ('課表管理', '科目建立', '方案建立', '雲端課程'):
    check(g in body(r), f'教務設定有「{g}」')
check(amy.get('/admin/classes/subjects').status_code == 200 and '科目建立' in body(amy.get('/admin/classes/subjects')), '科目建立頁')
check('id="sj-g"' in body(amy.get('/admin/classes/subjects')) and 'id="sj-s"' in body(amy.get('/admin/classes/subjects')), '科目建立頁用下拉選單篩選分類與狀態')
_s = body(amy.get('/admin/classes/subjects'))
check('id="sj-new"' in _s and '<dialog class="agr-dlg" id="sj-add"' in _s and 'sj-bar' not in _s, '新增科目的名稱與分類收在按鈕開的視窗裡')
amy.post('/admin/classes/subjects', data=dict(csrf='tok-amy', kind='subject', action='add', name='測試新科目', grp='英文'))
check(q1("SELECT 1 FROM subjects WHERE name='測試新科目'"), '科目建立頁新增科目')

print('出席查詢、停課管理')
_m = body(amy.get('/admin/classes/plans'))
check('/admin/classes/attendance' not in _m and '/admin/classes/leaves' in _m and '請假專區' in _m, '側邊選單不列出席查詢、列請假專區')
r = amy.get(f'/admin/classes/attendance?from={(T - timedelta(days=30)).isoformat()}&to={T.isoformat()}')
check(r.status_code == 200 and '測試學員甲' in body(r) and '雲端補課' in body(r), '出席查詢列出報到與雲端補課')
r = amy.get(f'/admin/classes/attendance?from={(T - timedelta(days=30)).isoformat()}&to={T.isoformat()}&kind=onsite')
check('雲端補課</span>' not in body(r), '出席查詢篩實體課程')
sd = T + timedelta(days=(wd - T.weekday()) % 7 + 14)
r = amy.post('/admin/classes/suspensions', data=dict(csrf='tok-amy', action='add', course=c_read, day=(sd + timedelta(days=1)).isoformat(), reason='x'), follow_redirects=True)
check(not q1('SELECT 1 FROM suspensions WHERE course_id=? AND day=?', (c_read, (sd + timedelta(days=1)).isoformat())) and '不是週' in body(r), '停課日期不是那門課的星期被擋下')
amy.post('/admin/classes/suspensions', data=dict(csrf='tok-amy', action='add', course=c_read, day=sd.isoformat(), reason='老師請假'))
su = q1('SELECT * FROM suspensions WHERE course_id=? AND day=? AND cancelled_at IS NULL', (c_read, sd.isoformat()))
check(su and '老師請假' in body(amy.get('/admin/classes/suspensions')), '停課管理登記停課')
check(stu.get(f'/classes/{st_id}?week={sd.isoformat()}').get_data(as_text=True).count('停課') >= 1, '學生課表顯示停課')
print('停課只記錄、到期前手動延期（2026-12-21 使用者要求）')
_ow = [r for r in classes.owed_sessions() if r['course']['id'] == c_read and r['day'] == sd.isoformat()]
check(_ow and all(r['kind'] == '單一課程停課' and r['status'] == 'owed' for r in _ow), '停課那天有選這門課的學員列入停課紀錄（待處理）')
check(not classes.q('SELECT * FROM suspension_items WHERE susp_id=?', (su['id'],)), '登記停課不再自動延長方案期限')
_lid0 = _ow[0]['learner_id'] if _ow else None
check(_lid0 and q1("SELECT 1 FROM logs WHERE learner_id=? AND kind='停課紀錄' AND text LIKE '%老師請假%'", (_lid0,)), '停課寫進學員紀錄')
check(amy.get('/admin/classes/owed').status_code == 404, '後台補課名單頁已拿掉')
_hb = zones()
check('停課補課' in _hb and '停課紀錄' not in _hb and '老師請假' in _hb and '出席滿 3 次' in _hb and '櫃台會逐筆確認' in _hb and '已延長期限' not in _hb, '學生「課程」頁顯示停課補課、說明由櫃台到期前確認')
# 即將停課的也要當月出席滿 3 次才列入（2026-12-30 使用者要求「一個月有出席三次的課才在補課範圍」）
_fut = lambda k: [r for g in classes.stop_records(_lid0) for r in g[k] if r['course']['id'] == c_read and r['day'] == sd.isoformat()]
with classes.Tx() as c:
    c.execute("UPDATE attendance SET mode='x-'||mode WHERE learner_id=? AND course_id=? AND substr(day,1,7)=? AND mode<>'缺課'", (_lid0, c_read, sd.isoformat()[:7]))
    c.execute("UPDATE attendance SET cancelled_at=COALESCE(cancelled_at,'測試') WHERE learner_id=? AND course_id=? AND substr(day,1,7)=? AND mode LIKE 'x-%'", (_lid0, c_read, sd.isoformat()[:7]))
check(not _fut('rows') and [r['future'] for r in _fut('skipped')] == [True], '即將停課、當月出席未滿 3 次：先不列入')
check('月目前出席 0 次' in body(amy.get(f'/admin/classes/learner/{_lid0}')), '未列入的寫出目前出席次數')
with classes.Tx() as c:
    for _i in (1, 2, 3):
        c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, deducted, at) VALUES (?,?,?,'測試',0,'')", (_lid0, c_read, sd.replace(day=_i).isoformat()))
check(_fut('rows') and not _fut('skipped') and not any(r['future'] for g in classes.stop_records(_lid0) for r in g['pending']), '出席滿 3 次後自動列入，停課當天過後才待處理')
with classes.Tx() as c:
    c.execute("DELETE FROM attendance WHERE mode='測試'")
    c.execute("UPDATE attendance SET cancelled_at=NULL WHERE cancelled_at='測試'")
    c.execute("UPDATE attendance SET mode=substr(mode,3) WHERE mode LIKE 'x-%'")
# 停課日放到過去，才算「待處理」（未來的停課是「即將停課」）
_past = sd - timedelta(days=7 * ((sd - T).days // 7 + 1))
with classes.Tx() as c:
    c.execute('UPDATE suspensions SET day=? WHERE id=?', (_past.isoformat(), su['id']))
    c.execute('UPDATE enrollments SET created_at=? WHERE course_id=?', ((_past - timedelta(days=1)).isoformat() + ' 00:00', c_read))
_have = {r['day'] for r in classes.q("SELECT day FROM attendance WHERE learner_id=? AND course_id=? AND cancelled_at IS NULL AND mode<>'缺課' AND substr(day,1,7)=?",
                                      (_lid0, c_read, _past.isoformat()[:7]))}
_odays = [d for d in (_past.replace(day=i) for i in range(1, 29)) if d != _past and d.isoformat() not in _have][:max(0, 3 - len(_have))]
with classes.Tx() as c:
    for _d in _odays[:-1]:
        c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, deducted, at) VALUES (?,?,?,?,0,?)", (_lid0, c_read, _d.isoformat(), '實體', classes.now_str()))
_recs = classes.stop_records(_lid0)
check(not any(r['course']['id'] == c_read and r['day'] == _past.isoformat() for g in _recs for r in g['rows'])
      and any(r['day'] == _past.isoformat() for g in _recs for r in g['skipped']), '當月這門課出席未滿 3 次：不列入後台停課紀錄')
with classes.Tx() as c:
    c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, deducted, at) VALUES (?,?,?,?,0,?)", (_lid0, c_read, _odays[-1].isoformat(), '實體', classes.now_str()))
# 2026-12-30 使用者要求「兩堂的課只來一堂的話不算」：點名單標「只上 1 堂」，扣堂不變、不計入出席次數
_pa = q1('SELECT id, deducted FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND cancelled_at IS NULL', (_lid0, c_read, _odays[-1].isoformat()))
_pn = lambda: next(r['month_n'] for r in classes.owed_sessions(_lid0) if r['course']['id'] == c_read and r['day'] == _past.isoformat())
_ps = lambda act: amy.post(f'/admin/classes/roll/{c_read}', data=dict(csrf='tok-amy', day=_odays[-1].isoformat(), action=act, att=_pa['id']))
_pd = q1('SELECT deduct FROM courses WHERE id=?', (c_read,))['deduct']
with classes.Tx() as c:
    c.execute('UPDATE courses SET deduct=1 WHERE id=?', (c_read,))
_n0 = _pn()
_ps('part')
check(_pn() == _n0 and "value='part'" not in body(amy.get(f'/admin/classes/roll/{c_read}?day={_odays[-1]}')), '一次 1 堂的課沒有「只上 1 堂」')
with classes.Tx() as c:
    c.execute('UPDATE courses SET deduct=2 WHERE id=?', (c_read,))
_ps('part')
check(_pn() == _n0 - 1 and q1('SELECT deducted FROM attendance WHERE id=?', (_pa['id'],))['deducted'] == _pa['deducted']
      and '取消標記' in body(amy.get(f'/admin/classes/roll/{c_read}?day={_odays[-1]}')), '標「只上 1 堂」：不計入當月出席次數，扣堂不變')
_ps('part_off')
check(_pn() == _n0, '取消標記後恢復計算')
with classes.Tx() as c:
    c.execute('UPDATE courses SET deduct=? WHERE id=?', (_pd, c_read))
_recs = classes.stop_records(_lid0)
_g = next((g for g in _recs if any(r['course']['id'] == c_read and r['day'] == _past.isoformat() for r in g['rows'])), None)
check(_g and _g['card'] and _g['pending'], '當月出席滿 3 次：後台學員頁依方案分組列出待處理的停課紀錄')
_lp = body(amy.get(f'/admin/classes/learner/{_lid0}'))
check('停課影響紀錄' in _lp and '延長方案期限' in _lp and '待處理' in _lp, '後台學員頁有停課影響紀錄與手動延期')
check(_lid0 and '停課影響紀錄' in body(amy.get('/admin/classes/stop-records')), '停課影響紀錄總表')
# 一次停課一筆，展開看受影響的學員；只列快到期、建議日期還沒過去的方案（2026-12-31 使用者要求）
_cid9 = _g['card']['id']
_end0, _mk0 = (lambda r: (r['end_date'], r['makeup_end']))(q1('SELECT end_date, makeup_end FROM cards WHERE id=?', (_cid9,)))
def _set_end(n):
    with classes.Tx() as c:
        c.execute('UPDATE cards SET end_date=?, makeup_end=? WHERE id=?', ((T + timedelta(days=n)).isoformat(), (T + timedelta(days=60)).isoformat(), _cid9))
def _evs(**k):
    return [e for e in classes.stop_events(**k)[0] if any(x['l']['id'] == _lid0 and x['g']['card']['id'] == _cid9 for x in e['people'])]
_due0 = lambda: any(x['l']['id'] == _lid0 and x['card']['id'] == _cid9 for x in classes.stop_due_list(due_only=True))
_got = {}
for _n in (classes.STOP_DUE_DAYS, classes.STOP_DUE_DAYS + 1, -1, -60):
    _set_end(_n)
    _got[_n] = (bool(_evs()), _due0())
check(_got == {classes.STOP_DUE_DAYS: (True, True), classes.STOP_DUE_DAYS + 1: (False, False), -1: (True, True), -60: (False, False)}, f'只列 30 天內到期或剛過期的，首頁件數一致 {_got}')
check(any(g['card'] and g['card']['id'] == _cid9 and g['pending'] and g['past'] for g in classes.stop_records(_lid0)), '不列出的停課紀錄仍在學員頁、狀態沒有改')
def _ask():
    rs = classes.mark_past(_lid0, classes.owed_sessions(_lid0))
    return {classes.stop_chip(r) for r in rs if r['course']['id'] == c_read and r['day'] == _past.isoformat()}, [classes.stop_why(r) for r in rs if r.get('past')]
_a1 = _ask()
check(_a1[0] == {classes.STOP_ASK} and set(_a1[1]) == {'原方案已到期'} and any(r['status'] == 'owed' for r in classes.owed_sessions(_lid0)), f'學生端：建議日期已過的停課寫「請洽櫃台」，紀錄狀態不變 {_a1}')
_set_end(10)
check(_ask() == ({'確認中'}, []), f'方案還沒過期的照舊寫「確認中」 {_ask()}')
_ev = [e for e in _evs() if e['course'] and e['course']['id'] == c_read and e['first'] == _past.isoformat()]
check(len(_ev) == 1 and _ev[0]['n'] == len({x['l']['id'] for x in _ev[0]['people']}), '同一門課同一天的停課是一筆事件，人數不重複計算')
check(classes.stop_events(lambda l: False) == ([], []) and classes.stop_events(s='查無此人') == ([], []), '看不到的學員不列出事件；搜尋不到就沒有')
with classes.Tx() as c:      # 連續兩天的全校停課＝一筆
    _xid = c.execute("INSERT INTO extensions (name, first_day, days, by, at) VALUES ('測試連假',?,2,'x','')", ((_past - timedelta(days=1)).isoformat(),)).lastrowid
    c.execute('UPDATE suspensions SET cancelled_at=? WHERE id=?', ('測試', su['id']))
_all = [e for e in _evs() if e['reason'] == '測試連假']
check(len(_all) == 1 and _all[0]['course'] is None and (_all[0]['first'], _all[0]['last']) == ((_past - timedelta(days=1)).isoformat(), _past.isoformat())
      and '測試連假' in body(amy.get('/admin/classes/stop-records')), '連續幾天的全校停課合成一筆事件')
with classes.Tx() as c:
    c.execute('DELETE FROM extensions WHERE id=?', (_xid,))
    c.execute('UPDATE suspensions SET cancelled_at=NULL WHERE id=?', (su['id'],))
amy.post(f'/admin/classes/learner/{_lid0}', data=dict(csrf='tok-amy', action='stop_waive', card=_cid9, rec=f'{c_read}|{_past.isoformat()}', reason='測試不延'))
check(not [e for e in _evs() if e['course'] and e['course']['id'] == c_read and e['first'] == _past.isoformat()] and any(x['l']['id'] == _lid0 for e in classes.stop_events()[1] for x in e['people'])
      and '不延長（測試不延）' in body(amy.get('/admin/classes/stop-records')), '處理後移出待處理，收到「已處理」並寫出結果')
amy.post(f'/admin/classes/learner/{_lid0}', data=dict(csrf='tok-amy', action='stop_reset', card=_cid9, rec=f'{c_read}|{_past.isoformat()}'))
with classes.Tx() as c:
    c.execute('UPDATE cards SET end_date=?, makeup_end=? WHERE id=?', (_end0, _mk0, _cid9))
# 扣堂數的方案停課一次補一週：後台算好建議延到哪一天，不自動改（2026-12-24 使用者要求）
if _g and _g['card']:
    _gc = _g['card']
    with classes.Tx() as c:
        _qs = c.execute('SELECT subject_id, quota FROM card_subjects WHERE card_id=?', (_gc['id'],)).fetchall()
        c.execute('UPDATE card_subjects SET quota=40 WHERE card_id=? AND quota IS NULL', (_gc['id'],))
    def _grp():
        return next(g for g in classes.stop_records(_lid0) if g['card'] and g['card']['id'] == _gc['id'])
    _s = _grp()
    _wk = {classes.week_of(r['day']) for r in _s['pending']}
    check(_s['suggest'] == 7 * len(_wk) and classes.pdate(_s['suggest_end']) == classes.pdate(_gc['end_date']) + timedelta(days=_s['suggest']), '扣堂數方案：每停課一週建議延 7 天並算好日期')
    check(q1('SELECT end_date FROM cards WHERE id=?', (_gc['id'],))['end_date'] == _gc['end_date'], '只是建議，方案結束日沒有自動改')
    _lp = body(amy.get(f'/admin/classes/learner/{_lid0}'))
    check('建議延長' in _lp and _s['suggest_end'] in _lp and f'value="{_s["suggest"]}"' in _lp, '學員頁顯示建議日期並先填好天數')
    _set_end(10)
    check(_grp()['suggest_end'] in body(amy.get('/admin/classes/stop-records')), '停課影響紀錄總表顯示建議延至哪一天')
    with classes.Tx() as c:
        c.execute('UPDATE cards SET end_date=?, makeup_end=? WHERE id=?', (_end0, _mk0, _cid9))
    check('>確認中</span>' in zones() or '不符合補課條件' in zones() or _lid0 != classes.learner_of_student(db.session.get(Student, st_id))['id'], '學生端：扣堂數方案判斷前標確認中')
    # 同一週另一門課也停：仍算一週；已延期過的那一週不再算
    _o2 = dict(next(r for r in _s['pending']))
    _rows0 = classes.owed_sessions
    _day2 = (_past + timedelta(days=1 if _past.weekday() < 6 else -1)).isoformat()
    classes.owed_sessions = lambda *a, **k: [dict(r) for r in _rows0(*a, **k)] + [dict(_o2, day=_day2)]
    check(_grp()['suggest'] == _s['suggest'], '同一週停兩堂只算一週')
    classes.owed_sessions = lambda *a, **k: [dict(r) for r in _rows0(*a, **k)] + [dict(_o2, day=(_past - timedelta(days=7)).isoformat())]
    check(_grp()['suggest'] == _s['suggest'] + 7, '不同週停課各補一週')
    classes.owed_sessions = lambda *a, **k: [dict(r) for r in _rows0(*a, **k)] + [dict(_o2, day=_day2, status='extended')]
    check(_grp()['suggest'] == _s['suggest'] - 7, '已延期過的那一週不重複算')
    classes.owed_sessions = _rows0
    # 延 7 天時上課、補課期限都只多 7 天（英文堂數制補課期間＝上課期間，不能變成多 14 天）
    with classes.Tx() as c:
        _u0 = c.execute('SELECT ' + classes.CARD_UNTIL + ' u FROM cards WHERE id=?', (_gc['id'],)).fetchone()['u']
        classes.shift_card_end(c, _gc['id'], 14, same_makeup=True)
        _u1 = c.execute('SELECT ' + classes.CARD_UNTIL + ' u FROM cards WHERE id=?', (_gc['id'],)).fetchone()['u']
        check(abs((classes.pdate(_u1) - classes.pdate(_u0)).days - 14) <= 3, '停課延期：補課期限也只多同樣天數')
        c.execute('UPDATE cards SET end_date=?, makeup_end=? WHERE id=?', (_gc['end_date'], _gc['makeup_end'], _gc['id']))
        for x in _qs:
            c.execute('UPDATE card_subjects SET quota=? WHERE card_id=? AND subject_id=?', (x['quota'], _gc['id'], x['subject_id']))
    # 英文堂數制 6 個月（1/1～6/30，可補課到 12/31）延 7 天 → 上課到 7/7、可補課到隔年 1/7
    with classes.Tx() as c:
        _en = c.execute("SELECT id FROM subjects WHERE grp='英文' LIMIT 1").fetchone()['id']
        _ec = c.execute("INSERT INTO cards (learner_id, plan_name, start_date, end_date, active) VALUES (?,'測試英文 40 堂','2026-01-01','2026-06-30',1)", (_lid0,)).lastrowid
        c.execute('INSERT INTO card_subjects (card_id, subject_id, quota) VALUES (?,?,40)', (_ec, _en))
        _un = lambda: c.execute('SELECT ' + classes.CARD_UNTIL + ' u FROM cards WHERE id=?', (_ec,)).fetchone()['u']
        check(_un() == '2026-12-31', '英文堂數制 6 個月：可補課到 12/31')
        check(classes.shift_card_end(c, _ec, 7, same_makeup=True) == ('2026-06-30', '2026-07-07') and _un() == '2027-01-07', '英文堂數制延 7 天：上課、補課期限都只多 7 天')
        classes.shift_card_end(c, _ec, 7, same_makeup=True)
        check(_un() == '2027-01-14', '再延 7 天：補課期限跟著再往後')
        c.execute('DELETE FROM card_subjects WHERE card_id=?', (_ec,))
        c.execute('DELETE FROM cards WHERE id=?', (_ec,))
    if all(x['quota'] is None for x in _qs):
        check(_grp()['suggest'] == 0, '不限堂數的方案不自動建議天數')
if _g and _g['card']:
    _cid = _g['card']['id']
    _e0 = q1('SELECT end_date FROM cards WHERE id=?', (_cid,))['end_date']
    _key = f"{c_read}|{_past.isoformat()}"
    r = amy.post(f'/admin/classes/learner/{_lid0}', data=dict(csrf='tok-amy', action='stop_extend', card=_cid, rec=_key, days='0'), follow_redirects=True)
    check(q1('SELECT end_date FROM cards WHERE id=?', (_cid,))['end_date'] == _e0, '延期天數不正確時擋下')
    ro.post(f'/admin/classes/learner/{_lid0}', data=dict(csrf='tok-ro', action='stop_extend', card=_cid, rec=_key, days='7'))
    check(q1('SELECT end_date FROM cards WHERE id=?', (_cid,))['end_date'] == _e0, '唯讀人員不能延期')
    amy.post(f'/admin/classes/learner/{_lid0}', data=dict(csrf='tok-amy', action='stop_extend', card=_cid, rec=_key, days='10', reason='老師請假補償'))
    _e1 = q1('SELECT end_date FROM cards WHERE id=?', (_cid,))['end_date']
    check(classes.pdate(_e1) - classes.pdate(_e0) == timedelta(days=10), '工作人員手動延期 10 天，方案結束日延後')
    _m = q1('SELECT * FROM owed_marks WHERE learner_id=? AND course_id=? AND day=?', (_lid0, c_read, _past.isoformat()))
    check(_m and _m['status'] == 'extended' and '10' in _m['note'], '停課紀錄標成已延期')
    check(q1("SELECT 1 FROM logs WHERE learner_id=? AND kind='停課延期' AND text LIKE '%手動延長 10 天%'", (_lid0,)), '手動延期寫進學員紀錄')
    amy.post(f'/admin/classes/learner/{_lid0}', data=dict(csrf='tok-amy', action='stop_reset', card=_cid, rec=_key))
    check(not q1('SELECT 1 FROM owed_marks WHERE learner_id=? AND course_id=? AND day=?', (_lid0, c_read, _past.isoformat())), '改回待處理')
    amy.post(f'/admin/classes/learner/{_lid0}', data=dict(csrf='tok-amy', action='stop_waive', card=_cid, rec=_key))
    check(q1('SELECT status FROM owed_marks WHERE learner_id=? AND course_id=? AND day=?', (_lid0, c_read, _past.isoformat()))['status'] == 'waived', '標為不需延期')
    with classes.Tx() as c:
        c.execute('UPDATE cards SET end_date=?, makeup_end=NULL WHERE id=?', (_e0, _cid))
        c.execute('DELETE FROM owed_marks')
    # 方案快到期：首頁待辦提醒
    with classes.Tx() as c:
        c.execute('UPDATE cards SET end_date=? WHERE id=?', ((T + timedelta(days=5)).isoformat(), _cid))
    check(any(x['due'] and x['l']['id'] == _lid0 for x in classes.stop_due_list()), '方案 30 天內到期、還有待處理停課紀錄 → 列入提醒')
    check('停課延期待判斷' in body(amy.get('/admin/')), '後台首頁待辦提醒判斷延期')
    with classes.Tx() as c:
        c.execute('UPDATE cards SET end_date=? WHERE id=?', (_e0, _cid))
with classes.Tx() as c:
    c.execute('UPDATE suspensions SET day=? WHERE id=?', (sd.isoformat(), su['id']))
    c.execute('DELETE FROM attendance WHERE learner_id=? AND course_id=? AND day IN (%s)' % ','.join('?' * len(_odays)), (_lid0, c_read) + tuple(d.isoformat() for d in _odays))
amy.post('/admin/classes/suspensions', data=dict(csrf='tok-amy', action='cancel', id=su['id']))
check(q1('SELECT cancelled_at FROM suspensions WHERE id=?', (su['id'],))['cancelled_at'], '取消停課')
check(not [r for r in classes.owed_sessions() if r['course']['id'] == c_read and r['day'] == sd.isoformat()], '取消停課後不再列入停課紀錄')
with classes.Tx() as c:
    _ext = c.execute("INSERT INTO extensions (name, first_day, days, at) VALUES ('測試連假', ?, 1, ?)", (sd.isoformat(), classes.now_str())).lastrowid
check([r for r in classes.owed_sessions() if r['course']['id'] == c_read and r['day'] == sd.isoformat() and r['kind'] == '全校停課' and r['reason'] == '測試連假'],
      '全校停課（國定假日）那天有課的學員也列入停課紀錄')
# 學生端的下一堂課、課表、雲端補課都要跳過全校停課（2026-12-29：跨年停課期間「下一堂課」仍顯示停課那天）
_mine = classes.enrolled(_lid0)
_nx0 = classes.next_class(_lid0, _mine)
check(_nx0, '有下一堂課可以比對')
with classes.Tx() as c:
    _ext2 = c.execute("INSERT INTO extensions (name, first_day, days, at) VALUES ('測試跨年', ?, 1, ?)", (_nx0['day'].isoformat(), classes.now_str())).lastrowid
_nx1 = classes.next_class(_lid0, _mine)
check(not _nx1 or _nx1['day'] > _nx0['day'], '下一堂課跳過全校停課的日子')
check(classes.day_stop(_nx0['id'], _nx0['day'])['reason'] == '測試跨年', '學生端看得到停課原因')
check(not [x for x in classes.makeup_options(_lid0) if x['day'] == _nx0['day']], '全校停課那天不列入雲端補課')
with classes.Tx() as c:
    c.execute('DELETE FROM extensions WHERE id=?', (_ext2,))
with classes.Tx() as c:
    c.execute('DELETE FROM extensions WHERE id=?', (_ext,))
    c.execute('DELETE FROM owed_marks')
ro.post('/admin/classes/suspensions', data=dict(csrf='tok-ro', action='add', course=c_read, day=sd.isoformat()))
check(not q1('SELECT 1 FROM suspensions WHERE course_id=? AND day=? AND cancelled_at IS NULL', (c_read, sd.isoformat())), '唯讀人員不能登記停課')

print('課程單元與講義（老師上傳）')
with open(admin_file, encoding='utf-8') as f:
    _users = json.load(f)
_users['users']['kate'] = user('teacher', 'kate')
_users['users']['kate']['name'] = '測試教師凱特'     # 不能和匯入的 Kate老師 同名，否則會自動對應
with open(admin_file, 'w', encoding='utf-8') as f:
    json.dump(_users, f)
kate = staff('kate')


def teach(cl, **kw):     # 「上傳講義」一整週（7 天）的內容
    return ''.join(body(cl.get('/admin/classes/teach', query_string=dict(kw, day=(T + timedelta(days=i)).isoformat()))) for i in range(7))


check(all(kate.get(u).headers.get('Location', '').endswith('/admin/classes/teach') for u in ('/admin/', '/admin/classes/timetable', f'/admin/classes/course/{c_conv}')),
      '教師的首頁、課表、課程頁都直接到「上傳講義」')
print('個別老師只能管理自己課程的講義')
with classes.Tx() as c:
    t_kate = c.execute("INSERT INTO teachers (name) VALUES ('Kate測試老師')").lastrowid
    t_other = c.execute("INSERT INTO teachers (name) VALUES ('別的測試老師')").lastrowid
    c.execute('UPDATE courses SET teacher_id=? WHERE id IN (?,?)', (t_kate, c_conv, c_jp))
    c.execute('UPDATE courses SET teacher_id=? WHERE id=?', (t_other, c_kor))
html = teach(kate)
check('尚未對應到課表上的老師' in html and '測試會話' not in html, '尚未對應課表老師的教師看不到任何課程並說明')
r = kate.post(f'/admin/classes/course/{c_conv}', data={'csrf': 'tok-kate', 'action': 'unit_add', 'title': '未對應'})
check(r.status_code == 403 and not q1("SELECT 1 FROM course_units WHERE title='未對應'"), '尚未對應時不能上傳')
amy.post('/admin/staff/kate', data=dict(csrf='tok-amy', action='link_teacher', cls_teacher=t_kate))
check('cls_teacher' not in json.load(open(admin_file, encoding='utf-8'))['users']['kate'], '一般工作人員不能設定教師對應')
boss.post('/admin/staff/kate', data=dict(csrf='tok-boss', action='link_teacher', cls_teacher=t_kate))
check(json.load(open(admin_file, encoding='utf-8'))['users']['kate'].get('cls_teacher') == t_kate, '管理者設定教師帳號對應的課表老師')
html = teach(kate)
check('測試會話' in html and '測試日文' in html and '測試文法' not in html, '教師只看得到自己任課的課程')
r = kate.get(f'/admin/classes/course/{c_kor}')
check(r.status_code == 302, '教師打不開別的老師的課程頁')
r = kate.post(f'/admin/classes/course/{c_kor}', data={'csrf': 'tok-kate', 'action': 'unit_add', 'title': '別人的課'})
check(r.status_code == 403 and not q1("SELECT 1 FROM course_units WHERE title='別人的課'"), '教師不能替別的老師的課上傳講義')
with classes.Tx() as c:
    oid = c.execute("INSERT INTO course_units (course_id, title, active, created_at) VALUES (?,?,1,?)", (c_kor, '他人講義', classes.now_str())).lastrowid
check(kate.get(f'/admin/classes/unit/{oid}/file').status_code == 403, '教師不能下載別的老師課程的講義')
with classes.Tx() as c:
    c.execute('DELETE FROM course_units WHERE id=?', (oid,))
boss.post('/admin/staff/kate', data=dict(csrf='tok-boss', action='link_teacher', cls_teacher=''))
with classes.Tx() as c:
    c.execute('UPDATE teachers SET name=? WHERE id=?', (json.load(open(admin_file, encoding='utf-8'))['users']['kate']['name'], t_kate))
check('測試會話' in teach(kate), '未設定時依名稱自動對應到同名的課表老師')
check(kate.get('/admin/classes').status_code == 302 and kate.get('/admin/classes/attendance').status_code == 302
      and kate.get(f'/admin/classes/roll/{c_conv}').status_code == 302, '教師不能課程報到、點名、出席查詢（只能上傳講義）')
_side = html.split('<aside')[1].split('</aside>')[0]
check('上傳講義</a>' in _side and not any(w in _side for w in ('首頁</a>', '課表管理', '排課選課', '打卡區', '業務專區')), '教師的選單只有上傳講義')
r = kate.get('/admin/classes/learners')
check(r.status_code == 302, '教師不能看學員管理')
check(kate.get('/admin/students').status_code == 302 and kate.get('/admin/leads').status_code in (302, 403), '教師不能進 AI學習系統管理後台、諮詢名單')
check(kate.get(f'/dashboard/{st_id}').status_code == 302, '教師不能預覽學生畫面')
print('教師上傳講義：選日期 → 單元照月課表填的 → 上傳')
_wd = classes.course(c_conv)['weekday']
_d = next(d for d in (T + timedelta(days=(_wd - T.weekday()) % 7 + 7 * k) for k in range(1, 9)) if not classes.closures(d, d) and not classes.suspended(c_conv, d))


def up(cl, course_id, d, name='a.pdf', data=b'%PDF-1.4 x', tok='kate'):
    return cl.post('/admin/classes/teach', data=dict(csrf='tok-' + tok, course_id=course_id, day=str(d), file=(io.BytesIO(data), name)), content_type='multipart/form-data')


def titles():
    return [u['title'] for u in classes.course_units(c_conv, day=_d) if u['day']]


def note(text):
    return amy.post('/admin/classes/month', data=dict(csrf='tok-amy', course_id=c_conv, day=_d.isoformat(), text=text), headers={'X-Requested-With': 'fetch'})


_page = lambda: body(kate.get(f'/admin/classes/teach?day={_d}'))  # noqa: E731
check('單元尚未填寫' in _page() and 'name="title"' not in _page(), '月課表還沒填單元時說明，老師不用自己命名')
check(up(kate, c_conv, _d, '先傳.pdf').get_json()['ok'] and titles() == [classes.UNIT_NO_NOTE], '還沒填單元也可以先上傳')
note('Unit 5-1')
check('Unit 5-1' in _page() and titles() == ['Unit 5-1'], '工作人員在月課表填單元後，已上傳的講義名稱跟著改')
check(up(kate, c_conv, _d, '第二份.pdf').get_json()['ok'] and titles() == ['Unit 5-1'] * 2 and '先傳.pdf' in _page() and '第二份.pdf' in _page(), '同一天可以傳多份，都歸在那個單元')
_n = len(titles())
check(up(kate, c_kor, T + timedelta(days=(classes.course(c_kor)['weekday'] - T.weekday()) % 7)).status_code == 403, '直接送出也不能上傳到別的老師的課')
check([up(kate, c_conv, x).status_code for x in (_d + timedelta(days=1), 'x', T - timedelta(days=700), T + timedelta(days=700))] == [400] * 4, '沒有課的日期、超出範圍的日期擋下')
check(up(kate, c_conv, _d, 'x.exe').status_code == 400 and up(kate, c_conv, _d, 'x.pdf', b'').status_code == 400 and len(titles()) == _n, '檔案種類不合、空檔擋下')
check(up(amy, c_conv, _d, tok='amy').status_code == 302 and len(titles()) == _n, '工作人員不從這一頁上傳')
with classes.Tx() as c:
    _s1 = c.execute("INSERT INTO suspensions (course_id, day, reason) VALUES (?,?,'老師請假')", (c_conv, _d.isoformat())).lastrowid
check('停課（老師請假）' in _page() and up(kate, c_conv, _d).status_code == 400, '停課的日子標出來、不能上傳')
with classes.Tx() as c:
    c.execute('DELETE FROM suspensions WHERE id=?', (_s1,))
_uo = classes.course_units(c_conv, day=_d)[-1]['id']
with classes.Tx() as c:
    _ok = c.execute("INSERT INTO course_units (course_id, title, active, day, created_at) VALUES (?,?,1,?,?)", (c_kor, '他人講義', T.isoformat(), classes.now_str())).lastrowid
check(kate.post('/admin/classes/teach', data=dict(csrf='tok-kate', action='remove', id=_ok)).status_code == 403, '不能移除別的老師的講義')
kate.post('/admin/classes/teach', data=dict(csrf='tok-kate', action='remove', id=_uo))
check(len(titles()) == _n - 1 and q1('SELECT 1 FROM course_units WHERE id=? AND active=0', (_uo,)), '移除＝下架，資料保留')
boss.post('/admin/view-as', data=dict(csrf='tok-boss', role='teacher'))
check('預覽老師' in teach(boss) and '測試文法' in teach(boss, t=t_other) and '測試會話' not in teach(boss, t=t_other)
      and '測試會話' in teach(boss, t=t_kate) and '測試文法' not in teach(boss, t=t_kate), '擁有者的教師視角：選一位老師，看到的和那位老師相同')
boss.post('/admin/view-as', data=dict(csrf='tok-boss', role='admin'))
with classes.Tx() as c:
    _t = {n: c.execute('INSERT INTO teachers (name) VALUES (?)', (n,)).lastrowid for n in ('Hoxx/Hirxx老師', 'Hirxx老師', 'Hirxxko老師')}
_ids = lambda **u: admin.own_teacher_ids(dict(role='teacher', **u))  # noqa: E731
check(_ids(name='hoxx', username='x1') == {_t['Hoxx/Hirxx老師']} and _ids(name='Hirxx老師', username='x2') == {_t['Hoxx/Hirxx老師'], _t['Hirxx老師']}
      and _ids(name='z', username='x3', cls_teacher=_t['Hirxx老師']) == {_t['Hoxx/Hirxx老師'], _t['Hirxx老師']}
      and _ids(name='', username='x4') == set(), '合授的課兩位老師都看得到，名稱相近的不會混在一起')
with classes.Tx() as c:
    c.execute('DELETE FROM teachers WHERE id IN (?,?,?)', tuple(_t.values()))
    c.execute('DELETE FROM course_units WHERE id=? OR from_note=1', (_ok,))
    c.execute('DELETE FROM session_notes WHERE course_id=? AND day=?', (c_conv, _d.isoformat()))
kate.post(f'/admin/classes/course/{c_conv}', data={'csrf': 'tok-kate', 'action': 'unit_add', 'title': 'Unit 1 講義', 'note': '預習', 'day': T.isoformat(),
                                                   'file': (io.BytesIO(b'%PDF-1.4 test'), 'unit1.pdf')}, content_type='multipart/form-data')
un = q1("SELECT * FROM course_units WHERE title='Unit 1 講義'")
check(un and un['file_name'] == 'unit1.pdf' and os.path.exists(os.path.join(classes.unit_dir(), un['file'])), '教師上傳講義')
kate.post(f'/admin/classes/course/{c_conv}', data={'csrf': 'tok-kate', 'action': 'unit_add', 'title': '壞檔', 'day': T.isoformat(),
                                                   'file': (io.BytesIO(b'MZ'), 'x.exe')}, content_type='multipart/form-data')
check(not q1("SELECT 1 FROM course_units WHERE title='壞檔'"), '不接受的檔案類型被擋下')
check(un and un['day'] == T.isoformat(), '講義記下上課日期')
kate.post(f'/admin/classes/course/{c_conv}', data={'csrf': 'tok-kate', 'action': 'unit_add', 'title': '沒選日期', 'note': 'x'})
check(not q1("SELECT 1 FROM course_units WHERE title='沒選日期'"), '沒選上課日期被擋下')
kate.post(f'/admin/classes/course/{c_conv}', data={'csrf': 'tok-kate', 'action': 'unit_add', 'title': '日期錯', 'note': 'x', 'day': (T + timedelta(days=1)).isoformat()})
check(not q1("SELECT 1 FROM course_units WHERE title='日期錯'"), '上課日期不是這門課的星期被擋下')
kate.post(f'/admin/classes/course/{c_conv}', data={'csrf': 'tok-kate', 'action': 'unit_add', 'title': '下週講義', 'note': '下週用', 'day': (T + timedelta(days=7)).isoformat()})
check(q1("SELECT 1 FROM course_units WHERE title='下週講義'"), '老師可以先上傳之後日期的講義')
check([u['title'] for u in classes.course_units(c_conv, day=T)] == ['Unit 1 講義'], '當天點名與列印只列那一天的講義')
with classes.Tx() as c:
    c.execute("DELETE FROM course_units WHERE title='下週講義'")
r = kate.post(f'/admin/classes/course/{c_conv}', data=dict(csrf='tok-kate', action='remove', lid=lid))
check(r.status_code == 403 and q1('SELECT 1 FROM enrollments WHERE learner_id=? AND course_id=? AND removed_at IS NULL', (lid, c_conv)), '教師不能移出學員')
check(kate.get(f'/admin/classes/course/{c_conv}/edit').status_code == 302, '教師不能修改課程設定')
r = stu.get(f'/classes/{st_id}')
check('Unit 1 講義' in body(r) and '講義' in body(r), '學生「課程」頁看到講義')
r = stu.get(f"/classes/{st_id}/unit/{un['id']}/file")
if not r.data.startswith(b'%PDF'):      # 還沒報到的那一堂：先提示「拿講義視同扣課」，按確認才下載（check_handouts.py 詳細檢查）
    with stu.session_transaction() as s:
        _ht = s.get('cls_csrf')
    r = stu.post(f"/classes/{st_id}/unit/{un['id']}/file", data=dict(csrf=_ht), follow_redirects=True)
check(r.status_code == 200 and r.data.startswith(b'%PDF') and 'unit1.pdf' in r.headers.get('Content-Disposition', ''), '學生下載講義')
check(q1("SELECT 1 FROM logs WHERE learner_id=? AND kind='講義下載'", (lid,)), '下載講義記在學員紀錄')
kate.post(f'/admin/classes/course/{c_jp}', data={'csrf': 'tok-kate', 'action': 'unit_add', 'title': '日文講義', 'day': T.isoformat(), 'video_url': 'https://youtu.be/abcdefghijk'})
uj = q1("SELECT * FROM course_units WHERE title='日文講義'")
with classes.Tx() as c:
    c.execute('UPDATE enrollments SET removed_at=? WHERE learner_id=? AND course_id=?', (classes.now_str(), lid, c_jp))
check(stu.get(f"/classes/{st_id}/unit/{un['id']}/file").status_code == 200 and 'unit1' not in body(stu.get(f'/admin/classes/unit/{un["id"]}/file')),
      '學生不能進後台下載')
kate.post(f'/admin/classes/course/{c_conv}', data=dict(csrf='tok-kate', action='unit_toggle', id=un['id']))
check(stu.get(f"/classes/{st_id}/unit/{un['id']}/file").status_code == 404, '下架後學生下載不到')
check(amy.get(f"/admin/classes/unit/{un['id']}/file").status_code == 200, '工作人員照樣可以下載')
print('當天課程列印講義')
kate.post(f'/admin/classes/course/{c_conv}', data=dict(csrf='tok-kate', action='unit_toggle', id=un['id']))
r = amy.get('/admin/classes?day=' + day)
check('講義列印' in body(r) and f"/admin/classes/unit/{un['id']}/print" in body(r), '課程報到（當天課程）列出講義與列印按鈕')
r = amy.get(f'/admin/classes/roll/{c_conv}?day={day}')
check('本堂講義' in body(r) and f"/admin/classes/unit/{un['id']}/print" in body(r), '點名單上方有本堂講義可列印')
r = amy.get(f"/admin/classes/unit/{un['id']}/print")
check(r.status_code == 200 and 'inline=1' in body(r) and 'print()' in body(r), '列印頁顯示講義並跳出列印')
r = amy.get(f"/admin/classes/unit/{un['id']}/file?inline=1")
check(r.status_code == 200 and 'attachment' not in r.headers.get('Content-Disposition', ''), '列印用的講義直接在瀏覽器開啟')
check(kate.get(f"/admin/classes/unit/{un['id']}/print").status_code == 302, '教師不能列印（由工作人員列印）')
check(stu.get(f"/admin/classes/unit/{un['id']}/print").status_code == 302, '學生不能開列印頁')
amy.post('/admin/staff/kate', data=dict(csrf='tok-amy', action='make_staff'))
print('老師請假時的學生電話名單')
with classes.Tx() as c:
    c.execute("UPDATE learners SET phone='0912000111' WHERE id=?", (lid,))
    classes.enroll(c, lid, c_conv, classes.ONLINE)
r = amy.get(f'/admin/classes/course/{c_conv}/phones?day={day}')
check(r.status_code == 200 and '0912000111' in body(r) and '複製全部電話' in body(r) and '停課' in body(r), '工作人員看得到這堂課所有學生電話與通知範本')
check('no-store' in r.headers.get('Cache-Control', ''), '電話名單不快取')
r = amy.get(f'/admin/classes/course/{c_conv}/phones?day={day}&fmt=csv')
check(r.status_code == 200 and '0912000111' in r.get_data(as_text=True) and 'text/csv' in r.content_type, '可以下載電話名單 CSV')
check(kate.get(f'/admin/classes/course/{c_conv}/phones').status_code == 302, '教師帳號看不到學生電話')
check(stu.get(f'/admin/classes/course/{c_conv}/phones').status_code == 302, '學生看不到電話名單')
with classes.Tx() as c:     # 近三個月出席過、現在沒選這門課的學員，與很久以前出席的學員
    l_old = c.execute("INSERT INTO learners (name, phone, status, created_at) VALUES ('近期出席生','0912000222','active',?)", (classes.now_str(),)).lastrowid
    l_far = c.execute("INSERT INTO learners (name, phone, status, created_at) VALUES ('半年前出席生','0912000333','active',?)", (classes.now_str(),)).lastrowid
    c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, at) VALUES (?,?,?,?,?)", (l_old, c_conv, (classes.today() - timedelta(days=20)).isoformat(), '線上', classes.now_str()))
    c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, at) VALUES (?,?,?,?,?)", (l_far, c_conv, (classes.today() - timedelta(days=150)).isoformat(), '線上', classes.now_str()))
_b = body(amy.get(f'/admin/classes/course/{c_conv}/phones?day={day}'))
check('0912000222' in _b and '近三個月出席' in _b, '電話名單列出近三個月有出席的學員')
check('0912000333' not in _b, '三個月前的出席不列入')
with classes.Tx() as c:
    c.execute('DELETE FROM attendance WHERE learner_id IN (?,?)', (l_old, l_far))
    c.execute('DELETE FROM learners WHERE id IN (?,?)', (l_old, l_far))
d2 = (classes.today() + timedelta(days=21 - classes.today().weekday() + classes.course(c_conv)['weekday'])).isoformat()
r = amy.post(f'/admin/classes/roll/{c_conv}', data=dict(csrf='tok-amy', action='suspend', day=d2, reason='老師請假'))
check(r.status_code == 302 and '/phones' in r.headers.get('Location', ''), '登記停課後直接帶到學生電話名單')
_b = body(amy.get(f'/admin/classes/course/{c_conv}/phones?day={d2}'))
check('因老師請假停課' in _b, '通知範本帶入停課原因')
amy.post(f'/admin/classes/roll/{c_conv}', data=dict(csrf='tok-amy', action='unsuspend', day=d2))
print('講義只有老師新增，工作人員列印並看建議份數')
r = amy.post(f'/admin/classes/course/{c_conv}', data=dict(csrf='tok-amy', action='unit_add', title='工作人員講義'))
check(r.status_code == 403 and not q1("SELECT 1 FROM course_units WHERE title='工作人員講義'"), '工作人員不能新增講義')
_b = body(amy.get(f'/admin/classes/course/{c_conv}'))
check('id="unit-add"' not in _b and '工作人員負責列印' in _b, '工作人員的課程頁沒有新增講義表單')
_past = (T - timedelta(days=7)).isoformat()
_base = q1('SELECT COUNT(DISTINCT learner_id) n FROM attendance WHERE course_id=? AND day=? AND cancelled_at IS NULL', (c_conv, _past))['n']
with classes.Tx() as c:
    for _i in range(5):
        c.execute('INSERT INTO attendance (learner_id, course_id, day, mode, deducted, at) VALUES (?,?,?,?,0,?)', (9000 + _i, c_conv, _past, '線上', classes.now_str()))
    c.execute("INSERT INTO legacy_charges (legacy_id, course_id, day, amount, kind, at) VALUES (77, ?, ?, 1, 'charge', ?)", (c_conv, _past, classes.now_str()))
    c.execute('INSERT INTO attendance (learner_id, course_id, day, mode, deducted, at, cancelled_at) VALUES (9100,?,?,?,0,?,?)', (c_conv, _past, '線上', classes.now_str(), classes.now_str()))
_l = classes.last_class(c_conv, T)
check(_l and _l['day'] == _past and _l['n'] == _base + 6 and _l['copies'] == _base + 5, '上次上課人數含舊系統學員、不含取消的報到，建議份數＝人數－1')
_b = body(amy.get(f'/admin/classes/roll/{c_conv}?day={day}'))
check('建議列印' in _b and f'<b>{_base + 5}</b> 份' in _b, '點名頁本堂講義顯示建議列印份數')
_b = body(amy.get(f"/admin/classes/unit/{un['id']}/print?day={day}"))
check('建議列印' in _b and f'<strong>{_base + 5}</strong>' in _b, '講義列印頁顯示建議份數')
check(classes.last_class(c_conv, T - timedelta(days=400)) is None, '沒有上次紀錄時回 None')
print('列印課表（依校區，標教室與線上會議室）')
_tp = classes.q1("SELECT id FROM branches WHERE name='台北站前校'")['id']
_co = classes.course(c_conv)
r = amy.post(f'/admin/classes/course/{c_conv}/edit', data={'csrf': 'tok-amy', 'name': _co['name'], 'subject_id': _co['subject_id'],
             'teacher_id': _co['teacher_id'] or '', 'weekday': _co['weekday'], 'start': '19:00', 'end': '20:30', 'deduct': 1,
             'start_date': _co['start_date'], 'online': '1', f'b_{_tp}': '1', 'room_online': 'Zoom 1 號會議室', f'room_b_{_tp}': 'A 教室',
             'room_b_999': '不該存', 'meeting': '會議 ID 123 456 7890'})
_co = classes.course(c_conv)
check(r.status_code == 302 and _co['rooms'] == {'線上': 'Zoom 1 號會議室', '台北站前校': 'A 教室'}, '課程設定可填各上課方式的教室與線上會議室')
check('A 教室' in body(amy.get(f'/admin/classes/course/{c_conv}')), '課程頁顯示教室')
check('timetable/print' in body(amy.get('/admin/classes/timetable', follow_redirects=True)), '課表頁有列印課表按鈕')
_b = body(amy.get('/admin/classes/timetable/print?branch=台北站前校'))
check('台北站前校課表' in _b and '測試會話' in _b and 'A 教室' in _b and '同步線上：<b style="color:var(--campus-on)">Zoom 1 號會議室</b>' in _b, '校區課表標出教室與同步線上會議室')
check('測試文法' in _b and '教室未設定' in _b, '尚未設定教室的課標「教室未設定」')
_b = body(amy.get('/admin/classes/timetable/print?branch=線上'))
check('線上課表' in _b and 'Zoom 1 號會議室' in _b, '線上課表標出會議室')
check(f'cp{classes.campus_tone("台北站前校")}">台北站前</span> A 教室' in _b, '線上課表標出同步上課的實體校區（校區顏色）與教室')
check(len({classes.campus_tone(b['name']) for b in classes.branches()}) == len(classes.branches()) and classes.campus_tone('線上') == 'on',
      '每個校區顏色不同')
_b = body(amy.get('/admin/classes/timetable/print?branch=桃園站前校'))
check('測試會話' not in _b, '別的校區課表不會列出這門課')
_b = body(amy.get('/admin/classes/timetable/print'))
check('123 456 7890' in body(amy.get(f'/admin/classes/course/{c_conv}')) and '123 456 7890' not in _b
      and '會議 ID' not in _b and '密碼' not in _b, '列印週課表（全部校區）不印會議 ID 與密碼，課程頁照舊看得到')
check(_b.count('class="sheet ') >= 2, '全部校區：每個校區一頁')
check(amy.get('/admin/classes/timetable/print?branch=不存在').status_code == 404, '不存在的校區 404')
check(kate.get('/admin/classes/timetable/print').status_code == 302, '教師不能列印課表')
print('固定線上教室（Zoom 會議室）連動')
r = amy.post('/admin/classes/rooms', data={'csrf': 'tok-amy', 'action': 'add', 'name': 'Zoom 1 號會議室', 'url': 'https://us06web.zoom.us/j/1112223333',
             'meeting': '會議 ID 111 222 3333　密碼 999'})
check(r.status_code == 302 and classes.q1("SELECT id FROM online_rooms WHERE name='Zoom 1 號會議室'"), '可新增線上教室')
_co = classes.course(c_conv)
check(_co['zoom_room'] and _co['live_url'] == 'https://us06web.zoom.us/j/1112223333' and '111 222 3333' in _co['meeting'],
      '課程選了固定線上教室：上課連結與會議號碼改讀教室設定')
check(_co['own_meeting'] == '會議 ID 123 456 7890', '課程自己填的會議號碼保留作備用')
_b = body(amy.get('/admin/classes/rooms'))
check('Zoom 1 號會議室' in _b and '測試會話' in _b, '線上教室頁列出每間教室每週使用的課')
check('會議 ID 123 456 7890' in body(amy.get(f'/admin/classes/course/{c_conv}/edit')), '課程修改頁的備用欄位顯示課程自己的值')
_rid = classes.q1("SELECT id FROM online_rooms WHERE name='Zoom 1 號會議室'")['id']
amy.post('/admin/classes/rooms', data={'csrf': 'tok-amy', 'action': 'save', 'id': _rid, 'name': 'Zoom A', 'url': 'https://us06web.zoom.us/j/4445556666',
         'meeting': '會議 ID 444 555 6666'})
_co = classes.course(c_conv)
check(_co['rooms'].get('線上') == 'Zoom A' and _co['live_url'].endswith('4445556666'), '教室改名、改連結：使用這間教室的課一起更新')
check(amy.post('/admin/classes/rooms', data={'csrf': 'tok-amy', 'action': 'add', 'name': 'X', 'url': 'javascript:alert(1)'}).status_code == 302
      and not classes.q1("SELECT 1 FROM online_rooms WHERE name='X'"), '上課連結須為 https')
check(kate.get('/admin/classes/rooms').status_code == 302, '教師不能進線上教室頁')
check('/admin/classes/rooms' not in body(amy.get('/admin/classes/plans')), '側邊選單不列線上教室')
check('/admin/classes/learners/import' not in body(amy.get('/admin/classes/plans')), '側邊選單不列批次匯入')
check('/admin/classes/legacy' not in body(amy.get('/admin/classes/plans')), '側邊選單不列舊系統學員')
check('/admin/classes/learners/import' in body(amy.get('/admin/classes/learners')), '學員列表仍可進入匯入學員與堂數')
check('/admin/classes/rooms' in body(amy.get(f'/admin/classes/course/{c_conv}/edit')), '課程修改頁仍可進線上教室設定')
print('月課表（第幾堂自動算、停課不算、分期、進度備註）')
_sd = date(2026, 11, 2)                       # 週一開課，每期 5 堂
_co = dict(id=999999, weekday=0, start_date=_sd.isoformat(), end_date=None, term_len=5)
_f, _days = classes.month_dates((2026, 12))
check([d.day for d in _days[0]] == [7, 14, 21, 28], '月課表：2026 年 12 月的週一是 7、14、21、28 日')
# 11 月上了 11/2、9、16、23、30（11/16 停課）→ 4 堂；12/14 全校停課
_cells = classes.session_cells(_co, _days[0], {(999999, date(2026, 11, 16)): '老師請假'}, {date(2026, 12, 14): '颱風停課'},
                               {(999999, date(2026, 12, 7)): 'Unit 6'})
check([c['kind'] for c in _cells] == ['class', 'closed', 'class', 'class'], '月課表：全校停課那天標停課、不算堂數')
check([(c.get('k'), c.get('n')) for c in _cells] == [(5, 5), (None, None), (6, 1), (7, 2)], '月課表：停課不算堂數，每 5 堂換新的一期')
check(_cells[0]['last'] and _cells[2]['first'] and _cells[0]['note'] == 'Unit 6', '月課表：標出本期最後一堂、新一期第 1 堂與進度')
_c2 = classes.session_cells(dict(_co, start_date='2026-12-20'), _days[0], {}, {}, {})
check([c['kind'] for c in _c2] == ['new', 'new', 'class', 'class'] and _c2[2]['k'] == 1, '月課表：開課日以前標「新班登記中」')
_c3 = classes.session_cells(dict(_co, end_date='2026-12-15'), _days[0], {}, {}, {})
check(_c3[-1]['kind'] == 'end', '月課表：結束日以後標「已結業」')
_fin = lambda cs: [c['day'].day for c in cs if c.get('fin')]
_ce = lambda e: dict(_co, id=999999, weekday=0, start_date='2026-11-02', end_date=e, term_len=0)
_dd = [date(2026, 12, x) for x in (7, 14, 21, 28)]
check(_fin(classes.session_cells(_ce('2026-12-23'), _dd, {}, {}, {})) == [21], '月課表：結業前最後一堂課標出（淡灰底）')
check(_fin(classes.session_cells(_ce('2026-12-23'), _dd, {(999999, date(2026, 12, 21)): '老師請假'}, {}, {})) == [14], '月課表：最後一次停課時，前一堂才是最後一堂')
check(_fin(classes.session_cells(_ce('2027-01-04'), _dd, {}, {}, {})) == [] and _fin(classes.session_cells(_ce(None), _dd, {}, {}, {})) == [], '月課表：還沒到最後一堂、沒填結束日的不標')
check(classes.level_tone('I1-I2') == 4 and classes.level_tone('F-B1') == 1 and classes.level_tone('初級') == 0, '月課表：程度代號對應 LEVEL 顏色')
_ym = T.strftime('%Y-%m')
_b = body(amy.get(f'/admin/classes/month?branch=台北站前校&month={_ym}'))
check('月課表' in _b and '測試會話' in _b and 'ms-note' in _b, '月課表頁列出該校區的課，可填進度')
_day = next(c['day'] for sec in classes.month_sheet('台北站前校', (T.year, T.month)) for row in sec['rows']
            if row['co']['id'] == c_conv for c in row['cells'] if c['kind'] == 'class')
r = amy.post('/admin/classes/month', data={'csrf': 'tok-amy', 'branch': '台北站前校', 'month': _ym, 'course_id': c_conv,
                                          'day': _day.isoformat(), 'text': 'Unit 3-1'}, headers={'X-Requested-With': 'fetch'})
check(r.status_code == 200 and classes.q1('SELECT text FROM session_notes WHERE course_id=? AND day=?', (c_conv, _day.isoformat()))['text'] == 'Unit 3-1',
      '月課表：進度輸入後自動儲存')
with classes.Tx() as c:
    c.execute('INSERT INTO suspensions (course_id, day, reason, at) VALUES (?,?,?,?)', (c_conv, _day.isoformat(), '月課表測試停課', classes.now_str()))
_cell = f'data-c="{c_conv}" data-d="{_day.isoformat()}" data-stop'
_url = f'/admin/classes/month?branch=台北站前校&month={_ym}'
check(_cell in re.sub(r'\s+', ' ', body(amy.get(_url))) and _cell in body(amy.get(_url + '&view=table')), '月課表：老師請假那天也能編輯進度（卡片、表格檢視）')
check('ms-note"' not in body(amy.get(_url + '&print=1')), '月課表：列印版不出現輸入格')
with classes.Tx() as c:
    c.execute("DELETE FROM suspensions WHERE reason='月課表測試停課'")
check('class="wdc wdc0"' in body(amy.get(_url + '&print=1')) and '#111; color: #fff; font-size: 11px' not in body(amy.get(_url + '&print=1')), '月課表列印：配色同學生端，每個星期一種色塊')
check(all(('#' + x).lower() in open('static/theme.css', encoding='utf-8').read() for x in (classes.SHEET_HEAD, *classes.SHEET_TILES)), '月課表 Excel 的顏色和 theme.css 相同')
print('月課表：編輯程度・教材')
_info = lambda who_, field, text, cid=c_conv, tok='tok-amy': who_.post('/admin/classes/month', data={
    'csrf': tok, 'branch': '台北站前校', 'month': _ym, 'action': 'course_info', 'course_id': cid, 'field': field, 'text': text},
    headers={'X-Requested-With': 'fetch'})
_was = classes.q1('SELECT level, book FROM courses WHERE id=?', (c_conv,))
check(_info(amy, 'level', 'F-B1').status_code == 200 and _info(amy, 'book', 'Azar Blue 5th').status_code == 200
      and tuple(classes.q1('SELECT level, book FROM courses WHERE id=?', (c_conv,))) == ('F-B1', 'Azar Blue 5th'), '程度、教材可以直接在表上改')
_b = body(amy.get(f'/admin/classes/month?branch=台北站前校&month={_ym}&view=info'))
check('data-f="level"' in _b and 'data-f="book"' in _b and 'value="Azar Blue 5th"' in _b and 'lv-list' in _b, '編輯程度・教材：每門課一列、帶出目前內容')
_b = body(amy.get(f'/admin/classes/month?branch=台北站前校&month={_ym}&print=1'))
check('F-B1' in _b and 'Azar Blue 5th' in _b, '改好的程度、教材印在月課表')
_b = body(amy.get(f'/admin/classes/course/{c_conv}'))
check('F-B1' in _b and 'Azar Blue 5th' in _b, '課程頁顯示程度與教材')
_b = body(amy.get(f'/admin/classes/course/{c_conv}/edit'))
check('name="level"' in _b and 'name="book"' in _b and _b.index('name="book"') < _b.index('name="weekday"') < _b.index('cx-more'), '編輯課程：程度、教材直接顯示，不收在更多設定')
check(_info(amy, 'name', 'X').status_code == 400 and _info(amy, 'level', 'X', cid=987654).status_code == 400, '只能改程度與教材、課程須存在')
_info(kate, 'level', 'HACK', tok='tok-kate')
check(classes.q1('SELECT level FROM courses WHERE id=?', (c_conv,))['level'] == 'F-B1', '教師不能改程度')
_info(amy, 'level', _was['level'] or ''); _info(amy, 'book', _was['book'] or '')
r = amy.get('/admin/classes/timetable?branch=台北站前校')
check(r.status_code == 302 and '/admin/classes/month' in r.headers['Location'], '課表管理只留月課表：工作人員開課表直接到月課表')
_b = body(amy.get(f'/admin/classes/month?branch=台北站前校&month={_ym}'))
check(f'/admin/classes/course/{c_conv}"' in _b and 'ms-link' in _b, '月課表的課名可點進課程資訊')
check('ms-link' not in body(amy.get(f'/admin/classes/month?branch=台北站前校&month={_ym}&print=1')), '列印的月課表課名不是連結')
amy.post('/admin/classes/month', data={'csrf': 'tok-amy', 'branch': '台北站前校', 'month': _ym, 'action': 'month_note', 'text': '12/27 多益模考'})
_b = body(amy.get(f'/admin/classes/month?branch=台北站前校&month={_ym}&print=1'))
check('Unit 3-1' in _b and '12/27 多益模考' in _b and 'window.print' in _b and '返回' in _b, '月課表列印頁：印出進度與本月公告')
_b = body(amy.get(f'/admin/classes/month?branch=線上&month={_ym}&print=1'))
check('Zoom A' in _b and '<i>台北站前</i> <i>A 教室</i>' in _b and 'cp-tag cp' not in _b, '列印線上月課表：標出 Zoom 會議室與同步的實體校區教室')
check('444 555 6666' not in _b and '密碼' not in _b and '線上會議室' not in _b
      and '444 555 6666' not in body(amy.get(f'/admin/classes/month?branch=台北站前校&month={_ym}&print=1')), '列印月課表不印會議 ID 與密碼')
# 匯出成檔案（2026-12-24 使用者要求「課表要可以匯出成檔案供儲存」）
import io as _io
from openpyxl import load_workbook as _lw
_xl = lambda r_: _lw(_io.BytesIO(r_.data))
_txt = lambda wb_: '\n'.join(str(c.value) for ws_ in wb_ for row_ in ws_.iter_rows() for c in row_ if c.value is not None)
_b = body(amy.get(f'/admin/classes/month?branch=台北站前校&month={_ym}'))
check(all(x in _b for x in ('月課表 Excel', '月課表 PDF', '週課表 Excel', '週課表 PDF')), '課表頁有匯出選單')
with classes.Tx() as c:
    c.execute('UPDATE courses SET book=? WHERE id=?', ('=1+1', c_conv))
r = amy.get(f'/admin/classes/month/export?branch=台北站前校&month={_ym}')
_x = _txt(_xl(r))
check(r.status_code == 200 and 'attachment' in r.headers['Content-Disposition'] and '測試會話' in _x and 'Unit 3-1' in _x
      and 'A 教室' in _x and '12/27 多益模考' in _x, '月課表 Excel：有課程、教室、進度與本月公告')
check('=1+1' in _x and all(c.data_type != 'f' for row_ in _xl(r).active.iter_rows() for c in row_), '月課表 Excel：「=」開頭的文字不會變成公式')
with classes.Tx() as c:
    c.execute('UPDATE courses SET book=? WHERE id=?', (_was['book'], c_conv))
_x2 = _txt(_xl(amy.get(f'/admin/classes/month/export?branch=線上&month={_ym}')))
check('Zoom A' in _x2 and '台北站前 A 教室' in _x2, '線上月課表 Excel：標出 Zoom 會議室與同步的實體教室')
r = amy.get('/admin/classes/timetable/export?branch=台北站前校')
_x3 = _txt(_xl(r))
check(r.status_code == 200 and '測試會話' in _x3 and 'A 教室' in _x3 and '同步線上' in _x3, '週課表 Excel：有課程、教室與同步線上會議室')
_wb = _xl(amy.get('/admin/classes/timetable/export'))
check(len(_wb.sheetnames) >= 2, '週課表 Excel 不指定校區：每個校區一張工作表')
check(not any('444 555 6666' in x or '密碼' in x or 'zoom.us' in x for x in (_x, _x2, _x3, _txt(_wb))), '匯出的課表沒有會議 ID、密碼與連結')
check(amy.get('/admin/classes/month/export?branch=不存在').status_code == 404 and amy.get('/admin/classes/timetable/export?branch=不存在').status_code == 404, '匯出不存在的校區 404')
check(kate.get('/admin/classes/month/export?branch=台北站前校').status_code == 302 and kate.get('/admin/classes/timetable/export').status_code == 302
      and app.test_client().get('/admin/classes/month/export?branch=台北站前校').status_code == 302, '教師與未登入的人不能匯出')
_b = body(amy.get(f'/admin/classes/month?branch=台北站前校&month={_ym}&print=1&pdf=1'))
check('sheet_pdf.js' in _b and 'auto: true' in _b and 'setTimeout(function () { window.print' not in _b, '月課表 PDF：直接下載、不跳列印')
_b = body(amy.get('/admin/classes/timetable/print?branch=台北站前校&pdf=1'))
check('sheet_pdf.js' in _b and 'auto: true' in _b and 'setTimeout(function () { window.print' not in _b, '週課表 PDF：直接下載、不跳列印')
# 老師簽到表（2026-12-28 使用者要求「在原有的月課表之上（進度不動）加入給老師簽名的格子」）
_su = f'/admin/classes/month?branch=台北站前校&month={_ym}'
_b = body(amy.get(_su))
check('sign=1' in _b and '老師簽到表' in _b, '老師簽到表：月課表的列印、匯出選單有入口')
_b = body(amy.get(_su + '&print=1&sign=1'))
check('月老師簽到表' in _b and '老師簽名' in _b and '測試會話' in _b and 'A 教室' in _b and '12/27 多益模考' in _b and 'class="sg">簽名</td>' in _b, '老師簽到表：版面同月課表，每個上課日有簽名格')
check('Unit 3-1' in _b and '444 555 6666' not in _b, '老師簽到表：進度照印、不印會議密碼')
check('月老師簽到表' not in body(amy.get(_su + '&print=1')) and 'class="sg"' not in body(amy.get(_su + '&print=1')) and 'Unit 3-1' in body(amy.get(_su + '&print=1')), '列印月課表照舊印進度')
_x = _txt(_xl(amy.get(f'/admin/classes/month/export?branch=台北站前校&month={_ym}&sign=1')))
check('老師簽到表' in _x and '老師簽名' in _x and '測試會話' in _x and 'Unit 3-1' in _x, '老師簽到表 Excel：有進度與簽名列')
with classes.Tx() as c:
    c.execute('INSERT INTO suspensions (course_id, day, reason, at) VALUES (?,?,?,?)', (c_conv, _day.isoformat(), '簽到表測試停課', classes.now_str()))
check('簽到表測試停課' in body(amy.get(_su + '&print=1&sign=1')), '老師簽到表：停課的日子標示原因、不用簽')
_old = classes.q1('SELECT end_date FROM courses WHERE id=?', (c_conv,))['end_date']
_months = classes.month_dates((T.year, T.month))[1]
with classes.Tx() as c:
    c.execute("DELETE FROM suspensions WHERE reason='簽到表測試停課'")
    c.execute('UPDATE courses SET end_date=? WHERE id=?', ((T - timedelta(days=1)).isoformat(), c_conv))
_has = lambda **k: any(r_['co']['id'] == c_conv for s_ in classes.month_sheet('台北站前校', (T.year, T.month), **k) for r_ in s_['rows'])
_wdays = _months[classes.course(c_conv)['weekday']]
check(not _has() and _has(ended=True) == (_wdays[0] < T), '老師簽到表：本月上過課、已結業的課仍列出；月課表照舊隱藏')
with classes.Tx() as c:
    c.execute('UPDATE courses SET end_date=? WHERE id=?', (_old, c_conv))
check(kate.get(_su + '&print=1&sign=1').status_code == 302, '教師不能開老師簽到表')
# 錄影簽名表（2026-12-28 使用者要求「長一樣，工作人員要簽名確認線上課有沒有錄，只有指定的課程但大部分都要」）
_ru = lambda br_: body(amy.get(f'/admin/classes/month?branch={br_}&month={_ym}&print=1&sign=rec'))
_recs = lambda br_: [r_['co'] for s_ in classes.month_sheet(br_, (T.year, T.month), ended=True, rec=True) for r_ in s_['rows']]
check(classes.course(c_conv)['rec'] == 1, '錄影：線上課預設需要錄影')
_b = _ru('線上')
check('月錄影簽名表' in _b and '錄影確認簽名' in _b and '測試會話' in _b and 'class="sg">錄影簽名</td>' in _b and 'Unit 3-1' in _b, '錄影簽名表：版面同老師簽到表，列出線上課')
check(all(co_['online'] and co_['rec'] for b_ in ('線上', '台北站前校') for co_ in _recs(b_)) and c_conv in [co_['id'] for co_ in _recs('台北站前校')], '錄影簽名表：校區只列同步線上的課')
_b = body(amy.get(_su + '&view=info'))
check('class="mi-rec"' in _b and 'sign=rec' in _b, '錄影：可以在課表上勾選，列印、匯出選單有錄影簽名表')
check(_info(amy, 'rec', '0').status_code == 200 and classes.course(c_conv)['rec'] == 0 and c_conv not in [co_['id'] for co_ in _recs('線上')]
      and '測試會話' in body(amy.get(f'/admin/classes/month?branch=線上&month={_ym}&print=1&sign=1')), '錄影：取消勾選後不列入錄影簽名表，老師簽到表照列')
_info(kate, 'rec', '1', tok='tok-kate')
check(classes.course(c_conv)['rec'] == 0, '教師不能改錄影設定')
_info(amy, 'rec', '1')
_wb = _xl(amy.get(f'/admin/classes/month/export?branch=線上&month={_ym}&sign=rec'))
check('錄影簽名' in _txt(_wb), '錄影簽名表 Excel')
# 2026-12-30 使用者要求「格式要一樣 要壓到2張」：兩種簽名表同一套版面，列印、PDF、Excel 都最多兩張
_strip = lambda t: t.split('<style>')[1].split('</style>')[0]
check(_strip(_ru('線上')) == _strip(body(amy.get(f'/admin/classes/month?branch=線上&month={_ym}&print=1&sign=1'))) and 'MAX_PAGES = 2' in _ru('線上'), '錄影簽名表和老師簽到表同一套版面、最多兩張')
check(all(ws_.page_setup.fitToHeight == 2 for k_ in ('1', 'rec') for ws_ in _xl(amy.get(f'/admin/classes/month/export?branch=線上&month={_ym}&sign={k_}')).worksheets), '兩種簽名表 Excel 最多印兩張')
_co = classes.course(c_conv)
with app.test_request_context('/', method='POST', data={'name': 'x'}):
    check(classes._course_form(dict(_co, rec=0))[0]['rec'] == 0 and classes._course_form()[0]['rec'] == 1, '更新前開著的編輯頁儲存時，錄影設定不變')
with app.test_request_context('/', method='POST', data={'name': 'x', 'rec_set': '1'}):
    check(classes._course_form(_co)[0]['rec'] == 0, '課程編輯頁可取消錄影')
check('name="rec"' in body(amy.get(f'/admin/classes/course/{c_conv}/edit')) and '需要錄影' in body(amy.get(f'/admin/classes/course/{c_conv}')), '課程頁、編輯頁有錄影設定')
# 進度自動往後填（2026-12-24 使用者要求像 Excel）：畫面上原本是空白、別人已先填的格子不能蓋掉
_fill = lambda text, was: amy.post('/admin/classes/month', data={'csrf': 'tok-amy', 'branch': '台北站前校', 'month': _ym, 'course_id': c_conv, 'day': _day.isoformat(),
                                   'text': text, 'was': was}, headers={'X-Requested-With': 'fetch'}).get_json()
_cur = classes.q1('SELECT text FROM session_notes WHERE course_id=? AND day=?', (c_conv, _day.isoformat()))['text']
check(_fill('9', '') == {'ok': True, 'kept': _cur}, '月課表：自動往後填不蓋掉別人先填的進度')
check(_fill('9', _cur) == {'ok': True} and _fill(_cur, '9') == {'ok': True}, '月課表：自動往後填與復原都會存檔')
check('progress_fill.js' in body(amy.get(f'/admin/classes/month?branch=台北站前校&month={_ym}')), '月課表：載入自動往後填')
_nx = (T.replace(day=1) + timedelta(days=32)).strftime('%Y-%m')
_mk = lambda b: re.search(r'name="month" value="([\d-]+)"', b).group(1)
amy.get(f'/admin/classes/month?branch=台北站前校&month={_nx}')
_co = dict(classes.q1('SELECT * FROM courses WHERE id=?', (c_conv,)))
r = amy.post(f'/admin/classes/course/{c_conv}/edit', data={
    'csrf': 'tok-amy', **{k: _co[k] if _co[k] is not None else '' for k in ('name', 'subject_id', 'teacher_id', 'weekday', 'start', 'end', 'deduct', 'level', 'start_date',
                                              'end_date', 'live_url', 'replay_url', 'meeting', 'note', 'tag', 'capacity', 'book', 'term_len')},
**({'online': '1', 'room_online': json.loads(_co['rooms'] or '{}').get(classes.ONLINE, '')} if classes.ONLINE in _co['modes'] else {}),
    **{k: v for b in classes.branches() if b['name'] in json.loads(_co['modes'])
       for k, v in ((f"b_{b['id']}", '1'), (f"room_b_{b['id']}", json.loads(_co['rooms'] or '{}').get(b['name'], '')))}})
check(r.status_code == 302 and f'/admin/classes/course/{c_conv}' in r.headers['Location'], '從下個月的課表點進課程，修改後存檔')
check(_mk(body(amy.get('/admin/classes/timetable', follow_redirects=True))) == _nx, '編輯課程後按「回課表」留在原本看的月份，不跳回本月')
check(_mk(body(amy.get(f'/admin/classes/month?month={_ym}'))) == _ym and _mk(body(amy.get('/admin/classes/month'))) == _ym, '切回本月後就記住本月')
with amy.session_transaction() as _s:
    _s['cls_month_ym'] = ['2020-01-01', _nx]
check(_mk(body(amy.get('/admin/classes/month'))) == _ym, '隔天打開課表照舊從本月開始')
check(kate.get('/admin/classes/month').status_code in (302, 403), '教師不能進月課表')
check('週課表' not in body(amy.get('/admin/classes/month')) or 'ms-views' not in body(amy.get('/admin/classes/month')), '月課表頁不再有週課表切換')
# 已結業的課自動不列（2026-12-21 使用者要求）：結束日在今天以前的課，本月月課表不再出現；過去月份照舊列出
_old = classes.q1('SELECT start_date, end_date FROM courses WHERE id=?', (c_conv,))
with classes.Tx() as c:
    c.execute('UPDATE courses SET start_date=?, end_date=? WHERE id=?',
              ((T - timedelta(days=90)).isoformat(), (T - timedelta(days=1)).isoformat(), c_conv))
_ids = lambda ym: {row['co']['id'] for sec in classes.month_sheet('台北站前校', ym) for row in sec['rows']}
check(c_conv not in _ids((T.year, T.month)), '月課表：已結業的課自動不列')
_pm = T - timedelta(days=40)
check(c_conv in _ids((_pm.year, _pm.month)), '月課表：看過去的月份照舊列出當時上過的課')
with classes.Tx() as c:
    c.execute('UPDATE courses SET end_date=? WHERE id=?', (T.isoformat(), c_conv))
check(c_conv in _ids((T.year, T.month)), '月課表：今天是最後一堂的課照樣列出')
with classes.Tx() as c:
    c.execute('UPDATE courses SET start_date=?, end_date=? WHERE id=?', (_old['start_date'], _old['end_date'], c_conv))
_secs = classes.month_sheet('台北站前校', (T.year, T.month))
_tk = [[(r['co']['teacher'], r['co']['start']) for r in sec['rows']] for sec in _secs]
def _grouped(x):
    seen = [t for k, (t, _) in enumerate(x) if not k or x[k - 1][0] != t]
    return len(seen) == len(set(seen)) and all(a[1] <= b[1] for a, b in zip(x, x[1:]) if a[0] == b[0])
check(_secs and all(_grouped(x) for x in _tk), '月課表：同一位老師的課排在一起，各自依時間從早到晚')
# 照老師排（2026-12-28 使用者要求）：週一放甲 19:00、乙 19:00、甲 20:30、無老師 18:00，確認同老師排在一起、課不會少
_tt = [r['id'] for r in classes.q('SELECT id FROM teachers WHERE active=1 ORDER BY name LIMIT 2')]
_was = [dict(r) for r in classes.q("SELECT id, teacher_id, start, end, weekday FROM courses WHERE active=1 AND modes LIKE '%台北站前校%' ORDER BY id")]
_live = [r['co']['id'] for sec in _secs for r in sec['rows']][:4]
with classes.Tx() as c:
    for _id, _t, _s, _e in zip(_live, (_tt[0], _tt[1], _tt[0], None), ('19:00', '19:00', '20:30', '18:00'), ('20:30', '20:30', '22:00', '19:00')):
        c.execute('UPDATE courses SET weekday=6, teacher_id=?, start=?, end=? WHERE id=?', (_t, _s, _e, _id))
_sun = lambda: [r['co']['id'] for sec in classes.month_sheet('台北站前校', (T.year, T.month)) if sec['wd'] == 6 for r in sec['rows'] if r['co']['id'] in _live]
check(_sun() == [_live[0], _live[2], _live[1], _live[3]], '月課表：同一位老師的課排在一起、依時間從早到晚，沒有老師的排最後')
check([co['id'] for co in classes.print_sheets('台北站前校')[0]['days'][6] if co['id'] in _live] == _sun(), '列印與匯出週課表：同一個順序')
_pos = lambda u: [i for i, _ in sorted(((i, h.find(f'/admin/classes/course/{i}"')) for h in [body(amy.get(u))] for i in _live), key=lambda x: x[1])]
_u = f'/admin/classes/month?branch=台北站前校&month={T:%Y-%m}'
check(_pos(_u + '&view=table') == _sun() and _pos(_u) == _sun(), '月課表頁：卡片與表格檢視都照老師排')
with classes.Tx() as c:
    for r in _was:
        c.execute('UPDATE courses SET weekday=?, teacher_id=?, start=?, end=? WHERE id=?', (r['weekday'], r['teacher_id'], r['start'], r['end'], r['id']))
print('贈課')
_p = q1('SELECT p.id FROM plans p JOIN plan_subjects ps ON ps.plan_id=p.id WHERE p.active=1 GROUP BY p.id '
        'HAVING SUM(ps.quota IS NULL)=0 AND COUNT(DISTINCT (SELECT grp FROM subjects WHERE id=ps.subject_id))=1 LIMIT 1')['id']
with classes.Tx() as c:
    _gl = c.execute("INSERT INTO learners (name, branch, status, created_at, created_by) VALUES ('贈課測試','台北站前校','active',?, 't')", (classes.now_str(),)).lastrowid
    _gc = classes.give_plan(c, _gl, _p, T - timedelta(days=3), gift=4, gift_cloud=2, by='t')
_g = next(x for x in classes.cards_of(_gl) if x['id'] == _gc)
_base = sum(x['quota'] for x in _g['subjects'])
check(_g['total_quota'] == _base + 4 and _g['gift'] == 4 and _g['gift_cloud_left'] == 2, '加方案時填贈課：一般贈課加進剩餘堂數、另記贈送雲端課')
_sid = _g['subjects'][0]['subject_id']
with classes.Tx() as c:
    _vid = c.execute("INSERT INTO cloud_videos (subject_id, ep, title, url, active, created_at, created_by) VALUES (?,?,?,?,1,?,?)",
                     (_sid, 99, '贈課測試影片', 'https://example.com/v', classes.now_str(), 't')).lastrowid
    _vid2 = c.execute("INSERT INTO cloud_videos (subject_id, ep, title, url, active, created_at, created_by) VALUES (?,?,?,?,1,?,?)",
                      (_sid, 98, '贈課測試影片2', 'https://example.com/v2', classes.now_str(), 't')).lastrowid
    _vid3 = c.execute("INSERT INTO cloud_videos (subject_id, ep, title, url, active, created_at, created_by) VALUES (?,?,?,?,1,?,?)",
                      (_sid, 97, '贈課測試影片3', 'https://example.com/v3', classes.now_str(), 't')).lastrowid
_left0 = classes.cards_of(_gl)[0]['total_left']
for v in (_vid, _vid2):
    classes.cloud_watch(_gl, dict(classes.q1('SELECT v.*, s.name subject FROM cloud_videos v JOIN subjects s ON s.id=v.subject_id WHERE v.id=?', (v,))))
_g = classes.cards_of(_gl)[0]
check(_g['gift_cloud_left'] == 0 and _g['total_left'] == _left0 and q1('SELECT counted FROM cloud_views WHERE learner_id=? AND video_id=?', (_gl, _vid))['counted'] == 2,
      '看雲端課程先用贈送雲端課，不扣方案堂數')
classes.cloud_watch(_gl, dict(classes.q1('SELECT v.*, s.name subject FROM cloud_videos v JOIN subjects s ON s.id=v.subject_id WHERE v.id=?', (_vid3,))))
check(classes.cards_of(_gl)[0]['total_left'] == _left0 - 1, '贈送雲端課用完後才扣方案堂數')
with classes.Tx() as c:
    _card = c.execute('SELECT * FROM cards WHERE id=?', (_gc,)).fetchone()
    _g0 = classes.group_pools(c, _card)[0]
    classes.set_group_total(c, _card, _g0['key'], _g0['used'] + 4 + 1)   # 付費堂只剩 1 堂、贈課 4 堂
    _n1 = classes.charge(c, _gc, _sid, 2)
_g = classes.cards_of(_gl)[0]
check(_n1 == 1 and _g['paid_left'] == 0 and _g['gift_used'] == 1 and _g['gift_left'] == 3,
      '先扣付費堂、贈課最後用：付費剩 1 堂時扣 2 堂＝付費 1＋贈課 1')
with classes.Tx() as c:
    _n2 = classes.charge(c, _gc, _sid, 1)
check(_n2 == 1 and classes.cards_of(_gl)[0]['gift_left'] == 2, '付費堂用完後扣的都是贈課')
check(classes.gift_note(2, 1) == '（付費 1 堂、贈課 1 堂）' and classes.gift_note(1, 1) == '（贈課）' and classes.gift_note(1, 0) == '',
      '學員紀錄標出扣的是付費堂還是贈課')
with classes.Tx() as c:
    c.execute('UPDATE cards SET gift_cloud=5 WHERE id=?', (_gc,))
    _cid, _info = classes.usable_card(c, _gl, _sid, T, _left0 + 1)
check(_cid is None, '贈送雲端課不能用於實體或線上課（報到只看方案堂數＋一般贈課）')
with classes.Tx() as c:
    _card = c.execute('SELECT * FROM cards WHERE id=?', (_gc,)).fetchone()
    classes.set_group_total(c, _card, classes.group_pools(c, _card)[0]['key'], 10)
check(classes.cards_of(_gl)[0]['total_quota'] == 10 and classes.cards_of(_gl)[0]['gift'] == 4, '工作人員改總堂數時贈課照算、不重複加')
_cd = q1('SELECT * FROM cards WHERE id=?', (_gc,))
r = amy.post(f"/admin/classes/learner/{_gl}/card/{_gc}", data=dict(csrf='tok-amy', plan_name=_cd['plan_name'], start=_cd['start_date'], end=_cd['end_date'] or '',
             active='1', gift='6', gift_cloud='5', reason=''), follow_redirects=True)
check(q1('SELECT gift FROM cards WHERE id=?', (_gc,))['gift'] == 4 and '請填原因' in body(r), '修改贈課沒寫原因被擋下')
_l1 = classes.cards_of(_gl)[0]['total_left']
amy.post(f"/admin/classes/learner/{_gl}/card/{_gc}", data=dict(csrf='tok-amy', plan_name=_cd['plan_name'], start=_cd['start_date'], end=_cd['end_date'] or '',
         active='1', gift='6', gift_cloud='1', reason='主管加贈'))
check(q1('SELECT gift FROM cards WHERE id=?', (_gc,))['gift'] == 4, '贈送雲端課不能改成少於已使用的堂數')
amy.post(f"/admin/classes/learner/{_gl}/card/{_gc}", data=dict(csrf='tok-amy', plan_name=_cd['plan_name'], start=_cd['start_date'], end=_cd['end_date'] or '',
         active='1', gift='6', gift_cloud='5', reason='主管加贈'))
check(classes.cards_of(_gl)[0]['total_left'] == _l1 + 2 and classes.cards_of(_gl)[0]['gift_cloud_left'] == 3, '編輯方案頁修改贈課堂數與贈送雲端課')
_b = body(amy.get(f'/admin/classes/learner/{_gl}'))
check('含贈課 6 堂' in _b and '贈送雲端課 5 堂' in _b, '學員頁方案標出贈課')
check('name="gift"' in body(amy.get('/admin/classes/learner/new')) and 'name="gift_cloud"' in body(amy.get(f'/admin/classes/learner/{_gl}')), '新增學員、加方案都有贈課欄位')
print('看雲端課程先扣雲端額度（2026-12-29）')
# 同時有扣堂制方案（先到期、勾了可看雲端課程）和含「雲端」分類科目的方案：先扣雲端，用完或過期才扣扣堂制
_cs = q1("SELECT id FROM subjects WHERE grp='雲端'")['id']
_cv = lambda vid: dict(classes.q1('SELECT v.*, s.name subject FROM cloud_videos v JOIN subjects s ON s.id=v.subject_id WHERE v.id=?', (vid,)))
with classes.Tx() as c:
    _ql = c.execute("INSERT INTO learners (name, branch, status, created_at, created_by) VALUES ('雲端優先測試','台北站前校','active',?, 't')", (classes.now_str(),)).lastrowid
    _qp = classes.give_plan(c, _ql, _p, T - timedelta(days=3), end=T + timedelta(days=30), by='t')
    _qc = classes.give_plan(c, _ql, _p, T - timedelta(days=3), end=T + timedelta(days=300), by='t')
    c.execute('DELETE FROM card_subjects WHERE card_id=?', (_qc,))
    c.execute('INSERT INTO card_subjects (card_id, subject_id, quota, used) VALUES (?,?,1,0)', (_qc, _cs))
    c.execute("UPDATE cards SET plan_name='扣堂制方案' WHERE id=?", (_qp,))
    c.execute("UPDATE cards SET plan_name='雲端方案' WHERE id=?", (_qc,))
    _was_cc = c.execute('SELECT can_cloud FROM plans WHERE id=?', (_p,)).fetchone()['can_cloud']
    c.execute('UPDATE plans SET can_cloud=1 WHERE id=?', (_p,))
_ql_left = lambda: {x['id']: x['total_left'] for x in classes.cards_of(_ql)}
_q0 = _ql_left()
_s = classes.cloud_source(_ql, _cv(_vid))
check((_s['kind'], _s['plan'], _s['left']) == ('cloud', '雲端方案', 1) and _ql_left() == _q0, '開始觀看前寫明會扣雲端課額度，只看不扣')
_ok, _msg = classes.cloud_watch(_ql, _cv(_vid))
check(_ok and '「雲端方案」使用雲端課額度 1 堂' in _msg and _ql_left() == {_qp: _q0[_qp], _qc: 0}, '扣堂制方案先到期也一樣先扣雲端額度')
_s = classes.cloud_source(_ql, _cv(_vid2))
_ok, _msg = classes.cloud_watch(_ql, _cv(_vid2))
check((_s['kind'], _s['plan']) == ('plan', '扣堂制方案') and '「扣堂制方案」扣 1 堂' in _msg and _ql_left()[_qp] == _q0[_qp] - 1, '雲端額度用完才扣扣堂制方案')
with classes.Tx() as c:
    c.execute('UPDATE card_subjects SET quota=9 WHERE card_id=?', (_qc,))
    c.execute('UPDATE cards SET start_date=?, end_date=?, makeup_end=? WHERE id=?', ('2020-01-01', '2020-02-01', '2020-02-01', _qc))
check(classes.cloud_source(_ql, _cv(_vid3))['kind'] == 'plan', '雲端額度過期時改扣扣堂制方案')
with classes.Tx() as c:
    c.execute('UPDATE cards SET start_date=?, end_date=NULL, makeup_end=NULL WHERE id=?', ((T - timedelta(days=3)).isoformat(), _qc))
    _u1 = classes.usable_card(c, _ql, _sid, T, 1)
    classes.set_group_total(c, c.execute('SELECT * FROM cards WHERE id=?', (_qp,)).fetchone(), classes.group_pools(c, c.execute('SELECT * FROM cards WHERE id=?', (_qp,)).fetchone())[0]['key'], 0)
    _u2 = classes.usable_card(c, _ql, _sid, T, 1)
check(_u1[0] == _qp and _u2 == (None, '堂數不足'), '報到（實體、線上）只扣扣堂制方案，不會用到雲端額度')
with classes.Tx() as c:
    c.execute('UPDATE cards SET active=0 WHERE id=?', (_qc,))
check(classes.cloud_source(_ql, _cv(_vid3))['kind'] == 'none', '兩邊都沒有堂數時寫明不能扣')
with classes.Tx() as c:
    c.execute('UPDATE plans SET can_cloud=? WHERE id=?', (_was_cc, _p))
print('日韓文扣堂先扣同級、再扣最接近的較高級數（2026-12-29）')
_k1, _k2, _k3, _k4 = (sid[x] for x in ('韓文初級班(1級)', '韓文初級班(2級)', '韓文中級班(3級)', '韓文中級班(4級)'))
def _kcard(c, lid_, name, quotas, days):
    """直接放一張方案卡（級數→堂數），結束日是 days 天後。"""
    k = c.execute('INSERT INTO cards (learner_id, plan_name, start_date, end_date, active, created_at) VALUES (?,?,?,?,1,?)',
                  (lid_, name, (T - timedelta(days=60)).isoformat(), (T + timedelta(days=days)).isoformat(), classes.now_str())).lastrowid
    for x, n in quotas.items():
        c.execute('INSERT INTO card_subjects (card_id, subject_id, quota, used) VALUES (?,?,?,0)', (k, x, n))
    return k
def _klearner(c, name):
    return c.execute("INSERT INTO learners (name, branch, status, created_at) VALUES (?, '台北站前校', 'active', ?)", (name, classes.now_str())).lastrowid
_kused = lambda k: {r['subject_id']: r['used'] for r in q('SELECT subject_id, used FROM card_subjects WHERE card_id=?', (k,))}
_c1 = mk_course('級數順序測試', '韓文初級班(1級)', T.weekday(), 1)
with classes.Tx() as c:      # 一張方案含 1～3 級
    _ka = _klearner(c, '級數順序甲')
    _kc = _kcard(c, _ka, 'KOR1-3級', {_k1: 1, _k2: 1, _k3: 1}, 100)
    classes.enroll(c, _ka, _c1, '線上', 'staff', by='測試')
    _got = [classes.check_in(c, _ka, classes.course(_c1), T - timedelta(days=7 * i), '線上') for i in range(4)]
check([x[0] for x in _got] == [True] * 3 + [False] and _kused(_kc) == {_k1: 1, _k2: 1, _k3: 1}, '一張方案含 1～3 級：上 1 級的課依序扣 1、2、3 級，全部用完才擋下')
_lg = [r['text'] for r in q("SELECT text FROM logs WHERE learner_id=? AND kind='扣堂' ORDER BY id", (_ka,))]
check('級)的堂數' not in _lg[0] and '扣韓文初級班(2級)的堂數' in _lg[1] and '扣韓文中級班(3級)的堂數' in _lg[2], '學員紀錄寫出扣的是哪一級')
with classes.Tx() as c:
    classes.cancel_check_in(c, q1('SELECT id FROM attendance WHERE learner_id=? AND subject_id=?', (_ka, _k2))['id'])
check(_kused(_kc)[_k2] == 0, '取消報到補回當初扣的那一級')
check('扣韓文初級班(2級)的堂數' in body(amy.get(f'/admin/classes/roll/{_c1}?day={(T + timedelta(days=7)).isoformat()}')), '點名單報到前就標出會扣哪一級')
check(classes.charge_hint(_ka, _k1, T, 1) == ('扣韓文初級班(2級)的堂數', True), '選課與雲端補課的提示用同一套順序')
with classes.Tx() as c:      # 分開買三張，較高級數先到期
    _kb = _klearner(c, '級數順序乙')
    _b3, _b2, _b1 = (_kcard(c, _kb, f'韓文 {n} 級方案', {x: 1}, d) for n, x, d in ((3, _k3, 10), (2, _k2, 50), (1, _k1, 90)))
    _seq = []
    for _i in range(4):
        _cid, _inf = classes.usable_card(c, _kb, _k1, T, 1)
        _seq.append(_cid or _inf)
        if _cid:
            classes.charge(c, _cid, classes.charge_subject(c, _cid, _k1, 1), 1)
    check(_seq == [_b1, _b2, _b3, '堂數不足'], '分開買的方案：不管哪張先到期，都先扣 1 級，再 2 級、3 級')
    _kd = _klearner(c, '級數順序丙')
    _d2 = _kcard(c, _kd, '韓文 2 級方案', {_k2: 5}, 50)
    check(classes.usable_card(c, _kd, _k3, T, 1)[0] is None and classes.usable_card(c, _kd, _k1, T, 1) == (_d2, False), '2 級方案可以上 1 級的課，不能上 3 級')
    # 雲端課：先扣雲端額度（照級數），再扣扣堂制（照級數）
    _ke = _klearner(c, '級數順序丁')
    _e3, _e2 = _kcard(c, _ke, '韓文 3 級方案', {_k3: 10}, 10), _kcard(c, _ke, '韓文 1、2 級方案', {_k1: 2, _k2: 10}, 90)
    c.execute('UPDATE cards SET gift_cloud=2 WHERE id IN (?,?)', (_e3, _e2))
    _kv = [c.execute("INSERT INTO cloud_videos (subject_id, ep, title, url, active, created_at) VALUES (?,?,?,?,1,?)", (_k1, 900 + i, f'級數影片{i}', 'https://example.com/k', classes.now_str())).lastrowid for i in range(4)]
_ks = []
for _v in _kv:
    _x = classes.cloud_source(_ke, _cv(_v))
    _ks.append((_x['kind'], _x['plan'], _x['level']))
    _ok, _msg = classes.cloud_watch(_ke, _cv(_v))
check(_ks == [('cloud', '韓文 1、2 級方案', ''), ('cloud', '韓文 3 級方案', ''), ('plan', '韓文 1、2 級方案', ''), ('plan', '韓文 1、2 級方案', '扣韓文初級班(2級)的堂數')],
      '雲端課：先扣雲端額度、再扣扣堂制，兩邊都照級數由近到遠')
check('扣韓文初級班(2級)的堂數' in _msg and _kused(_e2) == {_k1: 2, _k2: 2} and _kused(_e3) == {_k3: 0}, '雲端課扣完的訊息寫出扣的是哪一級')
# 雲端額度只剩 1 堂、單元要 2 堂：雲端 1 堂＋扣堂制 1 堂（同一天使用者要求「雲端一堂實體一堂」）
with classes.Tx() as c:
    c.execute('DELETE FROM cloud_views WHERE learner_id=?', (_ke,))
    c.execute('UPDATE cards SET gift_cloud=gift_cloud_used+1 WHERE id=?', (_e2,))
_x = classes.cloud_source(_ke, _cv(_kv[0]))
check(_x['kind'] == 'mix' and _x['n'] == 2 and [(y['kind'], y['plan'], y['n'], y['left']) for y in _x['parts']]
      == [('cloud', '韓文 1、2 級方案', 1, 1), ('plan', '韓文 1、2 級方案', 1, 8)], '雲端只剩 1 堂：提示分別寫出雲端 1 堂、扣堂制 1 堂')
_ok, _msg = classes.cloud_watch(_ke, _cv(_kv[0]))
_vw = q1('SELECT * FROM cloud_views WHERE learner_id=? AND video_id=?', (_ke, _kv[0]))
check(_ok and '使用雲端課額度 1 堂；' in _msg and '扣 1 堂，扣韓文初級班(2級)的堂數' in _msg and _vw['n'] == 2 and '；' in _vw['how']
      and _kused(_e2) == {_k1: 2, _k2: 3} and next(x for x in classes.cards_of(_ke) if x['id'] == _e2)['gift_cloud_left'] == 0, '實際各扣 1 堂，紀錄寫出兩邊各扣幾堂')
_lg = q1("SELECT text FROM logs WHERE learner_id=? AND kind='雲端課程' ORDER BY id DESC", (_ke,))['text']
check('使用雲端課額度 1 堂；' in _lg and '扣 1 堂' in _lg, '學員紀錄也寫出兩邊各扣幾堂')
with classes.Tx() as c:      # 兩張方案的雲端額度各剩 1 堂：先湊雲端額度，不動扣堂制
    c.execute('UPDATE cards SET gift_cloud=gift_cloud_used+1 WHERE id IN (?,?)', (_e2, _e3))
check([(y['kind'], y['n']) for y in classes.cloud_source(_ke, _cv(_kv[1]))['parts']] == [('cloud', 1), ('cloud', 1)], '兩張方案各剩 1 堂雲端額度時先湊著用')
with classes.Tx() as c:      # 扣堂制也不夠時一堂都不扣
    c.execute('UPDATE cards SET gift_cloud=gift_cloud_used WHERE id=?', (_e3,))
    c.execute('UPDATE card_subjects SET used=quota WHERE card_id IN (?,?)', (_e2, _e3))
_ok, _msg = classes.cloud_watch(_ke, _cv(_kv[1]))
check(not _ok and '堂數不足' in _msg and next(x for x in classes.cards_of(_ke) if x['id'] == _e2)['gift_cloud_left'] == 1, '兩邊加起來不夠時擋下，雲端額度不會被扣掉')
with classes.Tx() as c:
    c.execute('UPDATE cloud_videos SET active=0 WHERE id IN (%s)' % ','.join(map(str, _kv)))
    c.execute('UPDATE courses SET active=0 WHERE id=?', (_c1,))
print('學員審核開通（2026-12-17）')
with app.app_context():
    _St = site.Student
    _ap = _St(token='tok-approve-test', name='審核測試甲', email='approve-test@example.com', campus='新竹',
              status='pending', courses='["toeic"]', password_hash='x')
    _ub = _St(token='tok-unbound-test', name='尚未綁定測試乙', email='unbound-test@example.com', campus='新竹',
              status='pending', courses='["toeic"]')
    site.db.session.add_all([_ap, _ub])
    site.db.session.commit()
    _ap_id = _ap.id
_b = body(boss.get('/admin/classes/approvals?tab=unbound'))
check('尚未綁定測試乙' in _b and '審核測試甲' not in _b, '學生本人還沒註冊的列在「尚未綁定」')
_b = body(boss.get('/admin/classes/approvals?tab=pending'))
check('尚未綁定測試乙' not in _b, '尚未綁定的不列在「待校區設定」')
_b = body(boss.get('/admin/students?tab=unbound'))
check('尚未綁定測試乙' in _b and '審核測試甲' not in _b, 'AI學習系統的學生審核開通也分開列')
check('學生審核開通</a>' not in _b and _b.count('學員審核開通') >= 1 and 'href="/admin/students"' not in _b, '側邊選單的 AI學習系統沒有學生審核開通，只留學員管理的學員審核開通')
_b = body(boss.get('/admin/classes/approvals'))
check('審核測試甲' in _b and f'/admin/students/{_ap_id}' in _b, '學員審核開通列出待校區設定的申請，連到開通審核頁')
check('請先確認（' in _b and '查無對應的學員或方案' in _b, '沒有方案的申請標「請先確認」')
_b = body(boss.get('/admin/classes/approvals?tab=pending&q=尚未綁定測試乙'))
check('這個分頁沒有符合的學員' in _b and '尚未綁定 <span class="n">1</span>' in _b, '搜尋時各分頁件數跟著變，看得出要找的人在哪一個分頁')
check('審核測試甲' in body(boss.get('/admin/classes/approvals?tab=pending&campus=新竹')) and '審核測試甲' not in body(boss.get('/admin/classes/approvals?tab=pending&campus=台北')), '學員審核開通可依校區篩選')
_b = body(ro.get('/admin/classes/approvals?tab=pending'))
check('刪除申請' not in _b and '設定開通' not in _b, '唯讀人員沒有刪除申請與設定開通')
_b = body(boss.get('/admin/'))
check('等待開通的學生</h2>' in _b and '審核測試甲' in _b and '尚未綁定測試乙' not in _b, '後台首頁列出等待開通的學生，不含尚未綁定')
check('學員審核開通' in body(boss.get('/admin/classes/learners')), '學員列表上方提示待審核件數、側邊選單有學員審核開通')
check('審核測試甲' not in body(boss.get('/admin/classes/approvals?tab=review')), '待檢查分頁不列待校區設定的申請')
_admin_file_data = json.load(open(admin_file, encoding='utf-8'))
_admin_file_data['users']['amy']['student_campuses'] = ['台北']
json.dump(_admin_file_data, open(admin_file, 'w', encoding='utf-8'))
check('審核測試甲' not in body(amy.get('/admin/')), '首頁的等待開通名單也限定校區')
check('審核測試甲' not in body(amy.get('/admin/classes/approvals')), '限定校區的工作人員看不到別校區的申請')
_admin_file_data['users']['amy'].pop('student_campuses')
json.dump(_admin_file_data, open(admin_file, 'w', encoding='utf-8'))
check(ro.get('/admin/classes/approvals').status_code == 200, '唯讀人員可以查看學員審核開通')

print('審核開通以選課系統為主（2026-12-17）')
_form = dict(csrf='tok-boss', student_no='AP001', name='審核測試甲', email='approve-test@example.com', phone='0912345678',
             campus='新竹', courses='toeic', action='submit')
_b = body(boss.post(f'/admin/students/{_ap_id}', data=_form))
check('請先加入選課系統的方案' in _b, '沒有選課方案也沒有開通 AI 課程時不能送出')
check('選課系統開通' in _b and '尚無對應的排課選課學員' in _b, '審核頁最上面是選課系統開通，尚無學員時提示建立')
_pid = q1('SELECT id FROM plans WHERE active=1 ORDER BY id')['id']
boss.post(f'/admin/students/{_ap_id}', data=dict(_form, plan_id=str(_pid), start=classes.today().isoformat()))
_lr = q1('SELECT * FROM learners WHERE student_id=?', (_ap_id,))
check(_lr is not None and _lr['branch'] == '新竹站前校' and _lr['student_no'] == 'AP001', '選了班別送出：依申請資料建立學員並連結帳號（校區換成全名）')
check(_lr is not None and q1('SELECT 1 FROM cards WHERE learner_id=? AND plan_id=?', (_lr['id'], _pid)) is not None, '方案加進學員')
with app.app_context():
    _st = site.db.session.get(site.Student, _ap_id)
    check(_st.status == 'active' and _st.cls_ok_at is not None and _st.check_state == ('todo' if _st.access not in (None, '{}') else None),
          '加入方案後選課系統與 AI學習系統立即開通，AI 細項列入待檢查')
    import accounts as _acc
    check(_acc.cls_usable(_st), '開通後學生馬上可以使用')
_b = body(boss.get(f'/admin/students/{_ap_id}'))
check('排課選課學員：審核測試甲' in _b, '審核頁顯示對應的學員與方案')

print('舊系統搬過來的學生預設不開 AI學習系統（2026-12-28）')


def _mk_moved(n, moved=True):
    """已註冊、等待開通的學生＋一張日文方案；moved：學員與方案都是搬移程式建立的。"""
    with app.app_context():
        s = site.Student(token=f'tok-moved-{n}', name=f'搬移測試{n}', email=f'moved{n}@example.com', student_no=f'MV{n}', phone='0912000111',
                         campus='新竹', status='pending', courses='["japanese"]', password_hash='x')
        site.db.session.add(s)
        site.db.session.commit()
        sid = s.id
    by = classes.MOVED_BY if moved else '櫃台'
    with classes.Tx() as c:
        lid = c.execute("INSERT INTO learners (name, email, branch, status, student_id, created_at, created_by) VALUES (?,?,?,?,?,?,?)",
                        (f'搬移測試{n}', f'moved{n}@example.com', '新竹站前校', 'active', sid, classes.now_str(), by)).lastrowid
        classes.give_plan(c, lid, c.execute("SELECT id FROM plans WHERE name='N5-N4'").fetchone()['id'], T, T + timedelta(days=200), by=by)
    return sid, lid


def _acc_of(sid):
    with app.app_context():
        s = site.db.session.get(site.Student, sid)
        return s.status, {k for k, v in json.loads(s.access or '{}').items() if v.get('on')}


def _on(html, k):
    return re.search(rf'name="{k}__on" value="1"\s+checked', html) is not None


def _mv_form(n, **kw):
    return dict(csrf='tok-boss', student_no=f'MV{n}', name=f'搬移測試{n}', email=f'moved{n}@example.com', phone='0912000111',
                campus='新竹', courses='japanese', action='submit', **kw)


_ms1, _ml1 = _mk_moved(1)
_b = body(boss.get(f'/admin/students/{_ms1}'))
check(not any(_on(_b, k) for k in ('jlpt', 'toeic', 'topik')) and 'AI學習系統預設不開' in _b, '審核頁不預先勾 AI 科目，並說明原因')
boss.post(f'/admin/students/{_ms1}', data=_mv_form(1))
check(_acc_of(_ms1) == ('active', set()), '直接按開通：只開選課系統，沒有 AI學習系統權限')
_b = body(boss.get(f'/admin/classes/learner/{_ml1}'))
check('購課尚未開通' not in _b and 'AI學習系統未開通' in _b, '學員頁不提醒購課尚未開通，寫明未開通')
check('id="ai-btn"' in _b and f'/admin/students/{_ms1}?back=learner#ai' in _b and '>未開通</span></a>' in _b, '學員頁右上是「AI學習系統」小按鈕，舊生標未開通、點進去是開通設定')
_u1 = f'/admin/students/{_ms1}?back=learner'
_b = body(boss.get(_u1))
check('返回學員頁' in _b and 'id="cls"' not in _b and re.search(r'id="ai" open', _b) is not None and _b.count('data-step="1"') > 10, '從學員頁進來：直接展開開通內容，回數用 －／＋')
r = boss.post(_u1, data=dict(_mv_form(1, toeic__on='1', toeic__opt__learn='1', toeic__opt__mock='1', toeic__course_end='2099-12-31',
                                      **{'toeic__mock__P1-1': '1', 'toeic__mock__P1-3': '1'}), action='save'))
check(r.status_code == 302 and r.headers['Location'].endswith(f'/admin/classes/learner/{_ml1}') and _acc_of(_ms1) == ('active', {'toeic'}), '舊生由工作人員在按鈕裡開通，存好回到學員頁')
with app.app_context():
    _e = json.loads(site.db.session.get(site.Student, _ms1).access)['toeic']
check(_e['mock_open'] == ['P1-1', 'P1-3'] and _e['course_end'] == '2099-12-31', '使用時間與回數照填的存，以前指定的特定回數不會變')
_b = body(boss.get(f'/admin/classes/learner/{_ml1}'))
check('>已開通</span></a>' in _b and '開通科目：多益' in _b, '開通後按鈕標已開通')
with classes.Tx() as c:
    _ml9 = c.execute("INSERT INTO learners (name, email, phone, branch, status, created_at, created_by) VALUES ('沒帳號舊生','','0912-000-999','新竹站前校','active',?,?)",
                     (classes.now_str(), classes.MOVED_BY)).lastrowid
_u9 = f'/admin/classes/learner/{_ml9}'
check('id="ai-new"' in body(boss.get(_u9)), '沒有帳號的學員：按鈕開小視窗填電子郵件')
_n = lambda: q1('SELECT student_id, email FROM learners WHERE id=?', (_ml9,))
for _bad in ('', 'abc', 'moved1@example.com'):
    boss.post(_u9, data=dict(csrf='tok-boss', action='ai_open', email=_bad))
check(_n()['student_id'] is None and not _n()['email'], '信箱空白、格式不對、已有其他學員使用都擋下')
ro.post(_u9, data=dict(csrf='tok-ro', action='ai_open', email='noacc@example.com'))
check(_n()['student_id'] is None, '唯讀人員不能建立')
r = boss.post(_u9, data=dict(csrf='tok-boss', action='ai_open', email='NoAcc@example.com'))
_s9 = _n()['student_id']
check(_s9 and _n()['email'] == 'noacc@example.com' and f'/admin/students/{_s9}?back=learner' in r.headers['Location'] and _acc_of(_s9) == ('pending', set()),
      '填信箱後建立帳號、帶到開通設定，還沒勾選前沒有權限')
boss.post(_u9, data=dict(csrf='tok-boss', action='ai_open', email='noacc@example.com'))
with app.app_context():
    check(site.Student.query.filter_by(email='noacc@example.com').count() == 1, '連按兩次不會重複建立')
r = boss.post(f'/admin/students/{_s9}?back=learner', data=dict(csrf='tok-boss', student_no='NOACC9', name='沒帳號舊生', email='noacc@example.com', phone='0912000999',
                                                            campus='新竹', action='submit', topik__on='1', topik__opt__learn='1', topik__lv__1='1'))
with app.app_context():
    _c9 = site.db.session.get(site.Student, _s9).courses
check(r.status_code == 302 and _acc_of(_s9) == ('active', {'topik'}) and json.loads(_c9) == ['korean'], '沒有購課的舊生也能直接開通，報名課程照勾選的科目帶入')
_ms2, _ml2 = _mk_moved(2)
boss.post(f'/admin/students/{_ms2}', data=_mv_form(2, jlpt__on='1', jlpt__opt__learn='1', jlpt__lv__5='1'))
check(_acc_of(_ms2) == ('active', {'jlpt'}), '工作人員自己勾選的照開')
_ms3, _ml3 = _mk_moved(3)
_kp = q1("SELECT id FROM plans WHERE name='韓文初級班(1級)'")['id']
boss.post(f'/admin/students/{_ms3}', data=_mv_form(3, plan_id=str(_kp), start=T.isoformat()))
check(_acc_of(_ms3) == ('active', {'topik'}), '在新系統另外加的方案照舊帶入，搬來的日文方案不連帶開通')
_ms4, _ml4 = _mk_moved(4, moved=False)
check(_on(body(boss.get(f'/admin/students/{_ms4}')), 'jlpt'), '不是搬過來的學生照舊依購課預先勾好')

print('舊系統學生重新綁定：跳過審核、列入舊生待檢查（2026-12-30）')


def _mk_old(n, phone='0912-000-22%d', moved=True, status='active', bound=False):
    """舊系統搬來、尚未綁定的學員（沒有密碼的帳號）；bound：已設定密碼、還在等開通。"""
    phone = phone % n if '%' in phone else phone
    by = classes.MOVED_BY if moved else '櫃台'
    with app.app_context():
        s = site.Student(token=f'tok-old-{n}', name=f'舊生測試{n}', email=f'old{n}@example.com', student_no=f'OLD{n}', phone=re.sub(r'\D', '', phone) or None,
                         campus='新竹', status='pending', courses='["japanese"]', password_hash='x' if bound else None)
        site.db.session.add(s)
        site.db.session.commit()
        sid_ = s.id
    with classes.Tx() as c:
        lid = c.execute("INSERT INTO learners (name, email, phone, branch, status, student_id, created_at, created_by) VALUES (?,?,?,?,?,?,?,?)",
                        (f'舊生測試{n}', f'old{n}@example.com', phone, '新竹站前校', status, sid_, classes.now_str(), by)).lastrowid
        classes.give_plan(c, lid, c.execute("SELECT id FROM plans WHERE name='N5-N4'").fetchone()['id'], T, T + timedelta(days=200), by=by)
    return sid_


def _reg(n, **kw):
    c = app.test_client()
    with c.session_transaction() as s:
        s['form_csrf'], s['reg_at'] = 'rc', time.time() - 60
    _acc._reg_hits.clear()
    d = dict(csrf='rc', student_no=f'OLD{n}', name=f'舊生測試{n}', email=f'old{n}@example.com', phone=f'091200022{n}', campus='新竹',
             courses='japanese', password='abcdef1', password2='abcdef1')
    d.update(kw)
    return c, c.post('/register', data=d)


def _reset(sid_):
    with app.test_request_context():
        tok = _acc.make_reset_token(site.db.session.get(site.Student, sid_))
    c = app.test_client()
    with c.session_transaction() as s:
        s['form_csrf'] = 'rc'
    return c, c.post(f'/reset/{tok}', data=dict(csrf='rc', password='abcdef1', password2='abcdef1'))


def _state(sid_):
    with app.app_context():
        s = site.db.session.get(site.Student, sid_)
        return s.status, s.check_state


_o1 = _mk_old(1)
_c, _r = _reg(1)
check(_state(_o1) == ('active', 'moved') and _c.get(f'/dashboard/{_o1}').status_code == 200 and _c.get(f'/classes/{_o1}', follow_redirects=True).status_code == 200,
      '舊生用相同信箱、姓名、手機註冊：直接可用，列入舊生待檢查')
check(_acc_of(_o1)[1] == set(), 'AI學習系統照舊預設不開')
_o2 = _mk_old(2, phone='')
_c, _r = _reset(_o2)
check(_state(_o2) == ('active', 'moved') and f'/dashboard/{_o2}' in _r.headers.get('Location', ''), '舊生收信設定密碼（沒有登記手機也可以）：直接可用')
_o3 = _mk_old(3)
_reg(3, name='別人')
check(_state(_o3) == ('pending', None), '姓名和舊資料不同：照舊待校區設定')
_o4 = _mk_old(4, phone='')
_c, _r = _reg(4)
check(_state(_o4) == ('pending', None), '舊資料沒有手機可以核對、又沒有收信驗證：照舊待校區設定')
_reset(_o4)
check(_state(_o4) == ('active', 'moved'), '之後用忘記密碼收信驗證就開通')
_o5 = _mk_old(5, moved=False)
_reg(5)
check(_state(_o5) == ('pending', None), '不是舊系統搬來的：照舊要審核')
_o6 = _mk_old(6, status='left')
_reset(_o6)
check(_state(_o6) == ('pending', None), '已結業的舊生照舊要審核')
_o7, _o8 = _mk_old(7, bound=True), _mk_old(8, moved=False, bound=True)
with app.app_context():
    _acc.open_moved_waiting()
check(_state(_o7) == ('active', 'moved') and _state(_o8) == ('pending', None), '上線前已綁定、還在等開通的舊生一次開通，其他人不動')

print('核對用的課程期限與金額（2026-12-30）')
import agreements as _agrm  # noqa: E402
check([classes.money(x) for x in ('36100', '36,100元', 'NT$ 5000.0', '0', '', None, '另計')] == ['NT$36,100', 'NT$36,100', 'NT$5,000', '', '', '', '另計'], '金額格式；0 與空白不當成金額')
_plid = q1('SELECT id FROM learners WHERE student_id=?', (_o1,))['id']
_pcid = q1('SELECT id FROM cards WHERE learner_id=?', (_plid,))['id']
_pend = (T + timedelta(days=200)).strftime('%Y/%m/%d')
_plist = lambda: body(amy.get('/admin/classes/approvals?tab=moved&q=舊生測試1'))
_h = _plist()
check(_pend in _h and '無金額資料' in _h and 'NT$' not in _h, '舊生待檢查列出期限；沒有資料寫無金額資料，不顯示 0')
with classes.Tx() as c:
    c.execute("INSERT INTO import_records (learner_id, card_id, origin, legacy_no, raw, at, by) VALUES (?,NULL,'測試來源','x1',?,?,'x')", (_plid, json.dumps({'報名費': '36100'}, ensure_ascii=False), classes.now_str()))
_h = _plist()
check('舊系統報名費 NT$36,100' in _h and '無金額資料' not in _h, '舊系統的報名費列在方案下面')
for _u in (f'/admin/students/{_o1}', f'/admin/classes/learner/{_plid}', '/admin/students?tab=active&q=舊生測試1'):
    _h = body(amy.get(_u))
    check('舊系統報名費' in _h and 'NT$36,100' in _h, f'{_u.split("?")[0].rsplit("/", 1)[0]}：看得到舊系統報名費')
_pb = '<p><span class="f" data-f="a1" data-t="text" data-who="o" data-req="" data-key="total" data-w="8" data-label="完成註冊金額"></span></p>'
with app.test_request_context(), classes.Tx() as c:
    c.execute("INSERT INTO agreements (token, title, body, branch, name, learner_id, status, data, plan_rec, created_at) VALUES ('tk-pay','x',?,'新竹站前校','x',?,'signed',?,?,?)",
              (_pb, _plid, _agrm.pack({'v': {'a1': '45,000'}}), json.dumps(dict(lid=_plid, cards=[_pcid])), classes.now_str()))
check('NT$45,000' in _plist(), '其他校區的協議書也顯示金額（查看不限校區）')
check('NT$45,000' in _plist() and 'NT$45,000' in body(amy.get(f'/admin/students/{_o1}')), '協議書錄入的方案顯示完成註冊金額')
with classes.Tx() as c:
    c.execute('UPDATE cards SET end_date=? WHERE id=?', ((T - timedelta(days=400)).isoformat(), _pcid))
    c.execute('UPDATE cards SET start_date=? WHERE id=?', ((T - timedelta(days=500)).isoformat(), _pcid))
check('（已到期）' in _plist(), '只剩到期的方案時照樣列出並標已到期')
with classes.Tx() as c:
    c.execute("DELETE FROM agreements WHERE token='tk-pay'")
_b = body(amy.get('/admin/classes/approvals?tab=moved'))
check(all(f'舊生測試{n}' in _b for n in (1, 2, 4, 7)) and '舊生測試5' not in _b and _b.count('value="moved_ok"') == 4, '工作人員看得到舊生待檢查，每列可按檢查無誤')
check('舊生綁定待檢查' in body(amy.get('/admin/')) and '舊生待檢查' in body(amy.get('/admin/classes/learners')) and '舊生測試1' in body(amy.get('/admin/students?tab=moved')),
      '首頁待辦、學員列表、學生列表都標示')
_b = body(ro.get('/admin/classes/approvals?tab=moved'))
check('舊生測試1' in _b and 'moved_ok' not in _b and ro.post(f'/admin/students/{_o1}', data=dict(csrf='tok-ro', action='moved_ok')).status_code == 403, '唯讀人員只能看')
_b = body(amy.get(f'/admin/students/{_o1}'))
check('value="checked"' in _b and 'value="ask_fix"' not in _b and '資料與舊系統相符' in _b, '審核頁寫明綁定方式，工作人員可以按檢查無誤')
amy.post(f'/admin/students/{_o1}', data=dict(csrf='tok-amy', action='moved_ok'))
check(_state(_o1) == ('active', 'ok') and f'/admin/students/{_o1}"' not in body(amy.get('/admin/classes/approvals?tab=moved')), '按檢查無誤：結案、從清單消失')
check(amy.post(f'/admin/students/{_ms2}', data=dict(csrf='tok-amy', action='moved_ok')).status_code == 302 and _state(_ms2) == ('active', 'todo'),
      '一般的待檢查不能用這個動作結案')
_f7 = dict(csrf='tok-amy', student_no='OLD7', name='舊生測試7', email='old7@example.com', phone='0912000227', campus='新竹', courses='japanese')
amy.post(f'/admin/students/{_o7}', data=dict(_f7, action='save', jlpt__on='1', jlpt__opt__learn='1', jlpt__lv__5='1'))
check(_state(_o7) == ('active', 'moved'), '只存修改：仍在舊生待檢查')
amy.post(f'/admin/students/{_o7}', data=dict(_f7, action='checked', jlpt__on='1', jlpt__opt__learn='1', jlpt__lv__5='1'))
check(_state(_o7) == ('active', 'todo'), '工作人員另外開了 AI 科目：檢查後交給管理者檢查')
boss.post(f'/admin/students/{_o2}', data=dict(csrf='tok-boss', action='moved_ok'))
check(_state(_o2) == ('active', 'ok'), '管理者也能按檢查無誤')

print('雲端課程：貼 YouTube 播放清單一次上架（不連網，換掉 classes._yt_get）')
check(classes.youtube_list_id('https://www.youtube.com/playlist?list=PLAOgllJ7WNvU') == 'PLAOgllJ7WNvU'
      and classes.youtube_list_id('https://www.youtube.com/watch?v=abcdefghijk&list=PLxyz12345678') == 'PLxyz12345678'
      and classes.youtube_list_id('https://www.youtube.com/watch?v=abcdefghijk&list=RDabcdefghijk') is None
      and classes.youtube_list_id('https://example.com/?list=PLxyz12345678') is None, '辨認播放清單代碼（自動合輯不算）')


def _lock(vid, t):
    return {'lockupViewModel': {'contentId': vid, 'contentType': 'LOCKUP_CONTENT_TYPE_VIDEO',
                                'metadata': {'lockupMetadataViewModel': {'title': {'content': t}}}}}


_yt_calls = []
_yt_page2 = {'onResponseReceivedActions': [{'appendContinuationItemsAction': {'continuationItems': [
    _lock('PLvid000003', '韓語初級 第3課'), {'playlistVideoRenderer': {'videoId': 'PLvid000004', 'title': {'runs': [{'text': '韓語初級 第4課'}]}}}]}}]}


def _fake_yt(url, data=None):
    _yt_calls.append(url)
    if data is not None:
        return _yt_page2 if data.get('continuation') == 'TOKEN2' else {}
    if 'list=PLempty0000' in url:
        return '<script>var ytInitialData = {"alerts": [{"alertWithButtonRenderer": {"text": {"simpleText": "已隱藏 4 部無法播放的影片"}}}]};</script>'
    d = {'contents': {'x': [_lock('PLvid000001', '韓語初級 第1課'), _lock('PLvid000002', '韓語初級 第2課'), _lock('PLvid000001', '重複'),
                            {'lockupViewModel': {'contentId': 'PLxxxxxxxxx', 'contentType': 'LOCKUP_CONTENT_TYPE_PLAYLIST'}},
                            {'continuationItemViewModel': {'continuationCommand': {'innertubeCommand': {'continuationCommand': {'token': 'TOKEN2'}}}}}]}}
    return ('<html><meta property="og:title" content="韓語初級1-1"><script>var ytInitialData = ' + json.dumps(d)
            + ';</script><script>ytcfg.set({"INNERTUBE_CLIENT_VERSION":"2.20261217.11.00"})</script></html>')


_orig_yt = classes._yt_get
classes._yt_get = _fake_yt
amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'series_add', 'title': '韓語初級播放清單', 'subject_id': str(sid['Conversation'])},
         content_type='multipart/form-data')
_ps = q1("SELECT * FROM cloud_series WHERE title='韓語初級播放清單'")
r = amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='add', series_id=str(_ps['id']), ep='', teacher='Jen老師',
                                                url='https://www.youtube.com/playlist?list=PLAOgllJ7WNvU'), follow_redirects=True)
_pv = q('SELECT * FROM cloud_videos WHERE series_id=? ORDER BY ep', (_ps['id'],))
check([(x['ep'], x['title']) for x in _pv] == [(1, '韓語初級 第1課'), (2, '韓語初級 第2課'), (3, '韓語初級 第3課'), (4, '韓語初級 第4課')],
      '播放清單每支影片依序變成第 1～4 單元，標題用影片標題（跨頁、不重複、不收子清單）')
check(all(x['kind'] == 'link' and classes.youtube_id(x['url']) == f"PLvid00000{x['ep']}" and x['teacher'] == 'Jen老師' for x in _pv),
      '每個單元存成該影片的連結，老師套用到全部')
check('已從播放清單「韓語初級1-1」上架 4 個單元' in body(r), '上架後說明清單名稱與單元數')
check(classes.embed_of(dict(_pv[0])) == 'https://www.youtube-nocookie.com/embed/PLvid000001?rel=0&modestbranding=1', '單元內嵌播放的是那一支影片')
_yt_page2['onResponseReceivedActions'][0]['appendContinuationItemsAction']['continuationItems'].append(_lock('PLvid000005', '韓語初級 第5課'))
r = amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='add', series_id=str(_ps['id']), ep='',
                                                url='https://www.youtube.com/watch?v=PLvid000001&list=PLAOgllJ7WNvU'), follow_redirects=True)
_pv = q('SELECT * FROM cloud_videos WHERE series_id=? ORDER BY ep', (_ps['id'],))
check(len(_pv) == 5 and _pv[-1]['ep'] == 5 and _pv[-1]['title'] == '韓語初級 第5課' and '4 支這門課已經有了' in body(r),
      '清單加了新影片再貼一次：只補上新的，接在最後一個單元後面')
r = amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='add', series_id=str(_ps['id']), ep='',
                                                url='https://www.youtube.com/playlist?list=PLempty0000'), follow_redirects=True)
check(len(q('SELECT 1 FROM cloud_videos WHERE series_id=?', (_ps['id'],))) == 5 and '設成「不公開」' in body(r),
      '清單裡的影片都是私人（讀不到）：不新增並說明要改成不公開')

# 新增課程時直接貼播放清單：課程名稱留空＝用清單名稱，一次建立課程並上架全部單元
r = amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'series_add', 'title': '', 'subject_id': str(sid['Conversation']),
                                            'playlist': 'https://www.youtube.com/playlist?list=PLAOgllJ7WNvU'},
             content_type='multipart/form-data', follow_redirects=True)
_ps2 = q("SELECT * FROM cloud_series WHERE title='韓語初級1-1'")
check(len(_ps2) == 1 and [x['title'] for x in q('SELECT title FROM cloud_videos WHERE series_id=? ORDER BY ep', (_ps2[0]['id'],))]
      == ['韓語初級 第1課', '韓語初級 第2課', '韓語初級 第3課', '韓語初級 第4課', '韓語初級 第5課'] and '上架 5 個單元' in body(r),
      '新增課程表單貼播放清單：用清單名稱建立課程並上架全部單元')
_n = len(q('SELECT 1 FROM cloud_series'))
r = amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'series_add', 'title': '空清單', 'subject_id': str(sid['Conversation']),
                                            'playlist': 'https://www.youtube.com/playlist?list=PLempty0000'},
             content_type='multipart/form-data', follow_redirects=True)
check(len(q('SELECT 1 FROM cloud_series')) == _n and '設成「不公開」' in body(r), '新增課程貼的清單讀不到影片：不建立空課程並說明')
r = amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'series_add', 'title': '不是清單', 'subject_id': str(sid['Conversation']),
                                            'playlist': 'https://www.youtube.com/watch?v=abcdefghijk'},
             content_type='multipart/form-data', follow_redirects=True)
check(len(q('SELECT 1 FROM cloud_series')) == _n and '含 list=' in body(r), '新增課程貼的不是播放清單：不建立並說明')
r = amy.post('/admin/classes/cloud', data={'csrf': 'tok-amy', 'action': 'series_edit', 'id': str(_ps2[0]['id']), 'title': '韓語初級1-1',
                                            'subject_id': str(sid['Conversation']), 'playlist': 'https://www.youtube.com/playlist?list=PLAOgllJ7WNvU'},
             content_type='multipart/form-data', follow_redirects=True)
check(len(q('SELECT 1 FROM cloud_videos WHERE series_id=?', (_ps2[0]['id'],))) == 5 and '都已經有了' in body(r), '修改課程再貼同一個清單：不重複上架')


# 新增影片或課程：同一個貼上區先選類型（2026-12-23 使用者要求）
_yl, _yv = 'https://www.youtube.com/playlist?list=PLAOgllJ7WNvU', 'https://www.youtube.com/watch?v=PLvid000009&list=PLAOgllJ7WNvU'
_ad = lambda **kw: body(amy.post('/admin/classes/cloud', data=dict(dict(csrf='tok-amy', action='add'), **kw), content_type='multipart/form-data', follow_redirects=True))
_sr = lambda t: q1('SELECT * FROM cloud_series WHERE title=?', (t,))
_vn = lambda t: [r['url'] for r in q('SELECT url FROM cloud_videos WHERE series_id=? ORDER BY ep', (_sr(t)['id'],))]
_cv = str(sid['Conversation'])
_ad(ptype='list', url=_yl, series_id='new', s_title='合併區清單課', s_subject_id=_cv, s_teacher='Jen老師', draft='1')
check(len(_vn('合併區清單課')) == 5 and _sr('合併區清單課')['teacher'] == 'Jen老師'
      and all(r['draft'] == 1 for r in q('SELECT draft FROM cloud_videos WHERE series_id=?', (_sr('合併區清單課')['id'],))), '選播放清單＋建立新課程：一次建好課程與全部單元，可先不上架')
_ad(ptype='video', url=_yv, series_id='new', s_title='合併區單支課', s_subject_id=_cv)
check(_vn('合併區單支課') == ['https://www.youtube.com/watch?v=PLvid000009'], '選單支影片：連結含清單也只新增這一支，並同時建立新課程')
_ad(ptype='video', url='https://drive.google.com/file/d/abc/view', series_id=str(_sr('合併區單支課')['id']))
check(len(_vn('合併區單支課')) == 2, '選單支影片：加到既有課程，接在最後一個單元後面')
_ad(ptype='none', s_title='合併區空課程', s_subject_id=_cv)
check(_vn('合併區空課程') == [], '只建立課程')
_n = len(q('SELECT 1 FROM cloud_series'))
check('不是 YouTube 播放清單' in _ad(ptype='list', url='https://youtu.be/PLvid000009', series_id='new', s_title='錯一', s_subject_id=_cv)
      and '這是播放清單的連結' in _ad(ptype='video', url=_yl, series_id='new', s_title='錯二', s_subject_id=_cv)
      and '請填寫課程名稱' in _ad(ptype='video', url=_yv, series_id='new', s_title='', s_subject_id=_cv)
      and '須以 https' in _ad(ptype='video', url='http://x.tw/a', series_id='new', s_title='錯三', s_subject_id=_cv)
      and '請貼上影片連結' in _ad(ptype='video', url='', series_id='new', s_title='錯四', s_subject_id=_cv)
      and len(q('SELECT 1 FROM cloud_series')) == _n, '類型與連結不符、資料不全：說明原因，不留下空課程')
_h = body(amy.get(f"/admin/classes/cloud?series={_ps['id']}"))
check(_h.count('id="add-form"') == 1 and 'name="playlist"' not in _h and 'value="series_add"' not in _h and '上傳影片檔' not in _h and 'value="file"' not in _h, '後台只有一個新增影片或課程的地方')
check(_h.count('class="cx-btn go ca-new"') == 1 and '<dialog class="ca-add" id="add"' in _h and '<summary>＋ 新增影片或課程' not in _h, '新增影片或課程是按鈕、開視窗，不是整排收合列')
with classes.Tx() as c:
    for t in ('合併區清單課', '合併區單支課', '合併區空課程'):
        c.execute('DELETE FROM cloud_videos WHERE series_id=?', (_sr(t)['id'],)); c.execute('DELETE FROM cloud_series WHERE title=?', (t,))


# 播放清單建立後再加影片：網站自動補上、也可按「重新整理清單」（2026-12-29 使用者反映新影片沒有出現）
check(q1('SELECT playlist FROM cloud_series WHERE id=?', (_ps['id'],))['playlist'] == 'PLAOgllJ7WNvU', '匯入播放清單的課程記住清單代碼')
_before = {r['id']: r['ep'] for r in q('SELECT id, ep FROM cloud_videos WHERE series_id=?', (_ps['id'],))}
_yt_page2['onResponseReceivedActions'][0]['appendContinuationItemsAction']['continuationItems'].append(_lock('PLvid000006', '韓語初級 第6課'))
_orig_bg = classes._pl_bg
classes._pl_bg = lambda f, *a: f(*a)       # 測試時同步執行
with classes.Tx() as c:
    c.execute("UPDATE cloud_series SET pl_checked_at='2026-01-01 00:00' WHERE id=?", (_ps['id'],))
_h = body(amy.get(f"/admin/classes/cloud?series={_ps['id']}"))
_pv = q('SELECT * FROM cloud_videos WHERE series_id=? ORDER BY ep', (_ps['id'],))
check(len(_pv) == 6 and _pv[-1]['title'] == '韓語初級 第6課' and _pv[-1]['active'] == 1
      and all(_before[x['id']] == x['ep'] for x in _pv if x['id'] in _before), '打開課程頁：清單新影片自動接在最後，原本單元的順序不變')
_nc = len(_yt_calls)
amy.get(f"/admin/classes/cloud?series={_ps['id']}")
check(len(_yt_calls) == _nc, '剛檢查過的清單一小時內不再讀')
check('重新整理清單' in body(amy.get(f"/admin/classes/cloud?series={_ps['id']}")), '課程頁有「重新整理清單」按鈕')


def _no2(url, data=None):
    r = _fake_yt(url, data)
    return r.replace('PLvid000002', 'PLvid000099') if isinstance(r, str) else r


classes._yt_get = _no2
_r = body(amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='pl_refresh', series_id=str(_ps['id'])), follow_redirects=True))
_pv = q('SELECT * FROM cloud_videos WHERE series_id=? ORDER BY ep', (_ps['id'],))
check(any(classes.youtube_id(x['url']) == 'PLvid000002' for x in _pv) and len(_pv) == 7 and '新增 1 個單元' in _r
      and '已不在 YouTube 清單中' in _r, '重新整理清單：新影片補上；YouTube 移除的影片網站保留並提示')
classes._yt_get = _fake_yt
check('沒有新的影片' in body(amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='pl_refresh', series_id=str(_ps['id'])), follow_redirects=True))
      and len(q('SELECT 1 FROM cloud_videos WHERE series_id=?', (_ps['id'],))) == 7, '清單沒有新影片：不重複新增')
_chk = q1('SELECT pl_checked_at FROM cloud_series WHERE id=?', (_ps['id'],))['pl_checked_at']
with classes.Tx() as c:
    c.execute("UPDATE cloud_series SET pl_checked_at='2026-01-01 00:00' WHERE id=?", (_ps['id'],))
ro.post('/admin/classes/cloud', data=dict(csrf='tok-ro', action='pl_refresh', series_id=str(_ps['id'])))
check(q1('SELECT pl_checked_at FROM cloud_series WHERE id=?', (_ps['id'],))['pl_checked_at'] == '2026-01-01 00:00', '唯讀人員不能按重新整理清單')
with classes.Tx() as c:
    c.execute('DELETE FROM cloud_videos WHERE series_id=? AND url LIKE ?', (_ps['id'], '%PLvid00009%'))
    c.execute('DELETE FROM cloud_videos WHERE series_id=? AND url LIKE ?', (_ps['id'], '%PLvid000006%'))
# 工作人員用 ↑ ↓ 調過順序的課程：同步新影片只接在最後，不改原本順序
with classes.Tx() as c:
    c.execute("UPDATE cloud_videos SET ep=CASE ep WHEN 1 THEN 2 WHEN 2 THEN 1 ELSE ep END WHERE series_id=?", (_ps['id'],))
_before = [(r['id'], r['ep']) for r in q('SELECT id, ep FROM cloud_videos WHERE series_id=? ORDER BY ep', (_ps['id'],))]
_yt_page2['onResponseReceivedActions'][0]['appendContinuationItemsAction']['continuationItems'].append(_lock('PLvid000007', '韓語初級 第0課'))
classes.sync_playlist(_ps['id'])
_pw = q('SELECT id, ep, title FROM cloud_videos WHERE series_id=? ORDER BY ep', (_ps['id'],))
check([(x['id'], x['ep']) for x in _pw if x['id'] in dict(_before)] == _before and _pw[-1]['title'] == '韓語初級 第0課', '手動調過順序的課程：原本單元順序不變，新影片接在最後')
del _yt_page2['onResponseReceivedActions'][0]['appendContinuationItemsAction']['continuationItems'][-2:]   # 拿掉第6課、第0課
with classes.Tx() as c:
    c.execute('DELETE FROM cloud_videos WHERE series_id=? AND (url LIKE ? OR url LIKE ?)', (_ps['id'], '%PLvid000007%', '%PLvid000006%'))
    c.execute("UPDATE cloud_videos SET ep=CASE ep WHEN 1 THEN 2 WHEN 2 THEN 1 ELSE ep END WHERE series_id=?", (_ps['id'],))
# 剪輯過的單元不能因同步消失或被還原（2026-12-29 使用者要求「剪輯過的不可以消失」）
_u1 = q1("SELECT id FROM cloud_videos WHERE series_id=? AND url LIKE ?", (_ps['id'], '%PLvid000001%'))['id']
_u2 = q1("SELECT id FROM cloud_videos WHERE series_id=? AND url LIKE ?", (_ps['id'], '%PLvid000002%'))['id']
with classes.Tx() as c:
    c.execute("UPDATE cloud_videos SET cuts='[[60, 120]]', title='韓語初級 第1課（剪輯版）' WHERE id=?", (_u1,))
    c.execute("UPDATE cloud_videos SET t0=30, t1=600 WHERE id=?", (_u2,))
    c.execute("INSERT INTO cloud_videos (subject_id, ep, title, kind, url, series_id, t0, t1, created_at) SELECT subject_id, 99, '韓語初級 第2課 後半', kind, url, series_id, 600, 0, created_at FROM cloud_videos WHERE id=?", (_u2,))
_keep = lambda: {r['id']: (r['title'], r['cuts'], r['t0'], r['t1'], r['url'], r['active']) for r in q('SELECT * FROM cloud_videos WHERE series_id=?', (_ps['id'],))}
_k0 = _keep()


def _swap_drop(url, data=None):
    # YouTube 清單：第1課與第2課互換位置、第2課被移除
    r = _fake_yt(url, data)
    if isinstance(r, str):
        r = r.replace('PLvid000001', 'TMP').replace('PLvid000002', 'PLvid000001').replace('TMP', 'PLvid000088')
    return r


for _yf in (_swap_drop, _fake_yt):
    classes._yt_get = _yf
    amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='pl_refresh', series_id=str(_ps['id'])))
    amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='add', series_id=str(_ps['id']), ep='',
                                                url='https://www.youtube.com/playlist?list=PLAOgllJ7WNvU'))
classes._yt_get = _fake_yt
_k1 = _keep()
check(all(_k1.get(k) == v for k, v in _k0.items()), '同步、重新整理、重貼清單：剪輯過的單元（剪掉的片段、起訖、改過的名稱、分段）都原樣保留')
check(len([k for k in _k1 if k not in _k0]) == 1 and sum(1 for v in _k1.values() if 'PLvid000002' in v[4]) == 2,
      '已從 YouTube 移除的影片照留；分成兩段的影片不會被當成新影片重複新增')
with classes.Tx() as c:
    c.execute("DELETE FROM cloud_videos WHERE series_id=? AND (ep=99 OR url LIKE ?)", (_ps['id'], '%PLvid000088%'))
    c.execute("UPDATE cloud_videos SET cuts='', title='韓語初級 第1課' WHERE id=?", (_u1,))
    c.execute("UPDATE cloud_videos SET t0=0, t1=0 WHERE id=?", (_u2,))
# 更新前就建立的清單課程：啟動時依單元連結補上清單代碼
with classes.Tx() as c:
    c.execute("UPDATE cloud_series SET playlist='' WHERE id=?", (_ps['id'],))
    _ids = [classes.youtube_list_id(x[0]) for x in c.execute("SELECT url FROM cloud_videos WHERE series_id=? AND kind='link'", (_ps['id'],)) if classes.youtube_id(x[0])]
check(_ids and set(_ids) == {'PLAOgllJ7WNvU'}, '舊課程的單元連結帶有清單代碼，更新時可補上')
with classes.Tx() as c:
    c.execute("UPDATE cloud_series SET playlist='PLAOgllJ7WNvU' WHERE id=?", (_ps['id'],))


def _down(url, data=None):
    raise OSError('network down')


classes._yt_get = _down
r = amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='add', series_id=str(_ps['id']), ep='',
                                                url='https://www.youtube.com/playlist?list=PLAOgllJ7WNvU'), follow_redirects=True)
check(len(q('SELECT 1 FROM cloud_videos WHERE series_id=?', (_ps['id'],))) == 5 and '讀取 YouTube 播放清單失敗' in body(r), '連不上 YouTube：不新增並說明')
_r = body(amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='pl_refresh', series_id=str(_ps['id'])), follow_redirects=True))
check('讀取 YouTube 播放清單失敗' in _r and q1('SELECT pl_error FROM cloud_series WHERE id=?', (_ps['id'],))['pl_error']
      and 'ca-pl-err' in body(amy.get(f"/admin/classes/cloud?series={_ps['id']}")), '同步時連不上 YouTube：單元不動，課程頁顯示原因')
classes._pl_bg = _orig_bg
ro.post('/admin/classes/cloud', data=dict(csrf='tok-ro', action='add', series_id=str(_ps['id']), url='https://www.youtube.com/playlist?list=PLAOgllJ7WNvU'))
check(len(q('SELECT 1 FROM cloud_videos WHERE series_id=?', (_ps['id'],))) == 5, '唯讀人員不能匯入播放清單')
check(classes.yt_of(dict(_pv[0])) == {'video': 'PLvid000001', 'list': ''}, '清單匯入的單元：學生端只拿到那支影片的代碼，拿不到整個清單')
classes._yt_get = _orig_yt
check(classes.embed_of({'kind': 'link', 'url': 'https://www.youtube.com/playlist?list=PLAOgllJ7WNvU'})
      == 'https://www.youtube-nocookie.com/embed/videoseries?list=PLAOgllJ7WNvU&rel=0&modestbranding=1', '修改單元時貼清單連結：整個清單內嵌在同一個單元')

print('雲端課程單元排序、日韓文扣 2 堂')
_sid2 = _ps2[0]['id']
with classes.Tx() as c:
    for _t, _e in (('韓語初級 第3課', 1), ('韓語初級 第1課', 2), ('韓語初級 第5課', 3), ('韓語初級 第2課', 4), ('韓語初級 第4課', 5)):
        c.execute('UPDATE cloud_videos SET ep=? WHERE series_id=? AND title=?', (_e, _sid2, _t))
_order = lambda: [x['title'] for x in q('SELECT title FROM cloud_videos WHERE series_id=? ORDER BY ep', (_sid2,))]
r = amy.get(f'/admin/classes/cloud?series={_sid2}')
check('重新依標題排序' in body(r) and 'value="up"' in body(r), '課程頁有「重新依標題排序」與上下移按鈕')
ro.post('/admin/classes/cloud', data=dict(csrf='tok-ro', action='sort_title', series_id=str(_sid2)))
check(_order()[0] == '韓語初級 第3課', '唯讀人員不能排序')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='sort_title', series_id=str(_sid2)))
check(_order() == ['韓語初級 第1課', '韓語初級 第2課', '韓語初級 第3課', '韓語初級 第4課', '韓語初級 第5課']
      and [x['ep'] for x in q('SELECT ep FROM cloud_videos WHERE series_id=? ORDER BY ep', (_sid2,))] == [1, 2, 3, 4, 5],
      '依標題自動排序：照標題裡的數字排、重新編號 1～5')
check(sorted(['文老師1-1(4-10)', '文老師1-1(4-2)', '文老師1-1(4-1)'], key=classes.natural_key) == ['文老師1-1(4-1)', '文老師1-1(4-2)', '文老師1-1(4-10)'],
      '依數字大小排序（4-10 排在 4-2 後面）')
_v4 = q1("SELECT id FROM cloud_videos WHERE series_id=? AND title='韓語初級 第4課'", (_sid2,))['id']
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='move', series_id=str(_sid2), id=str(_v4), dir='up'))
check(_order()[2:4] == ['韓語初級 第4課', '韓語初級 第3課'], '上移一個單元')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='move', series_id=str(_sid2), id=str(_v4), dir='down'))
check(_order()[2:4] == ['韓語初級 第3課', '韓語初級 第4課'], '下移一個單元')
# 預設自動排序：新增一個單元後整門課依標題排好（2026-12-21 使用者要求「改成默認自動排序」）
with classes.Tx() as c:
    for _t, _e in (('韓語初級 第3課', 1), ('韓語初級 第1課', 2), ('韓語初級 第5課', 3), ('韓語初級 第2課', 4), ('韓語初級 第4課', 5)):
        c.execute('UPDATE cloud_videos SET ep=? WHERE series_id=? AND title=?', (_e, _sid2, _t))
_ssub = q1('SELECT subject_id FROM cloud_videos WHERE series_id=?', (_sid2,))['subject_id']
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='add', series_id=str(_sid2), subject_id=str(_ssub), ep='',
                                           title='韓語初級 第0課', url='https://www.youtube.com/watch?v=autosort0001'))
check(_order() == ['韓語初級 第0課', '韓語初級 第1課', '韓語初級 第2課', '韓語初級 第3課', '韓語初級 第4課', '韓語初級 第5課']
      and [x['ep'] for x in q('SELECT ep FROM cloud_videos WHERE series_id=? ORDER BY ep', (_sid2,))] == [1, 2, 3, 4, 5, 6],
      '新增單元後自動依標題排序並重新編號')
with classes.Tx() as c:
    c.execute("DELETE FROM cloud_videos WHERE series_id=? AND title='韓語初級 第0課'", (_sid2,))
    classes.sort_series(c, _sid2)
# 直接拖曳排序（2026-12-30 使用者要求「編輯雲端課順序可以直接用手動拖」）
_ids = [x['id'] for x in q('SELECT id FROM cloud_videos WHERE series_id=? ORDER BY ep', (_sid2,))]
_keep = lambda: ([tuple(x) for x in q('SELECT id, title, url, t0, t1, cuts, active, draft, subject_id FROM cloud_videos WHERE series_id=? ORDER BY id', (_sid2,))],
                 [tuple(x) for x in q('SELECT * FROM cloud_views')])
_k0, _drag = _keep(), [_ids[4], _ids[0], _ids[2], _ids[1], _ids[3]]
_now = lambda: [x['id'] for x in q('SELECT id FROM cloud_videos WHERE series_id=? ORDER BY ep, id', (_sid2,))]
ro.post('/admin/classes/cloud', data=dict(csrf='tok-ro', action='order', series_id=str(_sid2), ids=[str(i) for i in _drag]))
check(_now() == _ids and 'data-drag="' not in body(ro.get(f'/admin/classes/cloud?series={_sid2}')), '唯讀人員不能拖曳排序')
r = amy.post('/admin/classes/cloud', headers={'X-Drop': '1'}, data=dict(csrf='tok-amy', action='order', series_id=str(_sid2), ids=[str(i) for i in _drag] + ['999999']))
check(r.get_json()['ok'] and _now() == _drag, '拖曳單元：照拖的順序存，不是這門課的編號不理會')
check(_keep() == _k0, '拖曳單元：影片、剪輯、上下架與學生觀看扣堂紀錄都不變')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='add', series_id=str(_sid2), subject_id=str(_ssub), ep='',
                                           title='韓語初級 第0課', url='https://www.youtube.com/watch?v=dragsort001'))
check(_now()[:5] == _drag and len(_now()) == 6, '拖曳過的課程：新增單元不會重排，新單元接在最後')
_new0 = _now()[5]
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='order', series_id=str(_sid2), ids=[str(i) for i in reversed(_drag)]))
check(_now() == list(reversed(_drag)) + [_new0], '頁面開著時別人新增的單元：沒送來也不會不見，接在最後')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='sort_title', series_id=str(_sid2)))
check(_now() == [_new0] + _ids and not q1('SELECT manual FROM cloud_series WHERE id=?', (_sid2,))['manual'], '按「重新依標題排序」恢復自動排序')
with classes.Tx() as c:
    c.execute('DELETE FROM cloud_videos WHERE id=?', (_new0,))
    classes.sort_series(c, _sid2)
# 下架的不列在主要清單，收在「已下架」可以找回（2026-12-30 使用者要求「後台下架的影片直接消失」）
_pg = lambda who=amy: body(who.get(f'/admin/classes/cloud?series={_sid2}'))
_split = lambda h: (h.split('id="off"')[0], (h.split('id="off"') + [''])[1])
_tg = lambda i, to: amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='toggle', id=i, series_id=_sid2, to=to))
_views0, _x = [tuple(x) for x in q('SELECT * FROM cloud_views')], _ids[2]
check('id="off"' not in _pg(), '沒有下架的單元時不顯示「已下架」')
r = _tg(_x, '0')
_main, _offh = _split(_pg())
check(f'id="u{_x}"' not in _main and f'id="u{_x}"' in _offh and '重新上架' in _offh, '下架的單元從主要清單消失，收在「已下架的單元」')
check(r.headers['Location'].endswith(f'#u{_ids[3]}'), '下架後畫面停在下一個單元')
_tg(_x, '0')
check(not q1('SELECT active FROM cloud_videos WHERE id=?', (_x,))['active'], '連按兩次下架不會變回上架')
check(next(x for x in classes.cloud_series(False) if x['id'] == _sid2)['n'] == 4, '課程的單元數不含已下架的')
_mo = body(ro.get(f'/admin/classes/cloud?series={_sid2}'))
check(f'id="u{_x}"' in _split(_mo)[1] and '重新上架' not in _mo, '唯讀人員看得到已下架的單元、不能重新上架')
_vis = [i for i in _ids if i != _x]
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='move', series_id=str(_sid2), id=str(_ids[3]), dir='up'))
check([i for i in _now() if i != _x] == [_ids[0], _ids[3], _ids[1], _ids[4]], '往前移：跳過已下架的，一次就看得到移動')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='order', series_id=str(_sid2), ids=[str(i) for i in _vis]))
check(_now() == _vis + [_x] and [x['ep'] for x in q('SELECT ep FROM cloud_videos WHERE series_id=? ORDER BY ep', (_sid2,))] == [1, 2, 3, 4, 5]
      and not q1('SELECT manual FROM cloud_series WHERE id=?', (_sid2,))['manual'], '拖曳排序：看得到的單元編號連續，已下架的排在最後')
_tg(_x, '1')
_main, _offh = _split(_pg())
check(f'id="u{_x}"' in _main and not _offh and [tuple(x) for x in q('SELECT * FROM cloud_views')] == _views0, '重新上架回到主要清單，觀看與扣堂紀錄不變')
with classes.Tx() as c:
    c.execute('UPDATE cloud_videos SET active=0, draft=1 WHERE id=?', (_x,))
check(f'id="u{_x}"' in _split(_pg())[0] and not _split(_pg())[1], '「尚未上架」的單元照舊列在主要清單')
with classes.Tx() as c:
    c.execute('UPDATE cloud_videos SET active=1, draft=0 WHERE id=?', (_x,))
    classes.sort_series(c, _sid2)
_stt = lambda to: amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='series_toggle', id=_sid2, to=to))
_lk = f'/admin/classes/cloud?series={_sid2}"'
r = _stt('0')
_main, _offh = _split(body(amy.get('/admin/classes/cloud')))
check(_lk not in _main and _lk in _offh and 'series=' not in r.headers['Location'], '整門課下架：從課程卡片消失，收在「已下架的課程」')
check('重新上架' in _pg() and '整門課下架' not in _pg(), '已下架的課程頁可以直接重新上架')
_stt('1')
_main, _offh = _split(body(amy.get('/admin/classes/cloud')))
check(_lk in _main and _lk not in _offh, '課程重新上架後回到課程卡片')
with classes.Tx() as c:
    _ds = [c.execute("INSERT INTO cloud_series (subject_id, title, category, created_at, created_by) VALUES (?,?,'拖曳測試',?,'t')", (_ssub, _t, classes.now_str())).lastrowid
           for _t in ('拖曳課 1', '拖曳課 2', '拖曳課 3')]
_sord = lambda: [x['id'] for x in classes.cloud_series() if x['cat'] == '拖曳測試']
_oth = [x['id'] for x in classes.cloud_series(False) if x['cat'] != '拖曳測試']
check(_sord() == _ds, '沒拖過的課程照自動排序')
r = amy.post('/admin/classes/cloud', headers={'X-Drop': '1'}, data=dict(csrf='tok-amy', action='series_order', ids=[str(i) for i in (_ds[2], _ds[0], _ds[1])] + [str(_oth[0])]))
check(r.get_json()['ok'] and _sord() == [_ds[2], _ds[0], _ds[1]], '拖曳課程卡片：學生端也照這個順序')
check([x['id'] for x in classes.cloud_series(False) if x['cat'] != '拖曳測試'] == _oth, '拖曳課程卡片：其他分類的順序不變')
with classes.Tx() as c:
    _ds.append(c.execute("INSERT INTO cloud_series (subject_id, title, category, created_at, created_by) VALUES (?,'拖曳課 0','拖曳測試',?,'t')", (_ssub, classes.now_str())).lastrowid)
check(_sord()[-1] == _ds[3], '拖過之後新增的課程接在最後')
amy.post('/admin/classes/cloud', data=dict(csrf='tok-amy', action='series_order', auto='1', ids=str(_ds[0])))
check(_sord() == [_ds[3]] + _ds[:3], '恢復自動排序')
with classes.Tx() as c:
    c.execute("DELETE FROM cloud_series WHERE category='拖曳測試'")
_jp = q1("SELECT id FROM subjects WHERE grp='日文' LIMIT 1")
_en = q1("SELECT id FROM subjects WHERE grp='英文' LIMIT 1")
check(classes.cloud_cost({'subject_id': _jp['id']}) == 2 and classes.cloud_cost({'subject_id': _en['id']}) == 1,
      '日文、韓文一個單元扣 2 堂，其他 1 堂')
_jpp = q1("SELECT p.id FROM plans p JOIN plan_subjects ps ON ps.plan_id=p.id JOIN subjects s ON s.id=ps.subject_id WHERE p.active=1 "
          "GROUP BY p.id HAVING SUM(s.grp<>'日文')=0 AND SUM(ps.quota IS NULL)=0 LIMIT 1")
if _jpp:
    with classes.Tx() as c:
        _jl = c.execute("INSERT INTO learners (name, branch, status, created_at, created_by) VALUES ('日文雲端測試','台北站前校','active',?, 't')", (classes.now_str(),)).lastrowid
        _jc = classes.give_plan(c, _jl, _jpp['id'], T - timedelta(days=3), by='t')
        _js = c.execute('SELECT subject_id FROM card_subjects WHERE card_id=? LIMIT 1', (_jc,)).fetchone()['subject_id']
        _jv = c.execute("INSERT INTO cloud_videos (subject_id, ep, title, url, active, created_at, created_by) VALUES (?,?,?,?,1,?,?)",
                        (_js, 1, '日文扣堂測試', 'https://example.com/jp', classes.now_str(), 't')).lastrowid
    _l0 = classes.cards_of(_jl)[0]['total_left']
    _ok, _msg = classes.cloud_watch(_jl, dict(classes.q1('SELECT v.*, s.name subject FROM cloud_videos v JOIN subjects s ON s.id=v.subject_id WHERE v.id=?', (_jv,))))
    check(_ok and classes.cards_of(_jl)[0]['total_left'] == _l0 - 2 and '2 堂' in _msg
          and q1('SELECT n FROM cloud_views WHERE learner_id=? AND video_id=?', (_jl, _jv))['n'] == 2, '日文雲端課程第一次看扣 2 堂並記下')
    classes.cloud_watch(_jl, dict(classes.q1('SELECT v.*, s.name subject FROM cloud_videos v JOIN subjects s ON s.id=v.subject_id WHERE v.id=?', (_jv,))))
    check(classes.cards_of(_jl)[0]['total_left'] == _l0 - 2, '日文雲端課程重看不再扣')
else:
    check(False, '找不到只含日文的方案可測試')

print('關閉後')
boss.post('/admin/classes/settings', data=dict(csrf='tok-boss', kind='open', action='off'))
check(not classes.is_open() and app.test_client().get('/classes/1').status_code == 404, '擁有者關閉後學生端又打不開')
check(classes.sync_ai_application(lid) == '', '關閉時不會送出 AI學習系統開通申請')
with app.app_context():
    _em = db.session.get(Student, st_id).email
check(stu.get(f'/classes/{st_id}').status_code == 404, '關閉時學生登入也看不到我的課程')
boss.post('/admin/classes/settings', data=dict(csrf='tok-boss', kind='open', action='beta_add', email=_em.upper()))
check(_em.lower() in classes.beta_emails() and stu.get(f'/classes/{st_id}').status_code == 200
      and stu.get(f'/classes/{st_id}/cloud').status_code == 200, '加入學生端搶先試用：這個學生帳號先看得到我的課程、雲端課程')
check(app.test_client().get(f'/classes/{st_id}').status_code in (302, 404), '其他沒登入的人照樣看不到')
amy.post('/admin/classes/settings', data=dict(csrf='tok-amy', kind='open', action='beta_remove', email=_em))
check(_em.lower() in classes.beta_emails(), '只有擁有者能改搶先試用名單')
boss.post('/admin/classes/settings', data=dict(csrf='tok-boss', kind='open', action='beta_remove', email=_em))
check(stu.get(f'/classes/{st_id}').status_code == 404, '移出搶先試用後又看不到')

print('雅思口說線上一對一')
_sp = q1('SELECT * FROM plans WHERE name=?', (classes.SPEAKING_PLAN,))
_ss = q1('SELECT * FROM subjects WHERE name=?', (classes.SPEAKING_GRP,))
check(_sp and _sp['grp'] == classes.SPEAKING_GRP and _sp['active'] and '20 分鐘' in _sp['name'], '方案已建立、自成一個分類')
_m = body(boss.get('/admin/classes/plans'))
check(f'<b>{classes.SPEAKING_GRP}</b>' in _m and _m.index('<b>雙修／多科</b>') < _m.index(f'<b>{classes.SPEAKING_GRP}</b>') < _m.index('<b>贈課</b>'),
      '方案頁有獨立卡片，排在雙修／多科之後')
check(classes.SPEAKING_PLAN in body(boss.get('/admin/classes/plans', query_string=dict(grp=classes.SPEAKING_GRP))), '點進卡片看得到方案')
check(f'data-g="{classes.SPEAKING_GRP}"' in body(boss.get('/admin/classes/learner/new')), '新增學員可以選雅思口說線上一對一')
_eng = {r['id'] for r in q("SELECT id FROM subjects WHERE grp='英文'")}
check(_ss['id'] not in classes.english_ids('TE全方位96堂', _eng) and not classes.english_ids(_sp['name'], {_ss['id']}),
      '英文方案不能互選一對一，一對一方案也不能上英文課')
with classes.Tx() as _c:
    _l1 = _c.execute("INSERT INTO learners (name, status, created_at) VALUES ('一對一測試', 'active', ?)", (classes.now_str(),)).lastrowid
    _k = classes.give_plan(_c, _l1, _sp['id'], T)
    check(classes.usable_card(_c, _l1, _ss['id'], T, 1) == (_k, False) and classes.usable_card(_c, _l1, _ss['id'], T, 2)[0] is None,
          '給學員後可扣 1 堂，超過就擋下')
    check(classes.usable_card(_c, _l1, min(_eng), T, 1)[0] is None, '一對一方案不能拿去上英文課')
    _c.execute('UPDATE plans SET name=? WHERE id=?', ('改名測試', _sp['id']))
    classes.add_speaking_plan(_c)
    check(not _c.execute('SELECT 1 FROM plans WHERE name=?', (classes.SPEAKING_PLAN,)).fetchone(), '後台改名後不會又被加回來')
    _og, _op = classes.SPEAKING_OLD
    _c.execute('UPDATE plans SET name=?, grp=? WHERE id=?', (_op, _og, _sp['id']))
    _c.execute('UPDATE subjects SET name=?, grp=? WHERE id=?', (_og, _og, _ss['id']))
    _c.execute('UPDATE cards SET plan_name=? WHERE id=?', (_op, _k))
    _c.execute("DELETE FROM settings WHERE key='speaking_1on1_v2'")
    classes.add_speaking_plan(_c)
    _p = _c.execute('SELECT name, grp FROM plans WHERE grp IN (?,?)', (_og, classes.SPEAKING_GRP)).fetchall()
    check([tuple(x) for x in _p] == [(classes.SPEAKING_PLAN, classes.SPEAKING_GRP)]
          and tuple(_c.execute('SELECT name, grp FROM subjects WHERE id=?', (_ss['id'],)).fetchone()) == (classes.SPEAKING_GRP,) * 2
          and _c.execute('SELECT plan_name FROM cards WHERE id=?', (_k,)).fetchone()[0] == classes.SPEAKING_PLAN,
          '已用舊名稱建立的科目、方案、方案卡改成有「雅思」的名稱，不會多出一筆')

print('異動紀錄分類')
check([n for _k, n, _s in classes.LOG_CATS][:7] == ['扣堂', '堂數調整', '方案', '補課', '資料異動', '狀態變更', '課程異動'], '前七類照舊系統的名稱與順序')
_src = ''.join(open(os.path.join(ROOT, f), encoding='utf-8').read() for f in ('classes.py', 'agreements.py'))
_kinds = set(re.findall(r"\blog\(c, [^'\n]*?'([^']+)',", _src))
check(len(_kinds) >= 10 and _kinds <= set(classes.LOG_CAT_OF), '程式寫入的每一種紀錄都有分類' + str(_kinds - set(classes.LOG_CAT_OF) or ''))
check(classes.log_cat('扣堂', '2026-12-01「A」（雲端補課）報到') == 'makeup' and classes.log_cat('扣堂', '2026-12-01「A」（線上）報到') == 'charge',
      '雲端補課歸補課、一般報到歸扣堂')
with classes.Tx() as _c:
    _lg = _c.execute("INSERT INTO learners (name, status, phone, created_at) VALUES ('紀錄測試', 'active', '0911', ?)", (classes.now_str(),)).lastrowid
    for _i in range(105):
        classes.log(_c, _lg, '扣堂', f'第 {_i} 筆', by='測試')
boss.post(f'/admin/classes/learner/{_lg}/edit', data=dict(csrf='tok-boss', name='紀錄測試', phone='0922', status='paused'))
_rows, _cats = classes.learner_logs(_lg)
_n = {n: k for _k, n, k in _cats}
check(len(_rows) == 107 and _n['扣堂'] == 105 and _n['狀態變更'] == 1 and _n['資料異動'] == 1, '各類筆數正確、超過 100 筆也不會漏')
_b = body(boss.get(f'/admin/classes/learner/{_lg}'))
check('修改學員資料（電話）' in _b and '學員狀態「在學」改為「暫停」' in _b, '修改學員資料時記下改了哪些欄位，狀態改變另記一筆')
check('全部 <small>107</small>' in _b and '扣堂 <small>105</small>' in _b and '補課 <small>0</small>' in _b, '學員頁的分類列標出各類筆數')

for _x, _y in (('2026-11-29「韓文2級」（線上）報到（2026-11-29），不限堂數，不扣堂', '2026-11-29「韓文2級」（線上）報到（2026-11-29），不限堂數'),
               ('「A」（線上）報到，不限堂數不扣堂', '「A」（線上）報到，不限堂數'), ('「A」缺課，扣 2 堂（不限堂數，累計）（可雲端補課，另外扣堂）', '「A」缺課，不限堂數（可雲端補課，另外扣堂）'),
               ('「A」（線上）報到，扣 2 堂（不限堂數，累計，該週還可上 1 堂）', '「A」（線上）報到，不限堂數（該週還可上 1 堂）'),
               ('「A」（線上）報到，扣 2 堂（贈課）', '「A」（線上）報到，扣 2 堂（贈課）'), ('「A」報到，本課程不扣堂', '「A」報到，本課程不扣堂')):
    check(classes.log_show(_x) == _y, f'以前的紀錄顯示時省略「不扣堂」：{_y}')
print('舊系統搬來的異動紀錄')
_old = [dict(old_id=1, cat='charge', kind='雲端補課扣堂', text='舊扣堂紀錄', by='舊系統人員', at='2026-01-02 10:00', detail={'扣堂前': 12, '扣堂後': 11}),
        dict(old_id=2, cat='不認得', kind='其他', text='舊的其他紀錄', by='x', at='2099-01-01 00:00')]
for _t in range(2):
    with classes.Tx() as _c:
        classes.add_old_logs(_c, _lg, 'BrainBox', 'audit', _old)
_rows, _cats = classes.learner_logs(_lg)
_n = {n: k for _k, n, k in _cats}
check(len(_rows) == 109 and _n['扣堂'] == 106 and _n['資料異動'] == 2, '舊紀錄併進同一份分類、重複匯入不會多出來')
with classes.Tx() as _c:
    classes.log(_c, _lg, '扣堂', '「B」報到，不限堂數，不扣堂', by='測試')
_t = [r['text'] for r in classes.learner_logs(_lg)[0]]
check('「B」報到，不限堂數' in _t and '不限堂數，不扣堂' not in body(boss.get(f'/admin/classes/learner/{_lg}'))
      and q1("SELECT 1 FROM logs WHERE learner_id=? AND text='「B」報到，不限堂數，不扣堂'", (_lg,)), '學員頁不顯示「不扣堂」，資料庫裡的紀錄不改')
with classes.Tx() as _c:
    _c.execute("DELETE FROM logs WHERE learner_id=? AND text LIKE '「B」%'", (_lg,))
check(_rows[0]['text'] == '舊的其他紀錄' and _rows[-1]['text'] == '舊扣堂紀錄', '新舊紀錄依時間排在一起')
_b = body(boss.get(f'/admin/classes/learner/{_lg}'))
check('BrainBox（舊系統）' in _b and '<dt>扣堂後</dt><dd>11</dd>' in _b, '學員頁標出來自舊系統，點開看得到變更前後')
check(not q1('SELECT 1 FROM cards WHERE learner_id=?', (_lg,)), '舊紀錄只供查閱，不產生方案或扣堂')

print('舊系統資料搬移（tools/import_brainbox.py）')
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import import_brainbox as ib  # noqa: E402
import agreements  # noqa: E402
import staff_hr  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402

staff_hr._fernet = Fernet(Fernet.generate_key())      # 不用真的金鑰、檔案放暫存資料夾
agreements.file_dir = lambda: tmp

_bd = os.path.join(tmp, 'bb')


def _put(rel, data):
    os.makedirs(os.path.dirname(os.path.join(_bd, rel)), exist_ok=True)
    with open(os.path.join(_bd, rel), 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False)


_co = q1("SELECT c.*, t.name tn FROM courses c JOIN teachers t ON t.id=c.teacher_id WHERE c.modes LIKE '%線上%' AND c.modes LIKE '%台北站前校%' ORDER BY c.id LIMIT 1")
_oc = dict(id=5, name=_co['name'].replace('&', '&amp;'), teacher={'displayName': _co['tn']}, weekday=ib.WEEKDAYS[_co['weekday']], startTime=_co['start'],
           courseType='PHYSICAL', branchName='台北站前校', computedStatus='ONGOING')
_put('lookups/courses_all.json', [_oc, dict(_oc, id=6, name='早已結束的課', teacher={'displayName': '別人'}, computedStatus='ENDED'),
                                  dict(_oc, id=7, name='會話(已結束)', teacher={'displayName': '別人'}), dict(_oc, id=8, name='沒有的課', teacher={'displayName': '別人'}, startTime='03:33')])
_put('lookups/saas_plans_subjects.json', [dict(id=9, name='Conversation'), dict(id=10, name='Writng'), dict(id=20, name='N5日文初級班初級一')])
_put('lookups/saas_plans.json', [
    dict(id=1, name='TE全方位96堂(6M)*', subjects=[dict(subject_id=9, subject_name='Conversation', class_count=12), dict(subject_id=10, subject_name='Writng', class_count=12)]),
    dict(id=2, name='TE全方位192堂+JPN5-N3', subjects=[dict(subject_id=9, subject_name='Conversation', class_count=999), dict(subject_id=20, subject_name='N5日文初級班初級一', class_count=30)])])


def _stu(i, name, email, no, plans=(), **kw):
    s = dict(id=i, student_id=no, name=name, phone='09' + str(i) * 8, email=email, status='ACTIVE', registration_campus='台北站前校', plans=list(plans), enrollments=[], created_at='2026-01-01T20:00:00Z')
    s.update(kw)
    _put(f'full/{i}.json', dict(id=i, student=s, service_records=[dict(id=i, tagLabel='現場輔導', description='說明', createdBy='人員', createdAt='2026-02-01T01:00:00Z')],
                                rights_documents=[dict(id=i + 100, fileName='權益書.pdf', uploadedBy='人員', createdAt='2026-02-01T01:00:00Z')],
                                audit_logs=[dict(id=i, createdAt='2026-03-01T20:30:00Z', actorName='人員', changeType='HOURS_ADJUSTMENT', operationType='SUBJECT_HOURS_ADJUSTMENT', description='',
                                                 changes={'plan:3.subject:9': dict(before=19, after=9, plan_name='某方案', subject_name='Idioms')})]))


def _pl(i, pid, name, own=None, shown=None):
    return dict(id=i, plan_id=pid, plan_name=name, valid_from='2026-07-01', valid_until='2027-06-30', is_active=True, student_subject_class_counts=own or {},
                remaining_hours=dict(subject_hours=shown, cloud_hours=None), adjustment_records=[])


def _import(apply=True, **kw):
    with classes.Tx() as c:
        im = ib.Importer(classes, c, _bd, apply, **kw)
        im.run()
        if not apply:
            c.rollback()
    return im


with classes.Tx() as _c:
    _man = _c.execute("INSERT INTO learners (name, email, student_no, branch, status, created_at) VALUES ('既有甲', 'bb4@x.tw', '', '台北站前校', 'active', '2026-12-20')").lastrowid
    classes.give_plan(_c, _man, q1("SELECT id FROM plans WHERE name='TE全方位48堂(3M)*'")['id'], date(2026, 12, 20), by='x')
_en = [dict(courseId='5', courseName=_co['name']), dict(courseId='6', courseName='早已結束的課'), dict(courseId='7', courseName='會話(已結束)'), dict(courseId='8', courseName='沒有的課')]
_stu(1, '搬移甲', 'bb1@x.tw', 'BB1', [_pl(1, 1, 'TE全方位96堂(6M)*', {'9': 5, '20': 18}, 17)], enrollments=_en)
_stu(2, '搬移乙', 'bb2@x.tw', 'BB2', [_pl(2, 2, 'TE全方位192堂+JPN5-N3', None, 30)])
_stu(3, '搬移丙', 'bb2@X.tw', 'BB3')
_stu(4, '既有甲', 'bb4@x.tw', 'BB4', [_pl(4, 1, 'TE全方位96堂(6M)*', None, 24)], enrollments=_en)
_stu(5, '搬移甲', 'other@x.tw', 'BB5', phone='09' + '1' * 8)
_put('attendance/records_1.json', [dict(date='2026-12-07', weekday=ib.WEEKDAYS[_co['weekday']], records=[
    dict(id=70, studentNo='BB1', courseName=_co['name'], courseType='PHYSICAL', sessionTime=f"{_co['start']}-{_co['end']}", deductedSessions=1, branch='台北站前校', operator='人員', checkedInAt='2026-12-07T21:00:00+08:00'),
    dict(id=72, studentNo='BB1', courseName=_co['name'], courseType='ONLINE', sessionTime=f"{_co['start']}-{_co['end']}", deductedSessions=1, branch='', operator='人員', checkedInAt='2026-12-07T21:05:00+08:00'),
    dict(id=71, studentNo='BB1', courseName='早已結束的課', courseType='PHYSICAL', sessionTime='01:00-02:00', deductedSessions=1, branch='台北站前校', operator='人員', checkedInAt='2026-12-07T21:00:00+08:00')])])
_put('rights/1/101.pdf', '%PDF 測試')
_n0 = q1('SELECT COUNT(*) n FROM learners')['n']
_import(False)
check(q1('SELECT COUNT(*) n FROM learners')['n'] == _n0, '試算不寫入')
_im = _import()
_a = q1("SELECT * FROM learners WHERE student_no='BB1'")
_cards = classes.cards_of(_a['id'], True)
check(len(_cards) == 1 and _cards[0]['total_left'] == 17 and _cards[0]['end_date'] == '2027-06-30', '剩餘堂數：單獨設定的科目照設定、其他照方案預設，期間照舊系統，方案外的科目堂數不算')
check(['沒有的課' in k for k in _im.miss['進行中的課程']] == [True], '課名寫「已結束」的不列入對不到的課')
check(_a['created_at'] == '2026-01-02 04:00' and _a['origin'] == 'BrainBox', '時間換成台灣時間、標來源')
check([(e['id'], e['mode']) for e in classes.enrolled(_a['id'])] == [(_co['id'], '台北站前校')], '選課對到同一門課與校區，已結束的課不搬')
check(q1('SELECT COUNT(*) n FROM attendance WHERE learner_id=? AND card_id IS NULL', (_a['id'],))['n'] == 1 and _cards[0]['total_used'] == 0, '報到紀錄搬過來但不再扣堂')
_t = {r['kind']: r for r in classes.learner_logs(_a['id'])[0]}
check('19 → 9' in str(_t['科目堂數調整']['detail']) and _t['科目堂數調整']['cat'] == 'quota' and '服務紀錄' in _t and '報到' in _t, '變更、服務紀錄與已結束課程的報到都看得到')
check(not q1("SELECT 1 FROM learners WHERE student_no IN ('BB2','BB3','BB5')"), '舊系統同信箱、同姓名同電話的重複資料先不搬')
check(len(classes.cards_of(_man, True)) == 1 and not classes.enrolled(_man) and q1('SELECT 1 FROM old_logs WHERE learner_id=?', (_man,)), '人工加過方案的學員：方案、選課不動，只補紀錄')
check(any('人工加的方案' in k for k in _im.todo), '方案差異列出來核對')
_im.old_plan['1']['allow_cloud_course'] = True
check([_im.cloud(dict(plan_id=x, student_allow_cloud_course=y, remaining_hours=dict(cloud_hours=z)))[1] for x, y, z in ((1, None, None), (1, None, 5), (2, None, None), (1, False, 33))]
      == ['不限', '剩 5 堂', '未開放', '未開放（存有 33 堂）'], '雲端權限：學員設定優先、其次方案，未開放的堂數另外標出')
_b = body(boss.get(f"/admin/classes/learner/{_a['id']}"))
check('匯入原文' in _b and '_check' not in _b, '學員頁看得到匯入原文')
_stu(3, '搬移丙', 'bb3@x.tw', 'BB3')
_stu(1, '搬移甲', 'bb1@x.tw', 'BB1', [_pl(1, 1, 'TE全方位96堂(6M)*', {'9': 3}, 15)])
_import()
check([x['total_left'] for x in classes.cards_of(_a['id'], True)] == [15] and not classes.enrolled(_a['id']), '重跑：更新堂數與退選，不會多一張方案')
_l2 = q1("SELECT id FROM learners WHERE student_no='BB2'")['id']
_c2 = {x['plan_name']: x for x in classes.cards_of(_l2, True)}
check(len(_c2) == 2 and _c2['JPN5-N3']['total_left'] == 30 and _c2['TE全方位192堂']['unlimited'], '合併方案拆成各語言一張，999 堂當不限')
with classes.Tx() as _c:
    _c.execute('UPDATE card_subjects SET used=1 WHERE card_id=?', (classes.cards_of(_a['id'], True)[0]['id'],))
_stu(1, '搬移甲', 'bb1@x.tw', 'BB1', [_pl(1, 1, 'TE全方位96堂(6M)*', {'9': 1}, 13)])
_im = _import()
check(classes.cards_of(_a['id'], True)[0]['total_quota'] == 15 and any('已在新系統使用' in k for k in _im.todo), '重跑：已在新系統扣過堂的方案不動、列出來')
check(q1('SELECT COUNT(*) n FROM attendance WHERE learner_id=?', (_a['id'],))['n'] == 1, '重跑：報到不會重複')
_f = q('SELECT * FROM agr_files WHERE learner_id=?', (_a['id'],))
check(len(_f) == 1 and _f[0]['name'] == '權益書.pdf', '權益書檔案搬過來、重跑不重複')
check('測試'.encode() in boss.get(f"/admin/classes/agreement-file/{_f[0]['id']}").data, '搬來的權益書在後台打得開')

# 舊系統同一個人兩筆
check([r['kind'] for r in classes.learner_logs(_a['id'])[0]].count('服務紀錄') == 2, '同一個人的第二筆沒有方案：紀錄併到有方案的那筆，不另外建學員')
_n0 = q1('SELECT COUNT(*) n FROM learners')['n']
_stu(6, '搬移己', 'bb6@x.tw', 'BB6', [_pl(6, 1, 'TE全方位96堂(6M)*', None, 24)], phone='0966000006')
_stu(7, '搬移己', 'bb7@x.tw', 'BB7', [_pl(7, 1, 'TE全方位96堂(6M)*', {'9': 3}, 15)], phone='0966000006')
_im = _import()
check(q1('SELECT COUNT(*) n FROM learners')['n'] == _n0 and any('同一個人有兩筆' in k for k in _im.todo), '兩筆都有方案：先不搬、列出來')
_import(main={'7'})
_l7 = q1("SELECT id FROM learners WHERE student_no='BB7'")['id']
check([x['total_left'] for x in classes.cards_of(_l7, True)] == [15], '指定用哪一筆的方案')
with classes.Tx() as _c:
    _c.execute("INSERT INTO learners (name, email, student_no, status) VALUES ('別人', 'bb8@x.tw', 'BB8', 'active')")
_stu(8, '搬移庚', 'bb8@x.tw', 'BB8', [_pl(8, 1, 'TE全方位96堂(6M)*', None, 24)])
_import(main={'7'}, no_email={'8'})
check((lambda x: x and not x['email'] and not x['student_no'])(q1("SELECT * FROM learners WHERE name='搬移庚'")), '信箱、學號重複的可以留白搬進來')
check(q1("SELECT COUNT(*) n FROM logs WHERE learner_id=? AND text LIKE '合併方案%'", (_l2,))['n'] == 1, '重跑：拆開合併方案的紀錄不會重複')
_two = ib.Importer(classes, classes.conn(), _bd)
_two.slots = {(1, '18:30'): [dict(id=1, name='BBC Reading', teacher='K', modes=['線上'], active=1, end='20:00'),
                             dict(id=2, name='Bbc Reading', teacher='K', modes=['線上', '新竹站前校'], active=1, end='20:00')]}
check([_two.find_course('BBC Reading★新班登記中', 'K', 1, '18:30', m)['id'] for m in ('線上', '新竹站前校')] == [1, 2], '純線上與實體＋線上兩門同時段的課分得出來')
check(_two.find_course('BBC Reading', 'K', 1, '18:29', '線上')['id'] == 1, '舊系統時間打差一分鐘的課照樣對得到')
check(q1("SELECT COUNT(*) n FROM old_logs WHERE source='attendance' AND learner_id=?", (_a['id'],))['n'] == 2, '同一堂重複報到的第二筆留在異動紀錄')

# 學員很多時列表分頁，每一位都列得到
with classes.Tx() as _c:
    for _i in range(320):
        _c.execute("INSERT INTO learners (name, branch, status, created_at) VALUES (?, '中壢站前校', 'active', '2026-12-26')", (f'分頁{_i:03d}號',))
_seen, _pg = set(), 1
while True:
    _h = boss.get(f'/admin/classes/learners?q=分頁&page={_pg}').get_data(as_text=True)
    _seen |= set(re.findall(r'分頁\d{3}號', _h))
    if '下一頁' not in _h:
        break
    _pg += 1
check(len(_seen) == 320 and _pg == 4 and '符合 320 位' in _h, '學員超過 300 位時列表分頁，每一位都列得到')

print('學員列表的方案欄一個語言一行')
with classes.Tx() as _c:
    _pl_l = _c.execute("INSERT INTO learners (name, branch, status, created_at) VALUES ('方案精簡學員', '中壢站前校', 'active', '2026-12-28')").lastrowid

    def _pcard(grp, name, end, off=0):
        k = _c.execute("INSERT INTO cards (learner_id, plan_name, start_date, end_date, active, makeup_off) VALUES (?,?,'2026-01-01',?,1,?)", (_pl_l, name, end, off)).lastrowid
        _c.execute('INSERT INTO card_subjects (card_id, subject_id, quota, used) VALUES (?,(SELECT id FROM subjects WHERE grp=? ORDER BY id LIMIT 1),10,0)', (k, grp))
    for _n in range(1, 7):
        _pcard('韓文', f'韓文測試{_n}級', '2099-03-03')
    _pcard('日文', '日文測試N5', '2099-05-05')
    _pcard('日文', '日文測試N4', '2099-04-04')
    _pcard('英文', '英文測試單一方案', '2099-06-06')


def _plan_cell():
    h = body(boss.get('/admin/classes/learners?q=方案精簡學員'))
    cell = re.search(r'<td data-label="方案">(.*?)</td>', h, re.S).group(1)
    return cell, ' '.join(re.sub(r'<[^>]+>', ' ', cell).split())


_cell, _txt = _plan_cell()
check(_txt == '英文測試單一方案 至 2099-06-06 日文 2 項 最近至 2099-04-04 韓文 6 項 至 2099-03-03', f'每個語言一行，只有一項時寫方案名稱，到期日不同標最近的：{_txt}')
check('title="韓文測試1級 至 2099-03-03' in _cell, '滑鼠提示看得到全部方案')
_yday = (classes.today() - timedelta(days=1)).isoformat()
with classes.Tx() as _c:
    _c.execute("UPDATE cards SET end_date=?, makeup_end='2099-01-01' WHERE learner_id=? AND plan_name IN ('日文測試N5', '英文測試單一方案')", (_yday, _pl_l))
    _c.execute("UPDATE cards SET end_date=?, makeup_end='2099-02-02' WHERE learner_id=? AND plan_name LIKE '韓文%'", (_yday, _pl_l))
_txt = _plan_cell()[1]
check(_txt == '英文測試單一方案 補課期間・至 2099-01-01 日文 2 項 至 2099-04-04 1 項已過結束日 韓文 6 項 補課期間・至 2099-02-02', f'已過結束日與補課期間照樣標示：{_txt}')

print('舊系統的雲端堂數搬成雲端專用堂數（tools/import_cloud_lessons.py）')
import import_cloud_lessons as icl  # noqa: E402
with classes.Tx() as c:
    c.execute('DELETE FROM import_records WHERE card_id IS NOT NULL')
    _cl = c.execute("INSERT INTO learners (name, created_at) VALUES ('雲端堂數學員','2026-12-01')").lastrowid
    _cs = c.execute("SELECT id FROM subjects WHERE grp='英文' ORDER BY id LIMIT 1").fetchone()['id']

    def _ccard(no, text, quota=10, active=1, end='2099-01-01', name='測試方案'):
        k = c.execute("INSERT INTO cards (learner_id, plan_name, start_date, end_date, active) VALUES (?,?,'2026-01-01',?,?)", (_cl, name, end, active)).lastrowid
        c.execute('INSERT INTO card_subjects (card_id, subject_id, quota, used) VALUES (?,?,?,0)', (k, _cs, quota))
        c.execute("INSERT INTO import_records (learner_id, card_id, origin, legacy_no, raw) VALUES (?,?,'BrainBox',?,?)",
                  (_cl, k, no, json.dumps({'舊系統雲端課程': text}, ensure_ascii=False)))
        return k
    _ck = [_ccard('1', '剩 12 堂'), _ccard('1', '剩 12 堂'), _ccard('2', '未開放（存有 5 堂）'), _ccard('3', '不限'), _ccard('4', '剩 0 堂'),
           _ccard('5', '剩 8 堂', quota=None), _ccard('6', '剩 8 堂', active=0), _ccard('7', '剩 8 堂', end='2020-01-01'), _ccard('8', '剩 999 堂'), _ccard('9', '剩 462 堂', name='日韓雙語密集班(12M)')]
    _n1, _n2 = icl.run(classes, c, out=lambda *_: None), icl.run(classes, c, out=lambda *_: None)
    _got = [c.execute('SELECT gift_cloud FROM cards WHERE id=?', (k,)).fetchone()[0] or 0 for k in _ck]
check(_got == [12] + [0] * 9 and _n1['補上'] == 1 and _n1['堂數合計'] == 12, '只補使用中、有剩餘堂數的方案，拆開的不重複給，未開放、不限、停用、過期的不補')
check(not _n2['補上'], '重複執行不會再加')
check(q1("SELECT COUNT(*) n FROM logs WHERE learner_id=? AND kind='堂數調整'", (_cl,))['n'] == 1, '補上的堂數記在學員異動紀錄')

print('最舊系統的學員搬移（tools/import_oldest.py）')
import import_oldest as iold  # noqa: E402


def _oc_(course, used, quota, week=None):
    return dict(course=course, used=used, quota=quota, week=week)


def _os_(no, phone, *plans, **kw):
    return dict(dict(no=no, name='最舊' + no, phone=phone, email='', phone2='', branch='台北校', specialist='Eva', class_note='班別', gifts='',
                     plans=[dict(name=n, start='2026-01-01', end='2099-12-31', courses=list(cs)) for n, cs in plans]), **kw)


_neihu = _os_('B21300001', '0900111009', ('日文密集班', [_oc_('日文N5', 3, None)]))
_old = [_os_('OLD001', '0900111001(I)', ('英文全修12M', [_oc_('TOEIC', 4, 24), _oc_('Reading', 0, 12)]), ('韓文初級班(1級)', [_oc_('韓文初級班(1級)', 18, 60)]), gifts='贈24堂'),
        _os_('OLD002', '0900111002', ('TF時數+全方位', [_oc_('TOEFL', 0, None), _oc_('托福上機模考', 30, 48, 3), _oc_('全方位', 0, 48)]), ('日文密集班', [_oc_('日文N5', 3, None)])),
        _os_('OLD003', '0900111003', ('航空培訓班', [_oc_('航空培訓班', 20, 28)])),
        _os_('OLD004', '0900111001'), _os_('OLD005', '0900111005')]
with classes.Tx() as c:
    iold.Importer(classes, c, ['OLD005']).run(_old)
    c.rollback()
check(not q1("SELECT 1 FROM learners WHERE origin='最舊系統'"), '試算不寫入')
with classes.Tx() as c:
    _i1 = iold.Importer(classes, c, ['OLD005']).run(_old)
with classes.Tx() as c:
    _i2 = iold.Importer(classes, c, ['OLD005']).run(_old)
check(_i1.n['學員'] == 3 and _i1.n['方案'] == 4 and not _i2.n['學員'] and _i2.n['之前已搬過'] == 3, '搬三位；重複執行不會再建一次')
check([x[0] for x in _i1.todo if '沒有搬' in x[1] or '先不搬' in x[1]] == ['OLD004', 'OLD005'], '電話和網站學員一樣的、指定先不搬的都不搬並列出來')
_o1 = q1("SELECT * FROM learners WHERE student_no='OLD001'")
_ok = q("SELECT * FROM cards WHERE learner_id=? ORDER BY id", (_o1['id'],))
_oq = {r['name']: r['quota'] for r in q('SELECT s.name, cs.quota FROM card_subjects cs JOIN subjects s ON s.id=cs.subject_id WHERE cs.card_id=?', (_ok[0]['id'],))}
check(_oq == {'TE': 20, 'Reading': 12} and _ok[0]['end_date'] == '2099-12-31' and _ok[0]['makeup_off'] == 1, '剩餘堂數＝權限－已上，到期日照舊，不另外給補課期間')
check(_o1['branch'] == '台北站前校' and _o1['phone'] == '0900111001' and '贈24堂' in _o1['note'] and classes.is_moved(_o1), '校區對到網站、贈課寫備註、AI學習系統預設不開')
_o2 = {r['name']: r['quota'] for r in q("SELECT s.name, cs.quota FROM card_subjects cs JOIN subjects s ON s.id=cs.subject_id JOIN cards k ON k.id=cs.card_id "
                                        "JOIN learners l ON l.id=k.learner_id WHERE l.student_no='OLD002'")}
check(_o2['TOEFL'] is None and _o2['TE'] == 48 and _o2['Reading'] == 0 and _o2['N5日文初級班初級一'] is None, '全方位的堂數各科共用，不限的照樣不限')
_o2id = q1("SELECT id FROM learners WHERE student_no='OLD002'")['id']
_sid = {r['name']: r['id'] for r in q('SELECT id, name FROM subjects')}
with classes.Tx() as c:
    check(classes.usable_card(c, _o2id, _sid['Reading'], date.today(), 48)[0] and not classes.usable_card(c, _o2id, _sid['Reading'], date.today(), 49)[0], '全方位 48 堂上 Reading 可以扣，超過就擋下')
check('網站沒有這個科目' in q1("SELECT note FROM learners WHERE student_no='OLD003'")['note'], '網站沒有的課程寫在備註，不建立方案')
_hc = _os_('OLD006', '0900111006', ('白金卡', [_oc_('EC', 19, None), _oc_('GEPT', 0, None), _oc_('Business English', 0, None)]), ('日文課程(36m)', [_oc_('日文進階班', 1, 26)]), branch='新竹校')
_hc['plans'][0]['end'] = '2999-12-31'
with classes.Tx() as c:
    iold.Importer(classes, c).run([_neihu, _hc])
_h1 = q1("SELECT * FROM learners WHERE student_no='OLD006'")
_hk = q('SELECT * FROM cards WHERE learner_id=? ORDER BY id', (_h1['id'],))
_hq = {r['name']: r['quota'] for r in q('SELECT s.name, cs.quota FROM card_subjects cs JOIN subjects s ON s.id=cs.subject_id JOIN cards k ON k.id=cs.card_id WHERE k.learner_id=?', (_h1['id'],))}
check(_h1['branch'] == '新竹站前校' and [k['end_date'] for k in _hk] == [None, '2099-12-31'] and 'GEPT' in _h1['note']
      and _hq == {'Conversation': None, 'Biz': None, 'N4日文進階班進階一': 25, 'N4日文進階班進階二': 0}, '新竹校：終身課程沒有結束日，課程名稱對到網站的科目')
check(boss.get(f"/admin/classes/learner/{_h1['id']}").status_code == 200, '沒有結束日的學員頁打得開')
_ty = _os_('G21300007', '0900111007', ('雲端課-韓文', [_oc_('韓文', 5, 75)]), ('日文密集班', [_oc_('N3日文中級班', 3, 50), _oc_('IELTS一對一20分鐘', 3, 6), _oc_('韓文', 0, 30)]), branch='南崁校', note='可上課分校')
with classes.Tx() as c:
    iold.Importer(classes, c).run([_ty])
_t1 = q1("SELECT * FROM learners WHERE student_no='G21300007'")
_tk = q('SELECT * FROM cards WHERE learner_id=? ORDER BY id', (_t1['id'],))
_tq = {r['name']: r['quota'] for r in q('SELECT s.name, cs.quota FROM card_subjects cs JOIN subjects s ON s.id=cs.subject_id WHERE cs.card_id=?', (_tk[1]['id'],))}
check(_t1['branch'] == '桃園南崁校' and _t1['note'] == '可上課分校' and _tk[0]['gift_cloud'] == 70 and not q('SELECT 1 FROM card_subjects WHERE card_id=?', (_tk[0]['id'],)), '南崁校；雲端課套裝搬成只能看雲端課程的堂數')
check(_tq['N3讀解聽解導入'] == 47 and _tq['雅思口說線上一對一'] == 3 and _tq['韓文初級班(1級)'] == 30 and _tq['韓文高級班(6級)'] == 0, '桃園的課程名稱對到網站的科目')
check(boss.get(f"/admin/classes/learner/{_t1['id']}").status_code == 200, '只有雲端堂數的方案，學員頁打得開')
_fam = [_os_('G21300008', '0900111007'), dict(_os_('G21300009', '0900111099'), name=_t1['name'])]
with classes.Tx() as c:
    _f1 = iold.Importer(classes, c).run(_fam)
    c.rollback()
with classes.Tx() as c:
    _f2 = iold.Importer(classes, c, (), ['G21300008']).run(_fam)
    c.rollback()
check(_f1.n['學員'] == 1 and '姓名不同' in _f1.todo[0][1] and '同名' in _f1.todo[1][1] and _f2.n['學員'] == 2, '家人共用電話的確認後可以照樣搬；同名但電話不同的列出來核對')
_nh = q1("SELECT * FROM learners WHERE student_no='B21300001'")
with app.app_context():
    classes.set_staff_open(True)
_af = json.load(open(admin_file, encoding='utf-8'))
_af['users']['amy']['student_campuses'] = ['新竹']
json.dump(_af, open(admin_file, 'w', encoding='utf-8'))
check(amy.get(f"/admin/classes/learner/{_nh['id']}").status_code == 200 and amy.get(f"/admin/classes/learner/{_nh['id']}/edit").status_code == 200
      and '最舊B21300001' in body(amy.get('/admin/classes/learners?q=B21300001')), '以前內湖校的學員（學號 B 開頭）每個校區的工作人員都看得到')
check(amy.get(f"/admin/classes/learner/{_o1['id']}").status_code == 404 and '最舊OLD001' not in body(amy.get('/admin/classes/learners?q=OLD001')), '其他學員照舊只有自己校區看得到')
_af['users']['amy'].pop('student_campuses')
json.dump(_af, open(admin_file, 'w', encoding='utf-8'))
check(boss.get(f"/admin/classes/learner/{_o1['id']}").status_code == 200 and boss.get(f'/admin/classes/learner/{_o2id}').status_code == 200, '搬來的學員頁打得開')

# 學員列表篩選來源系統
with classes.Tx() as c:
    for _n, _o in (('來源甲', ''), ('來源乙', 'BrainBox'), ('來源丙', '最舊系統'), ('來源丁', 'BrainBox＋最舊系統')):
        c.execute("INSERT INTO learners (name, branch, status, origin, created_at) VALUES (?, '中壢站前校', 'active', ?, '2026-12-28')", (_n, _o))
def _by_origin(**kw):
    return set(re.findall('來源[甲乙丙丁]', body(boss.get('/admin/classes/learners', query_string=dict(q='來源', **kw)))))
check(_by_origin() == {'來源甲', '來源乙', '來源丙', '來源丁'}, '沒選來源系統：全部都列')
check(_by_origin(origin='new') == {'來源甲'}, '篩選新系統：只列沒有來源的學員')
check(_by_origin(origin='BrainBox') == {'來源乙', '來源丁'} and _by_origin(origin='最舊系統') == {'來源丙', '來源丁'}, '篩選舊系統、最舊系統：合併成一人的兩邊都列')
check(_by_origin(origin='最舊系統', branch='台北站前校') == set() and _by_origin(origin='最舊系統', branch='中壢站前校') == {'來源丙', '來源丁'}, '來源系統可以和校區一起篩')
_h = body(boss.get('/admin/classes/learners', query_string=dict(q='分頁')))
check('origin=new' in body(boss.get('/admin/classes/learners', query_string=dict(q='分頁', origin='new'))) and '舊系統（BrainBox）' in _h, '換頁保留來源系統，選單列出實際有的來源')

print('舊系統停課延長的期限：學生端顯示原本日期、後台逐筆判斷（2026-12-28）')
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import import_old_extends as _iox  # noqa: E402
_oxd = lambda n: (T + timedelta(days=n)).isoformat()
with classes.Tx() as c:
    c.execute('UPDATE cards SET active=0 WHERE learner_id=?', (lid,))
    _oxp = c.execute("SELECT p.id FROM plans p WHERE p.active=1 AND (SELECT COUNT(DISTINCT s.grp) FROM plan_subjects ps JOIN subjects s ON s.id=ps.subject_id "
                     "WHERE ps.plan_id=p.id)=1 AND NOT EXISTS (SELECT 1 FROM plan_subjects ps WHERE ps.plan_id=p.id AND ps.quota IS NULL) AND p.name NOT LIKE '%密集%' LIMIT 1").fetchone()      # 單一語言，不會拆成兩張
    _ox = classes.give_plan(c, lid, _oxp['id'], T - timedelta(days=30), T + timedelta(days=60))
    c.execute("INSERT INTO import_records (learner_id, card_id, origin, legacy_no, raw, at) VALUES (?,?,'BrainBox','OX-1','{}',?)", (lid, _ox, classes.now_str()))
_oxrows = [dict(plan='OX-1', id='1', kind='auto', stop_date=_oxd(-9), reason='國慶日甲', days=2, before=_oxd(50), after=_oxd(52), by='張三', at=_oxd(-12)),
           dict(plan='OX-1', id='2', kind='auto', stop_date=_oxd(-5), reason='颱風乙', days=1, before=_oxd(52), after=_oxd(53), by='張三', at=_oxd(-6)),
           dict(plan='OX-1', id='3', kind='leave', stop_date='', reason='出國請假丙', days=7, before=_oxd(53), after=_oxd(60), by='張三', at=_oxd(-3)),
           dict(plan='OX-404', id='4', kind='auto', days=1)]
_mute = lambda *_a: None
with classes.Tx() as c:      # 前面的檢查把系統關閉了，這裡要看學生頁
    c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('open', '1')")
_iox.run(classes, _oxrows, out=_mute)
check(not q1('SELECT 1 FROM old_extends'), '試算不寫入')
_iox.run(classes, _oxrows, True, out=_mute)
_iox.run(classes, _oxrows, True, out=_mute)
_oxc = lambda: next(x for x in classes.cards_of(lid) if x['id'] == _ox)
_oxs = lambda: next(x for x in classes.student_cards(lid) if x['id'] == _ox)
_oxid = lambda no: str(q1('SELECT id FROM old_extends WHERE card_id=? AND old_id=?', (_ox, no))['id'])
check(q1('SELECT COUNT(*) n FROM old_extends')['n'] == 3 and _oxc()['end_date'] == _oxd(60), '匯入只新增紀錄、不改結束日，重跑不重複')
check(_oxs()['end_date'] == _oxd(57) and _oxs()['days_left'] == 57, '學生端扣掉停課自動延長的 3 天，請假的 7 天保留')
_h = prof()
check(_oxd(57).replace('-', '/') in _h and _oxd(60).replace('-', '/') not in _h and _oxd(60) not in _h, '學生頁面只看得到原本的期限')
_h = body(amy.get('/admin/classes/stop-records?tab=old'))
check(re.search(r'\d+ 筆，共 \+\d+ 天', _h) and '國慶日甲' not in _h and '颱風乙' not in _h and _oxd(57) in _h and _oxd(60) in _h, '舊系統延長清單只列幾筆、共幾天，和原本與延長後的日期')
check(f'class="to-l" href="/admin/classes/learner/{lid}"' in _h and 'learner_back.js' in _h, '清單的學員姓名可點進學員頁')
check(f'/admin/classes/learner/{lid}#oldext' in body(amy.get('/admin/classes/stop-records?tab=old&kind=leave')) and f'/admin/classes/learner/{lid}#oldext' not in body(amy.get('/admin/classes/stop-records?tab=old&st=waived')), '請假延長另外列，可篩狀態')
_h = body(amy.get(f'/admin/classes/learner/{lid}'))
check('舊系統延長紀錄' in _h and '國慶日甲' in _h and '颱風乙' in _h and 'data-list' in _h and f'學生端顯示 {_oxd(57)}' in _h, '學員頁逐筆列出並註明學生端顯示的日期')
def _oxpost(who_, act, *nos):
    who_.post(f'/admin/classes/learner/{lid}', data=dict(csrf='tok-ro' if who_ is ro else 'tok-amy', action=act, ox=[_oxid(n) for n in nos], reason=''))
_oxpost(ro, 'oldext_waive', '1')
_oxpost(amy, 'oldext_waive', '3')
check(_oxc()['end_date'] == _oxd(60), '唯讀人員不能處理；請假的紀錄不能在這裡扣回')
_oxpost(amy, 'oldext_extend', '1')
check(_oxs()['end_date'] == _oxd(59) and _oxc()['end_date'] == _oxd(60), '同意延期：學生端改顯示含那 2 天的日期')
_oxpost(amy, 'oldext_waive', '2')
_oxpost(amy, 'oldext_waive', '2')
check(_oxs()['end_date'] == _oxd(59) and _oxc()['end_date'] == _oxd(59), '不延期：方案結束日扣回，重複按不重複扣')
_oxpost(amy, 'oldext_reset', '1', '2')
check(_oxs()['end_date'] == _oxd(57) and _oxc()['end_date'] == _oxd(60), '改回待處理：扣回的天數加回來')
# 2026-12-30 使用者要求：超過 1 天的用＋－調整天數
def _oxstep(act, **okd):
    d = dict(csrf='tok-amy', action=act, ox=[_oxid(n[1:]) for n in okd], reason='')
    d.update({f'okd_{_oxid(n[1:])}': v for n, v in okd.items() if v is not None})
    amy.post(f'/admin/classes/learner/{lid}', data=d)
_oxrow = lambda no: q1('SELECT * FROM old_extends WHERE card_id=? AND old_id=?', (_ox, no))
_h = body(amy.get(f'/admin/classes/learner/{lid}'))
check(f'name="okd_{_oxid("1")}" value="7"' in _h and f'name="okd_{_oxid("2")}" value="7"' in _h, '每筆都有＋－，查不到課的先帶一週')
_oxstep('oldext_extend', n2='0')
check(_oxrow('2')['status'] == 'waived' and _oxc()['end_date'] == _oxd(59), '只有 1 天的調到 0 也是不延期')
_oxpost(amy, 'oldext_reset', '2')
_oxstep('oldext_extend', n1='1', n2=None)
check(_oxc()['end_date'] == _oxd(59) and _oxs()['end_date'] == _oxd(59) and (_oxrow('1')['days'], _oxrow('1')['ok_days'], _oxrow('1')['status']) == (2, 1, 'extended')
      and _oxrow('1')['done_by'] and _oxrow('1')['done_at'], '同意其中 1 天：另 1 天從結束日扣回，留下原天數、同意天數、處理人與時間')
_h = body(amy.get(f'/admin/classes/learner/{lid}'))
check('同意 1 天' in _h and '原 2 天、同意 1 天' in _h and '同意 1 天' in body(amy.get('/admin/classes/stop-records?tab=old&st=extended')), '學員頁、清單頁、異動紀錄都寫同意幾天')
_oxstep('oldext_extend', n1='1')
check(_oxc()['end_date'] == _oxd(59), '重複按不重複扣')
_oxstep('oldext_extend', n1='2')
check(_oxc()['end_date'] == _oxd(60) and _oxrow('1')['ok_days'] is None, '改回全部同意：加回來')
_oxstep('oldext_extend', n1='0')
check(_oxc()['end_date'] == _oxd(58) and _oxrow('1')['status'] == 'waived', '調到 0 天等於不延期')
_oxstep('oldext_extend', n1='99')
check(_oxc()['end_date'] == _oxd(118) and _oxrow('1')['ok_days'] == classes.OLD_EXT_MAX, '填太多：最多到上限天數')
_oxstep('oldext_extend', n1='7')
check(_oxc()['end_date'] == _oxd(65) and _oxs()['end_date'] == _oxd(65), '補一週：比舊系統的 2 天再往後 5 天，學生端也含這 7 天')
_oxstep('oldext_extend', n1='1')
_oxpost(amy, 'oldext_waive', '1')
check(_oxc()['end_date'] == _oxd(58), '同意一部分之後改不延期：只再扣剩下的天數')
_oxstep('oldext_extend', n1='1')
_oxpost(amy, 'oldext_reset', '1', '2')
check(_oxs()['end_date'] == _oxd(57) and _oxc()['end_date'] == _oxd(60) and _oxrow('1')['ok_days'] is None and _oxrow('1')['done_at'] is None, '改回待處理：完整還原')
# 2026-12-30 使用者要求「這種的要顯示哪堂課」：推算停課當天受影響的課
import old_ext_courses as _oxk  # noqa: E402
_sd = T - timedelta(days=9)
_oxg = q1('SELECT s.grp FROM card_subjects cs JOIN subjects s ON s.id=cs.subject_id WHERE cs.card_id=?', (_ox,))['grp']
_oxs1 = q1('SELECT id FROM subjects WHERE grp=? LIMIT 1', (_oxg,))['id']
_oxs2 = q1("SELECT id FROM subjects WHERE grp<>? AND grp IN ('英文','日文','韓文') LIMIT 1", (_oxg,))['id']
with classes.Tx() as c:
    _t = c.execute('SELECT id FROM teachers LIMIT 1').fetchone()['id']
    _mk = lambda name, sid, wd=_sd.weekday(): c.execute('INSERT INTO courses (name, subject_id, teacher_id, weekday, start, end, modes, start_date) VALUES (?,?,?,?,?,?,?,?)',
                                                       (name, sid, _t, wd, '19:00', '21:00', '["線上"]', _oxd(-200))).lastrowid
    _c1, _c2, _c3, _c4, _c5 = _mk('停課甲課', _oxs1), _mk('停課乙課', _oxs1), _mk('停課丙課', _oxs1), _mk('停課別語言課', _oxs2), _mk('停課隔天課', _oxs1, (_sd.weekday() + 1) % 7)
    for x in (_c1, _c2, _c3, _c4, _c5):
        classes.enroll(c, lid, x, '線上', by='測試')
    c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, deducted, at) VALUES (?,?,?,'線上',0,'')", (lid, _c1, (_sd - timedelta(days=7)).isoformat()))
    classes.add_old_logs(c, lid, 'BrainBox', 'audit', [dict(old_id='ox-e1', cat='course', kind='選課變更', text='x', at=_oxd(-3) + ' 10:00', detail={'停課丙課': '加入'})])
    classes.add_old_logs(c, lid, 'BrainBox', 'attendance', [dict(old_id='ox-a1', cat='charge', kind='報到', at='', text=f"{(_sd + timedelta(days=7)).isoformat()}「已結束的課」（線上）報到，扣 2 堂", detail={'時間': '09:00-12:00'})])
_oxa = lambda no='1': next(r for g in classes.old_ext_groups(lid, classes.cards_of(lid)) for r in g['judge'] if r['old_id'] == no)['aff']
check([(x['name'], x['seen']) for x in _oxa()['courses']] == [('已結束的課', True), ('停課乙課', False), ('停課甲課', True)],
      '列出停課當天的課：有出席、只有選課分開；當時還沒選的、別的語言、別天的課不列，已結束的課看舊報到紀錄')
_oxm = {x['name']: x['month_n'] for x in _oxa()['courses']}
_same = lambda n: int((_sd + timedelta(days=n)).isoformat()[:7] == _sd.isoformat()[:7])
check(_oxm == {'已結束的課': _same(7), '停課乙課': 0, '停課甲課': _same(-7)} and '未滿 3 次' in body(amy.get(f'/admin/classes/learner/{lid}'))
      and '月出席' not in body(amy.get('/admin/classes/stop-records?tab=old')), '舊系統延長紀錄標出這門課當月出席幾次')
# 當月出席未滿 3 次、查不到課的預設不勾；沒勾的維持待處理
def _oxck(no='1'):
    tag = re.search(rf'<input type="checkbox" name="ox" value="{_oxid(no)}"[^>]*>', body(amy.get(f'/admin/classes/learner/{lid}')))[0]
    return tag.rstrip('> ').endswith('checked')
_h = body(amy.get(f'/admin/classes/learner/{lid}'))
check(not _oxck() and not _oxck('2') and '建議不補' in _h and '查不到課，請自行判斷' in _h and '3 門課未滿 3 次，不列入' in _h, '未滿 3 次建議不延、查不到課請自行判斷，都不預先勾選')
check(f'name="okd_{_oxid("1")}" value="0"' in _h, '建議不延：天數預設 0')
_m1 = _sd.replace(day=1)
with classes.Tx() as c:
    for n in range(3):
        c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, deducted, at) VALUES (?,?,?,'缺課',0,'ox3')", (lid, _c2, (_m1 + timedelta(days=n)).isoformat()))
check(not _oxck(), '缺課不算出席，仍不勾選')
with classes.Tx() as c:
    c.execute("UPDATE attendance SET mode='線上' WHERE at='ox3'")
check(_oxck() and not _oxck('2'), '任一門當月滿 3 次的預先勾選')
with classes.Tx() as c:
    c.execute("UPDATE attendance SET part=1 WHERE at='ox3' AND day=?", (_m1.isoformat(),))
check(not _oxck(), '舊系統延長：只上 1 堂的也不算出席次數')
with classes.Tx() as c:
    c.execute("UPDATE attendance SET part=0 WHERE at='ox3'")
# 2026-12-30 使用者要求「之前的紀錄也要列出來」：學生端停課紀錄也列換系統以前的停課
_osr = classes.old_stop_rows(lid, classes.student_cards(lid))
_osz = {r['course']['name']: classes.stop_chip(dict(r)) for r in _osr}
check(_osz.get('停課乙課') == '確認中' and _osz.get('停課甲課') == ('確認中' if _sd.isoformat()[:7] == T.isoformat()[:7] else '不符合補課條件')
      and all(classes.stop_chip(dict(r, day='2026-01-05')) == '不符合補課條件' and '未滿 3 次' in classes.stop_why(dict(r, day='2026-01-05')) for r in _osr if not r['counted'] and not r['unknown']) and any(r['unknown'] and classes.stop_chip(r) == '確認中' for r in _osr), '學生端列出以前的停課：滿 3 次、查不到課的寫確認中，未滿的寫次數')
_osg = classes.stop_courses(_osr)
check(sum(len(g['rows']) for g in _osg) == len(_osr) and all(g['course'] or all(r['unknown'] for r in g['rows']) for g in _osg) and not any(g['course'] is None for g in _osg[:-1])
      and len({g['course']['id'] for g in _osg if g['course']}) == len([g for g in _osg if g['course']]), '停課補課：一門課一組、每筆都列出，查不到課的放最後')
check(not any(k in str(_osr) for k in ('延長後', _oxd(60))), '學生端的以前停課不含舊系統延長後的日期')
_h = body(amy.get(f'/admin/classes/learner/{lid}'))
check('建議延 7 天' in _h and f'name="okd_{_oxid("1")}" value="7"' in _h and 'name="okn_' not in _h and '另有 2 門課未滿 3 次，不列入' in _h and _oxc()['end_date'] == _oxd(60), '停課一週延 7 天，堂數制不另外加堂數，沒按之前不改期限')
_oxpost(amy, 'oldext_extend', '1')
check(_oxrow('1')['status'] == 'extended' and _oxrow('2')['status'] == 'pending' and _oxc()['end_date'] == _oxd(60), '沒勾選的維持待處理，不扣回天數')
_oxpost(amy, 'oldext_extend')
check(_oxrow('2')['status'] == 'pending' and _oxc()['end_date'] == _oxd(60), '全部沒勾選時按同意延期：不變動')
_oxpost(amy, 'oldext_reset', '1')
with classes.Tx() as c:
    c.execute("DELETE FROM attendance WHERE at='ox3'")
with classes.Tx() as c:
    c.execute('UPDATE courses SET subject_id=? WHERE id IN (?,?,?)', (_oxs2, _c1, _c2, _c3))
    c.execute("DELETE FROM old_logs WHERE old_id='ox-a1'")
check(not _oxa()['courses'] and {'停課甲課', '停課別語言課'} <= {x['name'] for x in _oxa()['other']}
      and '當天查到其他語言的課' in body(amy.get(f'/admin/classes/learner/{lid}')), '方案的語言當天沒有課：另外列出其他語言的課並註明')
with classes.Tx() as c:
    c.execute('UPDATE courses SET subject_id=? WHERE id IN (?,?,?)', (_oxs1, _c1, _c2, _c3))
check(_oxa()['hit'] == 1 and not _oxa('2')['courses'], '別天沒有課的查不到，不猜')
_h, _h2 = body(amy.get(f'/admin/classes/learner/{lid}')), body(amy.get('/admin/classes/stop-records?tab=old'))
for _x in ('停課甲課', '課程依選課與出席推算', '門課未滿 3 次，不列入', '查不到課，請自行判斷'):
    check(_x in _h and _x not in _h2, f'「{_x}」只在學員頁顯示，清單頁收起來')
check('停課甲課' not in prof() or '門課未滿 3 次，不列入' not in prof(), '學生端不顯示推算的內容')
check([str(d) for d in _oxk.stop_days(dict(stop_date='2026-10-24', reason='光復節連假'))] == ['2026-10-24', '2026-10-25', '2026-10-26']
      and len(_oxk.stop_days(dict(stop_date='', reason='115/09/25-115/09/28中秋節停課4天'))) == 4 and not _oxk.stop_days(dict(stop_date='', reason='國定假日')), '連假逐日查，沒有日期的不查')
check(_oxc()['end_date'] == _oxd(60), '只加顯示：查詢不改期限')
with classes.Tx() as c:
    c.execute('DELETE FROM enrollments WHERE course_id>=?', (_c1,))
    c.execute('DELETE FROM attendance WHERE course_id>=?', (_c1,))
    c.execute('DELETE FROM courses WHERE id>=?', (_c1,))
# 2026-12-30 使用者要求「補課是補堂數加天數」：算時間的方案，延長的那幾天只能上補的堂數
with classes.Tx() as c:
    _tl = c.execute("INSERT INTO learners (name, branch, status, created_at) VALUES ('舊延長時間制','台北站前校','active',?)", (classes.now_str(),)).lastrowid
    _tc = classes.give_plan(c, _tl, c.execute("SELECT id FROM plans WHERE name LIKE '%雙語密集%' OR name LIKE 'TE全方位%不限%' ORDER BY name LIKE 'TE%' DESC LIMIT 1").fetchone()['id'], T - timedelta(days=60), T + timedelta(days=40))
    _tc = c.execute('SELECT id FROM cards WHERE learner_id=?', (_tl,)).fetchone()['id']
    for i, (d, n) in enumerate(((-20, 3), (-13, 1))):
        c.execute("INSERT INTO old_extends (learner_id, card_id, old_id, kind, days, status, stop_date, reason, at) VALUES (?,?,?,'auto',?,'pending',?,'停課',?)", (_tl, _tc, f'tm{i}', n, _oxd(d), _oxd(d)))
_tr = lambda i: q1('SELECT * FROM old_extends WHERE old_id=?', (f'tm{i}',))
_tk = lambda: (lambda r: (r['end_date'], r['stop_from'], r['stop_n'] or 0))(q1('SELECT * FROM cards WHERE id=?', (_tc,)))
def _tpost(act, i, d='7', n='2'):
    amy.post(f'/admin/classes/learner/{_tl}', data={'csrf': 'tok-amy', 'action': act, 'ox': str(_tr(i)['id']), f"okd_{_tr(i)['id']}": d, f"okn_{_tr(i)['id']}": n, 'reason': ''})
check(f"name=\"okn_{_tr(0)['id']}\" value=\"1\"" in body(amy.get(f'/admin/classes/learner/{_tl}')), '算時間的方案：另有可上堂數的＋－，英文先帶 1 堂')
_t0 = _tk()
_tpost('oldext_extend', 0)
check(_tk() == (_oxd(44), _oxd(37), 2) and _tr(0)['ok_n'] == 2, '同意：舊系統 3 天改成 7 天，那 7 天可上 2 堂')
_tpost('oldext_extend', 0)
check(_tk() == (_oxd(44), _oxd(37), 2), '重複按不重複加')
_tpost('oldext_extend', 1)
check(_tk() == (_oxd(50), _oxd(36), 4), '第二筆累加：共 14 天、4 堂')
with classes.Tx() as c:
    check(classes.stop_left(c, _tc, T + timedelta(days=36)) is None and classes.stop_left(c, _tc, T + timedelta(days=37)) == 4, '原本的期間照舊不限堂數，之後最多 4 堂')
check('同意 7 天、2 堂' in body(amy.get(f'/admin/classes/learner/{_tl}')), '判斷結果寫出天數與堂數')
_tpost('oldext_extend', 0, '7', '3')
check(_tk() == (_oxd(50), _oxd(36), 5), '只改堂數：天數不變')
_tpost('oldext_waive', 1)
check(_tk() == (_oxd(43), _oxd(36), 3), '改不延期：堂數與天數一起收回')
_tpost('oldext_extend', 1, '0', '2')
check(_tr(1)['status'] == 'waived' and _tk() == (_oxd(43), _oxd(36), 3), '天數調到 0 就是不延期')
amy.post(f'/admin/classes/learner/{_tl}', data={'csrf': 'tok-amy', 'action': 'oldext_extend', 'ox': str(_tr(1)['id']), f"okd_{_tr(1)['id']}": '0', f"okn_{_tr(1)['id']}": '1', f"okw_{_tr(1)['id']}": '1'})
check(_tr(1)['status'] == 'extended' and _tk() == (_oxd(43), _oxd(36), 4) and '同意 1 堂' in body(amy.get(f'/admin/classes/learner/{_tl}')), '同一週天數已補過的，可以只補堂數')
_tpost('oldext_reset', 0)
_tpost('oldext_reset', 1)
check(_tk() == _t0, '改回待處理：完整還原')
with classes.Tx() as c:
    for t_, k_ in (('old_extends', 'learner_id'), ('card_subjects', 'card_id'), ('cards', 'learner_id'), ('learners', 'id')):
        c.execute(f'DELETE FROM {t_} WHERE {k_}=?', (_tc if k_ == 'card_id' else _tl,))
_wa = lambda *cs: dict(unit=1, courses=[dict(id=i, name='', day=d, month_n=n, deduct=k) for i, d, n, k in cs])
_wf = [_wa((1, '2026-10-24', 3, 1), (2, '2026-10-24', 4, 2), (3, '2026-10-24', 1, 2)), _wa((4, '2026-10-23', 3, 1)), _wa((5, '2026-10-09', 3, 1), (1, '2026-10-12', 3, 1)), _wa((1, '2026-09-26', 0, 1))]
_wk = [dict(aff=_wf[i], id=i, stop_date=d, at='', days=1, status='pending', weeks=w, ok_days=None, ok_n=None) for i, (d, w) in enumerate((('2026-10-24', {'2026-10-19'}), ('2026-10-23', {'2026-10-19'}), ('2026-10-09', {'2026-10-05', '2026-10-12'}), ('2026-09-26', set())))]
classes.old_ext_plan(_wk, True)
check([(x['suggest'], x['suggest_n'], x['same_week']) for x in _wk] == [(0, 3, True), (7, 1, False), (14, 2, False), (0, 0, False)] and [x['keep'] for x in _wk] == [True, False, False, False],
      '堂數是符合的每門課一次扣幾堂相加；同一週停好幾天，天數只補一次；跨兩週補兩週')
with classes.Tx() as c:
    c.execute('UPDATE cards SET end_date=? WHERE id=?', (_oxd(1), _ox))
check(_oxs()['state'] == 'makeup' and _oxs()['hide_makeup'] and _oxc()['state'] == 'on' and '仍可上課' in prof(), '原本的期限已過、延長後還沒過：學生端標仍可上課')
check(any(x['due'] and x['lid'] == lid for x in classes.old_ext_list()) and '舊系統延期待判斷' in body(amy.get('/admin/')), '快到期的列入首頁待辦')
# 清單依狀態分區，一張方案只在一區（2026-12-31 使用者要求）
_ozsec = lambda: [x['sec'] for x in classes.old_ext_list(status='') if x['lid'] == lid]
_ozsub = [dict(r) for r in q('SELECT rowid AS rid, quota, used FROM card_subjects WHERE card_id=?', (_ox,))]
_ozc = dict(q1('SELECT pool, gift, gift_cloud, gift_cloud_used FROM cards WHERE id=?', (_ox,)))
_ozrow = [dict(r) for r in q('SELECT * FROM old_extends WHERE card_id=? ORDER BY id', (_ox,))]
def _ozset(quota, used, cloud=0):
    with classes.Tx() as c:
        c.execute('UPDATE card_subjects SET quota=?, used=? WHERE card_id=?', (quota, used, _ox))
        c.execute('UPDATE cards SET pool=NULL, gift=0, gift_cloud=?, gift_cloud_used=0 WHERE id=?', (cloud, _ox))
        c.execute('DELETE FROM card_group_pools WHERE card_id=?', (_ox,))
_ozset(10, 10)
_h = body(amy.get('/admin/classes/stop-records?tab=old'))
check(_ozsec() == ['zero'] and 'id="sec-zero"' in _h and f'/admin/classes/learner/{lid}#oldext' in _h.split('id="sec-zero"')[1].split('</details>')[0]
      and _h.count(f'/admin/classes/learner/{lid}#oldext') == 1, '堂數用完的列在「剩餘 0 堂」，一張方案只在一區')
check([dict(r) for r in q('SELECT * FROM old_extends WHERE card_id=? ORDER BY id', (_ox,))] == _ozrow, '分區不改延長紀錄')
_ozset(10, 9)
check(_ozsec() == ['over'], '還有堂數、學生端期限已過')
_ozset(None, 30)
check(_ozsec() == ['over'], '不限堂數的不算 0 堂')
_ozset(10, 10, cloud=2)
check(_ozsec() == ['over'], '還有贈送雲端課的不算 0 堂')
for _oze, _ozw in ((_oxd(20), 'soon'), (_oxd(90), 'later'), (_oxd(-900), 'ended')):
    with classes.Tx() as c:
        c.execute('UPDATE cards SET end_date=? WHERE id=?', (_oze, _ox))
    check(_ozsec() == [_ozw], f'依期限分區：{_ozw}')
with classes.Tx() as c:
    c.execute('UPDATE cards SET end_date=? WHERE id=?', (_oxd(1), _ox))
for _ozs in ('extended', 'waived'):
    with classes.Tx() as c:
        c.execute("UPDATE old_extends SET status=? WHERE card_id=? AND kind='auto'", (_ozs, _ox))
    check(_ozsec() == [_ozs], f'已處理的分區：{_ozs}')
with classes.Tx() as c:
    for r in _ozrow:
        c.execute('UPDATE old_extends SET status=? WHERE id=?', (r['status'], r['id']))
with classes.Tx() as c:
    for r in _ozsub:
        c.execute('UPDATE card_subjects SET quota=?, used=? WHERE rowid=?', (r['quota'], r['used'], r['rid']))
    c.execute('UPDATE cards SET pool=?, gift=?, gift_cloud=?, gift_cloud_used=? WHERE id=?', (*_ozc.values(), _ox))
amy.post(f'/admin/classes/learner/{lid}', data=dict(csrf='tok-amy', action='card_dates', card=_ox, start=_oxd(-30), end=_oxd(80), reason='測試'))
check(_oxs()['end_date'] == _oxd(80), '工作人員直接改結束日：學生端就顯示那個日期')

print('本月停課看前兩個月出席率（2026-12-30 使用者要求）')
classes.STOP_RATE_FROM = T.isoformat()[:7]
_pe = T.replace(day=1) - timedelta(days=1)
_p2 = (_pe.replace(day=1) - timedelta(days=1)).replace(day=1)
_off = _oxk.off_days()
_pd = [d for d in (_p2 + timedelta(days=i) for i in range((_pe - _p2).days + 1)) if d.weekday() == T.weekday() and d.isoformat() not in _off]
_pt = f'{_p2.month}、{_pe.month}月'
with classes.Tx() as c:
    _rc = c.execute('INSERT INTO courses (name, subject_id, teacher_id, weekday, start, end, modes, start_date) SELECT ?, subject_id, teacher_id, ?, ?, ?, modes, ? FROM courses WHERE id=?',
                    ('出席率課', T.weekday(), '19:00', '21:00', _oxd(-200), c_read)).lastrowid
    _re = c.execute("INSERT INTO enrollments (learner_id, course_id, mode, created_at, created_by) VALUES (?,?,'線上',?,'櫃台')", (lid, _rc, _oxd(-150))).lastrowid
    c.execute("INSERT INTO suspensions (course_id, day, reason) VALUES (?,?,'老師請假')", (_rc, T.isoformat()))
_rr = lambda: next(((r['prev']['label'], r['prev']['n'], r['prev']['of']) if r['prev'] else None, r['counted']) for r in classes.owed_sessions(lid) if r['course']['id'] == _rc and r['day'] == T.isoformat())
_held = len([d for d in _pd if d not in classes.closures(_pd[0], _pd[-1])])
def _ratt(n, **kw):
    with classes.Tx() as c:
        c.execute('DELETE FROM attendance WHERE course_id=?', (_rc,))
        for d in _pd[:n]:
            c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, part, deducted, at) VALUES (?,?,?,?,?,0,'')", (lid, _rc, d.isoformat(), kw.get('mode', '線上'), kw.get('part', 0)))
    return _rr()
check(_ratt(0) == (_rr()[0], False), '前兩個月與當月都沒出席：不列入')
check(_ratt(_held // 2)[1] is False and _ratt(_held // 2 + 1)[1] is True, '剛好一半以下不列入，超過一半才列入（當月不用滿 3 次）')
check(f'{_pt}出席 {_held // 2 + 1}/{_held} 次' in body(amy.get(f'/admin/classes/learner/{lid}')), '學員頁寫出前兩個月出席幾次、開課幾次')
check(not _ratt(_held, mode='缺課')[1] and not _ratt(_held, part=1)[1], '缺課、只上 1 堂不算出席')
with classes.Tx() as c:
    for d in _pd[1:]:
        c.execute("INSERT INTO suspensions (course_id, day, reason) VALUES (?,?,'老師請假')", (_rc, d.isoformat()))
check(_ratt(1) == ((_pt, 1, 1), True), '前兩個月停課的日子不算在開課次數')
with classes.Tx() as c:
    c.execute('DELETE FROM suspensions WHERE course_id=? AND day<>?', (_rc, T.isoformat()))
    c.execute('UPDATE enrollments SET created_at=? WHERE id=?', (_pd[-1].isoformat() + ' 09:00', _re))
_ratt(0)
with classes.Tx() as c:
    c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, deducted, at) VALUES (?,?,?,'線上',0,'')", (lid, _rc, _pd[-1].isoformat()))
check(_rr() == ((_pt, 1, 1), True), '最近才選課的從選課日算起')
with classes.Tx() as c:
    c.execute('UPDATE enrollments SET created_by=? WHERE id=?', (classes.MOVED_BY, _re))
check(_rr()[0][2] == _held, '舊系統搬來的選課：搬移時間不當成選課日')
_h = zones()
check('停課前兩個月，這門課的出席超過一半' in _h and '前兩個月還沒有出席紀錄的' in _h, '學生端說明寫出新規則')
_ratt(1)
check(any(k in zones() for k in (f'{_pt}出席 1/{_held} 次，未超過一半',)), '學生端：前兩個月出席不到一半的寫出次數')
# 換系統前沒對到課程、只留在舊紀錄的報到也算；同一天不重複
with classes.Tx() as c:
    classes.add_old_logs(c, lid, 'BrainBox', 'attendance', [dict(old_id=f'rt{i}', cat='charge', kind='報到', at='', text=f"{d.isoformat()}「出席率課」（線上）報到，扣 2 堂", detail={'時間': '19:00-21:00'}) for i, d in enumerate(_pd[:3])])
check(_rr()[0][1] == min(3, _held), '舊系統紀錄裡的報到一起算，同一天只算一次')
with classes.Tx() as c:
    c.execute("DELETE FROM old_logs WHERE old_id LIKE 'rt%'")
    c.execute('UPDATE courses SET start_date=? WHERE id=?', (T.isoformat(), _rc))
_ratt(_held)
check(_rr() == ((_pt, _held, _held), True), '開課日是換期日、之前就有出席的，以最早的出席為準')
with classes.Tx() as c:
    c.execute('UPDATE courses SET start_date=? WHERE id=?', (_oxd(-200), _rc))
_ratt(0)
_tm = [d for d in (T.replace(day=1) + timedelta(days=i) for i in range((T - T.replace(day=1)).days)) if d.weekday() == T.weekday() and d not in classes.closures(d, d)]
if _tm:      # 月初執行時當月還沒有上過課，略過
    with classes.Tx() as c:
        c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, deducted, at) VALUES (?,?,?,'線上',0,'')", (lid, _rc, _tm[0].isoformat()))
    check(_rr() == ((f'{T.month}、{(T.replace(day=1) + timedelta(days=32)).month}月', 1, len(_tm)), 1 > len(_tm) / 2), '前兩個月沒有紀錄：改看當月與下個月')
_ratt(_held)
classes.STOP_RATE_FROM = '9999-12'
check(_rr() == (None, False), '起算月份以前的停課照舊只看當月滿 3 次')
with classes.Tx() as c:
    for t_, k_ in (('suspensions', 'course_id'), ('attendance', 'course_id'), ('enrollments', 'course_id'), ('courses', 'id')):
        c.execute(f'DELETE FROM {t_} WHERE {k_}=?', (_rc,))

print('刪除與復原學員方案')
with classes.Tx() as c:
    _dc = classes.give_plan(c, lid, _oxp['id'], T - timedelta(days=30), T + timedelta(days=60), gift_cloud=26)
_url = f'/admin/classes/learner/{lid}'
def _del(who_, act='card_delete', **kw):
    return who_.post(_url, data=dict(dict(csrf='tok-ro' if who_ is ro else 'tok-amy', action=act, card=_dc), **kw))
_row = lambda: q1('SELECT * FROM cards WHERE id=?', (_dc,))
_h = body(amy.get(_url))
check(f'id="del-{_dc}"' in _h and '贈送雲端課剩 26 堂' in _h and '刪除方案' in _h, '學員頁有刪除按鈕，確認畫面寫出剩餘的贈送雲端課')
check(f'id="del-{_dc}"' not in body(ro.get(_url)), '唯讀人員看不到刪除')
_del(ro)
check(_row()['deleted_at'] is None, '唯讀人員不能刪除')
with classes.Tx() as c:
    c.execute("INSERT INTO attendance (learner_id, course_id, day, mode, card_id, deducted, at) VALUES (?,1,'2020-01-06','線上',?,1,'2020-01-06 10:00')", (lid, _dc))
check('上課紀錄 1 筆' in body(amy.get(_url)), '扣過堂的方案，確認畫面會提醒')
_del(amy, reason='重複加入')
check(_row()['deleted_at'] and _row()['deleted_by'] and not _row()['active'], '刪除：記下時間與人員')
check(all(_dc != x['id'] for x in classes.cards_of(lid, include_inactive=True) + classes.student_cards(lid)) and [x['id'] for x in classes.cards_of(lid, deleted=True)] == [_dc], '後台方案清單與學生端都不再列出，只在已刪除的方案')
check(q1("SELECT 1 FROM logs WHERE learner_id=? AND kind='方案' AND text LIKE '刪除方案%26 堂%重複加入%'", (lid,)) and q1('SELECT 1 FROM attendance WHERE card_id=? AND cancelled_at IS NULL', (_dc,)), '寫進異動紀錄，上課紀錄保留')
_h = body(amy.get(_url))
check('已刪除的方案（1）' in _h and 'value="card_restore"' in _h, '學員頁列出已刪除的方案與復原')
check(amy.get(f'{_url}/card/{_dc}').status_code == 404, '已刪除的方案不能編輯')
_n = q1('SELECT COUNT(*) n FROM logs')['n']
_del(amy); _del(amy, 'card_off')
check(q1('SELECT COUNT(*) n FROM logs')['n'] == _n and not _row()['active'], '重複刪除、舊頁面的停用／恢復都不會動到已刪除的方案')
check(amy.post(f'/admin/classes/learner/{lid + 1}', data=dict(csrf='tok-amy', action='card_restore', card=_dc)).status_code == 404 and _row()['deleted_at'], '不能從別的學員頁復原')
_del(amy, 'card_restore')
check(_row()['deleted_at'] is None and _row()['active'] == 1 and _row()['gift_cloud'] == 26 and any(x['id'] == _dc for x in classes.student_cards(lid)), '復原後堂數與狀態照舊')
with classes.Tx() as c:
    c.execute('UPDATE cards SET active=0 WHERE id=?', (_dc,))
_del(amy); _del(amy, 'card_restore')
check(_row()['active'] == 0 and _row()['deleted_at'] is None, '刪除前是停用的，復原後仍是停用')

print('多益方案自動開通 AI學習系統（2026-12-30）')
_FEATS = ['learn', 'mock']
_pl = {n: q1('SELECT id FROM plans WHERE name=?', (n,))['id'] for n in ('TE全方位96堂', 'IELTS 3M保證班', 'KOR1+2級', 'TE全方位192+KOR1-2')}


def _buy(n, plan, start=T, phone='0955000111', mail=True, client=boss):
    """櫃台新增學員並選班別，回學員編號。"""
    client.post('/admin/classes/learner/new', data=dict(csrf='tok-boss', name=f'自動開通{n}', student_no=f'AO{n}', email=f'auto{n}@example.com' if mail else '',
                                                        phone=phone, branch='新竹站前校', status='active', plan_id=str(_pl[plan]), start=start.isoformat()))
    return q1('SELECT id FROM learners WHERE name=?', (f'自動開通{n}',))['id']


def _state(x):
    """(帳號狀態, 開通內容, 檢查狀態, 備註)"""
    sid = q1('SELECT student_id FROM learners WHERE id=?', (x,))['student_id']
    if not sid:
        return None
    with app.app_context():
        s = site.db.session.get(site.Student, sid)
        return s.status, json.loads(s.access or '{}'), s.check_state, s.staff_note or ''


def _set(x, **kw):
    with app.app_context():
        s = site.db.session.get(site.Student, q1('SELECT student_id FROM learners WHERE id=?', (x,))['student_id'])
        for k, v in kw.items():
            setattr(s, k, v)
        site.db.session.commit()


def _end(x):
    return q1('SELECT * FROM cards WHERE learner_id=? ORDER BY id DESC', (x,))


def _extend(x, days):
    """在「編輯方案」改結束日。"""
    k = _end(x)
    e = (date.fromisoformat(k['end_date']) + timedelta(days=days)).isoformat()
    r = boss.post(f"/admin/classes/learner/{x}/card/{k['id']}", data=dict(csrf='tok-boss', plan_name=k['plan_name'], start=k['start_date'], end=e, active='1', reason='測試延長'))
    check(r.status_code == 302 and _end(x)['end_date'] == e, f'方案結束日改了 {days} 天')
    return e


_a1 = _buy(1, 'TE全方位96堂')
_s, _x, _k, _note = _state(_a1)
_t = _x['toeic']
check(_s == 'active' and set(_x) == {'toeic'} and _t['features'] == _FEATS, '買多益方案：自動開通單字庫與模擬考，沒有背單字神器')
check(len(_t['mock_open']) == 70 and all(f'P{p}-{r}' in _t['mock_open'] for p in range(1, 8) for r in range(1, 11)), '模考每個 Part 開第 1～10 回')
check(_t['course_start'] == T.isoformat() and _t['course_end'] == _end(_a1)['end_date'] and _k == 'todo', '使用期間照方案，列入管理者待檢查')
_h = body(boss.get(f'/admin/classes/learner/{_a1}'))
check('>已自動開通</span></a>' in _h and '已自動開通：多益（單字庫、模考 10 回）' in _h and '待校區設定開通' not in _h, '學員頁標「已自動開通」，異動紀錄寫開了什麼')
_sid = q1('SELECT student_id FROM learners WHERE id=?', (_a1,))['student_id']
_h = body(boss.get(f'/admin/students/{_sid}'))
check('name="toeic__opt__vocab_quiz" value="1" >' in _h and 'name="toeic__opt__learn" value="1" checked' in _h, '工作人員在編輯介面看得到開了哪些，可以再調整')
_e = _extend(_a1, 30)
check(_state(_a1)[1]['toeic']['course_end'] == _e and '多益使用期限隨方案調整' in body(boss.get(f'/admin/classes/learner/{_a1}')), '方案延長時使用期限一起延長，並記異動紀錄')
with classes.Tx() as c:
    classes.shift_card_end(c, _end(_a1)['id'], 7)
with app.app_context():
    classes.ai_auto_sweep()
check(_state(_a1)[1]['toeic']['course_end'] == _end(_a1)['end_date'] > _e, '請假、停課延長（不經過編輯方案）也跟著延長')
_set(_a1, access=json.dumps(dict(toeic=dict(_t, features=['learn', 'vocab_quiz'], mock_open=['P1-1'], course_end='2020-01-01'))))
_extend(_a1, 5)
_x = _state(_a1)[1]['toeic']
check(_x['course_end'] == '2020-01-01' and _x['features'] == ['learn', 'vocab_quiz'] and _x['mock_open'] == ['P1-1'], '工作人員調整過的功能、回數、期限不會被蓋回去')
_a2 = _buy(2, 'IELTS 3M保證班')
check(_state(_a2)[0] == 'pending' and 'toeic' not in _state(_a2)[1] and '待校區設定開通' in body(boss.get(f'/admin/classes/learner/{_a2}')), '雅思保證班不是多益方案：照舊等校區設定')
check(_state(_buy(3, 'KOR1+2級'))[0] == 'pending', '韓文方案照舊等校區設定')
_a4 = _buy(4, 'TE全方位192+KOR1-2', start=T + timedelta(days=20))
_s, _x, _k, _note = _state(_a4)
check(_s == 'active' and set(_x) == {'toeic'} and _k == 'fix' and '韓檢請校區設定' in _note, '雙修：多益先開，韓檢列入待校區修正，不會漏掉')
check(_x['toeic']['open_from'] == (T + timedelta(days=20)).isoformat() and '起可使用' in body(boss.get(f'/admin/classes/learner/{_a4}')), '還沒開課的：開課日起可使用')
_a5 = _buy(5, 'TE全方位96堂', mail=False)
check(_state(_a5) is None and _end(_a5)['ai_auto'] is None, '沒有電子郵件：先不建立帳號')
boss.post(f'/admin/classes/learner/{_a5}/edit', data=dict(csrf='tok-boss', name='自動開通5', student_no='AO5', email='auto5@example.com', phone='0955000111', branch='新竹站前校', status='active'))
check(_state(_a5) and _state(_a5)[0] == 'active' and 'toeic' in _state(_a5)[1], '補上電子郵件後自動開通')
with app.app_context():      # 學生自己先註冊、還在等開通
    for _n_, _ph in ((6, '0955000111'), (7, '0999888777')):
        site.db.session.add(site.Student(token=f'tok-ao{_n_}', name=f'自動開通{_n_}', email=f'auto{_n_}@example.com', phone=_ph, campus='新竹', status='pending',
                                         courses='["toeic"]', password_hash='x'))
    site.db.session.commit()
_a6 = _buy(6, 'TE全方位96堂')
check(_state(_a6)[0] == 'active' and _state(_a6)[2] == 'todo', '已自行註冊、等待開通的學生：加入多益方案就開通')
_a7 = _buy(7, 'TE全方位96堂')
check(_state(_a7)[0] == 'pending' and '多益未自動開通：帳號的電話與學員資料不一致' in body(boss.get(f'/admin/classes/learner/{_a7}')), '電話不一致：不自動開，寫明原因由工作人員確認')
_a8 = _buy(8, 'KOR1+2級')
_big = dict(on=True, features=['learn', 'vocab_quiz', 'mock'], levels=[], open_from='2026-01-01', course_start='', course_end='', mock_open=['P1-1', 'P9-9'])
_set(_a8, status='active', check_state='ok', access=json.dumps(dict(toeic=_big)))
boss.post(f'/admin/classes/learner/{_a8}', data=dict(csrf='tok-boss', action='add_plan', plan_id=str(_pl['TE全方位96堂']), start=T.isoformat()))
_x = _state(_a8)[1]['toeic']
check('P9-9' in _x['mock_open'] and len(_x['mock_open']) == 71 and 'vocab_quiz' in _x['features'] and _x['course_end'] == '', '已開得比較多的不縮減：功能、回數、不限期都保留')
_n0 = q1('SELECT COUNT(*) n FROM logs')['n']
with app.app_context():
    check(classes.ai_auto_sweep() == [] and q1('SELECT COUNT(*) n FROM logs')['n'] == _n0, '處理過的不會重複開通')
with classes.Tx() as c:      # 上線前的方案、舊系統搬來的方案
    _l9 = c.execute("INSERT INTO learners (name, email, phone, branch, status, created_at, created_by) VALUES ('自動開通9','auto9@example.com','0955000111','新竹站前校','active',?,?)", (classes.now_str(), classes.MOVED_BY)).lastrowid
    classes.give_plan(c, _l9, _pl['TE全方位96堂'], T, by=classes.MOVED_BY)
with app.app_context():
    classes.ai_auto_sweep()
check(_state(_l9) is None and _end(_l9)['ai_auto'] == 0, '舊系統搬來的方案不自動開')
with classes.Tx() as c:      # 使用者同意後批次開通（tools/open_toeic.py）；舊系統停課自動延長、還沒判斷的天數不算進使用期限
    c.execute("INSERT INTO old_extends (learner_id, card_id, old_id, kind, days, status) VALUES (?,?,'t1','auto',10,'pending')", (_l9, _end(_l9)['id']))
    c.execute('UPDATE cards SET ai_auto=2 WHERE learner_id=?', (_l9,))
with app.app_context():
    classes.ai_auto_sweep()
_shown = classes.student_cards(_l9)[0]['end_date']
check(_state(_l9)[2] == 'ok', '批次開通的不塞進管理者待檢查')
check(_state(_l9)[0] == 'active' and _state(_l9)[1]['toeic']['course_end'] == _shown < _end(_l9)['end_date'], '批次開通舊生：使用期限和學生看到的方案期限一致')
with classes.Tx() as c:
    c.execute("UPDATE old_extends SET status='extended' WHERE learner_id=?", (_l9,))
with app.app_context():
    classes.ai_auto_sweep()
check(_state(_l9)[1]['toeic']['course_end'] == _end(_l9)['end_date'], '同意舊系統延長後，使用期限一起延長')

shutil.rmtree(tmp, ignore_errors=True)
print()
print('全部通過' if not failures else f'{len(failures)} 項失敗：' + '；'.join(failures))
sys.exit(1 if failures else 0)
