"""用資料複本模擬「每一位學員」的扣課與學生功能（2026-12-26 使用者搬完舊系統後要求「測試模擬扣課跟所有學生有關的功能」）。

用法：python tools/simulate_learners.py 資料夾 [--part 1/3] [--limit N] [--no-pages] [--make N]

- 資料夾裡要有 quiz.db、classes.db 的複本（在主機上用 sqlite 的 .backup 複製到暫存資料夾）。程式再複製一份到自己的暫存資料夾才開始改，
  **不會動到正式資料**，也不寄信、不連外部網路
- 每位學員都跑：①後台點名報到扣堂 → 重複報到擋下 → 取消補回 ②標缺課扣堂 → 學生雲端補課另外扣一次
  ③連續扣到堂數用完會擋下、不會變成負數 ④學生自己選課、退選、不能選方案外的課 ⑤申請請假、核准後期限延長
  ⑥雲端課程扣堂、48 小時內重看不扣、過期再扣 ⑦學生端與後台每一頁打得開、堂數顯示正確
- 結果只印學員編號，不印姓名、電話。「待處理」不是程式錯誤，是資料要人看的（例如選了課但方案沒有那一科）
- --part 1/3：學員分成三份只跑第一份，可以同時開三個一起跑（各用各的複本）
- --make N：沒有真實資料時，先在複本裡造 N 位學員（開發環境測這支程式用）
"""
import argparse
import collections
import json
import os
import random
import shutil
import smtplib
import sys
import tempfile
import time
from datetime import timedelta

ap = argparse.ArgumentParser()
ap.add_argument('folder')
ap.add_argument('--limit', type=int, default=0)
ap.add_argument('--part', default='1/1')
ap.add_argument('--no-pages', action='store_true')
ap.add_argument('--make', type=int, default=0)
args = ap.parse_args()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.abspath(args.folder)
sys.path.insert(0, ROOT)
os.chdir(ROOT)

tmp = tempfile.mkdtemp(prefix='simulate_learners_')
os.chmod(tmp, 0o700)
for f in ('quiz.db', 'classes.db'):
    shutil.copy(os.path.join(SRC, f), os.path.join(tmp, f))
os.environ['QUIZ_DB_URI'] = 'sqlite:///' + os.path.join(tmp, 'quiz.db').replace('\\', '/')


def _blocked(*a, **k):
    raise OSError('模擬測試不寄信')


smtplib.SMTP = smtplib.SMTP_SSL = _blocked

# 所有存在 instance 的東西（打卡區、協議書、操作紀錄…）都改到暫存資料夾
import flask  # noqa: E402
_FlaskInit = flask.Flask.__init__


def _init(self, *a, **k):
    k['instance_path'] = tmp
    _FlaskInit(self, *a, **k)


flask.Flask.__init__ = _init

import classes  # noqa: E402
import app as site  # noqa: E402
import accounts  # noqa: E402
import admin  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

app, db, Student = site.app, site.db, site.Student
app.config['TESTING'] = False
app.config['PROPAGATE_EXCEPTIONS'] = False
DB = os.path.join(tmp, 'classes.db')
if os.path.abspath(classes.db_path()) != DB or not app.instance_path.startswith(tmp):
    sys.exit('資料庫沒有指到複本，停止')
admin_file = os.path.join(tmp, 'admin.json')
admin._admin_file = lambda: admin_file
admin.log_action = lambda action, target='': None
with open(admin_file, 'w', encoding='utf-8') as fh:
    json.dump({'users': {'boss': dict(name='模擬', role='admin', owner=True, password_hash=generate_password_hash('x' * 10), active=True,
                                      version='v', must_change=False, created_at='2026-12-01', last_login='')}}, fh)

q, q1, Tx = classes.q, classes.q1, classes.Tx
T = classes.today()
bugs, todo, count = [], [], collections.Counter()


def bug(kind, what):
    bugs.append((kind, what))


