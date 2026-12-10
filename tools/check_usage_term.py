"""檢查學生看得到自己的 AI學習系統使用期限（accounts.usage_terms、選擇考試頁、各考試選單）。

用法：python tools/check_usage_term.py

在 instance/quiz.db 的複本上建一個測試學生，檢查：
- 有填課程結束日 → 選擇考試頁「使用期限」顯示「可使用至 日期、尚餘 N 天」，該考試選單也顯示
- 剩 14 天內 → 標「即將到期」並提醒洽櫃台
- 沒填結束日 → 顯示「無使用期限」；課程已結束的不列在使用期限（照舊用一行字說明）
- 示範帳號（給主管的分享連結 /dashboard/1）不顯示使用期限、頁面照常
全部通過會印出「全部通過」。
"""
import json
import os
import shutil
import sys
import tempfile
from datetime import timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

tmp = tempfile.mkdtemp(prefix='term_check_')
src = os.path.join(ROOT, 'instance', 'quiz.db')
if os.path.exists(src):
    shutil.copy(src, os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import app as site  # noqa: E402
import accounts  # noqa: E402
import exams  # noqa: E402

failures = []


def check(cond, what):
    print(('  ✓ ' if cond else '  ✗ ') + what)
    if not cond:
        failures.append(what)


app, db, Student = site.app, site.db, site.Student
app.config['TESTING'] = True
today = exams.today_tw()
d = lambda n: (today + timedelta(days=n)).isoformat()  # noqa: E731
slash = lambda n: d(n).replace('-', '/')  # noqa: E731

with app.app_context():
    access = {
        "ielts": {"on": True, "features": ["learn", "vocab_quiz"], "course_start": d(-30), "course_end": d(120)},
        "toeic": {"on": True, "features": ["learn"], "course_end": d(5)},
        "jlpt": {"on": True, "features": ["learn"], "levels": [5]},
        "topik": {"on": True, "features": ["learn"], "levels": [1], "course_end": d(-1)},
    }
    import secrets
    st = Student(name='期限測試', status='active', access=json.dumps(access), token=secrets.token_hex(8))
    for col in ('student_no', 'email', 'phone'):
        if hasattr(st, col):
            setattr(st, col, 'term_check@example.com' if col == 'email' else 'T0001')
    db.session.add(st)
    db.session.commit()
    sid = st.id

    terms = accounts.usage_terms(st)
    check(terms['ielts']['state'] == 'ok' and terms['ielts']['days_left'] == 120, '雅思：期限內，尚餘 120 天')
    check(terms['toeic']['state'] == 'soon' and terms['toeic']['days_left'] == 5, '多益：剩 5 天，標即將到期')
    check(terms['jlpt']['state'] == 'unlimited', '日檢：沒填結束日＝無使用期限')
    check('topik' not in terms, '韓檢：已結束的不列在使用期限')
    check(accounts.usage_terms(st, today + timedelta(days=5))['toeic']['days_left'] == 0, '到期當天顯示 0 天（今日到期）')
    demo = db.session.get(Student, 1)
    if demo is not None:
        check(accounts.usage_terms(demo) == {}, '示範帳號沒有使用期限')

c = app.test_client()
with c.session_transaction() as s:
    with app.app_context():
        s['student_id'], s['student_pw'] = sid, accounts.pw_tag(db.session.get(Student, sid))
html = c.get(f'/dashboard/{sid}').get_data(as_text=True)
check('使用期限' in html, '選擇考試頁有「使用期限」區塊')
check(f'可使用至 {slash(120)}' in html and '尚餘 120 天' in html, '選擇考試頁顯示雅思到期日與剩餘天數')
check(f'可使用至 {slash(5)}' in html and '即將到期' in html and '請洽櫃台' in html, '選擇考試頁提醒多益即將到期')
check('無使用期限' in html, '選擇考試頁顯示日檢無使用期限')
check(f'課程已在 {slash(-1)} 結束' in html, '韓檢已結束照舊用一行字說明')
open(os.path.join(tmp, 'select.html'), 'w', encoding='utf-8').write(html)

h2 = c.get(f'/dashboard/{sid}/toeic').get_data(as_text=True)
check(f'使用期限：{slash(5)}' in h2 and '即將到期' in h2, '多益選單顯示使用期限與提醒')
h3 = c.get(f'/dashboard/{sid}/ielts').get_data(as_text=True)
check(f'使用期限：{slash(120)}（尚餘 120 天）' in h3 and '即將到期' not in h3, '雅思選單顯示使用期限，不提醒')

c2 = app.test_client()
r = c2.get('/dashboard/1')
body = r.get_data(as_text=True)
check(r.status_code == 200 and '測試帳號' in body and 'id="term"' not in body, '主管分享連結 /dashboard/1 照常開啟、不顯示使用期限')

print(f'（頁面存在 {tmp}）')
print('全部通過' if not failures else f'有 {len(failures)} 項失敗')
sys.exit(1 if failures else 0)
