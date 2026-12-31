"""產生「AI學習系統功能介紹」（/admin/ai-guide）與「選課・上課功能介紹」（/admin/class-guide）、「桃園校專員使用說明」（/admin/taoyuan-guide）的圖：實際操作畫面＋圈出按鈕、標上編號。

用法（開發環境，要有 playwright、pillow 與 Chrome）：
    python tools/make_staff_guide_shots.py            # 全部重做
    python tools/make_staff_guide_shots.py swipe quiz # 只做指定的圖

- 排課選課（cls_ 開頭的圖）用全新的暫存 classes.db：課表是種子資料、老師改成示範名稱、會議號碼是假的，不碰 instance/classes.db
- 在暫存的資料庫複本上建一位「示範學生」與示範作答紀錄，不會動到真的資料
- AI 老師的內容是程式裡寫好的示範文字，不會呼叫真的 AI、也不花錢
- 每張圖要圈哪些地方寫在 SHOTS（CSS 選擇器，依序是 1、2、3…），說明文字在 templates/admin/ai_guide.html、class_guide.html、taoyuan_guide.html，順序要一致
- 桃園校說明（br_ 開頭的圖）另外建幾位「示範學員」，模擬舊系統搬過來、尚未選課或沒有電子郵件的情況
- 輸出到 static/images/staff_guide/<名稱>.webp；學生頁面改版後重跑這支就能更新圖
"""
import io
import json
import os
import random
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
OUT = os.path.join(ROOT, 'static', 'images', 'staff_guide')
tmp = tempfile.mkdtemp(prefix='guide_shots_')
DB = os.path.join(tmp, 'quiz.db')
shutil.copy(os.environ.get('GUIDE_SHOTS_DB', 'instance/quiz.db'), DB)
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + DB.replace('\\', '/')

import classes  # noqa: E402
_register = classes.register


def _reg(a, d, deps):       # 排課選課的資料庫換到暫存資料夾
    classes.db_path = lambda: os.path.join(tmp, 'classes.db')
    _register(a, d, deps)


classes.register = _reg
OPEN = [False]              # 只有拍排課選課的圖時才開放
classes.is_open = lambda: OPEN[0]

import app as site  # noqa: E402
import accounts  # noqa: E402
import admin  # noqa: E402
import agreements  # noqa: E402
import ai_tutor  # noqa: E402
import exams  # noqa: E402
import toeic_mock  # noqa: E402
import writing_bank  # noqa: E402

app, db = site.app, site.db
with app.app_context():
    if site.Vocabulary.query.filter_by(category='TOEIC').first() is None:   # 開發環境的資料庫沒有各科單字：先匯入
        for f in ('vocab_master.xlsx', 'toeic/toeic_vocab.csv', 'toefl/toefl_vocab.csv', 'basic/basic_vocab.csv',
                  'general/general_vocab.csv', 'topik/topik_vocab.csv', 'jlpt/jlpt_vocab.csv'):
            subprocess.run([sys.executable, 'import_sheet.py', f], check=True, stdout=subprocess.DEVNULL)
        subprocess.run([sys.executable, 'tools/dedupe_vocab.py'], check=True, stdout=subprocess.DEVNULL)


def fake_ai(system, message, schema, effort='high', light=False, quick=False):
    """示範用的 AI 回覆（格式和真的一樣）。"""
    p = schema['properties']
    if 'why' in p:
        return {'why': '空格在名詞前面，要用形容詞；您選的是副詞，不能直接修飾名詞。',
                'tip': '先看空格後面的字：後面是名詞，就找形容詞。',
                'practice': {'question': 'The company offers ___ training.', 'options': ['regular', 'regularly', 'regulate'],
                             'answer': 0, 'explain': 'training 是名詞，前面用形容詞 regular。'}}, 'demo'
    if 'mnemonic' in p:
        return {'mnemonic': '開學第一天拿到的「課程大綱」，寫著整學期要學什麼，就是 curriculum。',
                'example': {'sentence': 'The school updated its curriculum this year.', 'zh': '學校今年更新了課程。'}}, 'demo'
    if 'headline' in p:
        return {'headline': '答對率穩定上升，接下來優先加強閱讀的是非題與配對題。',
                'plan': [{'when': '第 1–4 天', 'todo': '不熟的單字每天 20 題'}, {'when': '第 5–9 天', 'todo': '完成一回閱讀模擬考'},
                         {'when': '第 10–14 天', 'todo': 'AI 弱點練習兩份'}]}, 'demo'
    raise RuntimeError('示範畫面沒有這種 AI 回覆')


writing_bank.ask_json = fake_ai
writing_bank.ai_ready = lambda: True

