"""檢查日文課本單字（textbook.py）：選冊、選課、順序、單字卡、學習紀錄互通、搜尋、背單字神器、開通權限。

用法：python tools/check_textbook_ja.py
在暫存資料庫上跑，不會動到真的資料。韓語課本另外用 tools/check_textbook.py 檢查。
"""
import contextlib
import html as H
import io
import json
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tempfile.mkdtemp(prefix='textbook_ja_'), 'quiz.db').replace('\\', '/')

import app as site  # noqa: E402
import import_sheet  # noqa: E402
import textbook  # noqa: E402
import vocab_quiz  # noqa: E402

app, db = site.app, site.db
app.config['TESTING'] = True
fails = []


def ok(cond, msg):
    print('✓' if cond else '✗', msg)
    if not cond:
        fails.append(msg)


with contextlib.redirect_stdout(io.StringIO()):
    import_sheet.run('jlpt/jlpt_vocab.csv')
with app.app_context():
    V = site.Vocabulary
    before = {v.word: (v.id, v.theme, v.reading, v.sentence) for v in V.query}
with contextlib.redirect_stdout(io.StringIO()):
    for _i in range(2):
        import_sheet.run('jlpt/textbook/extra_vocab.csv')
with app.app_context():
    after = {v.word: (v.id, v.theme, v.reading, v.sentence) for v in V.query}
    ok(all(after.get(w) == x for w, x in before.items()), f'匯入課本單字後，原有 {len(before):,} 個日檢單字完全不變')
    full = site.Student(token='ja_full', name='全開', enrolled_course='JLPT', status='demo')
    one = site.Student(token='ja_one', name='只開N5', enrolled_course='JLPT', status='demo', unlocked_levels=json.dumps({"jlpt": [5]}))
    db.session.add_all([full, one])
    db.session.commit()
    full_id, one_id = full.id, one.id
c = app.test_client()
c.set_cookie('exam', 'jlpt')


def get(url, code=200):
    r = c.get(url)
    if r.status_code != code:
        ok(False, f'{url} 回 {r.status_code}，應該是 {code}')
    return re.sub(r'\\u([0-9a-f]{4})', lambda m: chr(int(m[1], 16)), r.get_data(as_text=True))


home = get(f'/learn/{full_id}')
open_books = [b for b in ('J1', 'J2', 'J3', 'J4', 'J5', 'J6', 'J7') if textbook.PUBLISHED.get(b)]
ok([b for b in re.findall(r'/book/(J\d)"', home)] == open_books, f'單字庫首頁列出已公開的冊數：{open_books}')
ok(0 < home.find('日文課本') < home.find('N5 '), '日文課本在 N5～N1 上面')
ok('其他字庫' not in home, '課本多出來的字不會變成「其他字庫」')
lessons = {k: v for k, v in textbook.LESSONS.items() if k[0] in open_books}
bad = 0
for (b, n), want in lessons.items():
    got = [H.unescape(re.sub(r'<[^>]+>', '', w)).strip() for w in re.findall(r'<div class="word" lang="ja">(.*?)</div>', get(f'/learn/{full_id}/theme/{b}-{n}'))]
    if got != want:
        bad += 1
        ok(False, f'{b} 第 {n} 課的字或順序不一樣：{set(want) ^ set(got)}')
ok(not bad, f'{len(lessons)} 課的字數、順序都和課次表一樣（沒有被改成五十音順序）')
get(f'/learn/{full_id}/study/J1-1')
ok(get(f'/learn/{full_id}/book/J1').count('/theme/J1-') == 12, '初階I 有 12 課')

# 學習紀錄互通
with app.app_context():
    shared, extra = V.query.filter_by(category='JLPT', word='学生').one(), V.query.filter_by(category='JLPT', word='スーパー').one()
    shared_id, extra_id, key = shared.id, extra.id, site.theme_key_of(shared)
c.post('/api/update_progress', json=dict(student_id=full_id, vocab_id=shared_id, status='familiar'))
for k in ('J1-1', key):
    with app.test_request_context('/?exam=jlpt'):
        ok(site.theme_info(db.session.get(site.Student, full_id), k)['unlocked'] == 1, f'学生 標熟後 {k} 的進度也加一')
ok('スーパー' in get(f'/learn/{full_id}/theme/J1-5/word/{extra_id}'), '課本多出來的字打得開單字卡')
c.post('/api/favorite', json=dict(student_id=full_id, vocab_id=extra_id, favorite=True))
ok('/theme/J1-5/word/' in get(f'/learn/{full_id}/favorites'), '收藏裡點得開')
res = c.get(f'/learn/{full_id}/search?q=スーパー').get_json()['results']
ok(any('/theme/J1-5/' in r['url'] and r['theme'] == '日文課本' for r in res), '搜尋得到課本多出來的字')

# 背單字神器
quiz = get(f'/vocab-quiz/{full_id}?scope=theme:J1-5')
ok(re.search(r'value="J1-5"[^>]*checked', quiz) and '日文 初階I' in quiz, '背單字神器可以勾課次')
with app.test_request_context('/?exam=jlpt'):
    s = db.session.get(site.Student, full_id)
    words, label = vocab_quiz.quiz_words(s, 'all', ['J1-5'])
    ok({w.word for w in words} == set(textbook.LESSONS[('J1', 5)]) and '第 5 課' in label, '選一課只考那一課的字')
    ok(not any(w.theme in textbook.THEMES for w in vocab_quiz.quiz_words(s, 'all', [])[0]), '沒選課本時，不會考課本多出來的字')
    for w in V.query.filter_by(theme='日文課本'):
        cut = vocab_quiz.find_cloze_ja(w.sentence)
        if not cut or not cut[1]:
            ok(False, f'{w.word} 的例句不能出填空題')
ok('id="empty"' not in get(f'/vocab-quiz/{full_id}/start?t=J1-5&type=cloze&type=spell&n=20'), '背單字神器出得了題')

# 開通權限：只開 N5 的學生看得到初階I、II，其他鎖著
with app.test_request_context('/?exam=jlpt'):
    ok(textbook.books(db.session.get(site.Student, one_id))[:4] == [('J1', False), ('J2', False), ('J3', True), ('J4', True)],
       '沒勾選過冊數的學生跟著級數：開 N5 就有初階I、初階II')
get(f'/learn/{one_id}/book/J3', 403)
get(f'/learn/{one_id}/theme/J3-26', 403)
get(f'/learn/{one_id}/theme/J2-13')
get(f'/learn/{full_id}/book/Y1', 404)
c.set_cookie('exam', 'topik')
get(f'/learn/{full_id}/book/J1', 404)
get(f'/learn/{full_id}/theme/J1-1', 404)
c.set_cookie('exam', 'jlpt')

# 畫面上不寫教材書名
for u in (f'/learn/{full_id}', f'/learn/{full_id}/book/J1', f'/learn/{full_id}/theme/J1-5', f'/learn/{full_id}/favorites', f'/vocab-quiz/{full_id}'):
    page = get(u)
    ok(not re.search(r'大家的日本語|みんなの日本語|TRY!', page), f'{u} 沒有教材書名')
print('全部通過' if not fails else f'{len(fails)} 個問題')
sys.exit(1 if fails else 0)
