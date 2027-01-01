"""试卷 MD 中的版式指令：`{{名称 key=value ...}}` → HTML/SVG。

家长可直接编辑 MD 里的指令行；渲染时由 render_pdf.py 展开。
所有图形都由代码生成（纯 SVG，无第三方依赖），缺参数直接报错，不画“差不多”的图。
"""
from __future__ import annotations

import argparse
import base64
import math
import re
import shlex
import sys
from html import escape
from pathlib import Path

# ---- 田字格 / 拼音格 -------------------------------------------------------


def _svg_data_uri(svg: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


_CROSS = _svg_data_uri(
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100' preserveAspectRatio='none'>"
    "<g stroke='#999' stroke-width='1.5' stroke-dasharray='6,5' fill='none'>"
    "<line x1='50' y1='0' x2='50' y2='100'/><line x1='0' y1='50' x2='100' y2='50'/></g></svg>"
)
# 四线三格：四条横线等分上中下三格，供手写拼音（看字写拼音）
_PINYIN_LINES = _svg_data_uri(
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 90' preserveAspectRatio='none'>"
    "<line x1='0' y1='2' x2='100' y2='2' stroke='#666' stroke-width='1.5'/>"
    "<line x1='0' y1='31' x2='100' y2='31' stroke='#999' stroke-width='1.2' stroke-dasharray='5,4'/>"
    "<line x1='0' y1='60' x2='100' y2='60' stroke='#555' stroke-width='1.5'/>"
    "<line x1='0' y1='88' x2='100' y2='88' stroke='#666' stroke-width='1.5'/></svg>"
)


def tianzige(n="8", chars=""):
    """一行 n 个田字格；chars 非空时依次印出浅色范字（描红/抄写用）。"""
    n = int(n)
    cells = []
    for i in range(n):
        ch = escape(chars[i]) if i < len(chars) else ""
        cells.append(f"<span class='tzg'>{ch}</span>")
    return f"<span class='gridrow'>{''.join(cells)}</span>"


def pinyin_tianzige(py="", chars=""):
    """拼音格 + 田字格。py 给拼音（空格分隔音节）则印拼音、田字格留白（看拼音写词语）；
    chars 给汉字则印汉字、拼音格印四线三格留白（看字写拼音）。两者音节/字数必须一致。"""
    syll = py.split()
    if syll and chars and len(syll) != len(chars):
        raise ValueError(f"拼音音节数 {len(syll)} 与汉字数 {len(chars)} 不一致")
    n = len(syll) or len(chars)
    if n == 0:
        raise ValueError("pinyin_tianzige 需要 py 或 chars")
    py_cls = "pyg" if syll else "pyg pyg-empty"
    units = []
    for i in range(n):
        p = escape(syll[i]) if syll else ""
        c = escape(chars[i]) if chars else ""
        units.append(
            f"<span class='pzu'><span class='{py_cls}'>{p}</span><span class='tzg'>{c}</span></span>"
        )
    return f"<span class='pzword'>{''.join(units)}</span>"


def fourline(rows="2"):
    """英语四线三格，rows 行。基线（第三条线）加粗。"""
    rows = int(rows)
    h = 12  # 每行 12mm，三格各 4mm
    parts = []
    for r in range(rows):
        y0 = r * (h + 4)
        parts.append(
            f"<line x1='0' y1='{y0}' x2='178' y2='{y0}' stroke='#888' stroke-width='0.3'/>"
            f"<line x1='0' y1='{y0 + 4}' x2='178' y2='{y0 + 4}' stroke='#888' stroke-width='0.3' stroke-dasharray='1.5,1'/>"
            f"<line x1='0' y1='{y0 + 8}' x2='178' y2='{y0 + 8}' stroke='#000' stroke-width='0.5'/>"
            f"<line x1='0' y1='{y0 + 12}' x2='178' y2='{y0 + 12}' stroke='#888' stroke-width='0.3'/>"
        )
    total = rows * (h + 4) - 4
    return (
        f"<div class='fourline'><svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 178 {total}' "
        f"width='100%' style='height:{total}mm'>{''.join(parts)}</svg></div>"
    )


def workspace(h="30", label="解："):
    return f"<div class='workspace' style='height:{int(h)}mm'><span>{escape(label)}</span></div>"


def blank(n="4"):
    return f"<span class='blank' style='min-width:{float(n)}em'>&nbsp;</span>"


# ---- 数学图形 -------------------------------------------------------------

def _num(v, name):
    try:
        x = float(v)
    except ValueError:
        raise ValueError(f"参数 {name}={v!r} 不是数字")
    if x <= 0:
        raise ValueError(f"参数 {name} 必须大于 0")
    return x


def _fmt(x):
    return str(int(x)) if float(x).is_integer() else str(x)


def fig_rect(w=None, h=None, unit="厘米"):
    """长方形，标注长和宽；比例按真实数值缩放。w/h 传 ? 表示不标数值。"""
    if w is None or h is None:
        raise ValueError("fig_rect 需要 w 和 h")
    wv, hv = (None if w == "?" else _num(w, "w")), (None if h == "?" else _num(h, "h"))
    rw, rh = _num(w if wv else "1", "w"), _num(h if hv else "1", "h")
    scale = min(60 / rw, 36 / rh)
    pw, ph = max(rw * scale, 18), max(rh * scale, 12)
    x0, y0 = 14, 6
    wl = f"{_fmt(wv)}{escape(unit)}" if wv else "?"
    hl = f"{_fmt(hv)}{escape(unit)}" if hv else "?"
    svg = (
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {pw + 34} {ph + 20}' "
        f"style='width:{pw + 34}mm;height:{ph + 20}mm'>"
        f"<rect x='{x0}' y='{y0}' width='{pw}' height='{ph}' fill='none' stroke='#000' stroke-width='0.5'/>"
        f"<text x='{x0 + pw / 2}' y='{y0 + ph + 7}' text-anchor='middle' font-size='4'>{wl}</text>"
        f"<text x='{x0 - 2}' y='{y0 + ph / 2 + 1.5}' text-anchor='end' font-size='4'>{hl}</text></svg>"
    )
    return f"<div class='fig'>{svg}</div>"


def fig_clock(h=None, m=None):
    """钟面：整点/几时几分。时针按分钟连续偏移，和真实钟表一致。"""
    if h is None or m is None:
        raise ValueError("fig_clock 需要 h 和 m")
    hh, mm = int(h), int(m)
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"时间 {hh}:{mm} 不合法")
    r, cx, cy = 22, 25, 25
    parts = [f"<circle cx='{cx}' cy='{cy}' r='{r}' fill='none' stroke='#000' stroke-width='0.7'/>"]
    for i in range(60):
        a = math.radians(i * 6)
        long_ = i % 5 == 0
        r1 = r - (3 if long_ else 1.5)
        parts.append(
            f"<line x1='{cx + r * math.sin(a):.2f}' y1='{cy - r * math.cos(a):.2f}' "
            f"x2='{cx + r1 * math.sin(a):.2f}' y2='{cy - r1 * math.cos(a):.2f}' "
            f"stroke='#000' stroke-width='{0.5 if long_ else 0.2}'/>"
        )
    for i in range(1, 13):
        a = math.radians(i * 30)
        tx, ty = cx + (r - 5.6) * math.sin(a), cy - (r - 5.6) * math.cos(a)
        parts.append(
            f"<text x='{tx:.2f}' y='{ty + 1.4:.2f}' text-anchor='middle' font-size='3.8'>{i}</text>"
        )
    ha = math.radians(((hh % 12) + mm / 60) * 30)
    ma = math.radians(mm * 6)
    parts.append(
        f"<line x1='{cx}' y1='{cy}' x2='{cx + 9.5 * math.sin(ha):.2f}' y2='{cy - 9.5 * math.cos(ha):.2f}' "
        f"stroke='#000' stroke-width='1.2' stroke-linecap='round'/>"
        f"<line x1='{cx}' y1='{cy}' x2='{cx + 13.8 * math.sin(ma):.2f}' y2='{cy - 13.8 * math.cos(ma):.2f}' "
        f"stroke='#000' stroke-width='0.7' stroke-linecap='round'/>"
        f"<circle cx='{cx}' cy='{cy}' r='1' fill='#000'/>"
    )
    svg = (
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 50 50' style='width:42mm;height:42mm'>"
        f"{''.join(parts)}</svg>"
    )
    return f"<div class='fig'>{svg}</div>"


def fig_bars(data=None, title="", ymax=None, step="1"):
    """条形统计图。data='苹果:5,香蕉:8,梨:3'；ymax 缺省取数据最大值向上取到 step 的倍数。"""
    if not data:
        raise ValueError("fig_bars 需要 data，如 data='苹果:5,香蕉:8'")
    items = []
    for kv in data.split(","):
        k, _, v = kv.partition(":")
        if not k.strip() or not v.strip():
            raise ValueError(f"data 项格式应为 名称:数值，实际 {kv!r}")
        items.append((k.strip(), _num(v, k)))
    st = _num(step, "step")
    data_max = max(v for _, v in items)
    top = _num(ymax, "ymax") if ymax else math.ceil(data_max / st) * st
    if top < data_max:
        raise ValueError(f"ymax={_fmt(top)} 小于数据最大值 {_fmt(data_max)}，柱形会超出图表区域")
    W, H, L, B = 90, 55, 12, 10  # 画布宽高、左边距、底边距
    ph = H - B - 6
    pw = W - L - 4
    parts = []
    t = 0.0
    while t <= top + 1e-9:
        y = H - B - t / top * ph
        parts.append(
            f"<line x1='{L}' y1='{y:.2f}' x2='{L + pw}' y2='{y:.2f}' stroke='#bbb' stroke-width='0.2'/>"
            f"<text x='{L - 1.5}' y='{y + 1.2:.2f}' text-anchor='end' font-size='3.2'>{_fmt(t)}</text>"
        )
        t += st
    bw = pw / len(items) * 0.5
    for i, (k, v) in enumerate(items):
        cx = L + pw / len(items) * (i + 0.5)
        bh = v / top * ph
        parts.append(
            f"<rect x='{cx - bw / 2:.2f}' y='{H - B - bh:.2f}' width='{bw:.2f}' height='{bh:.2f}' "
            f"fill='#ddd' stroke='#000' stroke-width='0.3'/>"
            f"<text x='{cx:.2f}' y='{H - B + 4.5}' text-anchor='middle' font-size='3.4'>{escape(k)}</text>"
        )
    parts.append(
        f"<line x1='{L}' y1='{H - B}' x2='{L + pw}' y2='{H - B}' stroke='#000' stroke-width='0.4'/>"
        f"<line x1='{L}' y1='{H - B}' x2='{L}' y2='{H - B - ph - 2}' stroke='#000' stroke-width='0.4'/>"
    )
    if title:
        parts.append(f"<text x='{W / 2}' y='4' text-anchor='middle' font-size='3.8'>{escape(title)}</text>")
    svg = (
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {W} {H}' "
        f"style='width:{W}mm;height:{H}mm'>{''.join(parts)}</svg>"
    )
    return f"<div class='fig'>{svg}</div>"