# ---------------------------------------------------------------- 示範資料
NOW = datetime.now(timezone.utc).replace(tzinfo=None)
rnd = random.Random(7)
end = (exams.today_tw() + timedelta(days=180)).isoformat()
with app.app_context():
    everything = {e['key']: {'on': True, 'features': list(e['features']), 'levels': e.get('levels') or [], 'course_end': end}
                  for e in exams.EXAMS}
    st = site.Student(name='示範學生', student_no='A0001', status='active', email='student@example.com', phone='0900000000',
                      campus='台北', courses='["ielts", "toeic"]', access=json.dumps(everything), token=secrets.token_hex(8))
    new = site.Student(name='示範新生', student_no='A0002', status='pending', email='new@example.com', phone='0900000000',
                       campus='台北', courses='["toeic", "japanese"]', password_hash='x', token=secrets.token_hex(8), applied_at=NOW)
    db.session.add_all([st, new])
    db.session.commit()
    SID, NEW, TAG = st.id, new.id, accounts.pw_tag(st)
    import guide
    db.session.add(guide._['Seen'](student_id=SID, key=guide.ALL))      # 不要跳出使用引導
    for course in ('IELTS', 'TOEIC'):
        words = site.Vocabulary.query.filter_by(category=course).order_by(site.Vocabulary.id).limit(260).all()
        for v in words:
            r = rnd.random()
            if r < .75 and v.word.lower() != 'curriculum':
                db.session.add(site.LearningProgress(student_id=SID, vocab_id=v.id,
                                                     status='familiar' if r < .55 else 'unfamiliar'))
    db.session.commit()

