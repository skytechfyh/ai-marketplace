#!/usr/bin/env python3
"""从作业/试卷照片中裁剪错题配图，支持单区、批量及黑白打印去底色优化。

后端降级策略：
  1. 优先使用 Pillow (PIL.Image / PIL.ImageOps)，支持 EXIF 自动旋转与去灰底优化。
  2. 无 Pillow 时降级为 macOS 自带 `sips` 命令（不支持 --print-clean，会打印警告）。

用法:
  # 查看图片尺寸与可用后端
  python3 crop_image.py photo.jpg --info

  # 按归一化坐标 (x1,y1,x2,y2 ∈ [0,1]) 裁剪单图并去红笔/去底色
  python3 crop_image.py photo.jpg --box 0.1,0.2,0.5,0.45 --pad 0.01 --remove-red --print-clean -o q1.png

  # 按像素 (x,y,w,h) 裁剪单图
  python3 crop_image.py photo.jpg --px 100,200,400,300 -o q1.png

  # 批量裁剪多个区域到目录（输出 <out_dir>/<name>.png，stdout 输出 JSON 列表）
  python3 crop_image.py photo.jpg --crop q1=0.1,0.2,0.5,0.4 --crop q2=0.1,0.5,0.5,0.7 -o crops/

  # 旋转纠偏 + 自动裁黑边/白边 + 自适应局部去阴影（适合褶皱/暗光拍照）
  python3 crop_image.py photo.jpg --box 0.1,0.2,0.5,0.45 --rotate 90 --auto-trim --adaptive-clean -o q1.png

  # 生成 0.1-0.9 归一化坐标网格预览图，辅助精准定位裁剪框（仅 Pillow）
  python3 crop_image.py photo.jpg --grid -o photo_grid.png

  # 按清单 JSON 跨多张照片批量裁剪
  python3 crop_image.py --manifest crops.json -o crops/
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


def parse_norm_box(spec: str) -> tuple[float, float, float, float]:
    """解析归一化坐标 'x1,y1,x2,y2'，校验 0 <= x1 < x2 <= 1 且 0 <= y1 < y2 <= 1。"""
    parts = [p.strip() for p in spec.split(",")]
    if len(parts) != 4:
        raise ValueError(f"归一化坐标应为 4 个逗号分隔数字 x1,y1,x2,y2，实际：{spec!r}")
    try:
        x1, y1, x2, y2 = (float(p) for p in parts)
    except ValueError as e:
        raise ValueError(f"归一化坐标含非法数字：{spec!r} ({e})") from None
    if not (0.0 <= x1 < x2 <= 1.0 and 0.0 <= y1 < y2 <= 1.0):
        raise ValueError(
            f"归一化坐标须满足 0 <= x1 < x2 <= 1 且 0 <= y1 < y2 <= 1，实际：({x1}, {y1}, {x2}, {y2})"
        )
    return (x1, y1, x2, y2)


def parse_px_box(spec: str) -> tuple[int, int, int, int]:
    """解析像素裁剪框 'x,y,w,h'，校验 x,y >= 0 且 w,h >= 1。"""
    parts = [p.strip() for p in spec.split(",")]
    if len(parts) != 4:
        raise ValueError(f"像素坐标应为 4 个逗号分隔整数 x,y,w,h，实际：{spec!r}")
    try:
        x, y, w, h = (int(p) for p in parts)
    except ValueError as e:
        raise ValueError(f"像素坐标含非法整数：{spec!r} ({e})") from None
    if x < 0 or y < 0 or w < 1 or h < 1:
        raise ValueError(f"像素坐标须满足 x,y >= 0 且 w,h >= 1，实际：({x}, {y}, {w}, {h})")
    return (x, y, w, h)


def norm_box_to_pixels(
    box: tuple[float, float, float, float],
    width: int,
    height: int,
    pad: float = 0.0,
) -> tuple[int, int, int, int]:
    """将归一化框 (x1,y1,x2,y2) 按原图宽高与外扩 pad 转为像素框 (left, top, right, bottom)。"""
    if width < 1 or height < 1:
        raise ValueError(f"图片尺寸非法：{width}x{height}")
    if pad < 0:
        raise ValueError(f"pad 不能为负数：{pad}")
    x1, y1, x2, y2 = box
    if not (0.0 <= x1 < x2 <= 1.0 and 0.0 <= y1 < y2 <= 1.0):
        raise ValueError(f"归一化坐标越界或无效：{box}")

    px1_f = max(0.0, x1 - pad)
    py1_f = max(0.0, y1 - pad)
    px2_f = min(1.0, x2 + pad)
    py2_f = min(1.0, y2 + pad)

    left = int(round(px1_f * width))
    top = int(round(py1_f * height))
    right = int(round(px2_f * width))
    bottom = int(round(py2_f * height))

    left = max(0, min(left, width - 1))
    top = max(0, min(top, height - 1))
    right = max(left + 1, min(right, width))
    bottom = max(top + 1, min(bottom, height))
    return (left, top, right, bottom)


def sanitize_crop_name(name: str) -> str:
    """将批量裁剪名称清理为安全文件名（防止路径穿越）。"""
    cleaned = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", name.strip()).strip("._-")
    if not cleaned:
        raise ValueError(f"裁剪名称非法：{name!r}")
    return cleaned


def parse_named_crop(spec: str) -> tuple[str, tuple[float, float, float, float]]:
    if "=" not in spec:
        raise ValueError(f"批量裁剪参数应为 name=x1,y1,x2,y2，实际：{spec!r}")
    raw_name, raw_box = spec.split("=", 1)
    return sanitize_crop_name(raw_name), parse_norm_box(raw_box)


def detect_backend() -> str:
    try:
        from PIL import Image, ImageOps  # noqa: F401
        return "pil"
    except ImportError:
        pass
    if shutil.which("sips"):
        return "sips"
    raise RuntimeError("未找到可用的图像处理后端（需要安装 Pillow，或在 macOS 下使用自带 sips）")


def _load_pil_image(src: Path):
    from PIL import Image, ImageOps

    img = Image.open(src)
    return ImageOps.exif_transpose(img)


def _sips_dimensions(src: Path) -> tuple[int, int]:
    r = subprocess.run(
        ["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(src)],
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        raise RuntimeError(f"sips 读取图片信息失败：{r.stderr.strip() or r.stdout.strip()}")
    mw = re.search(r"pixelWidth:\s*(\d+)", r.stdout)
    mh = re.search(r"pixelHeight:\s*(\d+)", r.stdout)
    if not mw or not mh:
        raise RuntimeError(f"无法解析 sips 输出的图片尺寸：\n{r.stdout}")
    return int(mw.group(1)), int(mh.group(1))


def get_image_info(src: Path, backend: str | None = None) -> dict[str, Any]:
    if not src.exists():
        raise FileNotFoundError(f"图片文件不存在：{src}")
    be = backend or detect_backend()
    if be == "pil":
        img = _load_pil_image(src)
        w, h = img.size
    else:
        w, h = _sips_dimensions(src)
    return {
        "path": str(src.resolve()),
        "width": w,
        "height": h,
        "backend": be,
    }


def _apply_rotate(img, rotate_deg: int):
    """按顺时针角度 (0/90/180/270) 旋转 Pillow 图像。"""
    if rotate_deg == 0:
        return img
    from PIL import Image

    transpose_enum = getattr(Image, "Transpose", Image)
    mapping = {
        90: transpose_enum.ROTATE_270,
        180: transpose_enum.ROTATE_180,
        270: transpose_enum.ROTATE_90,
    }
    if rotate_deg not in mapping:
        raise ValueError(f"rotate 仅支持 0/90/180/270，实际：{rotate_deg}")
    return img.transpose(mapping[rotate_deg])


def _apply_auto_trim(img, *, max_dark_frac: float = 0.20, margin: int = 6):
    """自动裁除四周扫描黑边/暗边（每边最多裁 20%）及多余近白边，保留少量洁净留白。"""
    gray = img.convert("L")
    w, h = gray.size
    if w < 8 or h < 8:
        return img
    px = gray.load()

    def _is_dark_col(x: int, y0: int, y1: int) -> bool:
        total = y1 - y0
        if total <= 0:
            return False
        dark = 0
        s = 0
        for y in range(y0, y1):
            v = px[x, y]
            s += v
            if v < 55:
                dark += 1
        return (s / total < 45) or (dark / total >= 0.80)

    def _is_dark_row(y: int, x0: int, x1: int) -> bool:
        total = x1 - x0
        if total <= 0:
            return False
        dark = 0
        s = 0
        for x in range(x0, x1):
            v = px[x, y]
            s += v
            if v < 55:
                dark += 1
        return (s / total < 45) or (dark / total >= 0.80)

    max_dx = int(w * max_dark_frac)
    max_dy = int(h * max_dark_frac)
    left, top, right, bottom = 0, 0, w, h

    while left < max_dx and left < right - 4 and _is_dark_col(left, top, bottom):
        left += 1
    while (w - right) < max_dx and right - 1 > left + 4 and _is_dark_col(right - 1, top, bottom):
        right -= 1
    while top < max_dy and top < bottom - 4 and _is_dark_row(top, left, right):
        top += 1
    while (h - bottom) < max_dy and bottom - 1 > top + 4 and _is_dark_row(bottom - 1, left, right):
        bottom -= 1

    # 若裁后区域太小则回退不裁
    if right - left < 4 or bottom - top < 4:
        return img

    # 剥离四周纯白/近白多余边（>=248），保留 margin px
    sub_gray = gray.crop((left, top, right, bottom))
    mask = sub_gray.point(lambda v: 0 if v >= 248 else 255)
    bbox = mask.getbbox()
    if bbox is not None:
        bl, bt, br, bb = bbox
        sw, sh = sub_gray.size
        nl = max(0, bl - margin)
        nt = max(0, bt - margin)
        nr = min(sw, br + margin)
        nb = min(sh, bb + margin)
        left, top, right, bottom = left + nl, top + nt, left + nr, top + nb

    if (left, top, right, bottom) == (0, 0, w, h):
        return img
    return img.crop((left, top, right, bottom))


def _apply_remove_red(img):
    """在 RGB 空间清除红笔批改像素（红叉/红圈/批注），保留黑白印刷与铅笔线条。"""
    rgb = img.convert("RGB")
    pixels = rgb.load()
    w, h = rgb.size
    removed = 0
    for y in range(h):
        for x in range(w):
            r, g, b = pixels[x, y]
            if r > 130 and (r - max(g, b)) > 45 and r > g * 1.25 and r > b * 1.25:
                pixels[x, y] = (255, 255, 255)
                removed += 1
    total = w * h
    if total > 0 and (removed / total) > 0.02:
        pct = removed / total * 100.0
        print(
            f"WARN: --remove-red 移除了 {pct:.1f}% 红色像素；请确认原图不含红色印刷题干元素（如靶盘红点/红花），必要时改用矢量重绘或关闭 --remove-red",
            file=sys.stderr,
        )
    return rgb


def _apply_adaptive_clean(img):
    """自适应局部去阴影与纸皱（纯 Pillow）：缩小估计局部背景并归一化拉白，保留清晰黑线。"""
    from PIL import Image, ImageFilter, ImageOps

    gray = img.convert("L")
    w, h = gray.size
    if w < 2 or h < 2:
        return gray
    # 缩略图上做 BoxBlur 估计平滑局部纸面亮度，兼顾大照片速度与去皱效果
    scale_max = 320
    max_dim = max(w, h)
    if max_dim > scale_max:
        sw = max(2, int(round(w * scale_max / max_dim)))
        sh = max(2, int(round(h * scale_max / max_dim)))
        small = gray.resize((sw, sh), getattr(Image, "Resampling", Image).BILINEAR)
    else:
        sw, sh = w, h
        small = gray
    radius = max(4, min(sw, sh) // 10)
    bg_small = small.filter(ImageFilter.BoxBlur(radius))
    bg = bg_small.resize((w, h), getattr(Image, "Resampling", Image).BILINEAR) if (sw, sh) != (w, h) else bg_small

    # 局部除法归一化：val = min(255, p * 255 // max(bg, 1))
    _get_px = lambda im: im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata()
    norm_data = [
        255 if b <= 0 else min(255, (p * 255) // max(b, 1))
        for p, b in zip(_get_px(gray), _get_px(bg))
    ]
    out = Image.new("L", (w, h))
    out.putdata(norm_data)
    out = ImageOps.autocontrast(out, cutoff=1)
    lut = [255 if v >= 230 else min(255, int(v * 255 / 230)) for v in range(256)]
    return out.point(lut)


def _apply_print_clean(img):
    """转为灰度并拉伸对比度、将接近浅灰纸面的背景拉白，便于黑白打印。"""
    from PIL import ImageOps

    gray = img.convert("L")
    stretched = ImageOps.autocontrast(gray, cutoff=2)
    lut = [255 if v >= 225 else min(255, int(v * 255 / 225)) for v in range(256)]
    return stretched.point(lut)


def _crop_with_pil(
    src: Path | Any,
    dst: Path,
    px_box: tuple[int, int, int, int],
    *,
    rotate: int = 0,
    auto_trim: bool = False,
    remove_red: bool = False,
    adaptive_clean: bool = False,
    print_clean: bool = False,
) -> tuple[int, int]:
    img = _load_pil_image(src) if isinstance(src, Path) else src
    cropped = img.crop(px_box)
    # 顺序固定：裁剪 → 旋转 → 自动裁边 → RGB 去红笔 → 自适应去阴影（优先于简单 print_clean）
    if rotate:
        cropped = _apply_rotate(cropped, rotate)
    if auto_trim:
        cropped = _apply_auto_trim(cropped)
    if remove_red:
        cropped = _apply_remove_red(cropped)
    if adaptive_clean:
        cropped = _apply_adaptive_clean(cropped)
    elif print_clean:
        cropped = _apply_print_clean(cropped)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cropped.save(dst)
    return cropped.size


def _crop_with_sips(
    src: Path,
    dst: Path,
    px_box: tuple[int, int, int, int],
    *,
    rotate: int = 0,
    auto_trim: bool = False,
    remove_red: bool = False,
    adaptive_clean: bool = False,
    print_clean: bool = False,
) -> tuple[int, int]:
    if auto_trim:
        print("WARN: 当前使用 sips 后端，不支持 --auto-trim 自动裁边，已跳过", file=sys.stderr)
    if remove_red:
        print("WARN: 当前使用 sips 后端，不支持 --remove-red 去红笔优化，已原样裁剪", file=sys.stderr)
    if adaptive_clean:
        print("WARN: 当前使用 sips 后端，不支持 --adaptive-clean 自适应去阴影，已跳过", file=sys.stderr)
    if print_clean:
        print("WARN: 当前使用 sips 后端，不支持 --print-clean 去底色优化，已原样裁剪", file=sys.stderr)
    left, top, right, bottom = px_box
    w = right - left
    h = bottom - top
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "sips",
        "--cropOffset", str(top), str(left),
        "--cropToHeightWidth", str(h), str(w),
        str(src),
        "--out", str(dst),
    ]
    if dst.suffix.lower() == ".png":
        cmd.extend(["-s", "format", "png"])
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not dst.exists():
        raise RuntimeError(f"sips 裁剪失败：{r.stderr.strip() or r.stdout.strip()}")
    if rotate:
        rr = subprocess.run(["sips", "-r", str(rotate), str(dst)], capture_output=True, text=True)
        if rr.returncode != 0:
            raise RuntimeError(f"sips 旋转失败：{rr.stderr.strip() or rr.stdout.strip()}")
    return _sips_dimensions(dst)


def _estimate_print_layout(
    out_w: int,
    out_h: int,
    *,
    src_width: int | None = None,
    crop_px_w: int | None = None,
    page_width_mm: float = 175.0,
) -> dict[str, Any]:
    """根据原图宽度占比估算 A4 打印物理宽度与推荐 Markdown 图片 title 提示。"""
    aspect_ratio = round(out_w / out_h, 2) if out_h > 0 else 0.0
    if src_width and src_width > 0 and crop_px_w and crop_px_w > 0:
        width_ratio = min(1.0, crop_px_w / src_width)
        print_width_mm = max(35, min(145, int(round(width_ratio * page_width_mm))))
        if print_width_mm <= 72 and aspect_ratio >= 2.4:
            suggested = "aside"
        elif print_width_mm <= 115:
            suggested = f"w={print_width_mm}mm"
        else:
            suggested = "lg"
        return {
            "width_ratio": round(width_ratio, 3),
            "aspect_ratio": aspect_ratio,
            "print_width_mm": print_width_mm,
            "suggested_md_hint": suggested,
        }
    return {"aspect_ratio": aspect_ratio}


def crop_region(
    src: Path,
    dst: Path,
    px_box: tuple[int, int, int, int],
    *,
    rotate: int = 0,
    auto_trim: bool = False,
    remove_red: bool = False,
    adaptive_clean: bool = False,
    print_clean: bool = False,
    backend: str | None = None,
    pil_image: Any = None,
    src_width: int | None = None,
) -> dict[str, Any]:
    if rotate not in (0, 90, 180, 270):
        raise ValueError(f"rotate 仅支持 0/90/180/270，实际：{rotate}")
    be = backend or detect_backend()
    if be == "pil":
        out_w, out_h = _crop_with_pil(
            pil_image if pil_image is not None else src,
            dst,
            px_box,
            rotate=rotate,
            auto_trim=auto_trim,
            remove_red=remove_red,
            adaptive_clean=adaptive_clean,
            print_clean=print_clean,
        )
    else:
        out_w, out_h = _crop_with_sips(
            src,
            dst,
            px_box,
            rotate=rotate,
            auto_trim=auto_trim,
            remove_red=remove_red,
            adaptive_clean=adaptive_clean,
            print_clean=print_clean,
        )
    crop_px_w = (px_box[3] - px_box[1]) if rotate in (90, 270) else (px_box[2] - px_box[0])
    out = {
        "path": str(dst.resolve()),
        "width": out_w,
        "height": out_h,
        "backend": be,
    }
    out.update(_estimate_print_layout(out_w, out_h, src_width=src_width, crop_px_w=crop_px_w))
    return out


def render_grid_preview(src: Path, dst: Path) -> dict[str, Any]:
    """在原图副本上叠加 0.1–0.9 归一化坐标网格与标注，便于精准定位裁剪框（仅 Pillow）。"""
    try:
        from PIL import ImageDraw, ImageFont
    except ImportError as exc:
        raise RuntimeError("--grid 网格预览需要安装 Pillow") from exc
    img = _load_pil_image(src).convert("RGB")
    w, h = img.size
    draw = ImageDraw.Draw(img)
    line_width = max(1, min(w, h) // 400)
    font_size = max(14, min(w, h) // 45)
    try:
        font = ImageFont.load_default(size=font_size)
    except TypeError:
        font = ImageFont.load_default()
    grid_color = (220, 40, 40)
    pad_px = max(2, line_width)
    for step in range(1, 10):
        frac = step / 10.0
        x = int(round(frac * w))
        y = int(round(frac * h))
        draw.line([(x, 0), (x, h)], fill=grid_color, width=line_width)
        draw.line([(0, y), (w, y)], fill=grid_color, width=line_width)
        label = f"{frac:.1f}"
        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = min(max(0, x + 3), max(0, w - tw - pad_px * 2))
        ty = min(3, max(0, h - th - pad_px * 2))
        draw.rectangle(
            [tx, ty, min(w - 1, tx + tw + pad_px * 2), min(h - 1, ty + th + pad_px * 2)],
            fill=(255, 255, 255),
        )
        draw.text((tx + pad_px - bbox[0], ty + pad_px - bbox[1]), label, fill=grid_color, font=font)

        lx = min(3, max(0, w - tw - pad_px * 2))
        ly = min(max(0, y + 3), max(0, h - th - pad_px * 2))
        draw.rectangle(
            [lx, ly, min(w - 1, lx + tw + pad_px * 2), min(h - 1, ly + th + pad_px * 2)],
            fill=(255, 255, 255),
        )
        draw.text((lx + pad_px - bbox[0], ly + pad_px - bbox[1]), label, fill=grid_color, font=font)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img.save(dst)
    return {"path": str(dst.resolve()), "width": w, "height": h, "backend": "pil"}


def _parse_manifest_box(raw_box: Any) -> tuple[float, float, float, float]:
    if isinstance(raw_box, str):
        return parse_norm_box(raw_box)
    if isinstance(raw_box, (list, tuple)) and len(raw_box) == 4:
        try:
            x1, y1, x2, y2 = (float(v) for v in raw_box)
        except (TypeError, ValueError) as e:
            raise ValueError(f"manifest box 含非法数字：{raw_box!r} ({e})") from None
        if not (0.0 <= x1 < x2 <= 1.0 and 0.0 <= y1 < y2 <= 1.0):
            raise ValueError(f"manifest box 越界或无效：({x1}, {y1}, {x2}, {y2})")
        return (x1, y1, x2, y2)
    raise ValueError(f"manifest box 应为 'x1,y1,x2,y2' 或 4 元数字列表，实际：{raw_box!r}")


def run_manifest(
    manifest_path: Path,
    out_dir: Path | None = None,
    *,
    default_pad: float = 0.0,
    default_rotate: int = 0,
    default_auto_trim: bool = False,
    default_print_clean: bool = False,
    default_adaptive_clean: bool = False,
    default_remove_red: bool = False,
    backend: str | None = None,
) -> list[dict[str, Any]]:
    """按 JSON 清单跨多张照片批量裁剪。"""
    if not manifest_path.is_file():
        raise FileNotFoundError(f"manifest 文件不存在：{manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("crops"), list):
        entries = data["crops"]
    elif isinstance(data, list):
        entries = data
    else:
        raise ValueError("manifest JSON 须为列表，或含 crops 列表的对象")

    be = backend or detect_backend()
    base_dir = manifest_path.resolve().parent
    target_dir = out_dir or (base_dir / "crops")
    img_cache: dict[Path, Any] = {}
    dim_cache: dict[Path, tuple[int, int]] = {}
    results: list[dict[str, Any]] = []

    for idx, entry in enumerate(entries, 1):
        if not isinstance(entry, dict):
            raise ValueError(f"manifest 第 {idx} 项须为对象")
        raw_img = entry.get("image")
        raw_name = entry.get("name")
        if not raw_img or not raw_name:
            raise ValueError(f"manifest 第 {idx} 项缺少 image 或 name")
        src = Path(str(raw_img))
        if not src.is_absolute():
            src = (base_dir / src).resolve()
        else:
            src = src.resolve()
        if not src.is_file():
            raise FileNotFoundError(f"manifest 第 {idx} 项图片不存在：{src}")

        name = sanitize_crop_name(str(raw_name))
        nbox = _parse_manifest_box(entry.get("box"))
        pad = float(entry.get("pad", default_pad))
        rotate = int(entry.get("rotate", default_rotate))
        auto_trim = bool(entry.get("auto_trim", default_auto_trim))
        print_clean = bool(entry.get("print_clean", default_print_clean))
        adaptive_clean = bool(entry.get("adaptive_clean", default_adaptive_clean))
        remove_red = bool(entry.get("remove_red", default_remove_red))

        pil_img = None
        if be == "pil":
            if src not in img_cache:
                img_cache[src] = _load_pil_image(src)
                dim_cache[src] = img_cache[src].size
            pil_img = img_cache[src]
            w, h = dim_cache[src]
        else:
            if src not in dim_cache:
                dim_cache[src] = _sips_dimensions(src)
            w, h = dim_cache[src]

        raw_out = entry.get("output")
        if raw_out:
            dst = Path(str(raw_out))
            if not dst.is_absolute():
                dst = (base_dir / dst).resolve()
        else:
            dst = target_dir / f"{name}.png"

        px_box = norm_box_to_pixels(nbox, w, h, pad=pad)
        res = crop_region(
            src,
            dst,
            px_box,
            rotate=rotate,
            auto_trim=auto_trim,
            remove_red=remove_red,
            adaptive_clean=adaptive_clean,
            print_clean=print_clean,
            backend=be,
            pil_image=pil_img,
            src_width=w,
        )
        item = {"name": name, "path": res["path"], "width": res["width"], "height": res["height"]}
        for k in ("print_width_mm", "suggested_md_hint"):
            if k in res:
                item[k] = res[k]
        results.append(item)
    return results


def _resolve_px_box_from_px(spec: str, width: int, height: int) -> tuple[int, int, int, int]:
    x, y, w, h = parse_px_box(spec)
    if x >= width or y >= height:
        raise ValueError(f"像素起点 ({x},{y}) 超出原图尺寸 {width}x{height}")
    right = min(width, x + w)
    bottom = min(height, y + h)
    if right <= x or bottom <= y:
        raise ValueError(f"裁剪区域为空：{(x, y, right, bottom)}")
    return (x, y, right, bottom)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image", nargs="?", type=Path, help="原照片路径（--manifest 模式下可省略）")
    ap.add_argument("--info", action="store_true", help="仅输出图片尺寸与后端信息 JSON")
    ap.add_argument("--box", default=None, help="单区归一化坐标 x1,y1,x2,y2（∈[0,1]）")
    ap.add_argument("--px", default=None, help="单区像素坐标 x,y,w,h")
    ap.add_argument("--crop", action="append", default=None, help="批量归一化裁剪 name=x1,y1,x2,y2（可重复）")
    ap.add_argument("--grid", action="store_true", help="输出叠加 0.1-0.9 归一化坐标网格的预览图（仅 Pillow）")
    ap.add_argument("--manifest", type=Path, default=None, help="跨多张照片批量裁剪清单 JSON")
    ap.add_argument("--pad", type=float, default=0.0, help="归一化坐标四周外扩比例（默认 0.0）")
    ap.add_argument("--rotate", type=int, choices=[0, 90, 180, 270], default=0, help="裁剪后顺时针旋转角度（0/90/180/270）")
    ap.add_argument("--auto-trim", action="store_true", help="自动裁除四周黑边与多余近白边（仅 Pillow）")
    ap.add_argument("--remove-red", action="store_true", help="清除红笔批改像素（仅 Pillow，在去灰底前执行）")
    ap.add_argument("--adaptive-clean", action="store_true", help="自适应局部去阴影与纸皱（仅 Pillow，优先于 --print-clean）")
    ap.add_argument("--print-clean", action="store_true", help="黑白打印去灰底优化（仅 Pillow 后端）")
    ap.add_argument("-o", "--output", type=Path, default=None, help="输出文件路径（批量/manifest 模式为输出目录）")
    return ap


def main() -> int:
    args = build_parser().parse_args()

    modes = sum([
        bool(args.info),
        args.box is not None,
        args.px is not None,
        bool(args.crop),
        bool(args.grid),
        args.manifest is not None,
    ])
    if modes != 1:
        sys.exit("错误：请且仅请指定一种模式：--info、--box、--px、--crop、--grid 或 --manifest")

    try:
        backend = detect_backend()
        if args.manifest is not None:
            results = run_manifest(
                args.manifest,
                out_dir=args.output,
                default_pad=args.pad,
                default_rotate=args.rotate,
                default_auto_trim=args.auto_trim,
                default_print_clean=args.print_clean,
                default_adaptive_clean=args.adaptive_clean,
                default_remove_red=args.remove_red,
                backend=backend,
            )
            print(json.dumps(results, ensure_ascii=False, indent=2))
            return 0

        if args.image is None:
            sys.exit("错误：除 --manifest 外，必须提供原照片路径")
        src = args.image
        if not src.exists():
            sys.exit(f"错误：图片文件不存在：{src}")

        if args.grid:
            dst = args.output or (src.parent / f"{src.stem}_grid.png")
            res = render_grid_preview(src, dst)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        info = get_image_info(src, backend=backend)
        if args.info:
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return 0

        w, h = info["width"], info["height"]
        if args.crop:
            out_dir = args.output or (src.parent / f"{src.stem}_crops")
            results = []
            for spec in args.crop:
                name, nbox = parse_named_crop(spec)
                px_box = norm_box_to_pixels(nbox, w, h, pad=args.pad)
                dst = out_dir / f"{name}.png"
                res = crop_region(
                    src,
                    dst,
                    px_box,
                    rotate=args.rotate,
                    auto_trim=args.auto_trim,
                    remove_red=args.remove_red,
                    adaptive_clean=args.adaptive_clean,
                    print_clean=args.print_clean,
                    backend=backend,
                    src_width=w,
                )
                item = {"name": name, "path": res["path"], "width": res["width"], "height": res["height"]}
                for k in ("print_width_mm", "suggested_md_hint"):
                    if k in res:
                        item[k] = res[k]
                results.append(item)
            print(json.dumps(results, ensure_ascii=False, indent=2))
            return 0

        if args.box is not None:
            nbox = parse_norm_box(args.box)
            px_box = norm_box_to_pixels(nbox, w, h, pad=args.pad)
        else:
            px_box = _resolve_px_box_from_px(args.px, w, h)

        dst = args.output or (src.parent / f"{src.stem}_crop.png")
        res = crop_region(
            src,
            dst,
            px_box,
            rotate=args.rotate,
            auto_trim=args.auto_trim,
            remove_red=args.remove_red,
            adaptive_clean=args.adaptive_clean,
            print_clean=args.print_clean,
            backend=backend,
            src_width=w,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, RuntimeError, FileNotFoundError) as e:
        sys.exit(f"错误：{e}")


if __name__ == "__main__":
    raise SystemExit(main())