def _flt(v, name, lo=None, hi=None):
    """解析浮点参数，可限定闭区间 [lo, hi]；可为 0 或负数（_num 要求必须 > 0）。"""
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"参数 {name}={v!r} 不是数字")
    if lo is not None and x < lo:
        raise ValueError(f"参数 {name}={_fmt(x)} 不能小于 {_fmt(lo)}")
    if hi is not None and x > hi:
        raise ValueError(f"参数 {name}={_fmt(x)} 不能大于 {_fmt(hi)}")
    return x


def _int(v, name, lo=None, hi=None):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"参数 {name}={v!r} 不是整数")
    if not x.is_integer():
        raise ValueError(f"参数 {name}={v!r} 必须是整数")
    return int(_flt(x, name, lo, hi))


def _fmt6(x):
    return _fmt(round(float(x), 6) + 0.0)


def _yesno(v, name):
    if v not in ("yes", "no"):
        raise ValueError(f"参数 {name} 只能是 yes 或 no，实际 {v!r}")
    return v == "yes"


def _svg(vb_w, vb_h, body, w_mm=None, h_mm=None):
    w_mm = vb_w if w_mm is None else w_mm
    h_mm = vb_h if h_mm is None else h_mm
    return (
        f"<div class='fig'><svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {vb_w:.2f} {vb_h:.2f}' "
        f"style='width:{w_mm:.2f}mm;height:{h_mm:.2f}mm'>{body}</svg></div>"
    )


def fig_ruler(a=None, b=None, length=None, show="no"):
    """直尺量物：物体（铅笔条）从刻度 a 画到 b，尺面印厘米/毫米刻度；a、b 单位为厘米，可带小数（精确到 0.1）。
    length 为尺长（厘米，缺省取 ceil(b)+1，至多 20）。show=yes 时在物体上方标出长度（讲评用，题面默认 no）。"""
    if a is None or b is None:
        raise ValueError("fig_ruler 需要 a 和 b（物体左右端对应的刻度，单位厘米）")
    av, bv = _flt(a, "a", 0), _flt(b, "b", 0)
    if abs(av * 10 - round(av * 10)) > 1e-6 or abs(bv * 10 - round(bv * 10)) > 1e-6:
        raise ValueError("a、b 只能精确到 0.1 厘米（即整毫米）")
    if bv <= av:
        raise ValueError(f"需要 b > a，实际 a={_fmt6(av)} b={_fmt6(bv)}")
    L = _int(length, "length", 2, 20) if length is not None else max(3, math.ceil(bv) + 1)
    if bv > L:
        raise ValueError(f"物体右端 b={_fmt6(bv)} 超出尺长 {L} 厘米")
    u, x0 = 9.0, 6.0  # 每厘米 9 单位
    W = L * u + 2 * x0
    parts = [f"<rect x='{x0 + av * u:.2f}' y='4' width='{(bv - av) * u:.2f}' height='7' fill='#ddd' stroke='#000' stroke-width='0.4'/>"]
    if _yesno(show, "show"):
        parts.append(
            f"<text x='{x0 + (av + bv) / 2 * u:.2f}' y='3' text-anchor='middle' font-size='3.4'>{_fmt6(bv - av)}厘米</text>"
        )
    parts.append(f"<rect x='{x0 - 3}' y='12' width='{L * u + 6:.2f}' height='17' fill='none' stroke='#000' stroke-width='0.5'/>")
    for i in range(L * 10 + 1):
        x = x0 + i * u / 10
        tl, sw = (6, 0.5) if i % 10 == 0 else (4.2, 0.35) if i % 5 == 0 else (2.5, 0.25)
        parts.append(f"<line x1='{x:.2f}' y1='12' x2='{x:.2f}' y2='{12 + tl}' stroke='#000' stroke-width='{sw}'/>")
        if i % 10 == 0:
            parts.append(f"<text x='{x:.2f}' y='22' text-anchor='middle' font-size='3.6'>{i // 10}</text>")
    parts.append(f"<text x='{W - x0 + 1:.2f}' y='27.5' text-anchor='end' font-size='3'>cm</text>")
    return _svg(W, 31, "".join(parts))


def fig_angle(deg=None, show="no", label=""):
    """角：顶点处一条水平射线，另一条逆时针转 deg 度（1~359）；90° 画直角标记，其余画小弧。
    show=yes 时标出度数；label 非空时在角内标出该文字（如 ∠1 或 ?），优先于度数。"""
    if deg is None:
        raise ValueError("fig_angle 需要 deg（角度数，1~359）")
    d = _flt(deg, "deg", 1, 359)
    R, V = 28.0, (0.0, 0.0)
    rad = math.radians(d)
    tip = (R * math.cos(rad), -R * math.sin(rad))
    xs, ys = [0.0, R, tip[0]], [0.0, tip[1]]
    if d > 180:
        ys.append(R * 0.0 + 0.0)
    r = 8.0
    if abs(d - 90) < 1e-9:
        arc = f"<path d='M {r} 0 L {r} {-r} L 0 {-r}' fill='none' stroke='#000' stroke-width='0.4'/>"
    else:
        large = 1 if d > 180 else 0
        arc = (
            f"<path d='M {r} 0 A {r} {r} 0 {large} 0 {r * math.cos(rad):.3f} {-r * math.sin(rad):.3f}' "
            f"fill='none' stroke='#000' stroke-width='0.4'/>"
        )
    text = label if label else (f"{_fmt6(d)}°" if _yesno(show, "show") else "")
    lab = ""
    if text:
        mid = rad / 2
        lab = (
            f"<text x='{15 * math.cos(mid):.2f}' y='{-15 * math.sin(mid) + 1.2:.2f}' "
            f"text-anchor='middle' font-size='3.6'>{escape(text)}</text>"
        )
    body = (
        f"<line x1='0' y1='0' x2='{R}' y2='0' stroke='#000' stroke-width='0.6'/>"
        f"<line x1='0' y1='0' x2='{tip[0]:.3f}' y2='{tip[1]:.3f}' stroke='#000' stroke-width='0.6'/>"
        f"<circle cx='0' cy='0' r='0.9' fill='#000'/>{arc}{lab}"
    )
    # 视口：包住两条射线、整个小弧与文字，四周留白
    minx = min(xs) - 7
    maxx = max(xs) + 5
    miny = min(min(ys), -r) - 6 if d <= 180 else -R - 6
    maxy = 6 if d <= 180 else R + 6
    w, h = maxx - minx, maxy - miny
    svg = (
        f"<div class='fig'><svg xmlns='http://www.w3.org/2000/svg' viewBox='{minx:.2f} {miny:.2f} {w:.2f} {h:.2f}' "
        f"style='width:{w:.2f}mm;height:{h:.2f}mm'>{body}</svg></div>"
    )
    return svg


def fig_grid(rows=None, cols=None, cell="5", shade="", axis="", haxis=""):
    """方格纸（对称/平移/面积用）。shade='r,c;r,c' 涂灰指定方格（行列均从 0 起，自上而下、自左而右）；
    axis=n 在第 n 列右侧画竖虚线（对称轴，可为 2.5 等整格以外的位置不被允许，仅整数）；haxis=n 同理画横虚线。"""
    if rows is None or cols is None:
        raise ValueError("fig_grid 需要 rows 和 cols")
    R, C = _int(rows, "rows", 1, 20), _int(cols, "cols", 1, 20)
    cs = _num(cell, "cell")
    if cs > 12:
        raise ValueError("cell 不能超过 12 毫米")
    parts = []
    seen = set()
    for tok in [t for t in shade.split(";") if t.strip()]:
        rr, _, cc = tok.partition(",")
        ri, ci = _int(rr, "shade.行", 0, R - 1), _int(cc, "shade.列", 0, C - 1)
        if (ri, ci) in seen:
            raise ValueError(f"shade 中方格 {ri},{ci} 重复")
        seen.add((ri, ci))
        parts.append(f"<rect x='{ci * cs}' y='{ri * cs}' width='{cs}' height='{cs}' fill='#bbb'/>")
    for i in range(R + 1):
        parts.append(f"<line x1='0' y1='{i * cs}' x2='{C * cs}' y2='{i * cs}' stroke='#555' stroke-width='0.25'/>")
    for j in range(C + 1):
        parts.append(f"<line x1='{j * cs}' y1='0' x2='{j * cs}' y2='{R * cs}' stroke='#555' stroke-width='0.25'/>")
    dash = "stroke='#000' stroke-width='0.5' stroke-dasharray='2,1.2'"
    if axis != "":
        n = _int(axis, "axis", 0, C)
        parts.append(f"<line x1='{n * cs}' y1='-2' x2='{n * cs}' y2='{R * cs + 2}' {dash}/>")
    if haxis != "":
        n = _int(haxis, "haxis", 0, R)
        parts.append(f"<line x1='-2' y1='{n * cs}' x2='{C * cs + 2}' y2='{n * cs}' {dash}/>")
    pad = 3
    body = f"<g transform='translate({pad},{pad})'>{''.join(parts)}</g>"
    return _svg(C * cs + 2 * pad, R * cs + 2 * pad, body)