def ok(cond, kind, what):
    count[kind] += 1
    if not cond:
        bug(kind, what)
    return cond


boss = app.test_client()
with boss.session_transaction() as s:
    s.update(admin_user='boss', admin='v', admin_at=time.time(), admin_csrf='tok')


def bpost(url, **data):
    r = boss.post(url, data=dict(data, csrf='tok'))
    ok(r.status_code in (200, 302), '後台送出', f'{url} → {r.status_code}')
    return r


# ---- 準備：造測試學員（選用）、每位學員都有學生帳號、學生端開放 ----
if args.make:
    rnd = random.Random(7)
    plans = [r['id'] for r in q('SELECT id FROM plans WHERE active=1')]
    with app.test_request_context():
        for i in range(args.make):
            with Tx() as c:
                lid = c.execute("INSERT INTO learners (student_no, name, branch, status, created_at, created_by) VALUES (?,?,?,?,?,?)",
                                (f'SIM{i:04d}', f'模擬{i}', '台北站前校', 'active', classes.now_str(), '模擬')).lastrowid
                for p in rnd.sample(plans, rnd.choice([1, 1, 2])):
                    classes.give_plan(c, lid, p, T - timedelta(days=rnd.choice([5, 60, 200])), gift=rnd.choice([0, 0, 3]),
                                      gift_cloud=rnd.choice([0, 0, 4]))
            allowed = classes.subject_ids_of_learner(lid)
            cos = [x for x in classes.all_courses() if x['subject_id'] in allowed and x['state'] == 'on' and x['modes']]
            with Tx() as c:
                for x in rnd.sample(cos, min(3, len(cos))):
                    classes.enroll(c, lid, x['id'], x['modes'][0], by='模擬')
                c.execute('UPDATE enrollments SET created_at=? WHERE learner_id=?', (f'{T - timedelta(days=30)} 10:00', lid))
    with Tx() as c:
        for x in classes.subjects(True):
            c.execute('INSERT INTO cloud_videos (subject_id, ep, title, kind, url, active) VALUES (?,1,?,?,?,1)',
                      (x['id'], '模擬', 'link', 'https://www.youtube.com/watch?v=aaaaaaaaaaa'))
with app.app_context():
    for l in q("SELECT * FROM learners WHERE status<>'demo'"):
        st = db.session.get(Student, l['student_id']) if l['student_id'] else None
        if not st:
            st = Student(token=f"sim-{l['id']}", name=l['name'], status='active', email=f"sim{l['id']}@example.invalid",
                         campus=classes.campus_of(l['branch']) or '', access='{}')
            db.session.add(st)
            db.session.flush()
            with Tx() as c:
                c.execute('UPDATE learners SET student_id=? WHERE id=?', (st.id, l['id']))
        st.password_hash = st.password_hash or 'x'
    db.session.commit()
    tags = {s.id: accounts.pw_tag(s) for s in Student.query.all()}
with Tx() as c:
    c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('open', '1')")
BASE = os.path.join(tmp, 'baseline.db')


def save():
    src = classes.conn()
    src.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    src.close()
    shutil.copy(DB, BASE)


def restore():
    for x in ('-wal', '-shm', '-journal'):
        if os.path.exists(DB + x):
            os.remove(DB + x)
    shutil.copy(BASE, DB)


save()
learners = [dict(r) for r in q("SELECT * FROM learners WHERE status<>'demo' ORDER BY id")]
PART, PARTS = map(int, args.part.split('/'))
learners = learners[PART - 1::PARTS]
if args.limit:
    learners = learners[:args.limit]
IDS = {l['id'] for l in learners}
SID = {l['id']: l['student_id'] for l in learners}
smap = classes.subject_map()
print(f'學員 {len(learners)} 位（啟用中 {sum(l["status"] == "active" for l in learners)}）', flush=True)


