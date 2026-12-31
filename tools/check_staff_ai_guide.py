"""檢查給各校區專員看的「AI學習系統功能介紹」（/admin/ai-guide）與「選課・上課功能介紹」（/admin/class-guide）、「桃園校專員使用說明」（/admin/taoyuan-guide）。

用法：python tools/check_staff_ai_guide.py

- 頁面寫的模考回數、單字數和題庫、單字檔一致（題庫增加後會提醒改頁面）
- 工作人員、唯讀人員看得到；沒登入與教師看不到；側邊選單 2026-12-28 起不放入口
資料庫用複本、帳號檔用暫存的，不會動到真的資料。
"""
import csv
import json
import os
import re
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
tmp = tempfile.mkdtemp(prefix='ai_guide_check_')
if os.path.exists('instance/quiz.db'):
    shutil.copy('instance/quiz.db', os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import classes  # noqa: E402
_register = classes.register


def _reg(a, d, deps):       # 排課選課的資料庫也用暫存的
    classes.db_path = lambda: os.path.join(tmp, 'classes.db')
    _register(a, d, deps)


classes.register = _reg

import app as site  # noqa: E402
import accounts  # noqa: E402
import admin  # noqa: E402
import ai_tutor  # noqa: E402
import jlpt_mock  # noqa: E402
import toefl_mock  # noqa: E402
import toeic_mock  # noqa: E402
import topik_mock  # noqa: E402

failures = []


def check(cond, what):
    print(('  ✓ ' if cond else '  ✗ ') + what)
    if not cond:
        failures.append(what)


app = site.app
app.config['TESTING'] = True
admin_file = os.path.join(tmp, 'admin.json')
admin._admin_file = lambda: admin_file
with open(admin_file, 'w', encoding='utf-8') as f:
    json.dump({'users': {n: dict(name=n, role=n, password_hash='x', active=True, version='v-' + n, must_change=False,
                                 created_at='', last_login='') for n in ('admin', 'staff', 'viewer', 'teacher')}}, f)


def client_as(name):
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin'], s['admin_user'], s['admin_at'], s['admin_csrf'] = 'v-' + name, name, time.time(), 'tok'
    return c


print('權限與入口')
check(app.test_client().get('/admin/ai-guide').status_code == 302, '沒登入會導到登入頁')
check(client_as('teacher').get('/admin/ai-guide').status_code == 302, '教師導回首頁')
for name in ('admin', 'staff', 'viewer'):
    r = client_as(name).get('/admin/ai-guide')
    html = r.get_data(as_text=True)
    check(r.status_code == 200 and '系統功能介紹</a>' not in html, f'{name} 直接開網址看得到，側邊選單沒有入口')
check('系統功能介紹</a>' not in client_as('teacher').get('/admin/').get_data(as_text=True), '教師的選單沒有入口')

print('內容和系統一致')
rows = {}
for tr in re.findall(r'<tr>(.*?)</tr>', html, re.S):
    cells = [re.sub(r'<[^>]+>', '', x).strip() for x in re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)]
    if cells:
        rows[cells[0]] = ' '.join(cells[1:])


def tests(folder):
    with open(f'{folder}/tests.json', encoding='utf-8') as f:
        return len(json.load(f))


def same(name, found, unit='各 {} 回'):
    n = set(found)
    check(len(n) == 1 and unit.format(*n) in rows.get(name, ''), f'{name}模考回數：題庫是 {sorted(n)}')


same('雅思', [tests(d) for d in ('listening', 'reading', 'writing', 'speaking')])
same('多益', [len(toeic_mock.rounds(p)) for p in range(1, 8)])
ws = [len([f for f in os.listdir('toefl_mock') if re.fullmatch(rf'{s}-\d+\.json', f)]) for s in 'WS']
same('托福', [len(toefl_mock.rounds(s)) for s in 'RL'] + ws)
same('日檢', [len(jlpt_mock.rounds(n)) for n in range(1, 6)])
same('韓檢', [len(topik_mock.rounds(n)) for n in (1, 2)])

for name, path in (('多益', 'toeic/toeic_vocab.csv'), ('托福', 'toefl/toefl_vocab.csv'), ('日檢', 'jlpt/jlpt_vocab.csv'),
                   ('韓檢', 'topik/topik_vocab.csv'), ('英文零基礎', 'basic/basic_vocab.csv'), ('一般英文', 'general/general_vocab.csv')):
    with open(path, encoding='utf-8-sig') as f:
        n = sum(1 for _ in csv.DictReader(f))
    m = re.search(r'約 ([\d,]+)', rows.get(name, ''))
    said = int(m.group(1).replace(',', '')) if m else 0
    check(abs(said - n) <= n * 0.03, f'{name}單字數：寫約 {said:,}，單字檔 {n:,}')
check(f'每日 {ai_tutor.DAILY_LIMIT} 次' in html and f'每月 {ai_tutor.MONTHLY_LIMIT} 次' in html, 'AI 使用次數')
check(f'到期前 {accounts.EXPIRY_SOON_DAYS} 天' in html, '使用期限提醒天數')

print('圖文說明')
check(app.test_client().get('/admin/class-guide').status_code == 302, '選課・上課介紹：沒登入會導到登入頁')
check(client_as('teacher').get('/admin/class-guide').status_code == 302, '選課・上課介紹：教師導回首頁')
for name in ('admin', 'staff', 'viewer'):
    r = client_as(name).get('/admin/class-guide')
    cg = r.get_data(as_text=True)
    check(r.status_code == 200 and '選課・上課介紹</a>' not in cg, f'選課・上課介紹：{name} 直接開網址看得到，側邊選單沒有入口')
