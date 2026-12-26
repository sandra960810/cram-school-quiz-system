"""把舊系統（BrainBox）另外計算的「雲端課程剩餘堂數」補進新系統的雲端專用堂數（2026-12-26 使用者選「要，搬成雲端專用堂數」）。

搬移時舊系統的雲端堂數只寫在匯入紀錄（import_records 的「舊系統雲端課程：剩 N 堂」），沒有變成可以用的堂數；
這支把它寫進方案卡的 cards.gift_cloud：看雲端課程先扣這些堂數，用完才扣一般堂數。
只做一次：已經有雲端專用堂數的方案不動。預設試算，加 --apply 才寫入（先備份 instance/classes.db）。

- 舊系統一個方案拆成好幾張（英文＋日文）時只補在第一張使用中的，不會重複給
- 科目全部不限堂數、或算時間的方案（雙語密集班）不補：新系統看雲端本來就不扣堂、沒有 48 小時期限，補了反而多出限制
- 停用、已過期不能用的方案不補

用法（主機）：/opt/quiz-system/venv/bin/python tools/import_cloud_lessons.py [--apply]
"""
import collections
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BY = '系統（舊系統雲端堂數）'


def run(classes, c, out=print):
    """補上雲端專用堂數，回 {結果: 張數}。要不要存由呼叫端決定（commit／rollback）。"""
    n, learners, sizes, seen = collections.Counter(), set(), collections.Counter(), set()
    day = classes.today().isoformat()
    rows = c.execute('SELECT i.raw, i.legacy_no, cards.id, cards.learner_id, cards.plan_name, cards.active, cards.gift_cloud, '
                     f'(cards.end_date IS NULL OR {classes.CARD_UNTIL}>=?) AS usable '
                     "FROM import_records i JOIN cards ON cards.id=i.card_id WHERE i.origin='BrainBox' ORDER BY cards.id", (day,)).fetchall()
    for r in rows:
        m = re.fullmatch(r'剩 (\d+) 堂', json.loads(r['raw'] or '{}').get('舊系統雲端課程') or '')
        if not m or not int(m.group(1)):
            continue
        k = int(m.group(1))
        if not r['active'] or not r['usable']:
            n['略過：方案停用或已過期'] += 1
            continue
        if k >= 900:
            n['略過：舊系統用 999 代表不限'] += 1
            continue
        quotas = [x['quota'] for x in c.execute('SELECT quota FROM card_subjects WHERE card_id=? AND COALESCE(lent,0)=0', (r['id'],))]
        if classes.is_timed(r['plan_name']) or quotas and all(q is None for q in quotas):
            n['略過：不限堂數或算時間的方案（看雲端本來就不扣堂）'] += 1
            continue
        if (r['learner_id'], r['legacy_no']) in seen:
            n['略過：同一個舊方案拆開的另一張'] += 1
            continue
        seen.add((r['learner_id'], r['legacy_no']))
        if r['gift_cloud']:
            n['略過：已有雲端專用堂數'] += 1
            continue
        c.execute('UPDATE cards SET gift_cloud=? WHERE id=?', (k, r['id']))
        classes.log(c, r['learner_id'], '堂數調整', f"「{r['plan_name']}」補上舊系統剩餘的雲端堂數 {k} 堂（僅限觀看雲端課程）", by=BY)
        n['補上'] += 1
        n['堂數合計'] += k
        sizes[k] += 1
        learners.add(r['learner_id'])
    n['學員'] = len(learners)
    for k, v in n.items():
        out(f'{k}：{v}')
    out('各堂數的方案張數：' + '、'.join(f'{k} 堂 {v} 張' for k, v in sorted(sizes.items())))
    return n


def main():
    sys.path.insert(0, ROOT)
    os.chdir(ROOT)
    import app  # 註冊排課系統、找到 instance 路徑
    import classes
    apply = '--apply' in sys.argv
    with app.app.app_context(), classes.Tx() as c:
        run(classes, c)
        if not apply:
            c.rollback()
        print('已寫入' if apply else '試算，加 --apply 才寫入')


if __name__ == '__main__':
    main()