def snap(lid, c=None):
    """學員所有方案卡的堂數：{卡: ({語言: (總, 剩)}, {科目: 已上}, 贈送雲端已用, 結束日)}。"""
    own = c is None
    c = c or classes.conn()
    out = {}
    for card in c.execute('SELECT * FROM cards WHERE learner_id=?', (lid,)).fetchall():
        subs = c.execute('SELECT * FROM card_subjects WHERE card_id=?', (card['id'],)).fetchall()
        out[card['id']] = ({g['key']: g['left'] for g in classes.group_pools(c, card, subs)},
                           {x['subject_id']: x['used'] or 0 for x in subs if x['used'] or not x['lent']},
                           card['gift_cloud_used'] or 0, card['end_date'])
    if own:
        c.close()
    return out


def diff(a, b):
    """兩次之間：(改變的卡, 已上堂數增加, 剩餘堂數減少, 贈送雲端課增加)。"""
    ch = [k for k in b if a.get(k) != b[k]]
    used = sum(sum(b[k][1].values()) - sum(a[k][1].values()) for k in ch)
    left = sum(sum(a[k][0].values()) - sum(b[k][0].values()) for k in ch)
    return ch, used, left, sum(b[k][2] - a[k][2] for k in ch)


def att(lid, cid, day):
    return q1('SELECT * FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND cancelled_at IS NULL', (lid, cid, day.isoformat()))


def charged(kind, tag, before, after, a):
    """這筆扣堂對不對：只動一張卡、已上堂數加上應扣的堂數、限堂數的剩餘也少同樣堂數。"""
    ch, used, left, _g = diff(before, after)
    n = a['deducted'] or 0
    ok(used == n and left in ((n,) if a['subject_id'] and limited(a) else (0,)) and len(ch) == (1 if n else 0) and (not n or ch == [a['card_id']]),
       kind, f'{tag}：應扣 {n}，已上 +{used}、剩餘 -{left}、動到 {len(ch)} 張方案')


def limited(a):
    c = classes.conn()
    r = c.execute('SELECT quota FROM card_subjects WHERE card_id=? AND subject_id=?', (a['card_id'], a['subject_id'])).fetchone()
    name = c.execute('SELECT plan_name FROM cards WHERE id=?', (a['card_id'],)).fetchone()['plan_name']
    c.close()
    return bool(r) and r['quota'] is not None and not classes.is_timed(name)


courses = [co for co in classes.all_courses() if co['active']]


def nearest(co, step):
    for i in range(0 if step > 0 else 1, 15):
        d = T + timedelta(days=i * step)
        if classes.runs_on(co, d) and not classes.suspended(co['id'], d):
            return d
    return None


def section(name):
    restore()
    print(f'{time.strftime("%H:%M:%S")} {name}', flush=True)


# ---- ① 報到、重複報到、取消 ----
section('① 點名報到、取消')
for co in courses:
    day = nearest(co, 1)
    lids = [r['id'] for r in classes.roster(co['id']) if r['id'] in IDS and day and not att(r['id'], co['id'], day)]
    if not lids:
        continue
    url = f"/admin/classes/roll/{co['id']}"
    ok(boss.get(f'{url}?day={day}').status_code == 200, '點名頁', f"課程 {co['id']}")
    before = {x: snap(x) for x in lids}
    bpost(url, action='checkin', day=day, lid=lids)
    mid = {}
    for x in lids:
        a, mid[x] = att(x, co['id'], day), snap(x)
        if a:
            ok((a['deducted'] or 0) == (co['deduct'] or 0), '報到扣堂', f"學員 {x} 課程 {co['id']}：扣 {a['deducted']} 堂，課程設定 {co['deduct']}")
            charged('報到扣堂', f"學員 {x} 課程 {co['id']}", before[x], mid[x], a)
        else:
            ok(mid[x] == before[x], '擋下時不扣堂', f"學員 {x} 課程 {co['id']}")
            c = classes.conn()
            why = classes.usable_card(c, x, co['subject_id'], day, co['deduct'])[1]
            c.close()
            todo.append((why, x, co['id'], co['subject'], str(day)))
    bpost(url, action='checkin', day=day, lid=lids)
    for x in lids:
        ok(snap(x) == mid[x], '重複報到不重複扣', f"學員 {x} 課程 {co['id']}")
        a = att(x, co['id'], day)
        if a:
            bpost(url, action='cancel', day=day, att=a['id'])
            ok(diff(before[x], snap(x))[0] == [] and not att(x, co['id'], day), '取消報到補回', f"學員 {x} 課程 {co['id']}")

