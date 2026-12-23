"""檢查給各校區專員看的「AI學習系統功能介紹」（/admin/ai-guide）、「選課・上課功能介紹」（/admin/class-guide）與「影片上架流程」（/admin/cloud-guide）。

用法：python tools/check_staff_ai_guide.py

- 頁面寫的模考回數、單字數和題庫、單字檔一致（題庫增加後會提醒改頁面）
- 工作人員、唯讀人員看得到；沒登入與教師看不到；側邊選單有入口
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
    check(r.status_code == 200 and '系統功能介紹</a>' in html, f'{name} 看得到，側邊選單有入口')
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
    check(r.status_code == 200 and '選課・上課介紹</a>' in cg, f'選課・上課介紹：{name} 看得到，側邊選單有入口')
check(f'前 {classes.FREE_PREVIEW_SEC // 60} 分鐘免費' in cg and f'{classes.CLOUD_HOURS} 小時內' in cg and f'{classes.MAKEUP_BACK} 天內' in cg,
      '選課・上課介紹：試看、觀看時限、補課天數和設定一致')
check(classes.CLOUD_COST_BY_GROUP == {'日文': 2, '韓文': 2} and classes.MAKEUP_RATIO == 0.5, '選課・上課介紹：雲端扣堂、補課期間的文字和設定一致')
check('尚未全面開放' in cg, '學生端尚未開放時有註明')
classes.set_open(True)
check('尚未全面開放' not in client_as('staff').get('/admin/class-guide').get_data(as_text=True), '開放後不再顯示尚未開放')
html += cg
check(app.test_client().get('/admin/cloud-guide').status_code == 302, '影片上架流程：沒登入會導到登入頁')
check(client_as('teacher').get('/admin/cloud-guide').status_code == 302, '影片上架流程：教師導回首頁')
for name in ('admin', 'staff', 'viewer'):
    r = client_as(name).get('/admin/cloud-guide')
    vg = r.get_data(as_text=True)
    check(r.status_code == 200 and '影片上架流程</a>' in vg, f'影片上架流程：{name} 看得到，側邊選單有入口')
cut = open('templates/classes/cloud_cut.html', encoding='utf-8').read() + open('static/cloud_cut.js', encoding='utf-8').read()
check(all(w in vg and w in cut for w in ('在這裡切開', '刪除這段', '每一段各存成一個單元', '存成一個單元', '儲存剪輯')), '影片上架流程：按鈕名稱和剪輯頁一致')
html += vg
pics = re.findall(r'<img src="/static/(images/staff_guide/[^"?]+)[^"]*" width="(\d+)" height="(\d+)"', html)
check(len(pics) >= 36, f'每個功能都有圖（{len(pics)} 張）')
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
