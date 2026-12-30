"""停課補課的出席率（2026-12-30 使用者要求「本月的停課補課 看上兩個月的出席超過50% 就補給他」「沒有的話看之後或本月」）。

停課月份的前兩個月、同一門課合計出席超過 RATE（剛好一半不算）就列入補課；前兩個月沒有出席紀錄的，看停課當月與下個月。
只讀資料，不改任何東西。出席來自 attendance，加上換系統前沒有對到課程、留在 old_logs 的報到紀錄（同一天不重複算）。
"""
import json
from datetime import timedelta

import old_ext_courses as ox

RATE = 0.5


def month_of(d, n=0):
    """d 所在月份往後 n 個月的 1 號。"""
    i = d.year * 12 + d.month - 1 + n
    return d.replace(year=i // 12, month=i % 12 + 1, day=1)


_CACHE = {}


def old_records(K, d0, lid=None):
    """舊系統的紀錄 → (報到 [(學員id, 日期, 課名, 上課時間)], 開始選課日 {(學員id, 課名): 日期})。
    舊紀錄筆數多、只有匯入時才會增加，全部學員的結果留在記憶體，後台首頁與停課紀錄頁不用每次重讀（用最大編號判斷有沒有新匯入）。"""
    key = None
    if not lid:
        key = (K.db_path(), d0, K.q('SELECT MAX(id) AS n FROM old_logs')[0]['n'])
        got = _CACHE.get('all')      # (key, 結果) 一起換，多執行緒時不會拿到舊的結果
        if got and got[0] == key:
            return got[1]
    who, args = (' AND learner_id=?', (lid,)) if lid else ('', ())
    checkins, joined = [], {}
    for r in K.q("SELECT learner_id, text, detail FROM old_logs WHERE source='attendance' AND text>=?" + who, (d0,) + args):
        hit = ox._CHECKIN.match(r['text'] or '')
        if hit and hit[3] != K.ABSENT_MODE:
            start = (json.loads(r['detail'] or '{}').get('時間') or '').partition('-')[0]
            checkins.append((r['learner_id'], hit[1], ox._name(hit[2]), start))
    # 哪一天開始選這門課：新系統看選課紀錄；舊系統搬來的 created_at 是搬移時間，改看舊系統的選課異動
    for r in K.q("SELECT learner_id, detail, at FROM old_logs WHERE source='audit' AND cat='course' AND at>=?" + who, (d0,) + args):
        for name, v in json.loads(r['detail'] or '{}').items():
            if v == '加入':
                k = (r['learner_id'], ox._name(name))
                joined[k] = min(joined.get(k, '9999'), r['at'][:10])
    if key:
        _CACHE['all'] = (key, (checkins, joined))
    return checkins, joined


class Rater:
    """K＝classes 模組；first＝最早要看的停課月份（YYYY-MM）；stops＝已登記停課的 {(課程id, 日期)}；lid 空白＝全部學員。"""

    def __init__(self, K, first, stops, courses, ens, lid=None):
        self.K, self.stops, self.t = K, stops, K.today()
        self.d0 = month_of(ox._day(first + '-01'), -2).isoformat()
        self.off, self.held_, self.seen, self.first, self.since_ = ox.off_days(), {}, {}, {}, {}
        who, args = (' AND learner_id=?', (lid,)) if lid else ('', ())
        # 課程的開課日可能是換期的日子，更早就有人上課的以最早的出席為準（一定要看全部學員）
        for r in K.q('SELECT course_id, MIN(day) AS d FROM attendance WHERE cancelled_at IS NULL AND day>=? GROUP BY course_id', (self.d0,)):
            self.first[r['course_id']] = r['d']
        for r in K.q('SELECT learner_id, course_id, day FROM attendance WHERE cancelled_at IS NULL AND COALESCE(part,0)=0 AND mode<>? AND day>=?' + who,
                     (K.ABSENT_MODE, self.d0) + args):
            self.seen.setdefault((r['learner_id'], r['course_id']), set()).add(r['day'])
        by_name = {}
        for co in courses:
            by_name.setdefault(ox._name(co['name']), []).append(co)
        checkins, joined = old_records(K, self.d0, lid)
        for who_, day, name, start in checkins:
            for co in by_name.get(name, []):
                if ox._day(day).weekday() == co['weekday'] and start in ('', co['start']):
                    self.seen.setdefault((who_, co['id']), set()).add(day)
                    self.first[co['id']] = min(self.first.get(co['id'], day), day)
        names = {co['id']: ox._name(co['name']) for co in courses}
        for cid, es in ens.items():
            for e in es:
                d = joined.get((e['learner_id'], names.get(cid)), '') if e['created_by'] == K.MOVED_BY else (e['created_at'] or '')[:10]
                k = (e['learner_id'], cid)
                self.since_[k] = min(self.since_.get(k, d), d)

    def held(self, co, m):
        """這門課那個月實際開課的日期：不含停課日、換系統以前的連假、還沒到的日子。"""
        k = (co['id'], m)
        if k not in self.held_:
            sd, ed = self.K.pdate(co['start_date']), self.K.pdate(co['end_date'])
            f = ox._day(self.first.get(co['id']))
            sd = min(sd, f) if sd and f else sd
            days = [m + timedelta(days=i) for i in range(31)]
            self.held_[k] = [d.isoformat() for d in days if d.month == m.month and d < self.t and d.weekday() == co['weekday'] and (not sd or sd <= d)
                             and (not ed or d <= ed) and (co['id'], d.isoformat()) not in self.stops and d.isoformat() not in self.off]
        return self.held_[k]

    def rate(self, lid, co, day):
        """dict(label=看哪兩個月, n=出席幾次, of=開課幾次, ok=超過一半, wait=還沒有足夠紀錄、之後會再變)。"""
        m, k = month_of(ox._day(day)), (lid, co['id'])
        seen, since = self.seen.get(k, set()), self.since_.get(k, '')
        if seen and min(seen) < since:      # 退選後再加選等情況：之前就有上課的不從選課日算
            since = ''

        def one(a, b):
            of = [d for x in (a, b) for d in self.held(co, x) if d >= since]
            n = len([d for d in seen if d[:7] in (a.isoformat()[:7], b.isoformat()[:7])])
            n = min(n, len(of))      # 調課到別天上的也算，但不超過開課次數
            return dict(label=f'{a.month}、{b.month}月', n=n, of=len(of), ok=n > len(of) * RATE, wait=False)
        got = one(month_of(m, -2), month_of(m, -1))
        if got['n']:
            return got
        got = one(m, month_of(m, 1))
        got['wait'] = not got['ok'] and self.t < month_of(m, 2)
        return got