# ---- ② 缺課扣堂、學生雲端補課另外扣一次 ----
section('② 缺課與雲端補課')


def student(lid):
    c = app.test_client()
    with c.session_transaction() as s:
        s.update(student_id=SID[lid], student_pw=tags[SID[lid]], cls_csrf='stok')
    return c


for co in courses:
    day = nearest(co, -1)
    # 選課日之前的課學生端不列雲端補課，不算
    lids = [r['id'] for r in classes.roster(co['id']) if r['id'] in IDS and day and (r['since'] or '')[:10] <= str(day)
            and not att(r['id'], co['id'], day)]
    if not lids:
        continue
    before = {x: snap(x) for x in lids}
    bpost(f"/admin/classes/roll/{co['id']}", action='absent', day=day, lid=lids)
    for x in lids:
        a, now = att(x, co['id'], day), snap(x)
        if not a:
            ok(now == before[x], '擋下時不扣堂', f"學員 {x} 課程 {co['id']} 缺課")
            continue
        charged('缺課扣堂', f"學員 {x} 課程 {co['id']}", before[x], now, a)
        r = student(x).post(f'/classes/{SID[x]}/makeup', data=dict(csrf='stok', course=co['id'], day=day))
        b = classes.q1("SELECT * FROM attendance WHERE learner_id=? AND course_id=? AND day=? AND mode=? AND cancelled_at IS NULL", (x, co['id'], str(day), classes.MAKEUP_MODE))
        if b:
            charged('缺課後雲端補課另外扣堂', f"學員 {x} 課程 {co['id']} {day}", now, snap(x), b)
        else:
            ok(r.status_code == 302 and snap(x) == now, '補課擋下時不扣堂', f"學員 {x} 課程 {co['id']} {day}：{r.status_code}")

# ---- ③ 扣到用完 ----
section('③ 扣到堂數用完')


class Undo(Exception):
    pass


with app.test_request_context():
    for l in learners:
        lid = l['id']
        for card in classes.cards_of(lid):
            if card['state'] not in ('on', 'makeup'):
                continue
            seen = set()
            for sub in card['subjects']:
                grp = smap[sub['subject_id']]['grp'] or ''
                free = sub['quota'] is None
                if (grp, free) in seen:
                    continue
                seen.add((grp, free))
                try:
                    with Tx() as c:
                        a0, n, why = snap(lid, c), 0, ''
                        while n < (5 if free else 500):
                            good, why = classes.check_in(c, lid, dict(id=-1 - n, name='模擬', subject_id=sub['subject_id'], deduct=2), T, '線上')
                            if not good:
                                break
                            n += 1
                        a1 = snap(lid, c)
                        _ch, used, left, _g = diff(a0, a1)
                        tag = f"學員 {lid} 方案 {card['id']} {sub['name']}"
                        ok(used == 2 * n, '扣到用完', f'{tag}：報到 {n} 次、已上 +{used}')
                        if free:
                            ok(n == 5 or '停課補課' in why, '不限堂數不擋', f'{tag}：{why}')
                        else:
                            ok(all(v >= 0 or v == a0[k][0][g] for k in a1 for g, v in a1[k][0].items()), '堂數不會變負數', tag)
                            unlimited_other = left < used
                            ok(unlimited_other or a1[card['id']][0].get(grp, 0) < 2, '用完才擋', f'{tag}：剩 {a1[card["id"]][0]} 就擋（{why}）')
                        raise Undo
                except Undo:
                    pass
        for k, v in snap(lid).items():
            for g, n in v[0].items():
                if n < 0:
                    todo.append(('剩餘堂數是負數', lid, 0, g or '其他', str(n)))

