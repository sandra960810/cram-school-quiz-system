"""AI 學習報告的圖表（2026-12 使用者要求「AI學習報告看起來比較專業要有圖表」）。

資料由 ai_tutor.chart_data 從作答紀錄算好，這裡只負責畫成 SVG／HTML：
- vocab     學過的字裡熟／不熟（甜甜圈圖）＋學過幾字／字庫總數（進度條）
- trend     各科歷次答對率（折線圖，共用 0～100% 一條軸）
- skills    各題型答對率（橫條圖，低的排前面）
- activity  最近 8 週每週複習的單字、完成的測驗（兩張小長條圖，各自的刻度，不疊在一起）

伺服器端畫好 SVG：不用載入外部套件、列印成 PDF 也清楚。顏色用 CSS class（.c1～.c4），
色碼在 static/theme.css 的 --chart-1～4（已用色盲檢查工具驗過），這裡不寫死色碼。
每個點、每根長條都有 <title>，滑鼠移上去會顯示數字。
"""
import math

from markupsafe import Markup, escape


def _t(s):
    return str(escape(s))


def vocab_donut(v):
    """甜甜圈畫「學過的字裡熟與不熟的比例」，下面一條進度條畫「學過幾字／字庫總數」
    （字庫有幾千字，全部畫進甜甜圈的話熟與不熟會小到看不見）。"""
    if not v or not (v['fam'] + v['unf']):
        return None
    total, fam, unf = v['total'], v['fam'], v['unf']
    learned = fam + unf
    r, w = 62, 18
    c = 2 * math.pi * r
    segs, start = [], 0.0
    for cls, val, label in (('c1', fam, '熟'), ('c2', unf, '不熟')):
        if not val:
            continue
        ln = c * val / learned
        gap = 2 if val != learned else 0          # 段與段之間留 2px 底色
        segs.append(f'<circle class="seg {cls}" r="{r}" cx="80" cy="80" fill="none" stroke-width="{w}" '
                    f'stroke-dasharray="{max(ln - gap, 0.5):.2f} {c:.2f}" stroke-dashoffset="{-start:.2f}">'
                    f'<title>{label} {val} 字（{round(val * 100 / learned)}%）</title></circle>')
        start += ln
    pct = round(fam * 100 / learned)
    svg = (f'<svg class="donut" viewBox="0 0 160 160" role="img" aria-label="學過的 {learned} 字裡：熟 {fam}、不熟 {unf}">'
           f'<g transform="rotate(-90 80 80)">{"".join(segs)}</g>'
           f'<text x="80" y="80" class="big" text-anchor="middle">{pct}%</text>'
           f'<text x="80" y="100" class="sub" text-anchor="middle">已經熟了</text></svg>')
    legend = (f'<ul class="ch-legend col">'
              f'<li><i class="sw c1"></i>熟<b>{fam}</b>字</li>'
              f'<li><i class="sw c2"></i>不熟<b>{unf}</b>字</li></ul>')
    cover = learned * 100 / total
    bar = (f'<div class="cover"><div class="cover-l"><span>已學 <b>{learned}</b> ／ 字庫 {total} 字</span>'
           f'<b>{round(cover) if cover >= 1 else "<1"}%</b></div>'
           f'<div class="sk-track"><div class="sk-fill c1" style="width:{max(cover, 0.6):.1f}%"></div></div></div>')
    return Markup(f'<div class="donut-wrap">{svg}{legend}</div>{bar}')


def skill_bars(skills):
    if not skills:
        return None
    rows = []
    for s in skills:
        rows.append(f'<div class="sk-row" title="{_t(s["label"])}：答對 {s["r"]}/{s["n"]}">'
                    f'<div class="sk-l">{_t(s["label"])}</div>'
                    f'<div class="sk-track"><div class="sk-fill c1" style="width:{max(s["pct"], 1)}%"></div>'
                    f'<i class="sk-ref" style="left:80%"></i></div>'
                    f'<div class="sk-v">{s["pct"]}%<small>{s["r"]}/{s["n"]}</small></div></div>')
    return Markup('<div class="skills">' + ''.join(rows) +
                  '<p class="ch-note"><i class="ref-key"></i>虛線是 80%：低於這條線的題型建議多練</p></div>')


def trend_lines(trend):
    if not trend or not any(len(s['points']) for s in trend):
        return None
    W, H, L, R, T, B = 640, 250, 50, 58, 14, 30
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
        if x(t) - last_x >= 56 and at not in shown:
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
        f'<li><i class="sw c{i + 1}"></i>{_t(s["name"])}<small>（{len(s["points"])} 次）</small></li>'
        for i, s in enumerate(trend)) + '</ul>'
    return Markup(legend + '<div class="trend-wrap">' + ''.join(out) + '</div>')


def _week_bars(title, unit, weeks, vals, cls):
    W, H, L, T, B = 300, 150, 6, 18, 24
    top = max(vals) or 1
    bw = (W - 2 * L) / len(vals)
    out = [f'<figure class="mini"><figcaption>{title}</figcaption>'
           f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{title}">'
           f'<line class="grid base" x1="{L}" x2="{W - L}" y1="{H - B}" y2="{H - B}"/>']
    for i, v in enumerate(vals):
        h = (H - T - B) * v / top
        bx = L + i * bw + bw * 0.2
        if v:
            out.append(f'<path class="bar {cls}" d="M{bx:.1f},{H - B} v{-(h - 3):.1f} q0,-3 3,-3 h{bw * 0.6 - 6:.1f} '
                       f'q3,0 3,3 v{h - 3:.1f} z"><title>{weeks[i]} 那週：{v} {unit}</title></path>'
                       f'<text class="val" x="{bx + bw * 0.3:.1f}" y="{H - B - h - 4:.1f}" text-anchor="middle">{v}</text>')
        if i % 2 == 1 or len(vals) <= 4:
            out.append(f'<text class="ax" x="{bx + bw * 0.3:.1f}" y="{H - 6}" text-anchor="middle">{weeks[i]}</text>')
    out.append('</svg></figure>')
    return ''.join(out)


def activity_bars(a):
    if not a:
        return None
    return Markup('<div class="minis">'
                  + _week_bars('每週複習的單字', '字', a['weeks'], a['words'], 'c1')
                  + _week_bars('每週完成的測驗／模考', '次', a['weeks'], a['tests'], 'c2')
                  + '</div><p class="ch-note">日期是每週一；單字以最後一次滑卡的時間計算。</p>')


def render_all(data):
    return {'vocab': vocab_donut(data.get('vocab')), 'trend': trend_lines(data.get('trend')),
            'skills': skill_bars(data.get('skills')), 'activity': activity_bars(data.get('activity'))}