# 排課選課：一位學員、一個 192 堂的英文方案，今天有線上課、其他天有實體課；缺課一堂、下週停課一堂、一門雲端課程
T = classes.today()
STAMP = classes.now_str()
with classes.Tx() as c:
    for i, t in enumerate(c.execute('SELECT id FROM teachers ORDER BY id').fetchall()):
        c.execute('UPDATE teachers SET name=? WHERE id=?', (f'示範老師 {i + 1}', t['id']))
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           'classes_seed', 'course_info_台北站前校_2026-12.json'), encoding='utf-8') as f_:
        for r in json.load(f_):      # 程度照紙本課表，選課頁的底色用
            c.execute('UPDATE courses SET level=? WHERE name=? AND weekday=? AND start=?', (r['level'], r['name'], r['wd'], r['start']))
    lid = c.execute("INSERT INTO learners (student_no, name, email, branch, status, student_id, class_note, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    ('A0001', '示範學生', 'student@example.com', '台北站前校', 'active', SID, '多益全方位', STAMP)).lastrowid
    plan = c.execute("SELECT id FROM plans WHERE name='TE全方位192堂'").fetchone()['id']
    card = classes.give_plan(c, lid, plan, T - timedelta(days=60), by='示範', gift_cloud=5)
    c.execute('UPDATE cards SET can_leave=1 WHERE id=?', (card,))
    subs = {r['subject_id'] for r in c.execute('SELECT subject_id FROM plan_subjects WHERE plan_id=?', (plan,))}
    mine = []
    for k in (0, 1, 3, 5):                          # 今天、明天、三天後、五天後各一門
        wd = (T.weekday() + k) % 7
        for r in c.execute("SELECT * FROM courses WHERE active=1 AND weekday=? AND end_date IS NULL AND modes LIKE '%台北站前校%' ORDER BY start DESC", (wd,)):
            modes = json.loads(r['modes'])
            if r['subject_id'] in subs:
                if k in (0, 5) and '線上' not in modes:      # 示範資料要有線上課，不靠當天剛好有開
                    c.execute('UPDATE courses SET modes=? WHERE id=?', (json.dumps(['線上'] + modes), r['id']))
                classes.enroll(c, lid, r['id'], '線上' if k in (0, 5) else '台北站前校', 'student', by='示範')
                mine.append(r['id'])
                break
    c.execute('UPDATE enrollments SET created_at=? WHERE learner_id=?', ((T - timedelta(days=60)).isoformat() + ' 10:00', lid))
    c.execute("UPDATE courses SET live_url='https://example.com/', meeting='會議 ID：000 0000 0000　密碼：0000', rooms=? WHERE id=?",
              (json.dumps({'線上': 'Zoom 1', '台北站前校': 'A 教室'}), mine[0]))
    for i, title in enumerate(('單字與例句講義', '上週課堂練習')):
        c.execute("INSERT INTO course_units (course_id, sort, title, file, file_name, active, created_at) VALUES (?,?,?,'demo.pdf','demo.pdf',1,?)",
                  (mine[0], i, title, STAMP))
    ser = c.execute("INSERT INTO cloud_series (subject_id, title, teacher, level, category, created_at) VALUES (1, '1000 句會話', '示範老師 1', '初級', '英文', ?)",
                    (STAMP,)).lastrowid
    ser2 = c.execute("INSERT INTO cloud_series (subject_id, title, teacher, level, category, created_at) VALUES (6, '基礎文法', '示範老師 2', '初級', '英文', ?)",
                     (STAMP,)).lastrowid
    for sr, sub, titles in ((ser, 1, ('自我介紹', '點餐與購物', '問路與交通', '電話會話')), (ser2, 6, ('句子的組成', '現在式與過去式'))):
        for i, title in enumerate(titles):
            v = c.execute("INSERT INTO cloud_videos (subject_id, ep, title, kind, url, series_id, created_at) VALUES (?,?,?,'link',?,?,?)",
                          (sub, i + 1, title, f'https://www.youtube.com/watch?v=demo000000{i}', sr, STAMP)).lastrowid
            c.execute("INSERT INTO cloud_handouts (video_id, file, name, created_at) VALUES (?,'demo.pdf',?,?)", (v, f'第 {i + 1} 單元講義.pdf', STAMP))
rows = [classes.course(i) for i in mine]
with classes.Tx() as c:
    for n, co in enumerate(rows):
        back = (T.weekday() - co['weekday']) % 7 or 7
        for w in (3, 2, 1, 0):
            d = T - timedelta(days=back + 7 * w)
            if n == 1 and w == 0:
                classes.mark_absent(c, lid, co, d)
            else:
                classes.check_in(c, lid, co, d, '線上' if n == 0 else '台北站前校')
    d = T + timedelta(days=(rows[1]['weekday'] - T.weekday()) % 7 + 7)
    classes.suspend_course(c, rows[1], d, '老師請假')

client = app.test_client()
with client.session_transaction() as s:
    s['student_id'], s['student_pw'] = SID, TAG
LETTERS = 'ABCDEFGHIJ'
for sec, bank, path in (('reading', site.reading_bank, 'reading'), ('listening', site.listening_bank, 'listening-bank')):
    for i, rate in enumerate((.5, .58, .68, .75)):
        key = f'{sec[0].upper()}0{i + 1}'
        form = {}
        for n, ans in bank.answer_key(key).items():
            form[f'q_{n}'] = ans[0] if rnd.random() < rate else ('TRUE' if ans[0] != 'TRUE' else 'FALSE')
        r = client.post(f'/exam/{SID}/{path}/{key}/submit', data=form)
        assert r.status_code == 302, r.status_code
with app.app_context():
    for a in site.TestAttempt.query.filter_by(student_id=SID).all():
        a.finished_at = a.started_at = NOW - timedelta(days=(4 - int(a.test_key[1:])) * 7 + 1)
    A = toeic_mock._['Attempt']
    for part in (1, 2, 3, 5):
        t = toeic_mock.load(part, 1)
        ans = {q['n']: (q['answer'] if rnd.random() < .7 else q['answer'] % 3 + 1)
               for g in t['groups'] for q in g['items']}
        ok = sum(ans[q['n']] == q['answer'] for g in t['groups'] for q in g['items'])
        db.session.add(A(student_id=SID, part=part, rnd=1, answers=json.dumps(ans), correct=ok, total=len(ans)))
    crit = lambda b, why, good, bad: {'band': b, 'reason': why, 'strengths': [good], 'weaknesses': [bad]}  # noqa: E731
    essay = {1: 'The line graph illustrates changes over the period shown. Overall, the figures rose steadily. ' * 9,
             2: 'Some people believe that this trend is positive. In my opinion, it brings more benefits than drawbacks. ' * 15}
    task = {'band': 6, 'criteria': {}, 'summary': '重點清楚、段落分明，再加上具體數據會更有說服力。',
            'next_steps': ['每個主體段都引用一到兩個數據', '改用不同句型描述趨勢'],
            'errors': [{'original': 'The figure rise steadily.', 'correction': 'The figure rose steadily.', 'explain': '描述過去的資料要用過去式。'}],
            'model_paragraph': ''}
    res = {'overall': 6.0, 'model': 'demo', 'tasks': {}}
    for n in (1, 2):
        res['tasks'][str(n)] = dict(task, criteria={k: crit(6, '內容切題，但細節不足。', '有清楚的總結句', '數據引用太少')
                                                    for k, _e, _z in writing_bank.CRITERIA[n]})
    w = site.WritingSubmission(student_id=SID, test_key='W01', task1=essay[1], task2=essay[2], seconds_used=3300,
                               ai_status='done', ai_result=json.dumps(res), overall=6.0, graded_at=NOW)
    db.session.add(w)
    db.session.commit()
    WID, P5 = w.id, A.query.filter_by(student_id=SID, part=5).first().id
    TID = '01'
    CUR = site.Vocabulary.query.filter(site.Vocabulary.category == 'IELTS', db.func.lower(site.Vocabulary.word) == 'curriculum').first()

afile = os.path.join(tmp, 'admin.json')
with open(afile, 'w', encoding='utf-8') as f:
    json.dump({'users': {'demo': dict(name='示範專員', role='staff', password_hash='x', active=True, version='v', must_change=False,
                                      created_at='', last_login='', campus='台北'),
                         'demo2': dict(name='示範專員', role='staff', password_hash='x', active=True, version='v', must_change=False,
                                       created_at='', last_login='', campus='桃園')}}, f)
admin._admin_file = lambda: afile


def staff_client(user):
    c = app.test_client()
    with c.session_transaction() as s:
        s['admin'], s['admin_user'], s['admin_at'], s['admin_csrf'] = 'v', user, time.time(), 'tok'
    return c


staff, taoyuan = staff_client('demo'), staff_client('demo2')


def taoyuan_data():
    """桃園校說明的示範資料：五位從舊系統搬來的學員（第五位沒有電子郵件、沒有選課），今天一門桃園與線上同步的課。回 (課程, 第一位, 第五位)。"""
    B, ids = '桃園站前校', []
    with classes.Tx() as c:
        co = c.execute("SELECT * FROM courses WHERE active=1 AND weekday=? AND end_date IS NULL AND id NOT IN (%s) AND subject_id IN (%s) ORDER BY start"
                       % (','.join(map(str, mine)), ','.join(map(str, subs))), (T.weekday(),)).fetchone()
        c.execute('UPDATE courses SET modes=?, start_date=NULL WHERE id=?', (json.dumps([B, '線上'], ensure_ascii=False), co['id']))
        for i, n in enumerate('一二三四五'):
            lid2 = c.execute("INSERT INTO learners (student_no, name, email, phone, branch, status, origin, created_at, created_by) VALUES (?,?,?,?,?,'active','最舊系統',?,?)",
                             (f'C000{i + 1}', f'示範學員{n}', '' if n == '五' else f'demo{i + 1}@example.com', '0900000000', B, STAMP, classes.MOVED_BY)).lastrowid
            cid = classes.give_plan(c, lid2, plan, T - timedelta(days=90), by='示範')
            c.execute('UPDATE cards SET created_by=?, makeup_off=1 WHERE learner_id=?', (classes.MOVED_BY, lid2))
            classes.set_group_total(c, c.execute('SELECT * FROM cards WHERE id=?', (cid,)).fetchone(), '英文', 60 + 12 * i)
            if n != '五':
                classes.enroll(c, lid2, co['id'], B if i < 3 else '線上', 'staff', by='示範')
            ids.append(lid2)
        c.execute('UPDATE enrollments SET created_at=? WHERE course_id=?', ((T - timedelta(days=60)).isoformat() + ' 10:00', co['id']))
    with classes.Tx() as c:
        classes.check_in(c, ids[0], classes.course(co['id']), T, B)
    with app.app_context():       # 第二位已自行設定密碼：列在「舊生待檢查」
        x = site.Student(name='示範學員二', student_no='C0002', status='active', check_state='moved', email='demo2@example.com', phone='0900000000',
                         campus='桃園', courses='["toeic"]', access='{}', password_hash='x', token=secrets.token_hex(8), staff_ok_at=NOW, applied_at=NOW)
        db.session.add(x)
        db.session.commit()
        with classes.Tx() as c:
            c.execute('UPDATE learners SET student_id=? WHERE id=?', (x.id, ids[1]))
    day, stamp = T.isoformat(), T.isoformat() + ' 10:00'
    with classes.Tx() as c:       # 訪客、P+ 紀錄、優惠活動都是示範內容（真正的優惠不能外傳，圖會進公開的 repo）
        for i, (n, k) in enumerate((('示範訪客一', '多益'), ('示範訪客二', '日文、韓文'))):
            c.execute('INSERT INTO visitors (day, branch, name, phone, courses, specialist, note, created_at) VALUES (?,?,?,?,?,?,?,?)',
                      (day, '桃園', n, f'090000000{i + 1}', k, '示範專員', '想了解平日晚上的課' if i else '', stamp))
        c.execute('INSERT INTO pplus_records (day, learner_id, courses, specialist, branch, note, created_at) VALUES (?,?,?,?,?,?,?)',
                  (day, ids[0], '日文', '示範專員', '桃園', '想加購日文課程', stamp))
        secs = [{'t': t, 'h': h} for t, h in (('適用對象', '<ul><li>新生報名</li><li>舊生續報</li></ul>'), ('優惠內容', '<table><thead><tr><th>項目</th><th>內容</th></tr></thead><tbody>'
                '<tr><td>項目一</td><td>優惠說明</td></tr><tr><td>項目二</td><td>優惠說明</td></tr></tbody></table>'))]
        c.execute('INSERT INTO promos (title, period, note, secs, created_at, updated_at, updated_by) VALUES (?,?,?,?,?,?,?)',
                  ('示範優惠活動', '活動期間', '', json.dumps(secs, ensure_ascii=False), stamp, stamp, '管理者'))
        t = agreements.q1("SELECT * FROM agr_templates WHERE campus='桃園'") or agreements.q1('SELECT * FROM agr_templates ORDER BY id')
        aid = c.execute('INSERT INTO agreements (token, title, body, branch, name, phone, email, data, created_at, created_by) VALUES (?,?,?,?,?,?,?,?,?,?)',
                        (secrets.token_urlsafe(24), t['name'], t['body'], B, '示範新生', '', '', agreements.pack({'v': {}, 's': {}}), stamp, '示範專員')).lastrowid
    return co['id'], ids[0], ids[4], aid


CO, L1, L5, AGR = taoyuan_data() if not sys.argv[1:] or any(a.startswith('br_') for a in sys.argv[1:]) else (0, 0, 0, 0)

# ---------------------------------------------------------------- 要拍的畫面
# 名稱：(誰的畫面 s 學生手機／w 工作人員電腦／k 桃園校專員電腦／o 未登入手機, 網址, 要圈的地方, 其他設定)
# 設定：click 依序點、hide 藏掉哪些元素（讓重點排得進同一張圖）、top 捲到哪個元素（gap 上方留多少）、h 畫面高度、js 先執行的程式、main 只留右側內容
SHOTS = {
    'login': ('o', '/login', ['input[type=email], input[inputmode=email]', 'a[href*="/forgot"]', 'a[href*="/register"]'], {'h': 760}),
    'home': ('s', f'/dashboard/{SID}/ai', ['a.exam-card', '.report-box', '.as-tabs', '.gd-help.is-foot'],
             {'js': "document.querySelectorAll('a.exam-card').forEach((e, i) => i > 2 && e.remove())"}),
    'theme': ('s', f'/learn/{SID}/theme/{TID}?exam=ielts', ['.actions .btn-learn', '.actions .btn-weak', '.zones', '#dexGrid .dex-card'], {}),
    'swipe': ('s', f'/learn/{SID}/study/{TID}?exam=ielts', ['.word-row .play-btn', '#fav-btn', '#tools', '.swipe-actions'], {}),
    'word_ai': ('s', f'/learn/{SID}/theme/{TID}/word/{CUR.id}?exam=ielts', ['#ai-word-out'], {'click': ['#tool-ai']}),
    'quiz_home': ('s', f'/vocab-quiz/{SID}?exam=ielts', ['#start-btn', '#custom > summary'], {}),
    'quiz': ('s', f'/vocab-quiz/{SID}/start?exam=ielts&type=dictate&n=10', ['#play', '#ans', '#giveup'], {'click': ['#go']}),
    'mock': ('s', f'/toeic-mock/{SID}', ['.ts-grid', 'a.mk-sec', 'a.sk'],
             {'h': 1080, 'hide': '.banner, .mk-round:nth-child(n+2)'}),
    'explain': ('s', f'/toeic-mock/{SID}/result/{P5}', ['.ai-slot'], {'click': ['.ai-slot .ai-btn'], 'top': '.ai-slot'}),
    'practice': ('s', f'/ai/{SID}/practice?exam=ielts', ['.weak', '#go'],
                 {'js': "document.querySelectorAll('.weak li').forEach((e, i) => i > 3 && e.remove())", 'hide': '.stats', 'h': 860}),
    'report': ('s', f'/ai/{SID}/report?exam=ielts', ['.headline', '.two > .panel:nth-child(1)', '.two > .panel:nth-child(2)'],
               {'h': 1090, 'click': ['#make']}),
    'writing': ('s', f'/exam/{SID}/writing/result/{WID}', ['.overall', '.crit'],
                {'h': 1000, 'hide': '.tpanel .sheet:first-child, .actions, .nav-row, .exam-head'}),
    'phonics': ('s', f'/phonics/{SID}', ['#src', '#play', '#slow'], {}),
    'kana': ('s', f'/kana/{SID}', ['#mode', '#script', '#play'], {}),
    'hangul': ('s', f'/hangul/{SID}', ['#mode', '#play', '#name'], {}),
    # 排課選課的學生端（說明在 templates/admin/class_guide.html）
    'cls_home': ('s', f'/dashboard/{SID}', ['.sa-next', '.sa-zone', '.wk-cal', '.as-tabs'], {'h': 1060, 'hide': '.stop-notice'}),
    'cls_online': ('s', f'/dashboard/{SID}#online', ['#online .cx-btn'], {'h': 900, 'hide': '.sa-next, #week, .stop-notice', 'js': 'scrollTo(0, 0)'}),
    'cls_info': ('s', f'/classes/{SID}/course/{mine[0]}', ['.sc-meet ~ .cx-btn', '.sc-next', '.cs-units'], {'h': 980, 'hide': '.stop-notice, .sc-tbl tr:nth-child(n+5)'}),
    'cls_makeup': ('s', f'/classes/{SID}/onsite#makeup', ['#makeup .cx-btn'], {'h': 900, 'hide': '.sa-next, #week, .stop-notice', 'js': 'scrollTo(0, 0)'}),
    'cls_campus': ('s', f'/classes/{SID}/onsite#campus', ['#campus .pop-acts .cx-btn[data-pop="月課表"]', '#campus .pp-st'], {'h': 1060, 'js': "document.querySelectorAll('#campus li').forEach((e, i) => i > 2 && !e.contains(document.querySelector('#campus .pp-st')) && e.remove()); document.querySelectorAll('#campus .pp').forEach(e => e.children.length || (e.previousElementSibling.remove(), e.remove())); scrollTo(0, 0)", 'hide': '.sa-next, #week, .stop-notice'}),
    'cls_stop': ('s', f'/dashboard/{SID}', ['.stop-notice'], {'click': ['.stop-notice summary']}),
    'cls_pick': ('s', f'/classes/{SID}/pick', ['#zone', '.sp-search', '#fbtn', '.sp-day:not([hidden]) .sp-row', '.sp-save .cx-btn'], {'hide': '.stop-notice'}),
    'cls_cloud': ('s', f'/classes/{SID}/cloud', ['#cl-q', '.cl-langs a'], {'hide': '.stop-notice'}),
    'cls_watch': ('s', f'/classes/{SID}/cloud/c/{ser}', ['.cs-player', '.cs-handout', '.cw-list'], {'h': 1000, 'hide': '.stop-notice'}),
    'cls_gate': ('s', f'/classes/{SID}/cloud/c/{ser}', ['.cp-ok', '.cp-no'],
                 {'hide': '.stop-notice', 'js': "document.querySelector('.cp-gate').hidden = false"}),
    'cls_plans': ('s', f'/classes/{SID}/profile', ['.me-num', '.me-list'], {'hide': '.stop-notice'}),
    'cls_hist': ('s', f'/classes/{SID}/profile/hist', ['#hist .cx-log'], {'hide': '.stop-notice'}),
    'cls_leave': ('s', f'/classes/{SID}/profile/leave', ['.lv-left', '#leave input[type=date]', '#leave .cx-btn'], {'hide': '.stop-notice'}),
    'staff_list': ('w', '/admin/classes/approvals?tab=pending', ['.side .sd-link.on', '.cx-tabs a[href*="tab=pending"]', f'.main a.cx-btn[href*="/students/{NEW}"]'], {'h': 660}),
    'staff_info': ('w', f'/admin/students/{NEW}', ['form .row2', 'form .row2 ~ .checks'], {'h': 640, 'top': 'form .panel', 'gap': 20, 'main': True}),
    'staff_open': ('w', f'/admin/students/{NEW}', ['.exam-tone-jlpt .switch', '.exam-tone-jlpt .dates', '.exam-tone-jlpt .body > .checks',
                                                   '.exam-tone-jlpt .checks.lvl', '.exam-tone-jlpt .mock-grid', '.actions .btn'],
                   {'h': 740, 'top': '.exam-tone-jlpt', 'gap': 20, 'main': True, 'hide': '.exam-tone-jlpt .mock-row:nth-child(n+3)'}),
    # 桃園校專員使用說明（templates/admin/taoyuan_guide.html）
    'br_menu': ('k', '/admin/classes', ['.sd-link[href$="/student-numbers"]', '.sd-link[href$="/visitors"]', '.sd-link[href$="/promos"]', '.sd-link[href="/admin/classes/learners"]', '.sd-link[href="/admin/classes"]', '.sd-link[href="/admin/classes/leaves"]'],
                {'h': 900, 'js': "document.querySelectorAll('.side details').forEach(e => e.open = /業務專區|排課選課|學員管理|出缺管理/.test(e.querySelector('summary').textContent)); document.querySelector('.sd-scroll').scrollTop = 0"}),
    'br_list': ('k', '/admin/classes/learners', ['.cx-filter input[type=search]', '.cx-table tbody tr:first-child td:first-child a'], {'h': 560, 'main': True}),
    'br_learner': ('k', f'/admin/classes/learner/{L1}', ['.cx-acts a[href$="/edit"]', '#plans .cx-plan', '.lr-tile[data-open=courses]', '.lr-tile[data-open=hist]', '.lr-tile[data-open=service]'], {'h': 700, 'main': True}),
    'br_enroll': ('k', f'/admin/classes/learner/{L5}', ['#pickc', '#pickm', '#courses form .cx-btn.dark'],
                  {'h': 520, 'main': True, 'click': ['.lr-tile[data-open=courses]', '#courses .cx-more summary'],
                   'js': f"var p = document.getElementById('pickc'); p.value = '{CO}'; p.dispatchEvent(new Event('change', {{bubbles: true}})); p.closest('dialog').style.transform = 'translateX(100px)'"}),
    'br_edit': ('k', f'/admin/classes/learner/{L5}/edit', ['input[name=email]', 'input[name=phone]', 'form .cx-btn.go'], {'h': 760, 'main': True}),
    'br_login': ('o', '/login', ['a[href*="/forgot"]'], {'h': 760}),
    'br_forgot': ('o', '/forgot', ['input[type=email]', 'form .btn'], {'h': 760}),
    'br_moved': ('k', '/admin/classes/approvals?tab=moved', ['.cx-tabs a.on', 'button[value=moved_ok]'], {'h': 480, 'main': True}),
    'br_today': ('k', '/admin/classes?branch=桃園站前校', ['.cx-daynav', 'select[name=branch]', f'.cx-rl-r[href*="/roll/{CO}"]'], {'h': 520, 'main': True}),
    'br_roll': ('k', f'/admin/classes/roll/{CO}', ['#rollform li:not(.done) .pick', '#go', '#go-absent', '#rollform button.cx-link[onclick*="\'cancel\'"]'],
                {'h': 860, 'main': True, 'click': ['#rollform li:not(.done) input[name=lid]'], 'hide': '#handouts'}),
    'br_walkin': ('k', f'/admin/classes/roll/{CO}', ['#wk-q', '#walkin .cx-check', '#wk-go'],
                  {'h': 420, 'main': True, 'top': '#walkin', 'gap': 20, 'type': ('#wk-q', '示範學員五'), 'after': '#wk-s button', 'hide': '#legacy', 'js': "document.querySelector('#walkin .cx-check input').checked = true"}),
    'br_leave': ('k', '/admin/classes/leaves', ['#lv-q', '#lv-a', '#lv-b', '#lv-go'], {'h': 620, 'main': True}),
    'br_visit': ('k', '/admin/classes/visitors', ['#vn-open', '.cx-tabs a[href$="/pplus"]'], {'h': 480, 'main': True}),
    'br_kind': ('k', '/admin/classes/visitors', ['.vn-list a[href*="/visitors"]', '.vn-list a[href*="/pplus"]'], {'h': 480, 'main': True, 'click': ['#vn-open'], 'js': "document.getElementById('vn-dlg').style.transform = 'translateX(100px)'"}),
    'br_promo': ('k', '/admin/classes/promos', ['#pm', '.cx-head button.cx-btn'], {'h': 520, 'main': True}),
    'br_new': ('k', '/admin/classes/student-numbers', ['#sn-n', '#sn-pl', 'form .cx-btn.go'], {'h': 1000, 'main': True}),
    'br_sign': ('k', f'/admin/classes/agreements/{AGR}', ['#agr-link .cx-btn', '.cx-acts a[href*="print"]', '.cx-acts [data-paper]'], {'h': 420, 'main': True}),
    'br_paper': ('k', f'/admin/classes/agreements/{AGR}', ['#paper input[name=day]', '#paper input[name=file]', '#paper .cx-btn.go'],
                 {'h': 520, 'main': True, 'click': ['.cx-acts [data-paper]'], 'js': f"document.querySelector('#paper input[name=day]').value = '{T.isoformat()}'; document.activeElement.blur(); document.getElementById('paper').style.transform = 'translateX(100px)'"}),
    'staff_done': ('w', f'/admin/students/{SID}', ['.actions .btn', '.actions a.btn.ghost'], {'h': 330, 'top': '.actions', 'gap': 210, 'main': True}),
}
OVERLAY = """(sels) => {
  const vw = innerWidth, vh = innerHeight, pad = 6, boxes = [], miss = [];
  sels.forEach((s, i) => {
    const el = [...document.querySelectorAll(s)].find(e => { const r = e.getBoundingClientRect(); return r.width > 4 && r.height > 4 && r.bottom > 0 && r.top < vh; });
    if (!el) { miss.push(s); return; }
    const r = el.getBoundingClientRect();
    const tabs = document.querySelector('.as-tabs'), low = tabs && !tabs.contains(el) && tabs.offsetHeight ? tabs.getBoundingClientRect().top - 4 : vh - 4;   // 不要圈到下方分頁列
    const x = Math.max(4, r.left - pad), y = Math.max(4, r.top - pad);
    boxes.push({n: i + 1, x, y, w: Math.min(vw - 4, r.right + pad) - x, h: Math.min(low, r.bottom + pad) - y});
  });
  const R = 14, c = getComputedStyle(document.documentElement), ring = c.getPropertyValue('--cta').trim(), ink = c.getPropertyValue('--primary').trim();
  const d = document.createElement('div');
  d.style.cssText = 'position:fixed;inset:0;z-index:2147483000;pointer-events:none;width:auto;height:auto;margin:0;padding:0;border:0;background:none;overflow:hidden';
  d.innerHTML = `<svg width="${vw}" height="${vh}" style="position:absolute;inset:0"><defs><mask id="gsm"><rect width="100%" height="100%" fill="#fff"/>${
    boxes.map(b => `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="${R}" fill="#000"/>`).join('')}</mask></defs>
    <rect width="100%" height="100%" fill="rgb(31,29,26)" fill-opacity=".38" mask="url(#gsm)"/>${
    boxes.map(b => `<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="${R}" fill="none" stroke="${ring}" stroke-width="4"/>`).join('')}${
    boxes.map(b => { const cx = Math.min(vw - 17, Math.max(17, b.x - 4)), cy = Math.max(17, b.y - 3);
      return `<circle cx="${cx}" cy="${cy}" r="15" fill="${ink}" stroke="#fff" stroke-width="2.5"/><text x="${cx}" y="${cy + 6}" text-anchor="middle" font-family="Arial" font-size="17" font-weight="bold" fill="#fff">${b.n}</text>`; }).join('')}</svg>`;
  d.popover = 'manual';                 // 放進最上層，才會蓋在小視窗（dialog）上面
  document.body.appendChild(d);
  d.showPopover();
  return miss;
}"""


def main():
    from PIL import Image
    from playwright.sync_api import sync_playwright
    port = 5078
    threading.Thread(target=lambda: app.run(port=port, threaded=True), daemon=True).start()
    time.sleep(1.5)
    base = f'http://127.0.0.1:{port}'
    os.makedirs(OUT, exist_ok=True)
    names = sys.argv[1:] or list(SHOTS)
    bad = 0
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get('CHROME', '/usr/bin/google-chrome'))
        for name in names:
            who, url, sels, o = SHOTS[name]
            OPEN[0] = name.startswith(('cls_', 'br_')) or name == 'staff_list'      # 學員審核開通在排課選課的選單裡
            phone = who not in 'wk'
            if name == 'cls_leave':               # 只有時間制、不限堂數的方案能請假：暫時加一個
                with classes.Tx() as cc:
                    pid = next(q['id'] for q in cc.execute('SELECT id, name FROM plans WHERE active=1') if '雙語密集' in q['name'])
                    before = {q['id'] for q in cc.execute('SELECT id FROM cards')}
                    classes.give_plan(cc, lid, pid, T, by='示範')
            ctx = b.new_context(viewport={'width': 390 if phone else 1180, 'height': o.get('h', 780)}, device_scale_factor=2 if phone else 1.5,
                                is_mobile=phone, has_touch=phone, reduced_motion='reduce', locale='zh-TW')
            c = {'s': client, 'w': staff, 'k': taoyuan}.get(who)
            if c:
                ctx.add_cookies([{'name': 'session', 'value': c.get_cookie('session').value, 'url': base}])
            pg = ctx.new_page()
            pg.goto(base + url)
            pg.wait_for_timeout(700)
            for sel in o.get('click', []):
                pg.locator(sel).first.click()
                pg.wait_for_timeout(1200)
            if o.get('type'):                     # 打字搜尋後點選結果
                pg.locator(o['type'][0]).press_sequentially(o['type'][1])
                pg.wait_for_timeout(900)
                pg.locator(o['after']).first.click()
            if o.get('hide'):
                pg.add_style_tag(content=o['hide'] + ' { display: none !important }')
            pg.add_style_tag(content='.ui-toast { display: none !important }')      # 開發環境沒有語音，不要拍到提示
            if o.get('js'):
                pg.evaluate(o['js'])
                pg.wait_for_timeout(300)
            if o.get('top'):
                pg.evaluate('([s, d]) => { const e = document.querySelector(s); scrollTo(0, e.getBoundingClientRect().top + scrollY - d) }',
                            [o['top'], o.get('gap', 260)])
                pg.wait_for_timeout(300)
            miss = pg.evaluate(OVERLAY, sels) if sels else []
            im = Image.open(io.BytesIO(pg.screenshot())).convert('RGB')
            if o.get('main'):
                x = pg.evaluate("document.querySelector('.main').getBoundingClientRect().left") * im.width / 1180
                im = im.crop((int(x), 0, im.width, im.height))
            im.resize((780, im.height * 780 // im.width) if phone else (1500, im.height * 1500 // im.width)).save(
                os.path.join(OUT, name + '.webp'), quality=80, method=6)
            bad += len(miss)
            print(('✗ ' if miss else '✓ ') + name, im.size, '找不到：' + '、'.join(miss) if miss else '')
            ctx.close()
            if name == 'cls_leave':
                with classes.Tx() as cc:
                    for q in [q['id'] for q in cc.execute('SELECT id FROM cards').fetchall() if q['id'] not in before]:
                        cc.execute('UPDATE cards SET active=0 WHERE id=?', (q,))
        b.close()
    sys.exit(bool(bad))


if __name__ == '__main__':
    main()