def fig_fraction(n=None, d=None, shape="circle", show="no"):
    """分数图：整体平均分成 d 份，涂灰其中 n 份（圆或长条）。show=yes 时在图下印出分数 n/d（讲评用）。"""
    if n is None or d is None:
        raise ValueError("fig_fraction 需要 n（涂色份数）和 d（总份数）")
    dv = _int(d, "d", 1, 12)
    nv = _int(n, "n", 0, dv)
    if shape not in ("circle", "rect"):
        raise ValueError(f"shape 只能是 circle 或 rect，实际 {shape!r}")
    parts = []
    if shape == "circle":
        cx = cy = 16.0
        r = 14.0
        if dv == 1:
            parts.append(f"<circle cx='{cx}' cy='{cy}' r='{r}' fill='{'#bbb' if nv else 'none'}' stroke='#000' stroke-width='0.5'/>")
        else:
            for k in range(dv):
                a0, a1 = math.radians(k * 360 / dv), math.radians((k + 1) * 360 / dv)
                p0 = (cx + r * math.sin(a0), cy - r * math.cos(a0))
                p1 = (cx + r * math.sin(a1), cy - r * math.cos(a1))
                large = 1 if 360 / dv > 180 else 0
                parts.append(
                    f"<path d='M {cx} {cy} L {p0[0]:.3f} {p0[1]:.3f} A {r} {r} 0 {large} 1 {p1[0]:.3f} {p1[1]:.3f} Z' "
                    f"fill='{'#bbb' if k < nv else 'none'}' stroke='#000' stroke-width='0.5'/>"
                )
        w, h = 32.0, 32.0
    else:
        bw, bh, x0 = 54.0, 12.0, 3.0
        seg = bw / dv
        for k in range(dv):
            parts.append(
                f"<rect x='{x0 + k * seg:.3f}' y='3' width='{seg:.3f}' height='{bh}' "
                f"fill='{'#bbb' if k < nv else 'none'}' stroke='#000' stroke-width='0.5'/>"
            )
        w, h = bw + 2 * x0, bh + 6
    if _yesno(show, "show"):
        parts.append(f"<text x='{w / 2}' y='{h + 4.5}' text-anchor='middle' font-size='4'>{nv}/{dv}</text>")
        h += 6
    return _svg(w, h, "".join(parts))


