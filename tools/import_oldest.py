"""把最舊的系統（驅勢後台 sys.tlc.tw，BrainBox 之前用的）還沒搬過來、課程還沒到期的學員搬進排課選課系統
（2026-12-28 使用者選「搬成一般學員」：各課剩餘堂數和到期日照舊，之後選課、報到扣堂都在現在的網站，AI學習系統預設不開；過期的都不搬）。

資料是從最舊系統畫面讀出來的 JSON（只看不改），含個資、不進 git；複製到主機執行，搬完就把那份刪掉：

    /opt/quiz-system/venv/bin/python tools/import_oldest.py 檔案.json                 # 試算：不寫入
    /opt/quiz-system/venv/bin/python tools/import_oldest.py 檔案.json --apply         # 寫入（先備份 instance/classes.db）
    … --skip 學號,學號    這幾位先不搬（等使用者確認）
    … --same-phone 學號,學號  電話和別的學員相同、但確認是不同人（家人共用電話），照樣搬

規則：
- 只新增，不改任何已經在網站上的學員：學號、電話、電子郵件有一樣的就不搬，列出來
- 可以重複執行：搬過的（import_records 有同一個學號）直接略過
- 舊系統一筆套裝＝一張方案卡，期間照舊；堂數＝剩餘堂數（權限－已上），空白＝不限，已上從 0 起算；不綁新系統的方案、不排課
- 新系統沒有的課程（航空培訓班）只寫在備註；每週堂數、沒開的贈課寫在備註，不自動設定
- 新竹校用另一個帳號才看得到（2026-12-30 搬），規則相同
- 南崁在最舊系統登記成桃園校，由整理資料的人依學號（G213、155 開頭）分出來，branch 填「南崁校」
- 套裝「雲端課-…」只能看雲端課程，搬成贈送雲端課堂數
- 建立者用「系統（舊系統搬移）」：網站依這個判斷 AI學習系統預設不開、不另外給補課期間
"""
import argparse
import collections
import json
import os
import re
import sys

ORIGIN = '最舊系統'
BRANCH = {'台北校': '台北站前校', '桃園校': '桃園站前校', '南崁校': '桃園南崁校', '中壢校': '中壢站前校', '新竹校': '新竹站前校'}
ENGLISH = ['TE', 'Conversation', 'Listening', 'Vocabulary', 'Reading', 'Writing', 'Grammar', 'Idioms']
KANA, JP5, JP4 = '日語發音', ['N5日文初級班初級一', 'N5日文初級班初級二'], ['N4日文進階班進階一', 'N4日文進階班進階二']
JP3, JP2, JP1 = 'N3讀解聽解導入', 'N2學習策略使用', 'N1自律學習與應用'
KR = ['韓文初級班(1級)', '韓文初級班(2級)', '韓文中級班(3級)', '韓文中級班(4級)', '韓文中高級班(5級)', '韓文高級班(6級)']
# 最舊系統的課程名稱 → 新系統的科目；一對多時堂數放在第一個科目，其他科目共用（同一張方案同語言本來就共用堂數）
COURSES = {'TOEIC': ['TE'], 'TOEFL(Speaking)': ['TOEFL'], '托福上機模考': ['TOEFL'], 'EC': ['Conversation'], '全方位': ENGLISH,
           '五十音': [KANA], '日文發音': [KANA], '日文N5': JP5, '日文N4': JP4, '日文N3': [JP3], '日文N2': [JP2], '日文N1': [JP1],
           'N4日文初級班進階一': [JP4[0]], 'N4日文初級班進階二': [JP4[1]], 'N3日文中級班(I)': [JP3], 'N2日文中高級班(I)': [JP2],
           'N1日文高級班(I)': [JP1], '韓文入門班': ['韓語發音'],
           # 新竹校的課程名稱（2026-12-30）
           '日文初級班初級二': [JP5[1]], '日文進階班進階一': [JP4[0]], '日文進階班進階二': [JP4[1]], '日文初級班': JP5, '日文進階班': JP4,
           # 桃園、南崁的課程名稱（2026-12-30）；「日文」「韓文」沒有分級，各級都能上
           'N3日文中級班': [JP3], 'N2日文中高級班': [JP2], 'N1日文高級班': [JP1], '日文': JP5 + JP4 + [JP3, JP2, JP1], '韓文': KR,
           '韓文中高級班(6級)': [KR[5]], 'IELTS一對一20分鐘': ['雅思口說線上一對一'],
           'JP': JP5 + JP4 + [JP3, JP2, JP1], 'Listening&Speaking': ['Listening', 'Conversation'], 'Business English': ['Biz']}
