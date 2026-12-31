"""檢查學生端每一個介面都有功能列（手機在下方 .as-tabs、電腦在上方；app_shell.py）。

用法：python tools/check_bottom_tabs.py

在暫存資料庫上用示範帳號從主頁一路點進每個連結（排課選課關閉、開放各走一次）：
- 每一頁都要有功能列，只有作答中的測驗（FOCUS_ENDPOINTS）與列印頁例外
- 滑卡、單字卡有功能列、不加重複的標題列；正式模考開始計時前的說明頁也有功能列
"""
import html as htmllib
import os
import re
import shutil
import sys
import tempfile
from collections import deque
from urllib.parse import urljoin, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
tmp = tempfile.mkdtemp(prefix='tabs_check_')
if os.path.exists('instance/quiz.db'):
    shutil.copy('instance/quiz.db', os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import classes  # noqa: E402
_real_register = classes.register


def _register(app, db, deps):
    classes.db_path = lambda: os.path.join(tmp, 'classes.db')
    _real_register(app, db, deps)


classes.register = _register
import app as site  # noqa: E402
import app_shell  # noqa: E402

app = site.app
app.config['TESTING'] = True
failures = []
PER_PAGE_KIND = 4      # 同一種頁面（例如每個字的單字卡）看幾個就夠
SKIP = ('/audio', '/file', '/handout', '/cover', '/clip', '/rec/', '/api/', '/words', '/search')


def check(cond, what):
    print(('  ✓ ' if cond else '  ✗ ') + what)
    if not cond:
        failures.append(what)


def crawl(start):
    adapter = app.url_map.bind('localhost')
    c = app.test_client()
    todo, seen, count, bad = deque([start]), {start}, {}, []
    while todo:
        url = todo.popleft()
        path = urlsplit(url).path
        try:
            ep, args = adapter.match(path, method='GET')
        except Exception:
            continue
        if 'student_id' not in args or any(s in path for s in SKIP) or 'start=1' in url:
            continue
        if count.get(ep, 0) >= PER_PAGE_KIND:
            continue
        r = c.get(url)
        if r.status_code in (301, 302, 308):
            to = urljoin(url, r.headers['Location'])
            to = urlsplit(to).path
            if to not in seen:
                seen.add(to)
                todo.append(to)
            continue
        if r.status_code != 200 or r.mimetype != 'text/html':
            continue
        count[ep] = count.get(ep, 0) + 1
        page = r.get_data(as_text=True)
        focus = ep in app_shell.FOCUS_ENDPOINTS and 'class="sec-intro"' not in page
        if not focus and not ep.endswith('_print') and '<nav class="as-tabs"' not in page:
            bad.append(url)
        if focus and '<nav class="as-tabs"' in page:
            bad.append(url + '（作答中不應有功能列）')
        if not ep.endswith('_print') and focus == ('motion.css' in page):
            bad.append(url + ('（作答中不應載入動態）' if focus else '（沒有載入動態樣式）'))
        if re.search(r'href="/admin|工作人員後台', page):
            leaks.append(url)
        for h in re.findall(r'href="([^"#]+)', page):
            u = urljoin(url, htmllib.unescape(h))
            if u.startswith('/') and u not in seen:
                seen.add(u)
                todo.append(u)
    return count, bad


leaks = []      # 學生端不能有工作人員後台入口（2026-12-30 使用者要求）
for opened in (False, True):
    name = '排課選課開放' if opened else '排課選課關閉'
    if opened:
        with app.app_context():
            classes.set_open(True)
    count, bad = crawl('/dashboard/1')
    print(f'{name}：{len(count)} 種頁面、{sum(count.values())} 頁')
    check(len(count) > (25 if opened else 20), '走得到各科、單字、模考各頁')
    check(not bad, '每一頁都有功能列' + ('：缺 ' + '、'.join(bad[:8]) if bad else ''))

c = app.test_client()
c.get('/dashboard/1/ielts')
for url in ('/learn/1/study/01', '/learn/1/favorites/study'):
    r = c.get(url, follow_redirects=True)
    p = r.get_data(as_text=True)
    check('<nav class="as-tabs"' in p and '<nav class="as-dtabs"' in p, f'{url} 手機、電腦都有功能列')
p = c.get('/learn/1/study/01').get_data(as_text=True)
check('<header class="as-bar"' not in p and 'class="nav-back"' in p, '滑卡頁用自己的返回鍵，不加標題列')
c.get('/dashboard/1/toeic')
p = c.get('/toeic-mock/1/R-1').get_data(as_text=True)
check('class="sec-intro"' in p and '<nav class="as-tabs"' in p, '正式模考說明頁（尚未計時）有功能列')
for url in ('/dashboard/1', '/classes/1/onsite', '/classes/1/cloud', '/dashboard/1/ai', '/classes/1/profile'):      # 2026-12-30 使用者要求「房子改成漢堡選單」
    q_ = c.get(url).get_data(as_text=True)
    check(q_.count('data-as-menu') == 1 and '<dialog class="as-menu"' in q_ and 'profile/plans' in q_ and '登出' not in q_.split('<dialog class="as-menu"')[1].split('</dialog>')[0], f'{url} 左上角是漢堡選單（沒登入的示範帳號不列登出）')
p = c.get('/toeic-mock/1/R-1?start=1').get_data(as_text=True)
check('<nav class="as-tabs"' not in p, '開始計時後沒有功能列，避免誤觸離開')

p = c.get('/dashboard/1').get_data(as_text=True)
check('class="sa-zone"' in p and '<span>主頁</span>' in p and '<span>AI學習系統</span>' in p, '有學員資料：主頁是我的課程，功能列有「主頁」與「AI學習系統」')
_keep, classes.learner_of_student = classes.learner_of_student, lambda st: None
p = c.get('/dashboard/1').get_data(as_text=True)
classes.learner_of_student = _keep
check('class="exam-grid' in p and '<span>主頁</span>' in p and '<span>AI學習系統</span>' not in p, '沒有學員資料：主頁是選科目頁，不重複放 AI學習系統')

check(not leaks, '學生端每一頁都沒有工作人員後台入口' + (f'：{sorted(set(leaks))[:5]}' if leaks else ''))

shutil.rmtree(tmp, ignore_errors=True)
print('\n全部通過' if not failures else f'\n{len(failures)} 項沒過')
sys.exit(bool(failures))