# ---- ④ 選課、退選 ----
section('④ 學生選課、退選')
all_cos = classes.all_courses()
for l in learners:
    lid, sid = l['id'], SID[l['id']]
    cur = {e['id']: e['mode'] for e in classes.enrolled(lid)}
    allowed = classes.subject_ids_of_learner(lid)
    homes = classes.pick_branches(classes.learner(lid))
    base = {f'c_{k}': v for k, v in cur.items()}
    can = bad = None
    for co in all_cos:
        if co['state'] not in ('on', 'soon') or co['id'] in cur:
            continue
        modes = classes.pickable_modes(co, homes)
        if co['subject_id'] in allowed and modes and not can:
            can = (co['id'], modes[0])
        if co['subject_id'] not in allowed and not bad:
            bad = (co['id'], co['modes'][0] if co['modes'] else '線上')
    cl, url = student(lid), f'/classes/{sid}/pick'
    now = lambda: {e['id']: e['mode'] for e in classes.enrolled(lid)}
    if can:
        cl.post(url, data=dict(base, csrf='stok', **{f'c_{can[0]}': can[1]}))
        ok(now() == {**cur, can[0]: can[1]}, '學生加選', f'學員 {lid} 課程 {can[0]}')
        cl.post(url, data=dict(base, csrf='stok'))
        ok(now() == cur, '學生退選', f'學員 {lid} 課程 {can[0]}')
    elif l['status'] == 'active' and allowed:
        todo.append(('方案有效但沒有可加選的課', lid, 0, '', ''))
    if bad:
        cl.post(url, data=dict(base, csrf='stok', **{f'c_{bad[0]}': bad[1]}))
        ok(now() == cur, '方案外的課不能選', f'學員 {lid} 課程 {bad[0]}')

# ---- ⑤ 請假 ----
section('⑤ 請假與核准')
for l in learners:
    lid, sid = l['id'], SID[l['id']]
    cards = classes.cards_of(lid)
    ok_cards = classes.leave_open(cards, student=True)      # 學生自己申請只看時間制、不限堂數的方案
    mn = classes.leave_range(ok_cards)[0]
    mx = max([x['leave_left'] for x in ok_cards] or [0])      # 合計上限扣掉請過的，還剩幾天
    s0 = T + timedelta(days=1)
    cl = student(lid)
    n0 = q1('SELECT COUNT(*) n FROM leaves WHERE learner_id=?', (lid,))['n']
    send = lambda n: cl.post(f'/classes/{sid}/leave', data=dict(csrf='stok', start=s0, end=s0 + timedelta(days=n - 1), reason='模擬'))
    cnt = lambda: q1('SELECT COUNT(*) n FROM leaves WHERE learner_id=?', (lid,))['n'] - n0
    send((mx or 7) + 1)
    ok(cnt() == 0, '超過上限或未開放不能請假', f'學員 {lid}')
    if not mx:
        continue
    n = max(mn, 7)
    if mx < n:      # 剩餘不足一次最少天數
        continue
    if q1("SELECT 1 FROM leaves WHERE learner_id=? AND status IN ('pending','approved') AND start<=? AND end>=?",
          (lid, (s0 + timedelta(days=n)).isoformat(), s0.isoformat())):
        continue
    send(n)
    if not ok(cnt() == 1, '學生申請請假', f'學員 {lid} {n} 天'):
        continue
    send(n)
    ok(cnt() == 1, '重疊日期不能再請', f'學員 {lid}')
    lv = q1('SELECT * FROM leaves WHERE learner_id=? ORDER BY id DESC LIMIT 1', (lid,))
    want = {x['id']: (classes.pdate(x['end_date']) + timedelta(days=min(n, x['leave_left']))).isoformat()
            if x['leave_always'] and x['end_date'] and x['end_date'] >= s0.isoformat() else x['end_date'] for x in cards}
    bpost('/admin/classes/leaves', id=lv['id'], action='approve')
    got = {x['id']: x['end_date'] for x in classes.cards_of(lid)}
    ok(got == want, '核准後期限延長', f'學員 {lid} {n} 天')

