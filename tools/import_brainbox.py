"""把舊系統（BrainBox）讀出來的學員資料搬進排課選課系統（2026-12-23 使用者要求「全部搬，所有資料」）。

資料由櫃台電腦桌面 old-system-export 的程式逐頁讀取，含個資、不進 git；複製到主機後執行，搬完就把那份複本刪掉：

    /opt/quiz-system/venv/bin/python tools/import_brainbox.py 資料夾                # 試算：不寫入，列出結果與需要確認的
    /opt/quiz-system/venv/bin/python tools/import_brainbox.py 資料夾 --apply        # 寫入（先備份 instance/classes.db）
    … --only 87,102     只搬這幾位（舊系統的學員編號）
    … --main 415,352    同一個人在舊系統有兩筆、兩筆都有方案時，指定用哪一筆的方案（另一筆只搬紀錄）
    … --both 434        同一個人兩筆的方案都要搬（填其中一筆）
    … --no-email 823    信箱（與學號）和新系統別的學員重複，留白搬進來，原本的寫在匯入紀錄
    … --names           報告列出姓名（預設只列舊系統編號，不把個資印出來）

資料夾要有 full/<id>.json、lookups/（courses_all、saas_plans、saas_plans_subjects）、attendance/（records_*、suspensions）、rights/（權益書檔案）。

規則：
- 學員用電子郵件或學號加姓名比對；信箱或學號相同但姓名不同、舊系統裡同信箱（或同學號）有好幾筆的不搬，列出來請使用者決定
- 舊系統裡同一個人（姓名、電話相同）有兩筆：只有一筆有方案就用那一筆、另一筆的紀錄併進來；兩筆都有方案的等使用者決定
- 新系統已經有人工加過方案的學員：只補空白的基本資料、報到與紀錄，**不動方案、堂數與選課**，方案差異列出來核對
- 方案卡：期間照舊系統（已含延長的天數），堂數＝舊系統現在的剩餘堂數（學員沒有單獨設定的科目用方案預設值；空白＝不限），已上從 0 起算
- 可以重複執行（正式切換那天再跑一次更新堂數）：搬過來的方案還沒在新系統扣過堂、也沒被改過的重建，用過或改過的不動並列出來
- 報到紀錄寫進 attendance（不綁方案卡，不會再扣堂）；對不到課程的寫進舊系統紀錄。變更紀錄、服務紀錄都進 old_logs，只供查閱
"""
import argparse
import collections
import glob
import html
import json
import os
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone

ORIGIN = 'BrainBox'
BY = '系統（舊系統搬移）'
TW = timezone(timedelta(hours=8))
WEEKDAYS = ['MONDAY', 'TUESDAY', 'WEDNESDAY', 'THURSDAY', 'FRIDAY', 'SATURDAY', 'SUNDAY']
ONLINE = '線上'
STATUS = {'ACTIVE': 'active', 'PENDING': 'paused', 'INACTIVE': 'left', 'REJECTED': 'left'}
STATUS_NAME = {'PENDING': '待審核', 'INACTIVE': '停用', 'REJECTED': '已退回'}

# 變更紀錄的分類（classes.LOG_CATS 的代號）與顯示名稱
CAT = {'HOURS_DEDUCTION': 'charge', 'HOURS_ADJUSTMENT': 'quota', 'PLAN_CHANGE': 'plan', 'MAKEUP_ADJUSTMENT': 'makeup',
       'MANUAL_EDIT': 'data', 'STATUS_CHANGE': 'status', 'COURSE_TRANSFER': 'course'}
CAT_NAME = {'HOURS_DEDUCTION': '扣堂', 'HOURS_ADJUSTMENT': '堂數調整', 'PLAN_CHANGE': '方案', 'MAKEUP_ADJUSTMENT': '補課',
            'MANUAL_EDIT': '資料異動', 'STATUS_CHANGE': '狀態變更', 'COURSE_TRANSFER': '課程異動'}
OP_NAME = {'INPERSON_CLASS_DEDUCTION': '實體課扣堂', 'ONLINE_CLASS_DEDUCTION': '線上課扣堂', 'CLOUD_MAKEUP_DEDUCTION': '雲端補課扣堂',
           'SUBJECT_HOURS_ADJUSTMENT': '科目堂數調整', 'MANUAL_HOURS_INCREASE': '手動增加堂數', 'MANUAL_HOURS_DECREASE': '手動減少堂數',
           'PLAN_REPLACE': '方案整體替換', 'ENROLLMENT_MUTATION': '選課變更', 'ENROLLMENT_AUTO_CANCEL_PLAN_CHANGE': '換方案自動取消選課',
           'MAKEUP_BATCH_AFFECTED': '停課補課延期', 'MAKEUP_BATCH_REVOKED': '停課補課撤銷', 'PLAN_EXPIRY_MAKEUP': '方案期限調整',
           'STUDENT_APPROVE': '開通學員', 'STUDENT_PROFILE_UPDATE': '修改學員資料', 'LIVE_CLASSROOM_ENTER': '進入線上教室',
           'HANDOUT_DOWNLOAD': '下載講義', 'STUDENT_RIGHTS_UPLOAD': '上傳權益書',
           'ATTENDANCE_CHECKIN_CANCEL': '取消報到', 'STUDENT_CREATE': '建立學員', 'STUDENT_REJECT': '退回學員', 'PLAN_ADJUSTMENT_DELETE': '刪除期限調整'}