def fig_numline(min=None, max=None, step="1", marks="", labels="all", hide="", jumps="", subticks="1"):
    """数射线/数轴：[min,max] 按 step 画刻度。marks='A:3,B:7.5' 在对应位置画点并标字母；
    labels=all|ends|none 控制刻度数字；hide='3,5' 把这些刻度的数字换成空格子（填数用）；
    subticks=1..10 控制相邻主刻度间细分刻度数；jumps='0-7,7-14' 或 '0:7:4' 在上方画跳格弧线。"""
    if min is None or max is None:
        raise ValueError("fig_numline 需要 min 和 max")
    lo, hi, st = _flt(min, "min"), _flt(max, "max"), _num(step, "step")
    if hi <= lo:
        raise ValueError(f"需要 max > min，实际 min={_fmt6(lo)} max={_fmt6(hi)}")
    cnt_f = (hi - lo) / st
    cnt = round(cnt_f)
    if abs(cnt_f - cnt) > 1e-6:
        raise ValueError(f"(max-min) 必须是 step 的整数倍：({_fmt6(hi)}-{_fmt6(lo)})/{_fmt6(st)}={cnt_f:.4f}")
    if cnt > 40:
        raise ValueError(f"刻度过多（{cnt} 段），请增大 step（最多 40 段）")
    sub = _int(subticks, "subticks", 1, 10)
    if cnt * sub > 120:
        raise ValueError(f"细分刻度过多（{cnt * sub} 段），请减小 subticks 或增大 step（最多 120 段）")
    if labels not in ("all", "ends", "none"):
        raise ValueError(f"labels 只能是 all/ends/none，实际 {labels!r}")
    hidden = set()
    for t in [t for t in hide.split(",") if t.strip()]:
        v = _flt(t, "hide", lo, hi)
        k = (v - lo) / st
        if abs(k - round(k)) > 1e-6:
            raise ValueError(f"hide 中的 {t.strip()} 不在刻度上")
        hidden.add(round(k))

    jump_pairs: list[tuple[float, float]] = []
    for tok in [t.strip() for t in jumps.split(",") if t.strip()]:
        if ":" in tok:
            segs = [s.strip() for s in tok.split(":")]
            if len(segs) != 3:
                raise ValueError(f"jumps 简写格式应为 起点:步长:跳数，实际 {tok!r}")
            j_start = _flt(segs[0], "jumps.起点", lo, hi)
            j_step = _flt(segs[1], "jumps.步长")
            if abs(j_step) < 1e-9:
                raise ValueError(f"jumps.步长 不能为 0，实际 {tok!r}")
            j_cnt = _int(segs[2], "jumps.跳数", 1, 20)
            for idx in range(j_cnt):
                a_val = j_start + idx * j_step
                b_val = a_val + j_step
                if not (lo - 1e-9 <= a_val <= hi + 1e-9 and lo - 1e-9 <= b_val <= hi + 1e-9):
                    raise ValueError(f"jumps 弧线 {_fmt6(a_val)}→{_fmt6(b_val)} 超出 [{_fmt6(lo)}, {_fmt6(hi)}]")
                jump_pairs.append((a_val, b_val))
        else:
            m_pair = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)", tok)
            if not m_pair:
                raise ValueError(f"jumps 项格式应为 起点-终点 或 起点:步长:跳数，实际 {tok!r}")
            a_val = _flt(m_pair.group(1), "jumps.起点", lo, hi)
            b_val = _flt(m_pair.group(2), "jumps.终点", lo, hi)
            if abs(b_val - a_val) < 1e-9:
                raise ValueError(f"jumps 起点与终点不能相同：{tok!r}")
            jump_pairs.append((a_val, b_val))

    import builtins as _builtins

    W, m = 170.0, 8.0
    unit = (W - 2 * m - 6) / cnt
    has_jumps = bool(jump_pairs)
    has_marks = any(t.strip() for t in marks.split(","))
    arc_h = 0.0
    if has_jumps:
        max_span = _builtins.max(abs(b - a) / st * unit for a, b in jump_pairs)
        arc_h = _builtins.min(14.0, _builtins.max(6.0, max_span * 0.42))
    y0 = 10.0 + (arc_h + (5.0 if has_marks else 2.0) if has_jumps else 0.0)
    H = y0 + 10.5

    parts = [
        f"<line x1='{m - 3}' y1='{y0:.2f}' x2='{W - m + 3}' y2='{y0:.2f}' stroke='#000' stroke-width='0.5'/>"
        f"<path d='M {W - m + 3} {y0:.2f} l -2.5 -1.2 M {W - m + 3} {y0:.2f} l -2.5 1.2' stroke='#000' stroke-width='0.5' fill='none'/>"
    ]
    for k in range(cnt + 1):
        x = m + k * unit
        parts.append(f"<line x1='{x:.2f}' y1='{y0 - 2.0:.2f}' x2='{x:.2f}' y2='{y0 + 2.0:.2f}' stroke='#000' stroke-width='0.45'/>")
        if sub > 1 and k < cnt:
            for si in range(1, sub):
                sx = x + si * unit / sub
                th = 1.35 if (sub % 2 == 0 and si == sub // 2) else 0.95
                parts.append(f"<line x1='{sx:.2f}' y1='{y0 - th:.2f}' x2='{sx:.2f}' y2='{y0 + th:.2f}' stroke='#555' stroke-width='0.25'/>")
        show_lab = labels == "all" or (labels == "ends" and k in (0, cnt))
        if not show_lab:
            continue
        if k in hidden:
            parts.append(
                f"<rect x='{x - 3:.2f}' y='{y0 + 3.5:.2f}' width='6' height='4.6' fill='none' stroke='#000' stroke-width='0.35'/>"
            )
        else:
            parts.append(f"<text x='{x:.2f}' y='{y0 + 7.2:.2f}' text-anchor='middle' font-size='3.4'>{_fmt6(lo + k * st)}</text>")

    for a_val, b_val in jump_pairs:
        xa = m + (a_val - lo) / st * unit
        xb = m + (b_val - lo) / st * unit
        span = abs(xb - xa)
        ch = _builtins.min(14.0, _builtins.max(5.5, span * 0.42))
        mx = (xa + xb) / 2.0
        ya = y0 - 2.2
        cy = ya - ch * 2.0
        parts.append(
            f"<path d='M {xa:.2f} {ya:.2f} Q {mx:.2f} {cy:.2f} {xb:.2f} {ya:.2f}' "
            f"fill='none' stroke='#000' stroke-width='0.45'/>"
        )
        # 在终点沿切线方向画小箭头
        dx = xb - mx
        dy = ya - cy
        dlen = math.hypot(dx, dy) or 1.0
        ux, uy = dx / dlen, dy / dlen
        ah = 1.9
        px, py = -uy, ux
        p1x, p1y = xb - ah * ux + ah * 0.55 * px, ya - ah * uy + ah * 0.55 * py
        p2x, p2y = xb - ah * ux - ah * 0.55 * px, ya - ah * uy - ah * 0.55 * py
        parts.append(
            f"<path d='M {p1x:.2f} {p1y:.2f} L {xb:.2f} {ya:.2f} L {p2x:.2f} {p2y:.2f}' "
            f"fill='none' stroke='#000' stroke-width='0.45' stroke-linecap='round' stroke-linejoin='round'/>"
        )

    for tok in [t for t in marks.split(",") if t.strip()]:
        nm, _, val = tok.partition(":")
        if not nm.strip() or not val.strip():
            raise ValueError(f"marks 项格式应为 字母:数值，实际 {tok!r}")
        v = _flt(val, nm.strip(), lo, hi)
        x = m + (v - lo) / st * unit
        ly = y0 - (arc_h + 3.2 if has_jumps else 3.6)
        parts.append(
            f"<circle cx='{x:.2f}' cy='{y0:.2f}' r='1.3' fill='#000'/>"
            f"<text x='{x:.2f}' y='{ly:.2f}' text-anchor='middle' font-size='3.8'>{escape(nm.strip())}</text>"
        )
    return _svg(W, H, "".join(parts))


# ---- 游戏化识字题型 -------------------------------------------------------

def lianxian(left=None, right=None, shuffle="yes"):
    """连线题：左列与右列一一对应，中间画虚线连接区。
    left='妈妈,爸爸,哥哥' right='māma,bàba,gēge'（逗号分隔，数量必须相同）。
    shuffle=yes 时右列自动随机打乱顺序（默认 yes）。
    渲染为两列文字 + 中间空白留给孩子画线。"""
    if left is None or right is None:
        raise ValueError("lianxian 需要 left 和 right（逗号分隔）")
    lefts = [x.strip() for x in left.split(",") if x.strip()]
    rights = [x.strip() for x in right.split(",") if x.strip()]
    if not lefts:
        raise ValueError("lianxian left 不能为空")
    if len(lefts) != len(rights):
        raise ValueError(f"lianxian left 有 {len(lefts)} 项，right 有 {len(rights)} 项，数量必须相同")
    if len(lefts) > 10:
        raise ValueError("lianxian 最多 10 对")
    # shuffle right column in a deterministic way (sort by hash) for display
    if _yesno(shuffle, "shuffle"):
        import hashlib
        rights = sorted(rights, key=lambda x: hashlib.md5(x.encode()).hexdigest())

    rows = []
    for i, (l, r) in enumerate(zip(lefts, rights)):
        rows.append(
            f"<tr>"
            f"<td class='lx-left'>{escape(l)}</td>"
            f"<td class='lx-mid'></td>"
            f"<td class='lx-right'>{escape(r)}</td>"
            f"</tr>"
        )
    return (
        "<div class='lianxian'>"
        "<table class='lx-table'>"
        "<colgroup><col class='lx-col-l'/><col class='lx-col-m'/><col class='lx-col-r'/></colgroup>"
        f"{''.join(rows)}"
        "</table></div>"
    )


def zhaopengyou(char=None, candidates=None, answers=None):
    """找朋友：给出一个汉字，从候选字中找出能与之组词的字，圈出来。
    char='青' candidates='清,请,蜻,山,水,风' answers='清,请,蜻'（answers 仅出现在答案版，题面不显示）。"""
    if char is None or candidates is None:
        raise ValueError("zhaopengyou 需要 char 和 candidates（逗号分隔）")
    cands = [x.strip() for x in candidates.split(",") if x.strip()]
    if not cands:
        raise ValueError("zhaopengyou candidates 不能为空")
    if len(cands) > 12:
        raise ValueError("zhaopengyou candidates 最多 12 个")
    # answers 参数存在时在答案框里加标记（仅供 build_answer_md 用，题面忽略）
    ans_set: set[str] = set()
    if answers:
        ans_set = {x.strip() for x in answers.split(",") if x.strip()}

    boxes = []
    for c in cands:
        mark = " zpf-answer" if c in ans_set else ""
        boxes.append(f"<span class='zpf-box{mark}'>{escape(c)}</span>")

    return (
        "<div class='zhaopengyou'>"
        f"<span class='zpf-char'>{escape(char)}</span>"
        "<span class='zpf-plus'>＋</span>"
        f"<span class='zpf-cands'>{''.join(boxes)}</span>"
        "</div>"
    )


def caizimi(riddle=None, hint=""):
    """猜字谜：显示谜面文字，下方留一个大方格供孩子填写答案。
    riddle='左边绿，右边红，左右相遇起凉风。' hint='（提示：与树木有关）'（可选）。"""
    if not riddle:
        raise ValueError("caizimi 需要 riddle（谜面文字）")
    hint_html = f"<div class='czm-hint'>{escape(hint)}</div>" if hint else ""
    return (
        "<div class='caizimi'>"
        f"<div class='czm-riddle'>{escape(riddle)}</div>"
        f"{hint_html}"
        "<div class='czm-answer'><span class='czm-box'></span></div>"
        "</div>"
    )


def tupian_xuanzi(desc=None, candidates=None, answer=""):
    """看图选字：用文字描述图意（取代实际图片），候选字用方框展示，孩子圈出正确的字填入括号。
    desc='图中画着一只小（  ）在荷叶上跳来跳去。' candidates='蛙,娃,洼' answer='蛙'（answer 仅供答案版）。"""
    if not desc or not candidates:
        raise ValueError("tupian_xuanzi 需要 desc（图意描述）和 candidates（候选字，逗号分隔）")
    cands = [x.strip() for x in candidates.split(",") if x.strip()]
    if not cands:
        raise ValueError("tupian_xuanzi candidates 不能为空")
    if len(cands) > 6:
        raise ValueError("tupian_xuanzi candidates 最多 6 个")

    ans = answer.strip()
    boxes = []
    for c in cands:
        mark = " txz-answer" if c == ans else ""
        boxes.append(f"<span class='txz-box{mark}'>{escape(c)}</span>")

    return (
        "<div class='tupian-xuanzi'>"
        f"<div class='txz-desc'>{escape(desc)}</div>"
        f"<div class='txz-cands'>{''.join(boxes)}</div>"
        "</div>"
    )


def fig_cubes(layout=None, size="5"):
    """正方体搭的立体图（等轴测）：layout='2,1;1,3' 用 ; 分行（自后向前）、, 分列（自左向右），
    数字是该位置叠放的层数（0 表示空）。至多 4 行 × 5 列、每摞 5 层。用于数一数/观察物体。"""
    if not layout:
        raise ValueError("fig_cubes 需要 layout，如 layout='2,1;1,3'")
    s = _num(size, "size")
    if s > 8:
        raise ValueError("size 不能超过 8 毫米")
    rows = []
    for ri, row in enumerate(layout.split(";")):
        cells = [c for c in row.split(",")]
        if not all(c.strip() for c in cells):
            raise ValueError(f"layout 第 {ri + 1} 行含空项：{row!r}")
        rows.append([_int(c, "layout", 0, 5) for c in cells])
    if len(rows) > 4:
        raise ValueError("layout 至多 4 行")
    ncol = len(rows[0])
    if ncol > 5 or any(len(r) != ncol for r in rows):
        raise ValueError("layout 每行列数必须相同，且至多 5 列")
    if not any(h for r in rows for h in r):
        raise ValueError("layout 至少要有一个方块")
    a = s * math.sqrt(3) / 2
    polys = []  # (depth, [(points, fill)])
    for r, row in enumerate(rows):
        for c, h in enumerate(row):
            for k in range(h):
                X, Y = (c - r) * a, (c + r) * s / 2 - (k + 1) * s
                top = [(X, Y), (X + a, Y + s / 2), (X, Y + s), (X - a, Y + s / 2)]
                left = [(X - a, Y + s / 2), (X, Y + s), (X, Y + 2 * s), (X - a, Y + 1.5 * s)]
                right = [(X, Y + s), (X + a, Y + s / 2), (X + a, Y + 1.5 * s), (X, Y + 2 * s)]
                polys.append(((r + c, k), [(top, "#fff"), (left, "#ccc"), (right, "#999")]))
    polys.sort(key=lambda p: p[0])  # 先画远的、低的
    all_pts = [pt for _, faces in polys for pts, _ in faces for pt in pts]
    minx, maxx = min(p[0] for p in all_pts) - 3, max(p[0] for p in all_pts) + 3
    miny, maxy = min(p[1] for p in all_pts) - 3, max(p[1] for p in all_pts) + 3
    body = "".join(
        f"<polygon points='{' '.join(f'{x - minx:.2f},{y - miny:.2f}' for x, y in pts)}' "
        f"fill='{fill}' stroke='#000' stroke-width='0.35' stroke-linejoin='round'/>"
        for _, faces in polys
        for pts, fill in faces
    )
    return _svg(maxx - minx, maxy - miny, body)


def fig_counter(places="百位,十位,个位", beads="", label=""):
    """计数器：places 为逗号分隔 2–5 个数位名；beads 为逗号分隔与 places 等长的 0..9 珠数（留空画空计数器）。"""
    p_list = [p.strip() for p in str(places).split(",") if p.strip()]
    if not (2 <= len(p_list) <= 5):
        raise ValueError(f"places 需包含 2–5 个数位，实际 {len(p_list)} 个：{places!r}")
    b_list: list[int] = []
    if str(beads).strip():
        raw_b = [b.strip() for b in str(beads).split(",")]
        if len(raw_b) != len(p_list):
            raise ValueError(f"beads 数量 {len(raw_b)} 与 places 数量 {len(p_list)} 不一致")
        for idx, rb in enumerate(raw_b):
            b_list.append(_int(rb, f"beads[{idx}]", 0, 9))
    else:
        b_list = [0] * len(p_list)

    n = len(p_list)
    col_w = 18.0
    pad_x = 6.0
    box_w = n * col_w + 2 * 3.0
    W = box_w + 2 * pad_x
    max_b = max(b_list)
    rod_h = 34.0 if max_b <= 6 else 44.0
    bead_r = 2.05
    bead_step = 4.35
    top_y = 6.0
    base_y = top_y + rod_h
    base_h = 9.0
    H = base_y + base_h + (8.0 if str(label).strip() else 4.0)

    x_left = (W - box_w) / 2.0
    parts = [
        f"<rect x='0' y='0' width='{W:.2f}' height='{H:.2f}' fill='#fff'/>"
    ]
    for i, pname in enumerate(p_list):
        cx = x_left + 3.0 + (i + 0.5) * col_w
        parts.append(
            f"<line x1='{cx:.2f}' y1='{top_y:.2f}' x2='{cx:.2f}' y2='{base_y:.2f}' stroke='#000' stroke-width='0.95' stroke-linecap='round'/>"
        )
        for bi in range(b_list[i]):
            cy = base_y - bead_r - 0.8 - bi * bead_step
            parts.append(
                f"<ellipse cx='{cx:.2f}' cy='{cy:.2f}' rx='{bead_r * 1.45:.2f}' ry='{bead_r * 0.92:.2f}' "
                f"fill='#fff' stroke='#000' stroke-width='0.55'/>"
            )
    parts.append(
        f"<rect x='{x_left:.2f}' y='{base_y:.2f}' width='{box_w:.2f}' height='{base_h:.2f}' rx='1.0' "
        f"fill='#f5f5f5' stroke='#000' stroke-width='0.6'/>"
    )
    for i, pname in enumerate(p_list):
        cx = x_left + 3.0 + (i + 0.5) * col_w
        parts.append(
            f"<text x='{cx:.2f}' y='{base_y + 5.9:.2f}' text-anchor='middle' font-size='4.1'>{escape(pname)}</text>"
        )
    if str(label).strip():
        parts.append(
            f"<text x='{W / 2.0:.2f}' y='{base_y + base_h + 5.4:.2f}' text-anchor='middle' font-size='3.8'>{escape(str(label).strip())}</text>"
        )
    return _svg(W, H, "".join(parts))


def _parse_ring_hits(spec: str, ring_set: set[str]) -> dict[str, int]:
    hits_map: dict[str, int] = {}
    for tok in [t.strip() for t in spec.split(",") if t.strip()]:
        if ":" not in tok:
            raise ValueError(f"hits 项格式应为 环名:数量，实际 {tok!r}")
        rname, _, raw_cnt = tok.partition(":")
        rk = rname.strip()
        if rk not in ring_set:
            raise ValueError(f"未知环名 {rk!r}，可选：{sorted(ring_set)}")
        hits_map[rk] = hits_map.get(rk, 0) + _int(raw_cnt.strip(), f"hits.{rk}", 0, 12)
        if hits_map[rk] > 12:
            raise ValueError(f"环 {rk!r} 弹孔数超过上限 12")
    return hits_map


def _render_single_target(cx: float, cy: float, r_list: list[str], hits_map: dict[str, int], title: str) -> str:
    n = len(r_list)
    r_step = 8.0
    parts: list[str] = []
    # 从外向内绘制同心圆
    for i in range(n - 1, -1, -1):
        rad = (i + 1) * r_step
        fill = "#fff" if i % 2 == 0 else "#f6f6f6"
        parts.append(
            f"<circle cx='{cx:.2f}' cy='{cy:.2f}' r='{rad:.2f}' fill='{fill}' stroke='#000' stroke-width='0.5'/>"
        )
    # 环分值：内环居中偏上，其余放 12 点钟环带中央
    for i, rlabel in enumerate(r_list):
        if i == 0:
            ty = cy + 1.5
            fs = 3.9 if len(rlabel) <= 3 else 3.2
        else:
            r_mid = (i + 0.5) * r_step
            ty = cy - r_mid + 1.35
            fs = 3.5 if len(rlabel) <= 3 else 3.0
        parts.append(
            f"<text x='{cx:.2f}' y='{ty:.2f}' text-anchor='middle' font-size='{fs:.2f}'>{escape(rlabel)}</text>"
        )
    # 弹孔分布：避开 12 点钟数字区域
    for i, rlabel in enumerate(r_list):
        cnt = hits_map.get(rlabel, 0)
        if cnt <= 0:
            continue
        if i == 0:
            dot_r = r_step * 0.68
            for j in range(cnt):
                # 最内环优先放在下半圆避开中心数字
                if cnt == 1:
                    deg = 180.0
                else:
                    deg = 100.0 + (160.0 * j) / (cnt - 1)
                    if cnt > 5:
                        deg = 45.0 + (270.0 * j) / (cnt - 1)
                a = math.radians(deg)
                px = cx + dot_r * math.sin(a)
                py = cy - dot_r * math.cos(a)
                parts.append(f"<circle cx='{px:.2f}' cy='{py:.2f}' r='1.15' fill='#000'/>")
        else:
            r_mid = (i + 0.5) * r_step
            for j in range(cnt):
                if cnt == 1:
                    deg = 180.0
                else:
                    # 在 [42°, 318°] 弧段均匀分布，避开 12 点钟分值文字
                    deg = 42.0 + (276.0 * j) / (cnt - 1)
                a = math.radians(deg)
                px = cx + r_mid * math.sin(a)
                py = cy - r_mid * math.cos(a)
                parts.append(f"<circle cx='{px:.2f}' cy='{py:.2f}' r='1.35' fill='#000'/>")
    if title:
        outer_r = n * r_step
        parts.append(
            f"<text x='{cx:.2f}' y='{cy + outer_r + 6.5:.2f}' text-anchor='middle' font-size='4.3'>{escape(title)}</text>"
        )
    return "".join(parts)


def fig_target(rings="100,10,1", hits="", title="", group=""):
    """射击靶盘：rings 由内到外 2–5 个分值；单靶用 hits='100:2,10:3,1:1'；
    多靶对比用 group='丽丽@100:2,10:3,1:1|萌萌@100:3,10:0,1:4'（1–3 个靶）。"""
    r_list = [r.strip() for r in str(rings).split(",") if r.strip()]
    if not (2 <= len(r_list) <= 5) or len(set(r_list)) != len(r_list):
        raise ValueError(f"rings 须为 2–5 个不重复环分值，实际：{rings!r}")
    ring_set = set(r_list)

    targets: list[tuple[str, dict[str, int]]] = []
    if str(group).strip():
        entries = [e.strip() for e in str(group).split("|") if e.strip()]
        if not (1 <= len(entries) <= 3):
            raise ValueError(f"group 支持 1–3 个靶，实际 {len(entries)} 个")
        for ent in entries:
            if "@" in ent:
                t_name, _, t_hits = ent.partition("@")
            else:
                t_name, t_hits = "", ent
            targets.append((t_name.strip(), _parse_ring_hits(t_hits.strip(), ring_set)))
    else:
        targets.append((str(title).strip(), _parse_ring_hits(str(hits).strip(), ring_set)))

    outer_r = len(r_list) * 8.0
    gap = 14.0
    pad_x = 6.0
    pad_top = 4.0
    has_title = any(t[0] for t in targets)
    pad_bot = 10.0 if has_title else 4.0
    W = len(targets) * (2 * outer_r) + (len(targets) - 1) * gap + 2 * pad_x
    H = 2 * outer_r + pad_top + pad_bot
    cy = pad_top + outer_r
    body = [f"<rect x='0' y='0' width='{W:.2f}' height='{H:.2f}' fill='#fff'/>"]
    for idx, (t_name, h_map) in enumerate(targets):
        cx = pad_x + outer_r + idx * (2 * outer_r + gap)
        body.append(_render_single_target(cx, cy, r_list, h_map, t_name))
    return _svg(W, H, "".join(body))


def _expand_pattern_tokens(seq_str: str) -> list[str]:
    out: list[str] = []
    for raw in [t.strip() for t in seq_str.split(",") if t.strip()]:
        if "*" in raw:
            tok, _, raw_n = raw.partition("*")
            tok = tok.strip()
            cnt = _int(raw_n.strip(), f"seq.{tok}", 1, 24)
            out.extend([tok] * cnt)
        else:
            out.append(raw)
    return out


_PATTERN_FILLS = {"w": "#fff", "g": "#cfcfcf", "b": "#666"}
_PATTERN_SHAPES = {"smile", "circle", "square", "tri", "star"}


def _render_pattern_token(tok: str, x: float, y: float, size: float) -> str:
    cx = x + size / 2.0
    cy = y + size / 2.0
    r = size * 0.45
    if tok == "blank":
        return (
            f"<circle cx='{cx:.2f}' cy='{cy:.2f}' r='{r:.2f}' fill='#fff' "
            f"stroke='#555' stroke-width='0.45' stroke-dasharray='1.3,1.0'/>"
        )
    if "_" not in tok:
        raise ValueError(f"未知图形标记 {tok!r}，示例：smile_w, smile_g, circle_b, square_w, tri_g, star_w, blank")
    shape, _, shade = tok.partition("_")
    if shape not in _PATTERN_SHAPES or shade not in _PATTERN_FILLS:
        raise ValueError(f"未知图形标记 {tok!r}，支持形状：{sorted(_PATTERN_SHAPES)}，色阶：w/g/b，或 blank")
    fill = _PATTERN_FILLS[shade]
    stroke = "#000"
    if shape == "circle":
        return f"<circle cx='{cx:.2f}' cy='{cy:.2f}' r='{r:.2f}' fill='{fill}' stroke='{stroke}' stroke-width='0.45'/>"
    if shape == "square":
        s = size * 0.84
        sx, sy = cx - s / 2.0, cy - s / 2.0
        return f"<rect x='{sx:.2f}' y='{sy:.2f}' width='{s:.2f}' height='{s:.2f}' fill='{fill}' stroke='{stroke}' stroke-width='0.45'/>"
    if shape == "tri":
        pts = f"{cx:.2f},{cy - r:.2f} {cx - r * 1.02:.2f},{cy + r * 0.82:.2f} {cx + r * 1.02:.2f},{cy + r * 0.82:.2f}"
        return f"<polygon points='{pts}' fill='{fill}' stroke='{stroke}' stroke-width='0.45' stroke-linejoin='round'/>"
    if shape == "star":
        pts_list = []
        for k in range(10):
            rr = r * 1.04 if k % 2 == 0 else r * 0.44
            ang = math.radians(k * 36.0 - 90.0)
            pts_list.append(f"{cx + rr * math.cos(ang):.2f},{cy + rr * math.sin(ang):.2f}")
        return f"<polygon points='{' '.join(pts_list)}' fill='{fill}' stroke='{stroke}' stroke-width='0.4' stroke-linejoin='round'/>"
    # smile
    eye_dx = r * 0.36
    eye_y = cy - r * 0.14
    eye_r = r * 0.17
    sm_y = cy + r * 0.18
    sm_dx = r * 0.46
    sm_by = cy + r * 0.62
    return (
        f"<circle cx='{cx:.2f}' cy='{cy:.2f}' r='{r:.2f}' fill='{fill}' stroke='{stroke}' stroke-width='0.48'/>"
        f"<path d='M {cx - eye_dx - eye_r:.2f} {eye_y:.2f} Q {cx - eye_dx:.2f} {eye_y - eye_r * 1.55:.2f} {cx - eye_dx + eye_r:.2f} {eye_y:.2f}' "
        f"fill='none' stroke='{stroke}' stroke-width='0.42' stroke-linecap='round'/>"
        f"<path d='M {cx + eye_dx - eye_r:.2f} {eye_y:.2f} Q {cx + eye_dx:.2f} {eye_y - eye_r * 1.55:.2f} {cx + eye_dx + eye_r:.2f} {eye_y:.2f}' "
        f"fill='none' stroke='{stroke}' stroke-width='0.42' stroke-linecap='round'/>"
        f"<path d='M {cx - sm_dx:.2f} {sm_y:.2f} Q {cx:.2f} {sm_by:.2f} {cx + sm_dx:.2f} {sm_y:.2f}' "
        f"fill='none' stroke='{stroke}' stroke-width='0.45' stroke-linecap='round'/>"
    )


def fig_pattern(seq=None, size="8", gap="2.5", blank="0"):
    """规律图形串：seq='smile_w*3,smile_g*2'（支持 smile/circle/square/tri/star × _w/_g/_b 及 blank）；
    blank 在末尾追加 N 个虚线空位。"""
    if not seq or not str(seq).strip():
        raise ValueError("fig_pattern 需要 seq（如 seq='smile_w*3,smile_g*2'）")
    tokens = _expand_pattern_tokens(str(seq))
    if not (1 <= len(tokens) <= 24):
        raise ValueError(f"seq 展开后数量须为 1–24，实际 {len(tokens)}")
    blanks = _int(blank, "blank", 0, 10)
    tokens.extend(["blank"] * blanks)
    sz = _flt(size, "size", 4, 16)
    gp = _flt(gap, "gap", 0.5, 8)
    pad = 3.0
    W = len(tokens) * sz + (len(tokens) - 1) * gp + 2 * pad
    H = sz + 2 * pad
    parts = [f"<rect x='0' y='0' width='{W:.2f}' height='{H:.2f}' fill='#fff'/>"]
    for i, tok in enumerate(tokens):
        x = pad + i * (sz + gp)
        parts.append(_render_pattern_token(tok, x, pad, sz))
    return _svg(W, H, "".join(parts))


def fig_dotarray(rows=None, cols=None, split_row="", split_col="", dot_r="1.4", gap="5.5"):
    """规则点阵图：rows (1–12) × cols (1–15)；可选 split_row / split_col 画虚线拆分参考线。"""
    if rows is None or cols is None:
        raise ValueError("fig_dotarray 需要 rows 和 cols")
    R = _int(rows, "rows", 1, 12)
    C = _int(cols, "cols", 1, 15)
    dr = _flt(dot_r, "dot_r", 0.6, 3.0)
    gp = _flt(gap, "gap", 3.0, 12.0)
    if gp < dr * 2.2:
        raise ValueError(f"gap ({_fmt6(gp)}) 过小，须至少为 dot_r ({_fmt6(dr)}) 的 2.2 倍")
    sr = _int(split_row, "split_row", 1, R - 1) if str(split_row).strip() else None
    sc = _int(split_col, "split_col", 1, C - 1) if str(split_col).strip() else None
    pad = 4.0
    W = (C - 1) * gp + 2 * pad
    H = (R - 1) * gp + 2 * pad
    parts = [f"<rect x='0' y='0' width='{W:.2f}' height='{H:.2f}' fill='#fff'/>"]
    for r in range(R):
        for c in range(C):
            cx = pad + c * gp
            cy = pad + r * gp
            parts.append(f"<circle cx='{cx:.2f}' cy='{cy:.2f}' r='{dr:.2f}' fill='#000'/>")
    if sr is not None:
        ly = pad + (sr - 0.5) * gp
        parts.append(
            f"<line x1='{pad - gp * 0.45:.2f}' y1='{ly:.2f}' x2='{W - pad + gp * 0.45:.2f}' y2='{ly:.2f}' "
            f"stroke='#666' stroke-width='0.45' stroke-dasharray='1.6,1.2'/>"
        )
    if sc is not None:
        lx = pad + (sc - 0.5) * gp
        parts.append(
            f"<line x1='{lx:.2f}' y1='{pad - gp * 0.45:.2f}' x2='{lx:.2f}' y2='{H - pad + gp * 0.45:.2f}' "
            f"stroke='#666' stroke-width='0.45' stroke-dasharray='1.6,1.2'/>"
        )
    return _svg(W, H, "".join(parts))


def _norm_vert_op(op: str) -> str:
    raw = str(op or "").strip()
    if raw in ("+", "＋"):
        return "+"
    if raw in ("-", "－", "−"):
        return "−"
    if raw in ("×", "x", "X", "*", "·"):
        return "×"
    raise ValueError(f"fig_vertical 不支持的运算符 {op!r}（仅支持 + / - / ×）")


def _parse_box_spec(box: str) -> tuple[int, str]:
    raw = str(box or "").strip()
    if not raw:
        raise ValueError("box 不能为空")
    if ":" in raw:
        row_s, _, target = raw.partition(":")
        row_idx = _int(row_s.strip(), "box 行号", 1, 10)
        target = target.strip()
    else:
        row_idx, target = 1, raw
    if not target:
        raise ValueError(f"box={box!r} 缺少目标数字")
    return row_idx, target


def _parse_arrow_spec(arrow: str) -> tuple[int, str]:
    raw = str(arrow or "").strip()
    if ":" in raw:
        row_s, _, label = raw.partition(":")
        return _int(row_s.strip(), "arrow 行号", 1, 10), label.strip()
    return _int(raw, "arrow 行号", 1, 10), ""


def _wrap_bubble_text(text: str, max_units: float) -> list[str]:
    """按全角≈1.0、半角≈0.55 的宽度预算折行（保留显式换行）。"""
    lines: list[str] = []
    for para in text.replace("\r\n", "\n").split("\n"):
        if not para:
            lines.append("")
            continue
        cur = ""
        used = 0.0
        for ch in para:
            w = 1.0 if ord(ch) > 127 else 0.55
            if cur and used + w > max_units:
                lines.append(cur)
                cur = ch
                used = w
            else:
                cur += ch
                used += w
        if cur:
            lines.append(cur)
    return lines or [""]


def _text_visual_units(s: str) -> float:
    return sum(1.0 if ord(ch) > 127 else 0.55 for ch in s)


def fig_vertical(top=None, op=None, bottom=None, result="", rows="", box="", arrow=""):
    """算理竖式图（纯黑白 SVG）：支持加/减/乘竖式、多行部分积、方框高亮与右侧指示箭头。

    示例：
      fig_vertical top=43 op=× bottom=3 result=129 box=12
      fig_vertical top=24 op=× bottom=13 rows="72,24 ,312" box="2:24" arrow="2:表示24个十"
    """
    if top is None or op is None or bottom is None:
        raise ValueError("fig_vertical 需要 top、op、bottom")
    top_s = str(top).strip()
    bot_s = str(bottom).strip()
    if not top_s or not bot_s:
        raise ValueError("fig_vertical 的 top 和 bottom 不能为空")
    op_disp = _norm_vert_op(str(op))

    result_s = str(result)
    rows_s = str(rows)
    res_rows: list[str] = []
    if rows_s.strip():
        res_rows = [r.rstrip("\r\n") for r in rows_s.split(",")]
        if any(r.strip() == "" for r in res_rows):
            raise ValueError(f"rows={rows!r} 含空行")
        if result_s.strip() and res_rows[-1].strip() != result_s.strip():
            raise ValueError(f"result={result!r} 与 rows 最后一行 {res_rows[-1]!r} 不一致")
    elif result_s.strip():
        res_rows = [result_s.strip()]

    max_len = max([len(top_s), len(bot_s)] + [len(r) for r in res_rows])
    total_cols = max_len + 1  # 第 0 列预留给运算符

    col_w = 5.4
    row_h = 6.8
    pad_l = 4.0
    pad_t = 3.5
    pad_b = 3.5

    arrow_row_idx = None
    arrow_label = ""
    if str(arrow).strip():
        if not res_rows:
            raise ValueError("fig_vertical 使用 arrow 时需提供 result 或 rows")
        arrow_row_idx, arrow_label = _parse_arrow_spec(str(arrow))
        if arrow_row_idx > len(res_rows):
            raise ValueError(f"arrow 行号 {arrow_row_idx} 超出结果行数 {len(res_rows)}")

    extra_r = 4.0
    if arrow_row_idx is not None:
        extra_r = 10.5 + (_text_visual_units(arrow_label) * 3.4 + 2.0 if arrow_label else 0.0)

    grid_w = total_cols * col_w
    num_rows = 2 + len(res_rows)
    gap_after_line = 1.6
    line_extra_h = gap_after_line if res_rows else 0.0
    if len(res_rows) >= 2:
        line_extra_h += gap_after_line
    W = pad_l + grid_w + extra_r
    H = pad_t + num_rows * row_h + line_extra_h + pad_b

    def col_cx(col_idx: int) -> float:
        return pad_l + (col_idx + 0.5) * col_w

    def row_top_y(row_i: int) -> float:
        y = pad_t + row_i * row_h
        if row_i >= 2:
            y += gap_after_line
        if len(res_rows) >= 2 and row_i >= 2 + len(res_rows) - 1:
            y += gap_after_line
        return y

    parts = [f"<rect x='0' y='0' width='{W:.2f}' height='{H:.2f}' fill='#fff'/>"]

    # 高亮框放在数字底层，保证纯黑描边与浅灰填充不遮挡字形
    if str(box).strip():
        if not res_rows:
            raise ValueError("fig_vertical 使用 box 时需提供 result 或 rows")
        b_row, b_target = _parse_box_spec(str(box))
        if b_row > len(res_rows):
            raise ValueError(f"box 行号 {b_row} 超出结果行数 {len(res_rows)}")
        r_str = res_rows[b_row - 1]
        pos = r_str.find(b_target)
        if pos < 0:
            raise ValueError(f"box 目标 {b_target!r} 未出现在结果第 {b_row} 行 {r_str!r} 中")
        start_col = total_cols - len(r_str) + pos
        end_col = start_col + len(b_target) - 1
        bx = pad_l + start_col * col_w + 0.25
        bw = (end_col - start_col + 1) * col_w - 0.5
        by = row_top_y(1 + b_row) + 0.55
        bh = row_h - 1.1
        parts.append(
            f"<rect x='{bx:.2f}' y='{by:.2f}' width='{bw:.2f}' height='{bh:.2f}' "
            f"rx='1.0' ry='1.0' fill='#eeeeee' stroke='#000' stroke-width='0.65'/>"
        )

    def draw_chars(s: str, row_i: int) -> None:
        cy = row_top_y(row_i) + row_h * 0.72
        start_col = total_cols - len(s)
        for idx, ch in enumerate(s):
            if ch == " ":
                continue
            cx = col_cx(start_col + idx)
            parts.append(
                f"<text x='{cx:.2f}' y='{cy:.2f}' text-anchor='middle' "
                f"font-size='4.8' font-family='sans-serif' fill='#000'>{escape(ch)}</text>"
            )

    draw_chars(top_s, 0)
    # 运算符置于 bottom 左侧
    op_y = row_top_y(1) + row_h * 0.72
    parts.append(
        f"<text x='{col_cx(0):.2f}' y='{op_y:.2f}' text-anchor='middle' "
        f"font-size='4.8' font-family='sans-serif' fill='#000'>{escape(op_disp)}</text>"
    )
    draw_chars(bot_s, 1)

    line1_y = pad_t + 2 * row_h + gap_after_line * 0.45
    parts.append(
        f"<line x1='{pad_l:.2f}' y1='{line1_y:.2f}' x2='{pad_l + grid_w:.2f}' y2='{line1_y:.2f}' "
        f"stroke='#000' stroke-width='0.5'/>"
    )

    for idx, r_str in enumerate(res_rows):
        if len(res_rows) >= 2 and idx == len(res_rows) - 1:
            line2_y = row_top_y(2 + idx) - gap_after_line * 0.55
            parts.append(
                f"<line x1='{pad_l:.2f}' y1='{line2_y:.2f}' x2='{pad_l + grid_w:.2f}' y2='{line2_y:.2f}' "
                f"stroke='#000' stroke-width='0.5'/>"
            )
        draw_chars(r_str, 2 + idx)

    if arrow_row_idx is not None:
        ay = row_top_y(1 + arrow_row_idx) + row_h * 0.52
        x_tip = pad_l + grid_w + 1.0
        x_tail = x_tip + 6.5
        parts.append(
            f"<line x1='{x_tail:.2f}' y1='{ay:.2f}' x2='{x_tip:.2f}' y2='{ay:.2f}' "
            f"stroke='#000' stroke-width='0.45'/>"
            f"<polygon points='{x_tip:.2f},{ay:.2f} {x_tip + 1.8:.2f},{ay - 1.1:.2f} {x_tip + 1.8:.2f},{ay + 1.1:.2f}' fill='#000'/>"
        )
        if arrow_label:
            parts.append(
                f"<text x='{x_tail + 1.4:.2f}' y='{ay + 1.2:.2f}' font-size='3.3' "
                f"font-family='sans-serif' fill='#000'>{escape(arrow_label)}</text>"
            )

    return _svg(W, H, "".join(parts))


def fig_bubble(text=None, speaker="", width="78"):
    """信息型对话气泡条件卡（纯黑白 SVG）：将原卷人物气泡里的隐藏条件独立呈现，不揉进正文。

    示例：
      fig_bubble speaker="妈妈" text="中途在高速公路服务区休息了 1 小时。" width=78
    """
    txt = str(text or "").strip()
    if not txt:
        raise ValueError("fig_bubble 需要非空的 text 参数")
    spk = str(speaker or "").strip()
    bw_max = _flt(width, "width", 40, 150)

    pad = 3.0
    pill_gap = 4.2
    pill_w = max(14.0, _text_visual_units(spk) * 3.8 + 6.0) if spk else 0.0
    bubble_x = pad + (pill_w + pill_gap if spk else 0.0)
    avail_bubble_w = bw_max - bubble_x - pad
    if avail_bubble_w < 24.0:
        avail_bubble_w = 24.0
        bw_max = bubble_x + avail_bubble_w + pad

    font_size = 3.6
    line_h = 5.2
    inner_pad_x = 3.8
    inner_pad_y = 2.8
    max_units = max(6.0, (avail_bubble_w - 2 * inner_pad_x) / font_size)
    lines = _wrap_bubble_text(txt, max_units)
    used_units = max(_text_visual_units(ln) for ln in lines)
    bubble_w = min(avail_bubble_w, max(20.0, used_units * font_size + 2 * inner_pad_x))
    bubble_h = max(10.5, len(lines) * line_h + 2 * inner_pad_y)

    H = bubble_h + 2 * pad
    W = bubble_x + bubble_w + pad
    by = pad

    parts = [f"<rect x='0' y='0' width='{W:.2f}' height='{H:.2f}' fill='#fff'/>"]
    if spk:
        pill_h = 7.4
        py = (H - pill_h) / 2.0
        parts.append(
            f"<rect x='{pad:.2f}' y='{py:.2f}' width='{pill_w:.2f}' height='{pill_h:.2f}' "
            f"rx='3.7' ry='3.7' fill='#f2f2f2' stroke='#000' stroke-width='0.5'/>"
            f"<text x='{pad + pill_w / 2:.2f}' y='{py + pill_h * 0.67:.2f}' text-anchor='middle' "
            f"font-size='3.5' font-family='sans-serif' font-weight='600' fill='#000'>{escape(spk)}</text>"
        )

    # 带左侧尖角的纯白黑边圆角对话气泡（一体 path 描边，不产生内部接缝）
    rx = 2.2
    mid_y = by + bubble_h / 2.0
    tip_x = bubble_x - 2.4
    neck_top = max(by + rx, mid_y - 1.6)
    neck_bot = min(by + bubble_h - rx, mid_y + 1.6)
    d = (
        f"M {bubble_x + rx:.2f} {by:.2f} "
        f"H {bubble_x + bubble_w - rx:.2f} "
        f"Q {bubble_x + bubble_w:.2f} {by:.2f} {bubble_x + bubble_w:.2f} {by + rx:.2f} "
        f"V {by + bubble_h - rx:.2f} "
        f"Q {bubble_x + bubble_w:.2f} {by + bubble_h:.2f} {bubble_x + bubble_w - rx:.2f} {by + bubble_h:.2f} "
        f"H {bubble_x + rx:.2f} "
        f"Q {bubble_x:.2f} {by + bubble_h:.2f} {bubble_x:.2f} {by + bubble_h - rx:.2f} "
        f"V {neck_bot:.2f} "
        f"L {tip_x:.2f} {mid_y:.2f} "
        f"L {bubble_x:.2f} {neck_top:.2f} "
        f"V {by + rx:.2f} "
        f"Q {bubble_x:.2f} {by:.2f} {bubble_x + rx:.2f} {by:.2f} Z"
    ) if spk else (
        f"M {bubble_x + rx:.2f} {by:.2f} "
        f"H {bubble_x + bubble_w - rx:.2f} "
        f"Q {bubble_x + bubble_w:.2f} {by:.2f} {bubble_x + bubble_w:.2f} {by + rx:.2f} "
        f"V {by + bubble_h - rx:.2f} "
        f"Q {bubble_x + bubble_w:.2f} {by + bubble_h:.2f} {bubble_x + bubble_w - rx:.2f} {by + bubble_h:.2f} "
        f"H {bubble_x + rx:.2f} "
        f"Q {bubble_x:.2f} {by + bubble_h:.2f} {bubble_x:.2f} {by + bubble_h - rx:.2f} "
        f"V {by + rx:.2f} "
        f"Q {bubble_x:.2f} {by:.2f} {bubble_x + rx:.2f} {by:.2f} Z"
    )
    parts.append(f"<path d='{d}' fill='#fff' stroke='#000' stroke-width='0.5' stroke-linejoin='round'/>")

    text_y0 = by + (bubble_h - len(lines) * line_h) / 2.0 + line_h * 0.72
    for i, ln in enumerate(lines):
        parts.append(
            f"<text x='{bubble_x + inner_pad_x:.2f}' y='{text_y0 + i * line_h:.2f}' "
            f"font-size='{font_size:.2f}' font-family='sans-serif' fill='#000'>{escape(ln)}</text>"
        )

    return _svg(W, H, "".join(parts))


# ---- 展开 -----------------------------------------------------------------

DIRECTIVES = {
    "tianzige": tianzige,
    "pinyin_tianzige": pinyin_tianzige,
    "fourline": fourline,
    "workspace": workspace,
    "blank": blank,
    "fig_rect": fig_rect,
    "fig_clock": fig_clock,
    "fig_bars": fig_bars,
    "fig_ruler": fig_ruler,
    "fig_angle": fig_angle,
    "fig_grid": fig_grid,
    "fig_fraction": fig_fraction,
    "fig_numline": fig_numline,
    "fig_cubes": fig_cubes,
    "fig_counter": fig_counter,
    "fig_target": fig_target,
    "fig_pattern": fig_pattern,
    "fig_dotarray": fig_dotarray,
    "fig_vertical": fig_vertical,
    "fig_bubble": fig_bubble,
    "lianxian": lianxian,
    "zhaopengyou": zhaopengyou,
    "caizimi": caizimi,
    "tupian_xuanzi": tupian_xuanzi,
}
INLINE = {"pinyin_tianzige", "blank"}  # 其余为块级，前后补空行以便 Markdown 透传 HTML

_PAT = re.compile(r"(^[ \t]*)?\{\{\s*(\w+)([^{}]*)\}\}", re.MULTILINE)


def expand(text):
    """展开全文指令。未知指令名、未知参数、参数非法都抛 ValueError（带行号）。"""

    def repl(m):
        indent, name, argstr = m.group(1) or "", m.group(2), m.group(3)
        line = text.count("\n", 0, m.start()) + 1
        if name not in DIRECTIVES:
            raise ValueError(f"第 {line} 行：未知指令 {{{{{name}}}}}，可用：{', '.join(DIRECTIVES)}")
        kwargs = {}
        for tok in shlex.split(argstr):
            k, eq, v = tok.partition("=")
            if not eq:
                raise ValueError(f"第 {line} 行：参数 {tok!r} 应为 key=value")
            kwargs[k] = v
        try:
            html = DIRECTIVES[name](**kwargs)
        except TypeError as e:
            raise ValueError(f"第 {line} 行：{name} 参数错误：{e}") from None
        except ValueError as e:
            raise ValueError(f"第 {line} 行：{name}：{e}") from None
        if name in INLINE:
            return f"{indent}{html}"
        if indent:
            return f"{indent}{html}"
        return f"\n\n{html}\n\n"

    return _PAT.sub(repl, text)


CROSS_URI = _CROSS
PINYIN_URI = _PINYIN_LINES

_SVG_TAG_RE = re.compile(r"<svg\b[^>]*>.*?</svg>", re.DOTALL | re.IGNORECASE)
_STYLE_DIM_RE = re.compile(r"\b(width|height)\s*:\s*([0-9.]+(?:mm|px|cm|em|pt|%)?)", re.IGNORECASE)
_FIG_PAT = re.compile(r"(^[ \t]*)?\{\{\s*(fig_\w+)([^{}]*)\}\}", re.MULTILINE)


def _parse_directive_kwargs(argstr: str, line: int | None = None) -> dict[str, str]:
    kwargs: dict[str, str] = {}
    for tok in shlex.split(argstr):
        k, eq, v = tok.partition("=")
        if not eq:
            prefix = f"第 {line} 行：" if line is not None else ""
            raise ValueError(f"{prefix}参数 {tok!r} 应为 key=value")
        kwargs[k] = v
    return kwargs


def extract_svg(html: str) -> str:
    """从 fig_* 返回的 HTML 片段中提取独立 SVG，并确保含 xmlns 与 width/height 属性。"""
    m = _SVG_TAG_RE.search(html or "")
    if not m:
        raise ValueError("指令输出中未找到 <svg> 标签")
    svg = m.group(0)
    open_end = svg.find(">")
    open_tag = svg[:open_end]
    rest = svg[open_end:]
    if "xmlns=" not in open_tag:
        open_tag = open_tag.replace("<svg", "<svg xmlns='http://www.w3.org/2000/svg'", 1)
    style_m = re.search(r"style\s*=\s*(['\"])(.*?)\1", open_tag, re.IGNORECASE)
    if style_m:
        dims = {k.lower(): v for k, v in _STYLE_DIM_RE.findall(style_m.group(2))}
        if "width" in dims and not re.search(r"\bwidth\s*=", open_tag.replace(style_m.group(0), "")):
            open_tag += f" width='{dims['width']}'"
        if "height" in dims and not re.search(r"\bheight\s*=", open_tag.replace(style_m.group(0), "")):
            open_tag += f" height='{dims['height']}'"
    return open_tag + rest


def render_fig_svg(name: str, kwargs: dict[str, str]) -> str:
    """仅允许 fig_* 指令，返回独立可保存的 SVG 源码。"""
    if not name.startswith("fig_") or name not in DIRECTIVES:
        avail = ", ".join(k for k in DIRECTIVES if k.startswith("fig_"))
        raise ValueError(f"未知图形指令 {name!r}，可用：{avail}")
    try:
        html = DIRECTIVES[name](**kwargs)
    except TypeError as exc:
        raise ValueError(f"{name} 参数错误：{exc}") from None
    return extract_svg(html)


def materialize_figures(
    md_text: str,
    figures_dir: Path,
    *,
    rel_prefix: str = "figures",
    name_prefix: str = "fig",
) -> tuple[str, list[Path]]:
    """将 Markdown 中所有 {{fig_* ...}} 导出为独立 SVG 文件，并替换为 ![](rel_prefix/xxx.svg)。

    仅处理 fig_* 图形指令，不触碰 tianzige/pinyin_tianzige/fourline/blank/workspace 等排版指令。
    """
    written: list[Path] = []
    counter = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal counter
        indent, name, argstr = m.group(1) or "", m.group(2), m.group(3)
        line = md_text.count("\n", 0, m.start()) + 1
        kwargs = _parse_directive_kwargs(argstr, line=line)
        try:
            svg = render_fig_svg(name, kwargs)
        except ValueError as exc:
            raise ValueError(f"第 {line} 行：{name}：{exc}") from None
        counter += 1
        short = name[4:] if name.startswith("fig_") else name
        filename = f"{name_prefix}_{counter:02d}_{short}.svg"
        figures_dir.mkdir(parents=True, exist_ok=True)
        out_file = figures_dir / filename
        out_file.write_text(svg + "\n", encoding="utf-8")
        written.append(out_file)
        prefix = rel_prefix.rstrip("/")
        img_ref = f"{prefix}/{filename}" if prefix else filename
        return f"{indent}![]({img_ref})"

    return _FIG_PAT.sub(repl, md_text), written


def _cli_main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="渲染或物化导出 primary-exam-maker 的 L1 矢量图形指令（SVG）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ren = sub.add_parser("render", help="将单个 {{fig_*}} 指令渲染为独立 SVG 文件")
    p_ren.add_argument("fig_name", help="如 fig_vertical / fig_bubble / fig_numline")
    p_ren.add_argument("kv", nargs="*", help="key=value 参数列表")
    p_ren.add_argument("-o", "--out", type=Path, required=True, help="输出 SVG 路径")

    p_mat = sub.add_parser("materialize", help="将 Markdown 内所有 {{fig_*}} 导出为 SVG 并替换为图片引用")
    p_mat.add_argument("input", type=Path, help="输入 Markdown 文件路径")
    p_mat.add_argument("--figures-dir", type=Path, default=None, help="SVG 输出目录（默认：<md同级>/figures）")
    p_mat.add_argument("--prefix", default="fig", help="生成 SVG 文件名前缀（默认：fig）")
    p_mat.add_argument("--rel-prefix", default=None, help="替换进 MD 的相对路径前缀（默认根据 figures-dir 计算）")
    p_mat.add_argument("-o", "--out", type=Path, default=None, help="输出 Markdown 路径")
    p_mat.add_argument("--in-place", action="store_true", help="就地覆盖输入 Markdown 文件")

    args = ap.parse_args(argv)
    if args.cmd == "render":
        kwargs = _parse_directive_kwargs(" ".join(shlex.quote(x) for x in args.kv))
        svg = render_fig_svg(args.fig_name, kwargs)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(svg + "\n", encoding="utf-8")
        print(f"OK: {args.out}")
        return 0

    if not args.input.is_file():
        sys.exit(f"错误：文件不存在：{args.input}")
    if not args.in_place and args.out is None:
        sys.exit("错误：materialize 必须指定 --in-place 或 -o <out.md>")
    out_md = args.input if args.in_place else args.out
    fig_dir = args.figures_dir or (out_md.resolve().parent / "figures")
    if args.rel_prefix is not None:
        rel_prefix = args.rel_prefix
    else:
        try:
            rel_prefix = fig_dir.resolve().relative_to(out_md.resolve().parent).as_posix()
        except ValueError:
            rel_prefix = "figures"
    new_text, written = materialize_figures(
        args.input.read_text(encoding="utf-8"),
        fig_dir,
        rel_prefix=rel_prefix,
        name_prefix=args.prefix,
    )
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(new_text, encoding="utf-8")
    print(f"OK: 导出 {len(written)} 张 SVG → {out_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
