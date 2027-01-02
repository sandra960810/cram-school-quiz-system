"""檢查延世韓語課本單字（textbook.py）：選冊、選課、滑卡、單字卡、收藏、搜尋、背單字神器、開通權限。

用法：python tools/check_textbook.py
在暫存資料庫上跑，暫時把第 3 冊當成已公開，不會動到 books.json 和真的資料。
"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
tmp = tempfile.mkdtemp(prefix='textbook_check_')
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')

import app as site  # noqa: E402
import import_sheet  # noqa: E402
import textbook  # noqa: E402

app, db = site.app, site.db
app.config['TESTING'] = True
fails = []


def ok(cond, msg):
    print('✓' if cond else '✗', msg)
    if not cond:
        fails.append(msg)


with contextlib.redirect_stdout(io.StringIO()):
    for f in ('topik/topik_vocab.csv', 'topik/yonsei/extra_vocab.csv', 'topik/yonsei/extra_vocab.csv'):
        import_sheet.run(f)
with app.app_context():
    full = site.Student(token='tb_full', name='全開', enrolled_course='TOPIK', status='demo')
    one = site.Student(token='tb_one', name='只開一級', enrolled_course='TOPIK', status='demo',
                       unlocked_levels=json.dumps({"topik": [1]}))
    db.session.add_all([full, one])
    db.session.commit()
    full_id, one_id = full.id, one.id

c = app.test_client()
c.set_cookie('exam', 'topik')


def get(url, code=200):
    r = c.get(url)
    if r.status_code != code:
        ok(False, f'{url} 回 {r.status_code}，應該是 {code}')
    # 單字卡的內容是寫在 JSON 裡的 \\uXXXX，還原成韓文才比得到
    return re.sub(r'\\u([0-9a-f]{4})', lambda m: chr(int(m[1], 16)), r.get_data(as_text=True))


# 一、還沒公開：學生完全看不到
textbook.PUBLISHED.update({b: False for b in textbook.PUBLISHED})
home0 = get(f'/learn/{full_id}')
ok('韓語課本' not in home0, '未公開時單字庫首頁沒有韓語課本、也沒有多出「其他字庫」')
get(f'/learn/{full_id}/book/3', 404)
get(f'/learn/{full_id}/theme/Y3-1', 404)
ok('<summary>韓語 ' not in get(f'/vocab-quiz/{full_id}'), '未公開時背單字神器沒有課本')
ok(not c.get(f'/learn/{full_id}/search?q=무뚝뚝하다').get_json()['results'], '未公開時搜尋不到課本多出來的字')

# 二、公開第 3 冊
textbook.PUBLISHED['Y3'] = True
home = get(f'/learn/{full_id}')
ok(f'/learn/{full_id}/book/Y3"' in home and '/book/Y1"' not in home, '首頁只出現已公開的第 3 冊')
ok(re.findall(r'K\d \d級', home) == re.findall(r'K\d \d級', home0), 'K1～K6 不變')
book = get(f'/learn/{full_id}/book/3')
ok(all(f'/theme/Y3-{n}"' in book for n in range(1, 11)), '第 3 冊有 10 課')
for n in range(1, 11):
    html = get(f'/learn/{full_id}/theme/Y3-{n}')
    words = re.findall(r'<div class="word" lang="ko">(.*?)</div>', html)
    if words != textbook.LESSONS[('Y3', n)]:
        ok(False, f'第 {n} 課的字和課本順序不一樣：{set(textbook.LESSONS[('Y3', n)]) ^ set(words)}')
ok(True, '每一課的字數、順序都和課次表比過')
ok('回所有課次' in html, '課次頁可以回到選課')
ok('시간을 내다' in get(f'/learn/{full_id}/study/Y3-1'), '滑卡從第一個字開始')

# 三、學習紀錄：課本和 K1～K6 互通
with app.app_context():
    V = site.Vocabulary
    shared = V.query.filter_by(category='TOPIK', word='세계').one()
    extra = V.query.filter_by(category='TOPIK', word='무뚝뚝하다').one()
    shared_id, extra_id, shared_key = shared.id, extra.id, site.theme_key_of(shared)
c.post('/api/update_progress', json=dict(student_id=full_id, vocab_id=shared_id, status='familiar'))
for key in ('Y3-1', shared_key):
    with app.test_request_context(f'/?exam=topik'):
        info = site.theme_info(db.session.get(site.Student, full_id), key)
    ok(info['unlocked'] == 1, f'세계 標熟後 {key} 的進度也加一')
url = f'/learn/{full_id}/theme/Y3-5/word/{extra_id}'
ok('무뚝뚝하다' in get(url), '課本多出來的字打得開單字卡')
c.post('/api/favorite', json=dict(student_id=full_id, vocab_id=extra_id, favorite=True))
ok('/theme/Y3-5/word/' in get(f'/learn/{full_id}/favorites'), '收藏裡點得開課本多出來的字')
res = c.get(f'/learn/{full_id}/search?q=무뚝뚝하다').get_json()['results']
ok(res and get(res[0]['url']).count('무뚝뚝하다') > 0, '搜尋得到、也點得開')

# 四、背單字神器
quiz = get(f'/vocab-quiz/{full_id}?scope=theme:Y3-5')
ok(re.search(r'value="Y3-5"[^>]*checked', quiz) is not None, '從課次連過來時已勾好那一課')
with app.test_request_context('/?exam=topik'):
    import vocab_quiz
    s = db.session.get(site.Student, full_id)
    words, label = vocab_quiz.quiz_words(s, 'all', ['Y3-5'])
    ok({w.word for w in words} == set(textbook.LESSONS[('Y3', 5)]) and '第 5 課' in label, '選一課只考那一課的字')
    words, _l = vocab_quiz.quiz_words(s, 'all', [])
    ok(not any(w.theme in textbook.THEMES for w in words), '沒選課本時，不會考課本多出來的字')
    for w in V.query.filter_by(theme='延世韓語課本'):
        cut = vocab_quiz.find_cloze_ko(w.word, w.sentence)
        if not cut or not all(c.strip() for c in cut[1:2]):
            ok(False, f'{w.word} 的例句不能出填空題')
page = get(f'/vocab-quiz/{full_id}/start?t=Y3-5&type=cloze&type=spell&n=20')
ok('id="empty"' not in page and '"vocab_id"' in page, '背單字神器出得了題')

# 五、開通權限：只開 1 級的學生，第 3 冊鎖著、字也搜尋不到
ok('尚未開通' in get(f'/learn/{one_id}') and f'/learn/{one_id}/book/Y3"' not in get(f'/learn/{one_id}'), '第 3 冊顯示尚未開通')
get(f'/learn/{one_id}/book/3', 403)
get(f'/learn/{one_id}/theme/Y3-1', 403)
ok(not c.get(f'/learn/{one_id}/search?q=무뚝뚝하다').get_json()['results'], '沒開通的課本字搜尋不到')
with app.test_request_context('/?exam=topik'):
    ok(vocab_quiz.parse_range(db.session.get(site.Student, one_id), site.request.args.__class__([('t', 'Y3-1')]))[1] == [],
       '沒開通的課次不能拿來考')
# 第 1 冊開著、但字本身在更高級數：在課本裡照樣看得到
textbook.PUBLISHED['Y1'] = True
with app.test_request_context('/?exam=topik'):
    s = db.session.get(site.Student, one_id)
    locked = site.locked_theme_ids(s)
    high = next(v for v in V.query.filter(V.word.in_(textbook.words_of('Y1-5')), V.category == 'TOPIK')
                if site.official_id_of(v.theme) in locked)
    high_id, high_word = high.id, high.word
c.post('/api/favorite', json=dict(student_id=one_id, vocab_id=high_id, favorite=True))
fav = get(f'/learn/{one_id}/favorites')
m = re.search(rf'href="([^"]*/word/{high_id}[^"]*)"', fav)
ok(bool(m) and high_word in get(m[1].replace('&amp;', '&')), f'課本裡較高級數的字（{high_word}）可以收藏、打開')

# 開通時逐冊勾選（2027-01-02 使用者要求）：只看得到有勾的冊數，和級數分開
import accounts  # noqa: E402
import textbook_books as tb  # noqa: E402
textbook.PUBLISHED.update({b: True for b in textbook.PUBLISHED})
with app.app_context():
    def student(token, **entry):
        s = site.Student(token=token, name=token, enrolled_course='TOPIK', status='active', email=token + '@example.com',
                         access=json.dumps({'topik': dict(on=True, features=['learn', 'vocab_quiz'], **entry)}))
        db.session.add(s)
        db.session.commit()
        return s.id
    picked_id, old_id = student('tb_pick', levels=[1], books=['Y2']), student('tb_old', levels=[1])
E = lambda **k: dict(on=True, features=['learn'], **k)
ok(tb.of_entry('topik', E(levels=[1, 2])) == ['Y1', 'Y2'] and tb.of_entry('topik', E(levels=[1, 2], books=['Y4'])) == ['Y4'] and tb.of_entry('topik', E(levels=[1], books=[])) == [],
   '沒勾選過冊數的跟著級數；勾選過的照勾的，全部不勾＝一冊都看不到')
with app.test_request_context('/?exam=topik'):
    p, o = (db.session.get(site.Student, i) for i in (picked_id, old_id))
    ok(textbook.books(p) == [('Y2', False)] and {k.split('-')[0] for k in textbook.open_keys(p)} == {'Y2'}, '只開 1 級、勾第 2 冊：只有第 2 冊，其他冊不顯示')
    ok(textbook.books(o) == [('Y1', False), ('Y2', True), ('Y3', True), ('Y4', True)], '原本就開通的學生照舊：第 1 冊可用，其他顯示尚未開通')
    ok(vocab_quiz.parse_range(p, site.request.args.__class__([('t', 'Y1-1'), ('t', 'Y2-1')]))[1] == ['Y2-1'], '背單字神器也只認有勾的冊數')
    base = {'topik__on': '1', 'topik__opt__learn': '1', 'topik__lv__1': '1'}
    f = lambda **k: accounts._access_from_form({**base, **k})[0]['topik']
    ok(f(topik__books='1', topik__book__Y1='1', topik__book__Y3='1')['books'] == ['Y1', 'Y3'] and f(topik__books='1')['books'] == [] and 'books' not in f(), '審核頁存下勾選的冊數')
    ok(accounts.default_entry('topik', [1, 2])['books'] == ['Y1', 'Y2'] and 'books' not in accounts.default_entry('toeic'), '新開通預設勾好對應級數的冊數')
    m = lambda a, b: accounts.merge_access({'topik': a}, {'topik': b})[0]['topik'].get('books')
    ok(m(E(levels=[1]), E(levels=[2], books=['Y3'])) == ['Y1', 'Y3'] and m(E(levels=[1], books=['Y4']), E(levels=[2])) == ['Y2', 'Y4'] and m(E(levels=[1]), E(levels=[2])) is None,
       '協議書開通只加不減：原本看得到的冊數都留著')
    rows = {x['exam']['key']: x for x in accounts._exam_sections(o)}
    ok([b['checked'] for b in rows['topik']['books']] == [True, False, False, False] and not rows['toeic']['books'], '審核頁先勾好學生現在看得到的冊數')

# 每一冊每一課：字數、順序都和課次表一樣（全部都有單字卡）
textbook.PUBLISHED.update({b: True for b in textbook.PUBLISHED})
korean = {k: v for k, v in textbook.LESSONS.items() if k[0].startswith('Y')}
for (b, n), want in sorted(korean.items()):
    got = re.findall(r'<div class="word" lang="ko">(.*?)</div>', get(f'/learn/{full_id}/theme/{b}-{n}'))
    if got != want:
        ok(False, f'{b} 第 {n} 課和課次表不一樣：{set(want) ^ set(got)}')
ok(len(korean) == 40, '四冊各 10 課都比對過')

# 畫面上不寫「延世」、課本放在級數上面（2027-01-02 使用者要求）
for u in (f'/learn/{full_id}', f'/learn/{full_id}/book/3', f'/learn/{full_id}/theme/Y3-5', f'/learn/{full_id}/study/Y3-5', url,
          f'/learn/{full_id}/favorites', f'/learn/{full_id}/favorites/study', f'/vocab-quiz/{full_id}', f'/vocab-quiz/{full_id}/start?t=Y3-5&type=cloze&n=5'):
    if '延世' in get(u):
        ok(False, f'{u} 還有「延世」')
ok('延世' not in str(c.get(f'/learn/{full_id}/search?q=무뚝뚝하다').get_json()['results']), '學生看得到的地方都沒有「延世」')
home = get(f'/learn/{full_id}')
ok(-1 < home.find('/book/Y1"') < home.find('/book/Y4"') < home.find('/theme/K1"'), '韓語課本在 K1～K6 上面')

# 六、其他考試不受影響
c.set_cookie('exam', 'jlpt')
ok('韓語課本' not in get(f'/learn/{full_id}?exam=jlpt'), '日檢沒有韓語課本')
get(f'/learn/{full_id}/theme/Y3-1?exam=jlpt', 404)

print('全部通過' if not fails else f'{len(fails)} 項沒過')
sys.exit(1 if fails else 0)