# ---- ⑥ 雲端課程 ----
section('⑥ 雲端課程')
allv = classes.cloud_videos()
for l in learners:
    lid, sid = l['id'], SID[l['id']]
    seen = classes.cloud_subjects_for(lid)
    can = [v for v in allv if (seen is None or v['subject_id'] in seen) and not (v['pull'] or '').startswith('ing:')
           and not q1('SELECT 1 FROM cloud_views WHERE learner_id=? AND video_id=?', (lid, v['id']))]
    no = next((v for v in allv if seen is not None and v['subject_id'] not in seen), None)
    cl = student(lid)
    if no:
        ok(cl.get(f"/classes/{sid}/cloud/{no['id']}").status_code == 404, '方案外的影片看不到', f"學員 {lid} 影片 {no['id']}")
    done = set()
    for v in can:
        if v['subject_id'] in done:
            continue
        done.add(v['subject_id'])
        url, cost = f"/classes/{sid}/cloud/{v['id']}", classes.cloud_cost(v)
        watch = lambda: cl.post(url, data=dict(csrf='stok'))
        view = lambda: q1('SELECT * FROM cloud_views WHERE learner_id=? AND video_id=?', (lid, v['id']))
        a0 = snap(lid)
        r = watch()
        a1, w = snap(lid), view()
        _ch, used, left, gift = diff(a0, a1)
        ok(r.status_code == 302, '雲端課程', f"學員 {lid} 影片 {v['id']}：{r.status_code}")
        if not w:
            ok(a1 == a0, '擋下時不扣堂', f"學員 {lid} 影片 {v['id']}")
            count['雲端：堂數不足或無方案而擋下'] += 1
            continue
        right = {0: (0, 0, 0), 1: (cost, cost, 0), 2: (0, 0, cost)}[w['counted']]
        ok((used, left, gift) == right, '雲端課程扣堂', f"學員 {lid} 影片 {v['id']}：應扣 {right}，實扣 {(used, left, gift)}")
        watch()
        ok(snap(lid) == a1, '48 小時內重看不扣', f"學員 {lid} 影片 {v['id']}")
        ok(cl.get(url).status_code == 200, '雲端課程頁', f"學員 {lid} 影片 {v['id']}")
        if w['counted']:
            with Tx() as c:
                c.execute("UPDATE cloud_views SET until='2020-01-01 00:00' WHERE id=?", (w['id'],))
            watch()
            again = diff(a1, snap(lid))
            fresh = view()['until'] > '2021'
            ok((again[1] + again[3] == cost) if fresh and view()['counted'] else again[1] + again[3] == 0, '過期重看再扣', f"學員 {lid} 影片 {v['id']}：{again}")