CLOUD = '雲端課'      # 套裝名稱開頭是「雲端課」的只能看雲端課程，搬成贈送雲端課堂數（cards.gift_cloud）
NO_END = '2900'      # 結束日 2999/12/31 是終身課程，匯入成沒有結束日


def digits(s):
    return re.sub(r'\D', '', s or '')


def left_of(c):
    return None if c['quota'] is None else max(0, c['quota'] - c['used'])


def end_of(p):
    return None if p['end'] >= NO_END else p['end']


def left_text(c):
    n = left_of(c)
    return f"{c['course']} " + ('不限' if n is None else f'{n}')


class Importer:
    def __init__(self, K, c, skip=(), same_phone=()):
        self.K, self.c, self.skip, self.same_phone = K, c, set(skip), set(same_phone)
        self.subjects = {r['name']: r['id'] for r in c.execute('SELECT id, name FROM subjects')}
        self.n, self.todo = collections.Counter(), []

    def quotas(self, plan):
        """回 ({科目 id: 剩餘堂數或 None＝不限}, [新系統沒有的課程])。"""
        out, miss = {}, []
        for x in plan['courses']:
            names = COURSES.get(x['course'], [x['course']])
            if any(n not in self.subjects for n in names):
                miss.append(x)
                continue
            left = left_of(x)
            for i, name in enumerate(names):
                sid, v = self.subjects[name], None if left is None else (left if i == 0 else 0)
                out[sid] = v if sid not in out else (None if v is None or out[sid] is None else out[sid] + v)
        return out, miss

    def same_person(self, s):
        """網站上已經有的學員（學號、電子郵件或電話一樣），回 (哪一項相同, 那位學員)。"""
        for label, v, sql in (('學號', s['no'], 'upper(student_no)=upper(?)'), ('電子郵件', s.get('email', '').strip(), 'lower(email)=lower(?)')):
            row = v and self.c.execute(f"SELECT id, name, student_no, branch FROM learners WHERE {sql} AND status<>'demo'", (v,)).fetchone()
            if row:
                return label, row
        phone = digits(s.get('phone'))
        if phone and s['no'] not in self.same_phone:
            for r in self.c.execute("SELECT id, name, student_no, branch, phone FROM learners WHERE status<>'demo'"):
                if digits(r['phone']) == phone:
                    return '電話', r
        return '', None

    def same_name(self, s):
        """姓名一樣、但學號和電話都不同的學員：可能是同一個人換了電話，只列出來請人核對。"""
        return self.c.execute("SELECT id, name, student_no, branch FROM learners WHERE name=? AND status<>'demo'", (s['name'],)).fetchone()

    def record(self, lid, card_id, no, bought, left, total, raw):
        self.c.execute('INSERT INTO import_records (learner_id, card_id, origin, legacy_no, bought, left_text, left_total, raw, at, by) VALUES (?,?,?,?,?,?,?,?,?,?)',
                       (lid, card_id, ORIGIN, no, bought, left, total, json.dumps(raw, ensure_ascii=False), self.K.now_str(), self.K.MOVED_BY))

    def student(self, s):
        K, c, no = self.K, self.c, s['no']
        if no in self.skip:
            self.todo.append((no, '指定先不搬'))
            return
        if c.execute('SELECT 1 FROM import_records WHERE origin=? AND legacy_no=?', (ORIGIN, no)).fetchone():
            self.n['之前已搬過'] += 1
            return
        why, who = self.same_person(s)
        if why:
            self.n[f'網站已有（{why}相同）'] += 1
            self.todo.append((no, f"網站已有{why}相同的學員，沒有搬（{who['name']} {who['student_no']} #{who['id']}{'' if who['name'] == s['name'] else '，姓名不同'}）"))
            return
        who = self.same_name(s)
        if who:
            self.todo.append((no, f"網站有同名學員，請核對是不是同一人（{who['student_no']} #{who['id']}）"))
        branch = BRANCH.get(s['branch'], s['branch'])
        notes = [f"最舊系統贈課（照原文，請核對是否已開）：{s['gifts']}"] if s.get('gifts') else []
        cards = []
        if s.get('note'):
            notes.append(s['note'])
        for p in s['plans']:
            if p['name'].startswith(CLOUD):
                if sum(left_of(x) or 0 for x in p['courses']):
                    cards.append((p, {}))
                continue
            quotas, miss = self.quotas(p)
            for x in miss:
                notes.append(f"最舊系統「{x['course']}」剩 {left_text(x).split(' ')[-1]} 堂（{p['start']} ～ {end_of(p) or '不限期'}），網站沒有這個科目，沒有算進方案")
                self.todo.append((no, f"網站沒有「{x['course']}」，寫在備註"))
            week = [f"{x['course']} 每週 {x['week']}" for x in p['courses'] if x['week']]
            if week:
                notes.append(f"最舊系統「{p['name']}」每週堂數：{'、'.join(week)}（沒有自動限制）")
                self.todo.append((no, '有每週堂數，寫在備註'))
            if quotas and any(v is None or v > 0 for v in quotas.values()):
                cards.append((p, quotas))
        lid = c.execute('INSERT INTO learners (student_no, name, email, phone, branch, specialist, class_note, note, status, created_at, created_by, origin) '
                        "VALUES (?,?,?,?,?,?,?,?,'active',?,?,?)",
                        (no, s['name'], s.get('email', ''), digits(s.get('phone')), branch, s.get('specialist', ''), s.get('class_note', ''),
                         '\n'.join(notes), K.now_str(), K.MOVED_BY, ORIGIN)).lastrowid
        K.log(c, lid, '資料', f'從{ORIGIN}搬移學員資料（學號 {no}）', by=K.MOVED_BY)
        self.record(lid, None, no, '', '', None, {k: v for k, v in (
            ('學號', no), ('姓名', s['name']), ('電話', s.get('phone')), ('其他電話', s.get('phone2')), ('電子郵件', s.get('email')), ('校區', s['branch']),
            ('專員', s.get('specialist')), ('報名班別', s.get('class_note')), ('贈課', s.get('gifts'))) if v})
        self.n['學員'] += 1
        for p, quotas in cards:
            self.card(lid, no, p, quotas)

    def card(self, lid, no, p, quotas):
        K, c = self.K, self.c
        cid = c.execute('INSERT INTO cards (learner_id, plan_name, start_date, end_date, makeup_off, created_at, created_by) VALUES (?,?,?,?,1,?,?)',
                        (lid, p['name'], p['start'], end_of(p), K.now_str(), K.MOVED_BY)).lastrowid
        c.executemany('INSERT INTO card_subjects (card_id, subject_id, quota, used) VALUES (?,?,?,0)', [(cid, sid, q) for sid, q in quotas.items()])
        left = '、'.join(map(left_text, p['courses']))
        lefts = [left_of(x) for x in p['courses']]
        bought = [x['quota'] for x in p['courses']]
        K.log(c, lid, '方案', f"從{ORIGIN}搬移方案「{p['name']}」（{p['start']} ～ {end_of(p) or '不限期'}），剩餘堂數：{left}", by=K.MOVED_BY)
        self.record(lid, cid, no, '不限' if None in bought else str(sum(bought)), left, None if None in lefts else sum(lefts),
                    {'方案': p['name'], '期間': f"{p['start']} ～ {end_of(p) or '不限期'}",
                     **{x['course']: f"已上 {x['used']}／" + ('不限' if x['quota'] is None else f"{x['quota']} 堂") + (f"，每週 {x['week']}" if x['week'] is not None else '')
                        for x in p['courses']}})
        if not quotas:
            c.execute('UPDATE cards SET gift_cloud=? WHERE id=?', (sum(x or 0 for x in lefts), cid))
            self.n['雲端課堂數'] += sum(x or 0 for x in lefts)
        self.n['方案'] += 1
        if None in quotas.values():
            self.n['方案含不限堂數'] += 1
        self.n['剩餘堂數合計'] += sum(v or 0 for v in quotas.values())

    def run(self, students):
        for s in students:
            self.student(s)
        return self

    def report(self):
        return '\n'.join(['【結果】'] + [f'  {k}：{v}' for k, v in self.n.items()] + [f'【請核對】{len(self.todo)} 筆'] + [f'  {no}：{t}' for no, t in self.todo])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('file')
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--skip', default='')
    ap.add_argument('--same-phone', default='')
    a = ap.parse_args()
    with open(a.file, encoding='utf-8') as f:
        students = json.load(f)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, root)
    os.chdir(root)
    import app
    import classes
    with app.app.app_context(), classes.Tx() as c:
        im = Importer(classes, c, *([x.strip() for x in v.split(',') if x.strip()] for v in (a.skip, a.same_phone))).run(students)
        print(im.report())
        if not a.apply:
            c.rollback()
        print('\n已寫入' if a.apply else '\n試算，沒有寫入（加 --apply 才寫入）')


if __name__ == '__main__':
    main()