FILE_OPS = {'HANDOUT_DOWNLOAD', 'STUDENT_RIGHTS_UPLOAD'}
FIELD_NAME = {'is_active': '啟用', 'valid_from': '開始日', 'valid_until': '結束日', 'subscription_plan': '方案', 'registration_status': '審核狀態',
              'student_cloud_class_type': '雲端堂數類型', 'student_cloud_class_count': '雲端堂數', 'student_allow_cloud_course': '可看雲端課程',
              'student_allow_online_practice': '可線上練習', 'student_allow_leave_request': '可請假', 'watch_duration_seconds': '觀看秒數',
              'name': '姓名', 'phone': '電話', 'email': '電子郵件', 'student_id': '學號', 'gender': '性別', 'status': '狀態',
              'enroll_class': '報名班別', 'registration_date': '報名日期', 'specialist': '負責專員', 'attendance_record': '報到編號'}


def clean(s):
    return html.unescape(str(s)).strip() if s is not None else ''


def tw_time(s, sec=False):
    """舊系統的時間有的帶 +08:00、有的是 Z：一律換成台灣時間。"""
    if not s:
        return ''
    try:
        d = datetime.fromisoformat(re.sub(r'(\.\d{1,6})\d*', r'\1', str(s)).replace('Z', '+00:00'))
    except ValueError:
        return str(s)[:19].replace('T', ' ')
    if d.tzinfo:
        d = d.astimezone(TW)
    return d.strftime('%Y-%m-%d %H:%M:%S' if sec else '%Y-%m-%d %H:%M')


def squash(s):
    return re.sub(r'[\s\W_]+', '', clean(s).lower())


def course_name(s):
    """比對用的課名：不分大小寫，去掉「★新班登記中」這類註記。"""
    return squash(re.sub(r'★.*|新班登記中', '', clean(s))).lower()


def mins(t):
    h, m = (t or '0:0').split(':')[:2]
    return int(h) * 60 + int(m)


def digits(s):
    return re.sub(r'\D', '', clean(s))[-9:]


def show(v):
    if v is None or v == '':
        return '（空白）'
    if isinstance(v, bool):
        return '是' if v else '否'
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return tw_time(v) if re.match(r'^\d{4}-\d\d-\d\dT', str(v)) else clean(v)


def log_row(a):
    """一筆變更紀錄 → add_old_logs 的格式；明細保留變更前後的全部內容。"""
    ct, op = a.get('changeType') or '', a.get('operationType') or ''
    cat = 'file' if op in FILE_OPS or (not ct and not op) else CAT.get(ct, 'data')
    detail, names = {}, []
    for key, ch in (a.get('changes') or {}).items():
        if not isinstance(ch, dict):
            detail[FIELD_NAME.get(key, key)] = show(ch)
            continue
        extra = [clean(v) for k, v in ch.items() if k not in ('before', 'after') and v not in (None, '')]
        names += [clean(ch[k]) for k in ('course_name', 'subject_name', 'lesson_title', 'batch_name') if ch.get(k)]
        base = FIELD_NAME.get(key.split(':')[0], '') or FIELD_NAME.get(key.split('.')[-1], '')
        label = '・'.join(x for x in (' '.join(extra), base) if x) or key
        b, f = ch.get('before'), ch.get('after')
        if key.split(':')[0] == 'attendance_record':
            val = show(f if f is not None else b)
        elif key.startswith('course:') and '.' not in key:
            val = '加入' if b is None and f is not None else '移除' if f is None and b is not None else '—'
        elif b is None and f is None:
            val = '不限堂數' if '.subject:' in key else '—'
        else:
            val = f'{show(b)} → {show(f)}'
        while label in detail:
            label += ' '
        detail[label] = val
    if a.get('ipAddress'):
        detail['IP'] = clean(a['ipAddress'])
    kind = OP_NAME.get(op) or CAT_NAME.get(ct) or op or '其他'
    text = clean(a.get('description')) or kind + (f"：{'、'.join(dict.fromkeys(names))}" if names else '')
    return dict(old_id=a['id'], cat=cat, kind=kind, text=text, by=clean(a.get('actorName')), at=tw_time(a.get('createdAt'), True), detail=detail)


def service_row(s):
    return dict(old_id=s['id'], cat='data', kind='服務紀錄', text=f"{clean(s.get('tagLabel') or s.get('tag'))}：{clean(s.get('description'))}",
                by=clean(s.get('createdBy')), at=tw_time(s.get('createdAt'), True), detail={})


