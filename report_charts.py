"""AI 學習報告的走勢圖：各科歷次答對率（折線圖，共用 0～100% 一條軸）。

資料由 ai_tutor.trend_data 從作答紀錄算好，這裡只負責畫成 SVG。
2026-12 使用者反映報告太不簡潔，選了「保留走勢圖」的方案，原本的單字甜甜圈、題型長條、每週學習量三張圖已拿掉。

伺服器端畫好 SVG：不用載入外部套件、列印成 PDF 也清楚。顏色用 CSS class（.c1～.c4），
色碼在 static/theme.css 的 --chart-1～4（已用色盲檢查工具驗過），這裡不寫死色碼。
每個點都有 <title>，滑鼠移上去會顯示數字。
"""
from markupsafe import Markup, escape


def _t(s):
    return str(escape(s))


def trend_lines(trend, small=False):
    """small：手機版，畫布窄一點，字才不會被縮到看不清楚。"""
    if not trend or not any(len(s['points']) for s in trend):
        return None
    W, H, L, R, T, B = (340, 230, 40, 44, 14, 28) if small else (640, 250, 50, 58, 14, 30)
    ts = [p['ts'] for s in trend for p in s['points']]
    lo, hi = min(ts), max(ts)

    def x(t):
        return L + (W - L - R) / 2 if hi == lo else L + (t - lo) / (hi - lo) * (W - L - R)

    def y(pct):
        return T + (100 - pct) / 100 * (H - T - B)

    out = [f'<svg class="trend" viewBox="0 0 {W} {H}" role="img" aria-label="各科歷次答對率">']
    for g in (0, 25, 50, 75, 100):
        out.append(f'<line class="grid{" base" if g == 0 else ""}" x1="{L}" x2="{W - R}" y1="{y(g):.1f}" y2="{y(g):.1f}"/>'
                   f'<text class="ax" x="{L - 8}" y="{y(g) + 4:.1f}" text-anchor="end">{g}%</text>')
    # x 軸日期：最多 6 個，不重疊
    dates = sorted({(p['ts'], p['at']) for s in trend for p in s['points']})
    shown, last_x = [], -99
    for t, at in dates:
        if x(t) - last_x >= 52 and at not in shown:
            out.append(f'<text class="ax" x="{x(t):.1f}" y="{H - 8}" text-anchor="middle">{at}</text>')
            shown.append(at)
            last_x = x(t)
    ends = []
    for i, s in enumerate(trend):
        cls = f'c{i + 1}'
        pts = s['points']
        if len(pts) > 1:
            d = ' '.join(f'{x(p["ts"]):.1f},{y(p["pct"]):.1f}' for p in pts)
            out.append(f'<polyline class="ln {cls}" points="{d}"/>')
        for p in pts:
            out.append(f'<circle class="dot {cls}" cx="{x(p["ts"]):.1f}" cy="{y(p["pct"]):.1f}" r="4.5">'
                       f'<title>{_t(s["name"])} {p["at"]}：{p["pct"]}%（{p["r"]}/{p["n"]}）</title></circle>'
                       f'<circle class="hit" cx="{x(p["ts"]):.1f}" cy="{y(p["pct"]):.1f}" r="12">'
                       f'<title>{_t(s["name"])} {p["at"]}：{p["pct"]}%（{p["r"]}/{p["n"]}）</title></circle>')
        last = pts[-1]
        ends.append([y(last['pct']), x(last['ts']), last['pct']])
    # 線尾標最後一次的數字，彼此至少隔 14px
    order = sorted(range(len(ends)), key=lambda k: ends[k][0])
    prev = -99
    for k in order:
        ends[k][0] = max(ends[k][0], prev + 14)
        prev = ends[k][0]
    for yy, xx, pct in ends:
        out.append(f'<text class="end" x="{xx + 9:.1f}" y="{yy + 4:.1f}">{pct}%</text>')
    out.append('</svg>')
    legend = '<ul class="ch-legend">' + ''.join(
        f'<li><i class="sw c{i + 1}"></i>{_t(s["name"])}</li>'
        for i, s in enumerate(trend)) + '</ul>'
    return Markup(legend + ''.join(out))
