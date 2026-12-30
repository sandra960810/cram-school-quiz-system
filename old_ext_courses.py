"""舊系統（BrainBox）停課延長：那幾天這位學員受影響的是哪些課（2026-12-30 使用者要求「這種的要顯示哪堂課」）。

舊系統只記停課日與假期名稱，沒有記是哪堂課，所以這裡一律是**推算**，只用來顯示，不改任何資料：
- 選課：搬來的選課沒有原本的選課日期（created_at 是搬移時間），用舊系統的選課異動紀錄還原停課當天有沒有選那門課
- 出席：停課日前後 WEEKS 週內，同一門課、同一個星期幾有出席過 → seen=True；只有選課、前後都沒有出席 → seen=False
- 只列方案那個語言的課（英文、日文、韓文），同時有兩張方案的學員才不會兩邊都列
- 課程已結束、沒有搬進新系統的課，用舊系統報到紀錄的課名與時間（老師查不到就空白）
查不到就回空清單，不猜。
"""
import json
import re
from datetime import date, timedelta

WEEKS = 5      # 停課日前後幾週內的出席算數
ABSENT = '缺課'     # 和 classes.ABSENT_MODE 相同，不算出席
LANGS = ('英文', '日文', '韓文')
# 舊系統的連假批次：停課日＝第一天，連續停幾天（makeup.json 的 daysToAdd）。每位學員延長的天數是「其中有課的天數」，所以 3 天連假可能只延 1 天
SPANS = {('國慶日停課', '2026-10-09'): 3, ('光復節連假', '2026-10-24'): 3, ('中秋節連假', '2026-09-25'): 1, ('中秋節連假', '2026-09-26'): 1,
         ('中秋節連假', '2026-09-27'): 1, ('颱風天停課', '2026-10-23'): 1}
def off_days():
    """換系統以前的停課日（不在 suspensions／extensions 裡），算開課次數時要扣掉。2026-11-28（地方選舉投票日）全校沒有任何報到。"""
    return {'2026-11-28'} | {(date.fromisoformat(first) + timedelta(days=i)).isoformat() for (_n, first), n in SPANS.items() for i in range(n)}


_CHECKIN = re.compile(r'^(\d{4}-\d\d-\d\d)「(.+)」（([^（）]*)）報到(?:，扣 (\d+) 堂)?')


def _day(s):
    try:
        return date.fromisoformat(str(s or '')[:10])
    except ValueError:
        return None


def stop_days(row):
    """這一筆延長紀錄是哪幾天停課。沒有停課日的看原因裡寫的日期（例如「國慶日停課 10/9」「115/09/25-115/09/28中秋節」），看不出來回空清單。"""
    d, reason = _day(row['stop_date']), row['reason'] or ''
    if d:
        return [d + timedelta(days=i) for i in range(SPANS.get((reason, row['stop_date']), 1))]
    m = re.match(r'(\d{3})/(\d\d)/(\d\d)-(\d{3})/(\d\d)/(\d\d)', reason)
    if m:
        a, b = _day(f'{int(m[1]) + 1911}-{m[2]}-{m[3]}'), _day(f'{int(m[4]) + 1911}-{m[5]}-{m[6]}')
        return [a + timedelta(days=i) for i in range((b - a).days + 1)] if a and b and 0 <= (b - a).days <= 13 else []
    return sorted(_day(first) + timedelta(days=i) for (name, first), n in SPANS.items()
                  if f'{name} {int(first[5:7])}/{int(first[8:])}（' in reason for i in range(n))


def _name(s):
    return re.sub(r'\s+', '', s or '')