check(f'前 {classes.FREE_PREVIEW_SEC // 60} 分鐘免費' in cg and f'{classes.CLOUD_HOURS} 小時內' in cg and f'{classes.MAKEUP_BACK} 天內' in cg,
      '選課・上課介紹：試看、觀看時限、補課天數和設定一致')
check(classes.CLOUD_COST_BY_GROUP == {'日文': 2, '韓文': 2} and classes.MAKEUP_RATIO == 0.5
      and (classes.MAKEUP_JPKR_FEW, classes.MAKEUP_JPKR_MANY, classes.MAKEUP_JPKR_LEVELS) == (3, 6, 3) and '兩個級數以下 3 個月、三個級數以上 6 個月' in cg and '英文堂數制和上課期間一樣長' in cg
      and f'{classes.MAKEUP_EN_BIG} 堂以上統一一年' in cg and classes.MAKEUP_EN_BIG_MONTHS == 12, '選課・上課介紹：雲端扣堂、補課期間的文字和設定一致')
check('尚未全面開放' in cg, '學生端尚未開放時有註明')
classes.set_open(True)
check('尚未全面開放' not in client_as('staff').get('/admin/class-guide').get_data(as_text=True), '開放後不再顯示尚未開放')

print('桃園校專員使用說明')
check(app.test_client().get('/admin/taoyuan-guide').status_code == 302, '沒登入會導到登入頁')
check(client_as('teacher').get('/admin/taoyuan-guide').status_code == 302, '教師導回首頁')
for name in ('admin', 'staff', 'viewer'):
    r = client_as(name).get('/admin/taoyuan-guide')
    tg = r.get_data(as_text=True)
    check(r.status_code == 200 and '/admin/taoyuan-guide"' not in tg, f'{name} 直接開網址看得到，側邊選單沒有入口')
check(f'一次最少 {classes.TIMED_LEAVE_MIN} 天，合計最多 {classes.TIMED_LEAVE_MAX} 天' in tg, '請假天數和設定一致')
side = client_as('staff').get('/admin/classes/visitors').get_data(as_text=True)
check('/admin/classes/promos"' in side and '訪客建檔・P+ 紀錄</a>' in side and '訪客建檔・P+ 紀錄' in tg and '優惠活動' in tg, '說明寫的選單名稱和側邊選單一致')
# 照說明「讓學生可以登入」走一遍：搬來的學員 → 專員儲存 → 學生收信設定密碼 → 列在舊生待檢查
import lead_mail  # noqa: E402
sent = []
lead_mail.load_config = lambda: {'user': 'x'}
accounts._send_reset_mail = lambda cfg, to, name, link: sent.append((to, link))
MAIL = 'guide-check@example.com'
with classes.Tx() as c:
    plan = next(p['id'] for p in c.execute('SELECT id, name FROM plans WHERE active=1') if p['name'].startswith('TE全方位'))
    lid = c.execute("INSERT INTO learners (student_no, name, email, phone, branch, status, origin, created_at, created_by) VALUES "
                    "('CKG001','示範搬移','','0900111222','桃園站前校','active','最舊系統','2026-12-31 10:00',?)", (classes.MOVED_BY,)).lastrowid
    classes.give_plan(c, lid, plan, classes.today(), by='檢查')
    c.execute('UPDATE cards SET created_by=? WHERE learner_id=?', (classes.MOVED_BY, lid))


def forgot():
    c = app.test_client()
    c.get('/forgot')
    with c.session_transaction() as s:
        tok = next((v for k, v in s.items() if 'csrf' in k), '')
    c.post('/forgot', data={'email': MAIL, 'csrf': tok})
    time.sleep(0.3)      # 信在背景寄
    return c, tok


forgot()
check(not sent, '專員儲存電子郵件以前，學生按忘記密碼收不到信')
r = client_as('staff').post(f'/admin/classes/learner/{lid}/edit', data={'csrf': 'tok', 'name': '示範搬移', 'student_no': 'CKG001', 'email': MAIL,
                                                                   'phone': '0900111222', 'branch': '桃園站前校', 'status': 'active'})
check(r.status_code == 302 and classes.learner(lid)['email'] == MAIL, '專員儲存電子郵件')
c, tok = forgot()
check(len(sent) == 1 and sent[0][0] == MAIL, '儲存後學生按忘記密碼會收到信')
if sent:
    path = '/reset/' + sent[0][1].split('/reset/')[1]
    c.get(path)
    c.post(path, data={'csrf': tok, 'password': 'abc12345', 'password2': 'abc12345'})
    with app.app_context():
        st = site.Student.query.filter_by(email=MAIL).first()
        check(st.status == 'active' and st.check_state == 'moved', '學生設定密碼後直接可用')
    check('示範搬移' in client_as('staff').get('/admin/classes/approvals?tab=moved').get_data(as_text=True), '列在「舊生待檢查」')

html += cg + tg
pics = re.findall(r'<img src="/static/(images/staff_guide/[^"?]+)[^"]*" width="(\d+)" height="(\d+)"', html)
check(len(pics) >= 44, f'每個功能都有圖（{len(pics)} 張）')
for path, w, h in pics:
    f = os.path.join('static', path)
    ok = os.path.exists(f)
    if ok:
        from PIL import Image
        iw, ih = Image.open(f).size
        ok = abs(iw / ih - int(w) / int(h)) < 0.02      # 尺寸寫錯圖會變形
    check(ok, f'{path} 圖檔存在、比例和頁面寫的一致')

print('\n全部通過' if not failures else f'\n有 {len(failures)} 項失敗：' + '、'.join(failures))
sys.exit(bool(failures))