class Importer:
    def __init__(self, classes, c, folder, apply=False, main=(), both=(), no_email=()):
        self.main, self.both, self.no_email = set(main), set(both), set(no_email)
        self.K, self.c, self.dir, self.apply = classes, c, folder, apply
        self.n = collections.Counter()
        self.todo = collections.defaultdict(list)      # 需要確認的：種類 → [(舊編號, 姓名, 說明)]
        self.miss = collections.defaultdict(collections.Counter)
        look = lambda n: self.load(os.path.join('lookups', n))      # noqa: E731
        self.old_course = {str(x['id']): x for x in look('courses_all.json')}
        self.old_plan = {str(x['id']): x for x in look('saas_plans.json')}
        self.old_subject = {str(x['id']): clean(x['name']) for x in look('saas_plans_subjects.json')}
        subs = c.execute('SELECT id, name FROM subjects').fetchall()
        self.subject = {squash(r['name']): r['id'] for r in subs}
        self.plan = {clean(r['name']): r for r in c.execute('SELECT * FROM plans')}
        self.branch = {}
        for b in c.execute('SELECT name, short FROM branches'):
            self.branch[b['name']] = self.branch[b['short']] = b['name']
        self.slots = collections.defaultdict(list)
        for r in c.execute('SELECT c.*, t.name AS teacher FROM courses c LEFT JOIN teachers t ON t.id=c.teacher_id'):
            self.slots[(r['weekday'], r['start'])].append(dict(r, modes=json.loads(r['modes'] or '[]')))
        self.course_cache = {}

    def load(self, rel):
        with open(os.path.join(self.dir, rel), encoding='utf-8-sig') as f:
            return json.load(f)

    # ---- 對照 ----
    def subject_id(self, old_id, name=''):
        name = clean(name) or self.old_subject.get(str(old_id), '')
        key = squash(name)
        sid = self.subject.get({'writng': 'writing', '雲端': '雲端課程'}.get(key, key))
        if not sid:
            self.miss['科目'][name or str(old_id)] += 1
        return sid

    def find_course(self, name, teacher, weekday, start, mode, end=''):
        """舊課程 → 新課程：同星期、同時間、有開那個上課方式；再比課名，課名改過的比老師。對不到或分不出來回 None。"""
        if re.fullmatch(r'\d\d:[0-5][49]', start or ''):      # 舊系統有打成 18:29 的，其實是 18:30
            start = next((t for d, t in self.slots if d == weekday and mins(t) == mins(start) + 1), start)
        pool = [x for x in self.slots.get((weekday, start), []) if mode in x['modes']]
        same = [x for x in pool if course_name(x['name']) == course_name(name)]
        if teacher and len(same) != 1:
            same = [x for x in (same or pool) if self.K.teacher_key(x['teacher'] or '') == self.K.teacher_key(teacher)]
        # 同一堂課常有「純線上」和「實體＋線上」兩門：依序用還在開、只有這個上課方式、下課時間相同來分
        for ok in (lambda x: x['active'], lambda x: x['modes'] == [mode], lambda x: x['end'] == end):
            if len(same) > 1:
                same = [x for x in same if ok(x)] or same
        return same[0] if len(same) == 1 else None

    def similar(self, name, weekday, start):
        """對不到的課：列出新系統同名、或同一時段的課，方便核對。"""
        rows = [x for v in self.slots.values() for x in v if squash(x['name']) == squash(name) or (x['weekday'], x['start']) == (weekday, start)]
        rows.sort(key=lambda x: squash(x['name']) != squash(name))
        return '；'.join(f"{x['name']} {WEEKDAYS[x['weekday']]} {x['start']} {x['teacher'] or ''} {'/'.join(x['modes'])}" for x in rows[:4]) or '沒有相近的課'

    def course(self, old_id):
        """回 (新課程或 None, 上課方式, 是否已結束)。"""
        old_id = str(old_id)
        if old_id not in self.course_cache:
            o = self.old_course.get(old_id)
            if not o:
                self.course_cache[old_id] = (None, '', False)
            else:
                mode = ONLINE if o.get('courseType') == 'ONLINE' else self.branch.get(clean(o.get('branchName')), '')
                wd = WEEKDAYS.index(o['weekday']) if o.get('weekday') in WEEKDAYS else None
                self.course_cache[old_id] = (self.find_course(o.get('name'), clean((o.get('teacher') or {}).get('displayName')), wd, o.get('startTime'), mode,
                                                              o.get('endTime') or ''),
                                             mode, o.get('computedStatus') in ('ENDED', 'INACTIVE') or '已結束' in clean(o.get('name')))
        return self.course_cache[old_id]

    # ---- 學員 ----
    def held(self, docs):
        """舊系統裡同信箱或同學號的好幾筆：不自動搬。"""
        out = {}
        for field, label in (('email', '電子郵件'), ('student_id', '學號')):
            seen = collections.defaultdict(list)
            for i, s in docs:
                if clean(s.get(field)):
                    seen[clean(s[field]).lower()].append(i)
            for ids in seen.values():
                for i in ids if len(ids) > 1 else ():
                    out[i] = f"舊系統有 {len(ids)} 筆相同{label}（編號 {'、'.join(map(str, ids))}）"
        return out

    def pairs(self, docs):
        """舊系統裡同一個人有好幾筆（姓名、電話相同）：把資料併到要用的那一筆。回 {不用另外搬的編號: 原因或空白}。"""
        groups, skip = collections.defaultdict(list), {}
        for i, d in docs:
            s = d['student']
            if len(digits(s.get('phone'))) == 9:
                groups[(squash(s.get('name')), digits(s['phone']))].append((str(i), d))
        for g in groups.values():
            if len(g) < 2:
                continue
            ids = [i for i, _d in g]
            have = [x for x in g if x[1]['student'].get('plans')]
            pick = [x for x in g if x[0] in self.main | self.both]
            use = pick or (have if len(have) == 1 else [] if have else g[-1:])
            if len(use) != 1:
                skip.update({i: f"舊系統有 {len(g)} 筆同一個人（編號 {'、'.join(ids)}），都有方案，請決定用哪一筆" for i in ids})
                continue
            oid, doc = use[0]
            for i, d in g:
                if i == oid:
                    continue
                skip[i] = ''
                if oid in self.both:
                    for k in ('plans', 'enrollments'):
                        doc['student'][k] = (doc['student'].get(k) or []) + (d['student'].get(k) or [])
                doc.setdefault('merged', []).append((i, d))
                self.n['同一個人的第二筆，紀錄併到使用中的那筆'] += 1
        return skip

    def match(self, oid, s):
        """回 (新系統學員 row 或 None, 不能搬的原因)。同一位學員只對一筆舊資料，第二筆不自動合併（會蓋掉前一筆的方案）。"""
        row, why = self.find(oid, s)
        other = row and self.c.execute('SELECT legacy_no FROM import_records WHERE learner_id=? AND origin=? AND card_id IS NULL AND legacy_no<>?',
                                       (row['id'], ORIGIN, str(oid))).fetchone()
        return (None, f"和舊系統編號 {other['legacy_no']} 是同一位（姓名、電話相同），請確認要用哪一筆") if other else (row, why)

    def find(self, oid, s):
        r = self.c.execute('SELECT l.* FROM import_records i JOIN learners l ON l.id=i.learner_id WHERE i.origin=? AND i.legacy_no=? AND i.card_id IS NULL LIMIT 1',
                           (ORIGIN, str(oid))).fetchone()
        if r:
            return r, ''
        name, email, no = squash(s.get('name')), clean(s.get('email')).lower(), clean(s.get('student_id'))
        for val, col, label in ((email, 'lower(email)', '電子郵件'), (no, 'student_no', '學號')):
            if not val:
                continue
            rows = self.c.execute(f"SELECT * FROM learners WHERE {col}=? AND status<>'demo'", (val,)).fetchall()
            same = [x for x in rows if squash(x['name']) == name]
            if len(same) == 1:
                return same[0], ''
            if rows:
                return None, f'新系統已有相同{label}、但姓名不同（或有好幾筆）的學員'
        ph = digits(s.get('phone'))
        if len(ph) == 9:
            same = [x for x in self.c.execute("SELECT * FROM learners WHERE status<>'demo'") if squash(x['name']) == name and digits(x['phone']) == ph]
            if len(same) == 1:
                return same[0], ''
        return None, ''

    def save_learner(self, oid, s, row):
        st = clean(s.get('status')).upper()
        br = self.branch.get(clean(s.get('registration_campus')), '')
        if clean(s.get('registration_campus')) and not br:
            self.miss['校區'][clean(s['registration_campus'])] += 1
        f = dict(student_no=clean(s.get('student_id')), name=clean(s.get('name')), email=clean(s.get('email')).lower(), phone=clean(s.get('phone')),
                 branch=br, specialist=clean(s.get('specialistName')), class_note=clean(s.get('enroll_class')))
        if row:
            sets = {k: v for k, v in f.items() if v and not row[k]}      # 新系統已經有的不蓋掉
            if ORIGIN not in (row['origin'] or '').split('＋'):
                sets['origin'] = '＋'.join(filter(None, [row['origin'], ORIGIN]))
            if sets:
                self.c.execute('UPDATE learners SET ' + ', '.join(f'{k}=?' for k in sets) + ' WHERE id=?', (*sets.values(), row['id']))
            lid = row['id']
            self.n['更新既有學員'] += 1
        else:
            f.update(status=STATUS.get(st, 'active'), note=f'舊系統狀態：{STATUS_NAME[st]}' if st in STATUS_NAME else '', origin=ORIGIN,
                     created_at=tw_time(s.get('created_at')) or self.K.now_str(), created_by=BY)
            lid = self.c.execute(f"INSERT INTO learners ({', '.join(f)}) VALUES ({', '.join('?' * len(f))})", tuple(f.values())).lastrowid
            self.n['新增學員'] += 1
        raw = {'舊系統編號': str(oid), '舊系統電子郵件': s.get('old_email'), '舊系統學號': s.get('old_no'), '性別': s.get('gender'), '報名日期': s.get('registration_date'), '報名費': s.get('registrationFee'),
               '舊系統狀態': STATUS_NAME.get(st, '啟用' if st == 'ACTIVE' else st), '報名校區': s.get('registration_campus'),
               '上課校區': '、'.join(map(clean, s.get('attendance_campuses') or [])), '建立時間': tw_time(s.get('created_at')),
               '更新時間': tw_time(s.get('updated_at')), '可線上練習': '、'.join(clean(x.get('exam_code')) for x in s.get('exam_access') or [] if x.get('can_practice'))}
        raw = {k: show(v) for k, v in raw.items() if v not in (None, '', [])}
        self.c.execute('DELETE FROM import_records WHERE learner_id=? AND card_id IS NULL AND origin=? AND legacy_no=?', (lid, ORIGIN, str(oid)))
        self.record(lid, None, str(oid), '', '', None, raw)
        return lid

    def record(self, lid, card_id, legacy_no, bought, left_text, left, raw):
        self.c.execute('INSERT INTO import_records (learner_id, card_id, origin, legacy_no, bought, left_text, left_total, raw, at, by) VALUES (?,?,?,?,?,?,?,?,?,?)',
                       (lid, card_id, ORIGIN, legacy_no, bought, left_text, left, json.dumps(raw, ensure_ascii=False), self.K.now_str(), BY))

    # ---- 方案 ----
    def quotas(self, p):
        """這位學員這張方案各科現在剩幾堂 {新科目 id: 堂數或 None＝不限}，與原方案總堂數。"""
        own = {str(k): v for k, v in (p.get('student_subject_class_counts') or {}).items()}
        op = self.old_plan.get(str(p.get('plan_id'))) or {}
        base = {str(x['subject_id']): x for x in op.get('subjects') or []}
        out, bought = {}, 0
        # 舊系統有些學員存著「方案裡沒有的科目」堂數，舊系統畫面不計入，這裡也不算（方案本身查不到時才照學員的）
        for k in base or own:
            sid = self.subject_id(k, (base.get(k) or {}).get('subject_name'))
            n0 = (base.get(k) or {}).get('class_count')
            n = own.get(k, n0)
            bought += n0 if n0 and n0 < 900 else 0
            if sid:
                out[sid] = None if n is None or n >= 900 else int(n)      # 舊系統用 999 代表不限
        return out, bought

    def fingerprint(self, card_id):
        """方案卡的內容摘要，存在匯入紀錄；重跑時和現在不同＝有人改過，不重建。"""
        r = self.c.execute('SELECT * FROM cards WHERE id=?', (card_id,)).fetchone()
        subs = self.c.execute('SELECT subject_id, quota, used FROM card_subjects WHERE card_id=? ORDER BY subject_id', (card_id,)).fetchall()
        keep = [r[k] for k in ('plan_name', 'start_date', 'end_date', 'active', 'pool', 'gift', 'gift_cloud', 'makeup_end', 'stop_from', 'can_leave', 'leave_max')]
        return json.dumps([keep, [list(x) for x in subs]], ensure_ascii=False, default=str)

    def plans(self, oid, lid, s):
        c = self.c
        mine = c.execute('SELECT * FROM import_records WHERE learner_id=? AND origin=? AND card_id IS NOT NULL', (lid, ORIGIN)).fetchall()
        ids = {r['card_id'] for r in mine}
        manual = [r for r in c.execute('SELECT id, plan_name FROM cards WHERE learner_id=?', (lid,)) if r['id'] not in ids]
        old = [p for p in s.get('plans') or []]
        if manual:
            if old:
                self.ask('新系統已有人工加的方案，方案與選課不搬，請核對', oid, s, '新：' + '、'.join(r['plan_name'] for r in manual) + '｜舊：'
                         + '、'.join(self.plan_line(p) for p in old if p.get('is_active')))
            return False
        for r in mine:
            now = c.execute('SELECT 1 FROM cards WHERE id=?', (r['card_id'],)).fetchone()
            if not now or json.loads(r['raw']).get('_check') != self.fingerprint(r['card_id']) or c.execute(
                    'SELECT 1 FROM attendance WHERE card_id=? UNION SELECT 1 FROM cloud_views WHERE card_id=?', (r['card_id'],) * 2).fetchone():
                self.ask('搬過的方案已在新系統使用或修改，這次不更新', oid, s, '、'.join(self.plan_line(p) for p in old if p.get('is_active')))
                return False
        for cid in ids:
            for tb, col in (('cards', 'id'), ('card_subjects', 'card_id'), ('card_group_pools', 'card_id'), ('import_records', 'card_id')):
                c.execute(f'DELETE FROM {tb} WHERE {col}=?', (cid,))
        c.execute("DELETE FROM logs WHERE learner_id=? AND kind='方案' AND by=? AND text LIKE '合併方案「%'", (lid, BY))      # 重建時會再記一次
        for p in old:
            self.add_card(oid, lid, s, p)
        return True

    def plan_line(self, p):
        qs, _b = self.quotas(p)
        lim = [n for n in qs.values() if n is not None]
        return f"{clean(p.get('plan_name'))}（至 {p.get('valid_until') or '不限'}，" + (f'剩 {sum(lim)} 堂）' if lim else '不限堂數）')

    def cloud(self, p):
        """舊系統的雲端權限與堂數：回 (剩餘堂數或 None, 說明)。學員沒單獨設定時看方案；沒開放時就算存有堂數，舊系統畫面也是未開放。"""
        n, ok = (p.get('remaining_hours') or {}).get('cloud_hours'), p.get('student_allow_cloud_course')
        if n is None:
            n = p.get('student_cloud_class_count')
        if ok is None:
            ok = (self.old_plan.get(str(p.get('plan_id'))) or {}).get('allow_cloud_course')
        if not ok:
            return None, f'未開放（存有 {n} 堂）' if n else '未開放'
        return (n, f'剩 {n} 堂') if n is not None else (None, '不限')

    def add_card(self, oid, lid, s, p):
        c, name = self.c, clean(p.get('plan_name'))
        new = self.plan.get(name)
        if not new:
            self.miss['方案'][name] += 1
        qs, bought = self.quotas(p)
        if not qs:
            self.ask('方案沒有對應的科目', oid, s, name)
        shown = (p.get('remaining_hours') or {}).get('subject_hours')
        lim = [n for n in qs.values() if n is not None]
        left = sum(lim) if lim else None
        if shown is not None and left is not None and int(shown) != left:
            self.ask('各科加總和舊系統畫面的剩餘堂數不同', oid, s, f'{name}：各科 {left}、畫面 {shown}')
        cloud, cloud_text = self.cloud(p)
        if p.get('is_active') and cloud_text != '未開放':
            self.n[f"雲端：{re.sub(r'[0-9]+', 'N', cloud_text)}"] += 1
            if '存有' in cloud_text:
                self.ask('雲端未開放、但存有雲端堂數', oid, s, f'{name}：{cloud_text}')
        last = c.execute('SELECT COALESCE(MAX(id),0) FROM cards').fetchone()[0]
        note = '' if cloud_text == '未開放' else f'舊系統雲端課程：{cloud_text}'
        cid = c.execute('INSERT INTO cards (learner_id, plan_id, plan_name, start_date, end_date, cloud, can_leave, leave_max, active, created_at, created_by, note) '
                        'VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                        (lid, new['id'] if new else None, name, (p.get('valid_from') or '')[:10] or None, (p.get('valid_until') or '')[:10] or None, cloud,
                         new['can_leave'] if new else 0, new['leave_max'] if new else None, 1 if p.get('is_active') else 0, self.K.now_str(), BY, note)).lastrowid
        for sid, n in qs.items():
            c.execute('INSERT INTO card_subjects (card_id, subject_id, quota, used) VALUES (?,?,?,0)', (cid, sid, n))
        self.K.split_card(c, cid, by=BY)
        sub_name = {v: k for k, v in ((r['name'], r['id']) for r in c.execute('SELECT id, name FROM subjects'))}
        raw = {'舊系統方案編號': str(p.get('id')), '方案': name, '舊系統剩餘堂數': show(shown) if shown is not None else '不限',
               '舊系統雲端課程': cloud_text}
        for i, a in enumerate(p.get('adjustment_records') or [], 1):
            raw[f'期限調整 {i}'] = f"{tw_time(a.get('created_at'))}　{a.get('days_added')} 天（{a.get('valid_until_before')} → {a.get('valid_until_after')}）{clean(a.get('reason'))}　{clean(a.get('operator'))}"
        for r in c.execute('SELECT id FROM cards WHERE id>? AND learner_id=? ORDER BY id', (last, lid)).fetchall():
            subs = c.execute('SELECT subject_id, quota FROM card_subjects WHERE card_id=?', (r['id'],)).fetchall()
            part = [x['quota'] for x in subs if x['quota'] is not None]
            self.record(lid, r['id'], str(p.get('id')), str(bought or '不限'), '、'.join(f"{sub_name[x['subject_id']]} {'不限' if x['quota'] is None else x['quota']}" for x in subs),
                        sum(part) if part else None, dict(raw, _check=self.fingerprint(r['id'])))
        self.n['方案卡（舊系統的方案數）'] += 1

    def enrollments(self, oid, lid, s):
        # 重跑時先拿掉上次搬來的選課（舊系統可能已退選）；在新系統退選過的不加回來
        self.c.execute('DELETE FROM enrollments WHERE learner_id=? AND created_by=? AND removed_at IS NULL', (lid, BY))
        gone = {r['course_id'] for r in self.c.execute('SELECT course_id FROM enrollments WHERE learner_id=? AND created_by=?', (lid, BY))}
        for e in s.get('enrollments') or []:
            co, mode, ended = self.course(e.get('courseId'))
            if co and co['id'] in gone:
                continue
            if co:
                if self.K.enroll(self.c, lid, co['id'], mode, by=BY):
                    self.n['選課'] += 1
            elif ended:
                self.n['已結束的課程，不搬選課'] += 1
            else:
                o = self.old_course.get(str(e.get('courseId'))) or {}
                wd = WEEKDAYS.index(o['weekday']) if o.get('weekday') in WEEKDAYS else None
                self.miss['進行中的課程'][f"{clean(e.get('courseName'))}｜{o.get('weekday')} {o.get('startTime')}｜{clean((o.get('teacher') or {}).get('displayName'))}"
                                      f"｜{mode or clean(o.get('branchName')) or o.get('courseType')}"
                                      f" ← 新系統：{self.similar(e.get('courseName'), wd, o.get('startTime'))}"] += 1

    # ---- 報到、停課 ----
    def attendance(self, by_no):
        """報到紀錄只有學號：對回學員；已存在同一堂的不重複。"""
        seen = set()      # 同一人同一堂舊系統報到兩次（例如線上、實體各一筆）：出席只算一筆，第二筆留在異動紀錄
        for path in sorted(glob.glob(os.path.join(self.dir, 'attendance', 'records_*.json'))):
            for day in self.load(os.path.join('attendance', os.path.basename(path))):
                for r in day.get('records') or []:
                    lid = by_no.get(clean(r.get('studentNo')))
                    if not lid:
                        self.n['報到：學員沒有搬或沒有學號'] += 1
                        continue
                    mode = ONLINE if r.get('courseType') == 'ONLINE' else self.branch.get(clean(r.get('branch')), '')
                    start, _x, end = clean(r.get('sessionTime')).partition('-')
                    co = self.find_course(r.get('courseName'), '', WEEKDAYS.index(day['weekday']), start, mode, end)
                    twice = co and (lid, co['id'], day['date']) in seen
                    if co:
                        seen.add((lid, co['id'], day['date']))
                    if not co or twice:
                        self.K.add_old_logs(self.c, lid, ORIGIN, 'attendance', [dict(
                            old_id=r['id'], cat='charge', kind='報到', by=clean(r.get('operator')), at=f"{day['date']} {start}",
                            text=f"{day['date']}「{clean(r.get('courseName'))}」（{mode}）報到，扣 {r.get('deductedSessions') or 0} 堂",
                            detail={'時間': clean(r.get('sessionTime')), '報到登記': tw_time(r.get('checkedInAt'))})])
                        self.n['報到：同一堂重複報到，列在異動紀錄' if twice else '報到（課程已結束，列在異動紀錄）'] += 1
                    elif not self.c.execute('SELECT 1 FROM attendance WHERE learner_id=? AND course_id=? AND day=?',
                                            (lid, co['id'], day['date'])).fetchone():
                        self.c.execute('INSERT INTO attendance (learner_id, course_id, day, mode, card_id, subject_id, deducted, by, at) VALUES (?,?,?,?,NULL,?,?,?,?)',
                                       (lid, co['id'], day['date'], mode, co['subject_id'], r.get('deductedSessions') or 0,
                                        f"{clean(r.get('operator'))}（舊系統）", tw_time(r.get('checkedInAt'), True)))
                        self.n['報到'] += 1

    def suspensions(self):
        path = os.path.join('attendance', 'suspensions.json')
        if not os.path.exists(os.path.join(self.dir, path)):
            return
        for r in self.load(path):
            if r.get('status') != 'ACTIVE':
                continue
            co, _m, ended = self.course(r.get('courseId'))
            if not co:
                self.n['停課：課程已結束或對不到，不搬'] += 1
                if not ended:
                    self.miss['停課的課程'][f"{clean(r.get('courseName'))}｜{r.get('weekday')} {r.get('startTime')}"] += 1
            elif not self.c.execute('SELECT 1 FROM suspensions WHERE course_id=? AND day=? AND cancelled_at IS NULL', (co['id'], r['suspensionDate'])).fetchone():
                self.c.execute('INSERT INTO suspensions (course_id, day, reason, by, at) VALUES (?,?,?,?,?)',
                               (co['id'], r['suspensionDate'], clean(r.get('reason')) or '舊系統停課', f"{clean(r.get('createdBy'))}（舊系統）", tw_time(r.get('createdAt'), True)))
                self.n['停課'] += 1

    def rights(self, oid, lid, docs):
        """權益書 PDF（rights/<學員>/<文件編號>.<副檔名>）→ 學員頁「協議書・權益書」，和後台上傳一樣加密存放；同一份不重複。"""
        import agreements
        import staff_hr
        for d in docs:
            note = f"舊系統文件 {d['id']}"
            if self.c.execute('SELECT 1 FROM agr_files WHERE learner_id=? AND note=?', (lid, note)).fetchone():
                continue
            hit = glob.glob(os.path.join(self.dir, 'rights', str(oid), f"{d['id']}.*"))
            name = os.path.basename(clean(d.get('fileName')).replace('\\', '/'))[:120]
            ext = os.path.splitext(hit[0])[1].lower() if hit else ''
            if not hit or ext not in agreements.FILE_EXT:
                self.n['權益書：檔案不在資料夾或格式不收'] += 1
                continue
            self.n['權益書'] += 1
            if not name.lower().endswith(ext):
                name += ext
            fn = secrets.token_hex(12) + ext + '.enc'
            with open(hit[0], 'rb') as f:
                raw = f.read()
            if self.apply:      # 檔案不受資料庫交易控制，試算時不寫
                with open(os.path.join(agreements.file_dir(), fn), 'wb') as f:
                    f.write(staff_hr.fernet().encrypt(raw))
            self.c.execute('INSERT INTO agr_files (learner_id, file, name, size, note, created_at, created_by) VALUES (?,?,?,?,?,?,?)',
                           (lid, fn, name, len(raw), note, tw_time(d.get('createdAt'), True), f"{clean(d.get('uploadedBy'))}（舊系統）"))

    def ask(self, kind, oid, s, text):
        self.todo[kind].append((oid, clean(s.get('name')), text))

    def run(self, only=None):
        docs = []
        for path in glob.glob(os.path.join(self.dir, 'full', '*.json')):
            d = self.load(os.path.join('full', os.path.basename(path)))
            docs.append((d['id'], d))
        docs.sort(key=lambda x: int(x[0]))
        self.n['讀到的學員檔'] = len(docs)
        held = self.held([(i, d['student']) for i, d in docs])
        dup = self.pairs(docs)
        by_no = {}
        for oid, d in docs:
            if only and str(oid) not in only:
                continue
            s = d['student']
            if oid in held:
                self.ask('舊系統重複的學員，先不搬', oid, s, held[oid])
                continue
            if str(oid) in dup:
                if dup[str(oid)]:
                    self.ask('舊系統同一個人有兩筆，先不搬', oid, s, dup[str(oid)])
                continue
            if str(oid) in self.no_email:
                s.update(old_email=s.get('email'), old_no=s.get('student_id'), email='', student_id='')
            row, why = self.match(oid, s)
            if why:
                self.ask('和新系統的學員對不起來，先不搬', oid, s, why)
                continue
            lid = self.save_learner(oid, s, row)
            if self.plans(oid, lid, s):
                self.enrollments(oid, lid, s)
            for i, x in [(oid, d)] + d.get('merged', []):
                no = clean(x['student'].get('student_id') or x['student'].get('old_no'))
                if no:
                    by_no[no] = lid
                self.n['變更紀錄'] += self.K.add_old_logs(self.c, lid, ORIGIN, 'audit', [log_row(a) for a in x.get('audit_logs') or []])
                self.n['服務紀錄'] += self.K.add_old_logs(self.c, lid, ORIGIN, 'service', [service_row(a) for a in x.get('service_records') or []])
                self.rights(i, lid, x.get('rights_documents') or [])
        self.attendance(by_no)
        if not only:
            self.suspensions()

    def report(self, names=False):
        out = ['【結果】'] + [f'  {k}：{v}' for k, v in self.n.items()]
        for k, items in self.miss.items():
            out.append(f'【對不到的{k}】{len(items)} 種')
            out += [f'  {name}（{n} 筆）' for name, n in items.most_common()]
        for k, rows in self.todo.items():
            out.append(f'【{k}】{len(rows)} 筆')
            out += [f"  #{oid}{' ' + nm if names else ''}：{text}" for oid, nm, text in rows]
        return '\n'.join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('folder')
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--only', default='')
    for k in ('--main', '--both', '--no-email'):
        ap.add_argument(k, default='')
    ap.add_argument('--names', action='store_true')
    a = ap.parse_args()
    folder = os.path.abspath(a.folder)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, root)
    os.chdir(root)
    import app
    import classes
    ids = lambda t: {x.strip() for x in t.split(',') if x.strip()}      # noqa: E731
    with app.app.app_context(), classes.Tx() as c:
        im = Importer(classes, c, folder, a.apply, ids(a.main), ids(a.both), ids(a.no_email))
        im.run(ids(a.only))
        print(im.report(a.names))
        if not a.apply:
            c.rollback()
        print('\n已寫入' if a.apply else '\n試算，沒有寫入（加 --apply 才寫入）')


if __name__ == '__main__':
    main()
