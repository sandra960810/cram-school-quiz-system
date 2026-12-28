"""檢查 AI學習系統第一次操作的使用引導（guide.py）。

用法：python tools/check_guide.py

在 instance/quiz.db 的複本上檢查：
- 每一份引導的內容完整，而且每個功能頁都有插入；作答中的測驗頁不插入
- 引導要圈的 class／id 真的在頁面上（改版換掉名稱時會抓到）
- 學生看過後不再自動出現、每個功能分開記、按「關閉所有引導」後全部不出現
- 示範帳號不寫進資料庫；別人不能替學生記錄
"""
import json
import os
import re
import secrets
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
tmp = tempfile.mkdtemp(prefix='guide_check_')
if os.path.exists('instance/quiz.db'):
    shutil.copy('instance/quiz.db', os.path.join(tmp, 'quiz.db'))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import app as site  # noqa: E402
import accounts  # noqa: E402
import exams  # noqa: E402
import guide  # noqa: E402

failures = []


def check(cond, what):
    print(('  ✓ ' if cond else '  ✗ ') + what)
    if not cond:
        failures.append(what)


app, db, Student = site.app, site.db, site.Student
app.config['TESTING'] = True

for key, steps in guide.GUIDES.items():
    check(steps and all(x['title'] and x['text'] for x in steps), f'{key}：{len(steps)} 步，標題與說明都有')
check(set(guide.PAGES.values()) <= set(guide.GUIDES), '每個頁面對應的引導都存在')
endpoints = {r.endpoint for r in app.url_map.iter_rules()}
check(set(guide.PAGES) <= endpoints, '對應的頁面都存在')

with app.app_context():
    access = {e['key']: {"on": True, "features": list(e['features']), "levels": [1, 2, 3, 4, 5, 6]} for e in exams.EXAMS}
    st = Student(name='引導測試', status='active', access=json.dumps(access), token=secrets.token_hex(8),
                 email='guide_check@example.com')
    db.session.add(st)
    db.session.commit()
    sid, tag = st.id, accounts.pw_tag(st)

c = app.test_client()
with c.session_transaction() as s:
    s['student_id'], s['student_pw'] = sid, tag


def cfg_of(html):
    m = re.search(r'window\.APP_GUIDE=(\{.*?\});</script>', html)
    return json.loads(m.group(1)) if m else None


def tokens(sel):
    """選擇器裡的 class 與 id（:not() 裡的不算）。"""
    return re.findall(r'([.#])([\w-]+)', re.sub(r':not\([^)]*\)', '', sel))


def has(html, sel):
    """粗略檢查：任一個以逗號分開的選擇器，裡面的 class／id 都出現在頁面上。"""
    names = {(k, n) for attr, k in (('class', '.'), ('id', '#'))
             for v in re.findall(rf'\b{attr}="([^"]*)"', html) for n in v.split()}
    return any(all(t in names for t in tokens(one)) for one in sel.split(','))


# (先進哪一科, 網址, 引導代號, 沒有學習紀錄時本來就不會出現的)
P = [('ielts', '/dashboard/{}', 'home', []), ('ielts', '/dashboard/{}/ielts', 'menu', []),
     ('ielts', '/learn/{}', 'learn', []), ('ielts', '/learn/{}/theme/01', 'theme', ['.actions .btn-weak']),
     ('ielts', '/learn/{}/study/01', 'swipe', []), ('ielts', '/learn/{}/favorites', 'favorites', ['#study-btn:not(.disabled)', '#searchInput', '.unfav']),
     ('ielts', '/learn/{}/roots', 'roots', []), ('ielts', '/vocab-quiz/{}', 'quiz_home', []),
     ('ielts', '/exam/{}', 'mock_ielts', []), ('ielts', '/exam/{}/listening-bank', 'ielts_listening', []),
     ('ielts', '/exam/{}/reading', 'ielts_reading', []), ('ielts', '/exam/{}/writing', 'ielts_writing', []),
     ('ielts', '/exam/{}/speaking', 'ielts_speaking', []), ('basic', '/phonics/{}', 'phonics', []),
     ('jlpt', '/kana/{}', 'alphabet', []), ('topik', '/hangul/{}', 'hangul', []),
     ('toeic', '/toeic-mock/{}', 'mock_toeic', ['.ts-grid']), ('toefl', '/toefl-mock/{}', 'mock_toefl', []),
     ('jlpt', '/jlpt-mock/{}', 'mock_jlpt', []), ('topik', '/topik-mock/{}', 'mock_topik', []),
     ('toeic', '/ai/{}/practice?exam=toeic', 'practice', ['#go']), ('toeic', '/ai/{}/report?exam=toeic', 'report', ['#make'])]
for exam, url, key, optional in P:
    c.get(f'/dashboard/{sid}/{exam}')
    r = c.get(url.format(sid))
    html = r.get_data(as_text=True)
    cfg = cfg_of(html)
    check(r.status_code == 200 and cfg and cfg['key'] == key and not cfg['seen'], f'{url.format("<id>")} 有「{key}」引導')
    body = html + '<i class="gd-help">'   # 「使用引導」按鈕由 guide.js 加上
    miss = [x['sel'] for x in guide.GUIDES[key] if x['sel'] and x['sel'] not in optional and not has(body, x['sel'])]
    check(not miss, f'    要圈的元素都在頁面上{"：缺 " + "、".join(miss) if miss else ""}')

c.get(f'/dashboard/{sid}/ielts')
check(cfg_of(c.get(f'/exam/{sid}/reading/R01').get_data(as_text=True)) is None, '作答中的閱讀測驗不插入引導')
c.get(f'/dashboard/{sid}/toeic')
check(cfg_of(c.get(f'/toeic-mock/{sid}/P5-1').get_data(as_text=True)) is None, '作答中的多益測驗不插入引導')

seen = lambda cl, url: cfg_of(cl.get(url).get_data(as_text=True))['seen']  # noqa: E731
post = lambda cl, i, k: cl.post('/api/guide/seen', json={'student_id': i, 'key': k})  # noqa: E731
check(post(c, sid, 'home').get_json()['saved'] and post(c, sid, 'home').status_code == 200, '看完主頁引導會記錄，重複送出不出錯')
check(seen(c, f'/dashboard/{sid}') and not seen(c, f'/learn/{sid}'), '主頁不再自動出現，其他功能照樣引導')
check(post(c, sid, 'xxx').status_code == 400, '不存在的代號不收')
other = app.test_client()
check(post(other, sid, 'learn').status_code in (401, 403) and not seen(c, f'/learn/{sid}'), '沒登入的人不能替學生記錄')
post(c, sid, '*')
check(seen(c, f'/learn/{sid}') and seen(c, f'/dashboard/{sid}/toeic'), '關閉所有引導後，每個功能都不再自動出現')
with app.app_context():
    demo = Student.query.filter_by(status='demo').first()
    demo_id = demo.id if demo else None
if demo_id:
    check(post(other, demo_id, 'home').get_json()['saved'] is False and not seen(other, f'/dashboard/{demo_id}'),
          '示範帳號不寫進資料庫（記在各自的瀏覽器）')

shutil.rmtree(tmp, ignore_errors=True)
print('\n全部通過' if not failures else f'\n{len(failures)} 項沒過')
sys.exit(bool(failures))