# ---- ⑦ 每一頁 ----
slow = []
if not args.no_pages:
    section('⑦ 學生端與後台每一頁')

    def page(cl, url, tag, has=()):
        t = time.time()
        r = cl.get(url)
        slow.append((round(time.time() - t, 2), tag))
        hops = 0
        while r.status_code == 302 and hops < 3 and '/login' not in r.headers['Location']:
            r = cl.get(r.headers['Location'])
            hops += 1
        if ok(r.status_code == 200, '頁面打得開', f'{tag} → {r.status_code} {r.headers.get("Location", "")}'):
            html = r.get_data(as_text=True)
            for x in has:
                ok(str(x) in html, '頁面堂數顯示', f'{tag} 沒有顯示 {x}')
        r.close()

    for l in learners:
        lid, sid = l['id'], SID[l['id']]
        cl = student(lid)
        cards = [x for x in classes.cards_of(lid) if x['state'] in ('on', 'makeup')]
        lefts = {g['left'] for x in cards for g in x['groups']}
        page(cl, f'/dashboard/{sid}', f'學員 {lid} 主頁')
        for p in ('', '/profile', '/profile/plans', '/profile/weekly', '/profile/hist', '/profile/me', '/month', '/month/print', '/pick', '/cloud'):
            page(cl, f'/classes/{sid}{p}', f'學員 {lid} 學生端{p or "/課程"}', lefts if p == '/profile/plans' else ())
        for e in classes.enrolled(lid):
            page(cl, f"/classes/{sid}/course/{e['id']}", f"學員 {lid} 課堂資訊 {e['id']}")
        page(boss, f'/admin/classes/learner/{lid}', f'學員 {lid} 後台學員頁', lefts)
        page(boss, f'/admin/classes/learner/{lid}/edit', f'學員 {lid} 後台修改')
        for x in classes.cards_of(lid):
            page(boss, f"/admin/classes/learner/{lid}/card/{x['id']}", f"學員 {lid} 方案編輯 {x['id']}")
    others = [i for i in SID.values()][1:4]
    for i in others:
        r = student(learners[0]['id']).get(f'/classes/{i}/profile')
        ok(r.status_code != 200, '看不到別人的資料', f'學生帳號 {i} → {r.status_code}')
    others_pages = PART == 1      # 和學員無關的頁面只要一份跑
    pages = -(-q1("SELECT COUNT(*) n FROM learners WHERE status<>'demo'")['n'] // classes.LEARNERS_PER_PAGE)
    for i in range(1, pages + 1) if others_pages else ():
        page(boss, f'/admin/classes/learners?status=&page={i}', f'學員列表第 {i} 頁')
    for p in ('', '/signsheets', '/attendance', '/leaves', '/suspensions', '/breaks', '/stop-records', '/month', '/month?view=table', '/cloud',
              '/legacy', '/approvals', '/plans', '/subjects', '/settings', '/agreements') if others_pages else ():
        page(boss, f'/admin/classes{p}', f'後台 {p or "/課程報到"}')
    for co in courses if others_pages else ():
        page(boss, f"/admin/classes/course/{co['id']}", f"後台課程 {co['id']}")
        d = nearest(co, 1)
        if d:
            page(boss, f"/admin/classes/roll/{co['id']}/print?day={d}", f"點名單 {co['id']}")
            page(boss, f"/admin/classes/sign/{co['id']}?day={d}", f"簽到表 {co['id']}")

# ---- 結果 ----
print('\n檢查次數')
for k, n in sorted(count.items()):
    print(f'  {k}：{n}')
print(f'\n待處理（資料要人看的，不是程式錯誤）：{len(todo)} 筆')
for why, rows in sorted(collections.Counter(x[0] for x in todo).items()):
    print(f'  {why}：{rows} 筆、{len({x[1] for x in todo if x[0] == why})} 位學員')
with open(os.path.join(SRC, f'simulate_todo_{PART}.json'), 'w', encoding='utf-8') as fh:
    json.dump(todo, fh, ensure_ascii=False, indent=0)
if slow:
    print('\n最慢的頁面（秒）：', sorted(slow, reverse=True)[:8])
print(f'\n有問題：{len(bugs)} 項')
for k, n in collections.Counter(b[0] for b in bugs).items():
    print(f'  {k}：{n}')
    for x in [b[1] for b in bugs if b[0] == k][:12]:
        print('    -', x)
shutil.rmtree(tmp, ignore_errors=True)
print('全部通過' if not bugs else '有問題，請看上面')
sys.exit(1 if bugs else 0)
