"""把舊系統（BrainBox）的方案期限調整紀錄匯進「停課影響紀錄 → 舊系統延長」（2026-12-28）。

使用者要求：學生端顯示的期限改回買課程當時設定的日期，被停課影響、舊系統自動延長過的紀錄列在停課影響，方便之後判斷延期。
這支**只新增 old_extends 的紀錄，不改方案的結束日**；學生端顯示的日期由 classes.student_cards 扣掉待處理的天數。

輸入是 JSON 陣列（由櫃台電腦的舊系統資料整理，不含姓名、電話、信箱；用完就刪除，不進 git），一筆一次調整：
  {"plan": 舊方案編號, "id": 舊紀錄編號, "kind": "auto|stop|leave|manual", "stop_date": "2026-10-09", "reason": "國慶日",
   "days": 1, "before": "2027-01-01", "after": "2027-01-02", "by": "操作者", "at": "2026-09-30 12:00"}
kind：auto＝停課批次自動延長、stop＝人工延長但原因是停課或老師請假、leave＝學員請假、manual＝其他人工調整。
舊方案拆成幾張方案卡的，每一張都有一份。可以重複執行，已匯入的（方案卡＋舊紀錄編號相同）略過、不影響已判斷的結果。

用法（主機）：/opt/quiz-system/venv/bin/python tools/import_old_extends.py 檔案.json [--apply]
"""
import json
import os
import re
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

DATE = re.compile(r'\d{4}-\d\d-\d\d$')


def clean(r):
    """檢查一筆的格式，不對就直接停下來（不要匯入一半）。"""
    x = dict(plan=str(r['plan']), id=str(r['id']), kind=r['kind'], days=int(r['days']), stop_date=(r.get('stop_date') or '')[:10],
             before=(r.get('before') or '')[:10], after=(r.get('after') or '')[:10], reason=(r.get('reason') or '').strip()[:200],
             by=(r.get('by') or '')[:60], at=(r.get('at') or '')[:19])
    assert x['kind'] in ('auto', 'stop', 'leave', 'manual'), r
    assert all(not x[k] or DATE.match(x[k]) for k in ('stop_date', 'before', 'after')), r
    assert x['kind'] != 'auto' or x['days'] > 0, r
    return x


def run(classes, rows, apply=False, out=print):
    rows = [clean(r) for r in rows]
    n, cards, people, miss, moved = Counter(), {}, {}, set(), []
    with classes.Tx() as c:
        at = classes.now_str()
        by_plan = {}
        for r in c.execute("SELECT DISTINCT ir.legacy_no, cards.id, cards.learner_id, cards.end_date, ir.raw FROM import_records ir "
                           "JOIN cards ON cards.id=ir.card_id WHERE ir.origin='BrainBox'").fetchall():
            by_plan.setdefault(r['legacy_no'], {})[r['id']] = r
        for x in rows:
            if x['plan'] not in by_plan:
                miss.add(x['plan'])
                continue
            for card in by_plan[x['plan']].values():
                cur = c.execute('INSERT OR IGNORE INTO old_extends (learner_id, card_id, old_id, kind, stop_date, reason, days, before, after, by, at, status, imported_at) '
                                'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                                (card['learner_id'], card['id'], x['id'], x['kind'], x['stop_date'], x['reason'], x['days'], x['before'], x['after'],
                                 x['by'], x['at'], 'pending' if x['kind'] == 'auto' else 'extended', at))
                n[x['kind'] if cur.rowcount else '已匯入過'] += 1
                cards.setdefault(x['kind'], {})[card['id']] = card
                people.setdefault(x['kind'], set()).add(card['learner_id'])
        for cid, card in sorted(cards.get('auto', {}).items()):      # 搬過來以後結束日又改過的，列出來人工核對
            check = json.loads(card['raw'] or '{}').get('_check')
            if check and json.loads(check)[0][2] != card['end_date']:
                moved.append(f"學員 {card['learner_id']} 方案卡 {cid}：搬入時 {json.loads(check)[0][2]}，現在 {card['end_date']}")
        loose = [r['id'] for r in c.execute("SELECT id FROM cards WHERE created_by=? AND id NOT IN (SELECT card_id FROM import_records WHERE card_id IS NOT NULL)",
                                            (classes.MOVED_BY,))]      # 搬入後才拆開的方案卡，沒有匯入紀錄、對不到
        if not apply:
            c.rollback()
    for k, name in classes.OLD_EXT_KINDS.items():
        out(f"{name}：新增 {n[k]} 筆，{len(cards.get(k, {}))} 張方案卡、{len(people.get(k, ()))} 位學員")
    out(f"已匯入過 {n['已匯入過']} 筆；找不到方案的舊方案編號 {len(miss)} 個：{'、'.join(sorted(miss)) or '無'}")
    out(f'搬入後結束日改過的方案 {len(moved)} 張' + ''.join('\n  ' + m for m in moved))
    out(f"沒有匯入紀錄、對不到舊方案的搬入方案卡 {len(loose)} 張：{'、'.join(map(str, loose)) or '無'}")
    out('已寫入' if apply else '（試算，加 --apply 才寫入）')
    return n


if __name__ == '__main__':
    path = os.path.abspath([a for a in sys.argv[1:] if not a.startswith('--')][0])
    os.chdir(ROOT)
    import app  # noqa: F401  （註冊排課系統、找到 instance 路徑）
    import classes
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    with app.app.app_context():
        run(classes, data, '--apply' in sys.argv)
