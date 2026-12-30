"""列出請假合計已超過上限的方案（2026-12-30 改成合計上限後核對用）。只看不改，不印姓名、電話，只印學員編號。

用法（主機）：/opt/quiz-system/venv/bin/python tools/leave_over_limit.py
另列出：待審核的申請筆數、上課期間 18 個月以上的不限堂數方案數（協議書寫這種方案請假累加最長 180 天，系統是 90 天）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def run(classes, out=print):
    over, long_, people = [], 0, set()
    for l in classes.q('SELECT DISTINCT learner_id FROM cards WHERE active=1 AND end_date>=?', (classes.today().isoformat(),)):
        for x in classes.cards_of(l['learner_id']):
            if not x['leave_always'] or x['state'] not in ('on', 'soon'):
                continue
            people.add(l['learner_id'])
            long_ += (classes.card_days(x) or 0) >= 540
            if x['leave_used'] + x['leave_wait'] > x['leave_cap']:
                over.append((l['learner_id'], x['plan_name'], x['leave_used'], x['leave_wait'], x['leave_cap']))
    pend = classes.q1("SELECT COUNT(*) n FROM leaves WHERE status='pending'")['n']
    out(f'可請假的時間制、不限堂數學員 {len(people)} 位；18 個月以上的方案 {long_} 張')
    out(f"待審核的請假 {pend} 筆")
    out(f'請假合計超過上限 {len({x[0] for x in over})} 位、{len(over)} 張方案')
    for x in over:
        out('  學員 %s「%s」已請 %s 天、待審核 %s 天，上限 %s 天' % x)
    return over


if __name__ == '__main__':
    os.chdir(ROOT)
    import app
    import classes
    with app.app.app_context():
        run(classes)