class Finder:
    """一次讀好課程與這些學員的選課、出席、舊紀錄，之後逐日查。c＝sqlite 連線（row_factory=Row），只讀。"""

    def __init__(self, c, lids):
        lids = sorted({int(x) for x in lids})
        self.courses = {r['id']: dict(r) for r in c.execute('SELECT c.id, c.name, c.weekday, c.start, c.end, c.deduct, c.start_date, c.end_date, t.name AS teacher, s.grp '
                                                            'FROM courses c LEFT JOIN teachers t ON t.id=c.teacher_id LEFT JOIN subjects s ON s.id=c.subject_id')}
        self.grp = {_name(co['name']): co['grp'] for co in self.courses.values()}
        self.langs = {}
        self.enr, self.att, self.old, self.ev = {}, {}, {}, {}
        for i in range(0, len(lids), 500):
            part = lids[i:i + 500]
            m = ','.join('?' * len(part))
            for r in c.execute(f'SELECT learner_id, course_id, mode, created_at, created_by, removed_at FROM enrollments WHERE learner_id IN ({m})', part):
                self.enr.setdefault(r['learner_id'], []).append(r)
            for r in c.execute(f'SELECT learner_id, course_id, day, mode, part FROM attendance WHERE cancelled_at IS NULL AND learner_id IN ({m})', part):
                self.att.setdefault(r['learner_id'], []).append((r['course_id'], _day(r['day']), ABSENT if r['part'] else r['mode']))      # 只上 1 堂的不算出席次數
            for r in c.execute(f"SELECT learner_id, text, detail FROM old_logs WHERE source='attendance' AND learner_id IN ({m})", part):
                hit = _CHECKIN.match(r['text'] or '')
                if hit:
                    self.old.setdefault(r['learner_id'], []).append((_day(hit[1]), hit[2], json.loads(r['detail'] or '{}').get('時間') or '', hit[3], int(hit[4] or 0)))
            for r in c.execute(f"SELECT learner_id, detail, at FROM old_logs WHERE source='audit' AND cat='course' AND learner_id IN ({m}) ORDER BY at, id", part):
                for k, v in json.loads(r['detail'] or '{}').items():
                    if v in ('加入', '移除'):
                        self.ev.setdefault((r['learner_id'], _name(k)), []).append((r['at'][:10], v == '加入'))

    def _enrolled(self, lid, name, day, now):
        """停課當天有沒有選這門課：看那天以前最後一次異動；沒有就看之後第一次（之後才加入＝當時沒選）；都沒有就照目前。"""
        evs, d = self.ev.get((lid, _name(name)), []), day.isoformat()
        before = [on for at, on in evs if at <= d]
        after = [on for at, on in evs if at > d]
        return before[-1] if before else not after[0] if after else now

    @staticmethod
    def unit(langs):
        """查不到課程設定時，一次扣幾堂的預設：日文、韓文 2 堂，其他 1 堂。"""
        return 2 if langs and set(langs) <= {'日文', '韓文'} else 1

    def _runs(self, co, day):
        sd, ed = _day(co['start_date']), _day(co['end_date'])
        return co['weekday'] == day.weekday() and (not sd or sd <= day) and (not ed or ed >= day)

    def card_langs(self, c, card_id):
        if card_id not in self.langs:
            self.langs[card_id] = {r['grp'] for r in c.execute('SELECT s.grp FROM card_subjects cs JOIN subjects s ON s.id=cs.subject_id WHERE cs.card_id=?', (card_id,))} & set(LANGS)
        return self.langs[card_id]

    def on(self, lid, day, langs=()):
        """這位學員這一天受影響的課：[dict(day, id, name, time, teacher, seen)]，依時間排。"""
        near = lambda d: d and abs((d - day).days) <= WEEKS * 7 and d.weekday() == day.weekday()
        fits = lambda grp: not langs or grp not in LANGS or grp in langs
        out = {}
        now = {r['course_id']: r for r in self.enr.get(lid, []) if not r['removed_at']}
        seen = {cid for cid, d, _m in self.att.get(lid, []) if near(d)}
        names = {n for l, n in self.ev if l == lid}
        for cid, co in self.courses.items():
            if not self._runs(co, day) or not fits(co['grp']) or not (cid in now or cid in seen or _name(co['name']) in names):
                continue
            if cid in seen or self._enrolled(lid, co['name'], day, cid in now):
                out[cid] = dict(day=day.isoformat(), id=cid, name=co['name'], time=f"{co['start']}～{co['end']}", teacher=co['teacher'] or '', seen=cid in seen, deduct=co['deduct'] or 1)
        for d, name, time, _mode, n in self.old.get(lid, []):
            start = time.partition('-')[0]
            if near(d) and fits(self.grp.get(_name(name))) and not any(_name(x['name']) == _name(name) and x['time'][:5] == start for x in out.values()):
                out[(name, start)] = dict(day=day.isoformat(), id=None, name=name, time=time.replace('-', '～'), teacher='', seen=True, deduct=n or self.unit([self.grp.get(_name(name))]))
        for x in out.values():
            x['month_n'] = self.month_n(lid, day, x)
        return sorted(out.values(), key=lambda x: (x['time'], x['name']))

    def month_n(self, lid, day, x):
        """停課那個月這門課實際出席幾天（不含缺課，和 classes.owed_sessions 同一個算法），給工作人員判斷，不影響延期。"""
        same = lambda d: d and (d.year, d.month) == (day.year, day.month)
        got = {d for cid, d, mode in self.att.get(lid, []) if x['id'] and cid == x['id'] and mode != ABSENT and same(d)}
        got |= {d for d, name, time, mode, _n in self.old.get(lid, []) if mode != ABSENT and same(d) and _name(name) == _name(x['name'])
                and time.partition('-')[0] == x['time'][:5]}
        return len(got)

    def row(self, c, r):
        """一筆延長紀錄受影響的課：dict(days=停課那幾天, courses=[…], other=這張方案的語言沒有課時改列其他語言的課, hit=其中有課的天數,
        unit=查不到課時預設補幾堂)；每門課的 deduct＝一次扣幾堂。"""
        langs, days = self.card_langs(c, r['card_id']), stop_days(r)
        got = [x for d in days for x in self.on(r['learner_id'], d, langs)]
        hit = len({x['day'] for x in got})
        # 舊系統延長時不分方案語言（2026-12-30 核對正式資料）：這張方案的語言當天沒有課，就把其他語言的課另外列出來，讓工作人員看得出原因
        other = [] if got or not langs else [x for d in days for x in self.on(r['learner_id'], d)]
        for x in got + other:
            d = _day(x['day'])
            x['label'] = f"{d.month}/{d.day}（{'一二三四五六日'[d.weekday()]}）"
        return dict(days=[d.isoformat() for d in days], courses=got, other=other, hit=hit, unit=self.unit(langs))
