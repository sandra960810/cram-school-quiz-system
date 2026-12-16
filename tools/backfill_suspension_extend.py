"""停課自動延長方案期限上線前已登記的停課，補做延長（2026-12-16）。

預設只列出會延長哪些方案；加 --apply 才寫入。已補過的停課（suspension_items 有紀錄）不重做。
用法（主機）：/opt/quiz-system/venv/bin/python tools/backfill_suspension_extend.py [--apply]
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import app  # noqa: E402,F401  （註冊排課系統、找到 instance 路徑）
import classes  # noqa: E402


def main():
    apply = '--apply' in sys.argv
    with app.app.app_context():
        rows = classes.q('SELECT * FROM suspensions WHERE cancelled_at IS NULL AND id NOT IN (SELECT DISTINCT susp_id FROM suspension_items) '
                         'ORDER BY day')
        total = 0
        with classes.Tx() as c:
            for s in rows:
                co = classes.course(s['course_id'])
                d = classes.pdate(s['day'])
                if not co or not d:
                    continue
                n = classes.extend_for_suspension(c, s['id'], co, d, s['reason'] or '', by='系統（補做停課延期）')
                print(f"{s['day']} {co['name']}：{n} 張方案延長 {classes.SUSPEND_EXTEND_DAYS} 天")
                total += n
            if not apply:
                c.rollback()
        print(f"共 {len(rows)} 筆停課、{total} 張方案" + ('，已寫入' if apply else '（試算，加 --apply 才寫入）'))


if __name__ == '__main__':
    main()
