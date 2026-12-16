"""在主機上切換排課選課的開放狀態（和後台「系統開放狀態」同一個設定）。

用法：/opt/quiz-system/venv/bin/python tools/classes_open.py status|staff|staff_off
  staff      只開放後台給所有工作人員（學生端仍關閉）
  staff_off  後台改回僅擁有者
全部開放（含學生端）請由擁有者在後台按，會一併補送 AI學習系統開通申請。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import app  # noqa: E402
import classes  # noqa: E402


def main():
    act = sys.argv[1] if len(sys.argv) > 1 else 'status'
    with app.app.app_context():
        if act in ('staff', 'staff_off'):
            classes.set_staff_open(act == 'staff')
        elif act != 'status':
            print(__doc__)
            sys.exit(1)
        print(f"學生端（全部開放）：{'開' if classes.is_open() else '關'}；後台給工作人員：{'開' if classes.staff_open() or classes.is_open() else '關'}")


if __name__ == '__main__':
    main()
