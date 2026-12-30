"""舊系統（BrainBox）停課延長：那幾天這位學員受影響的是哪些課（2026-12-30 使用者要求「這種的要顯示哪堂課」）。

舊系統只記停課日與假期名稱，沒有記是哪堂課，所以這裡一律是**推算**，只用來顯示，不改任何資料：
- 選課：搬來的選課沒有原本的選課日期（created_at 是搬移時間），用舊系統的選課異動紀錄還原停課當天有沒有選那門課
- 出席：停課日前後 WEEKS 週內，同一門課、同一個星期幾有出席過 → seen=True；只有選課、前後都沒有出席 → seen=False
- 課程已結束、沒有搬進新系統的課，用舊系統報到紀錄的課名與時間（老師查不到就空白）
查不到就回空清單，不猜。
"""
import json
import re
from datetime import date, timedelta

WEEKS = 5      # 停課日前後幾週內的出席算數
ABSENT = '缺課'
_CHECKIN = re.compile(r'^(\d{4}-\d\d-\d\d)「(.+)」（([^（）]*)）報到')


def _day(s):
    try:
        return date.fromisoformat(str(s or '')[:10])
    except ValueError:
        return None


def _name(s):
    return re.sub(r'\s+', '', s or '')


class Finder:
    """一次讀好課程與這些學員的選課、出席、舊紀錄，之後逐日查。c＝sqlite 連線（row_factory=Row），只讀。"""

    def __init__(self, c, lids):
        lids = sorted({int(x) for x in lids})
        self.courses = {r['id']: dict(r) for r in c.execute('SELECT c.id, c.name, c.weekday, c.start, c.end, c.start_date, c.end_date, t.name AS teacher '
                                                            'FROM courses c LEFT JOIN teachers t ON t.id=c.teacher_id')}
        self.enr, self.att, self.old, self.ev = {}, {}, {}, {}
        for i in range(0, len(lids), 500):
            part = lids[i:i + 500]
            m = ','.join('?' * len(part))
            for r in c.execute(f'SELECT learner_id, course_id, mode, created_at, created_by, removed_at FROM enrollments WHERE learner_id IN ({m})', part):
                self.enr.setdefault(r['learner_id'], []).append(r)
            for r in c.execute(f'SELECT learner_id, course_id, day, mode FROM attendance WHERE cancelled_at IS NULL AND learner_id IN ({m})', part):
                self.att.setdefault(r['learner_id'], []).append((r['course_id'], _day(r['day']), r['mode']))
            for r in c.execute(f"SELECT learner_id, text, detail FROM old_logs WHERE source='attendance' AND learner_id IN ({m})", part):
                hit = _CHECKIN.match(r['text'] or '')
                if hit:
                    self.old.setdefault(r['learner_id'], []).append((_day(hit[1]), hit[2], json.loads(r['detail'] or '{}').get('時間') or '', hit[3]))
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

    def _runs(self, co, day):
        sd, ed = _day(co['start_date']), _day(co['end_date'])
        return co['weekday'] == day.weekday() and (not sd or sd <= day) and (not ed or ed >= day)

    def on(self, lid, day):
        """這位學員這一天受影響的課：[dict(day, id, name, time, teacher, seen)]，依時間排。"""
        near = lambda d: d and abs((d - day).days) <= WEEKS * 7 and d.weekday() == day.weekday()
        out = {}
        now = {r['course_id']: r for r in self.enr.get(lid, []) if not r['removed_at']}
        seen = {cid for cid, d, _m in self.att.get(lid, []) if near(d)}
        names = {n for l, n in self.ev if l == lid}
        for cid, co in self.courses.items():
            if not self._runs(co, day) or not (cid in now or cid in seen or _name(co['name']) in names):
                continue
            if cid in seen or self._enrolled(lid, co['name'], day, cid in now):
                out[cid] = dict(day=day.isoformat(), id=cid, name=co['name'], time=f"{co['start']}～{co['end']}", teacher=co['teacher'] or '', seen=cid in seen)
        for d, name, time, _mode in self.old.get(lid, []):
            start = time.partition('-')[0]
            if near(d) and not any(_name(x['name']) == _name(name) and x['time'][:5] == start for x in out.values()):
                out[(name, start)] = dict(day=day.isoformat(), id=None, name=name, time=time.replace('-', '～'), teacher='', seen=True)
        return sorted(out.values(), key=lambda x: (x['time'], x['name']))
