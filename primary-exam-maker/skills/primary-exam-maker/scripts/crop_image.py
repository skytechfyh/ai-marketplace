#!/usr/bin/env python3
"""从作业/试卷照片中裁剪错题配图，支持单区、批量及黑白打印去底色优化。

后端降级策略：
  1. 优先使用 Pillow (PIL.Image / PIL.ImageOps)，支持 EXIF 自动旋转与去灰底优化。
  2. 无 Pillow 时降级为 macOS 自带 `sips` 命令（不支持 --print-clean，会打印警告）。

用法:
  # 查看图片尺寸与可用后端
  python3 crop_image.py photo.jpg --info

  # 按归一化坐标 (x1,y1,x2,y2 ∈ [0,1]) 裁剪单图并去底色
  python3 crop_image.py photo.jpg --box 0.1,0.2,0.5,0.45 --pad 0.01 --print-clean -o q1.png

  # 按像素 (x,y,w,h) 裁剪单图
  python3 crop_image.py photo.jpg --px 100,200,400,300 -o q1.png

  # 批量裁剪多个区域到目录（输出 <out_dir>/<name>.png，stdout 输出 JSON 列表）
  python3 crop_image.py photo.jpg --crop q1=0.1,0.2,0.5,0.4 --crop q2=0.1,0.5,0.5,0.7 -o crops/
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


def _apply_print_clean(img):
    """转为灰度并拉伸对比度、将接近浅灰纸面的背景拉白，便于黑白打印。"""
    from PIL import ImageOps

    gray = img.convert("L")
    stretched = ImageOps.autocontrast(gray, cutoff=2)
    lut = [255 if v >= 225 else min(255, int(v * 255 / 225)) for v in range(256)]
    return stretched.point(lut)


def _crop_with_pil(
    src: Path,
    dst: Path,
    px_box: tuple[int, int, int, int],
    *,
    print_clean: bool = False,
) -> tuple[int, int]:
    img = _load_pil_image(src)
    cropped = img.crop(px_box)
    if print_clean:
        cropped = _apply_print_clean(cropped)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cropped.save(dst)
    return cropped.size


def _crop_with_sips(
    src: Path,
    dst: Path,
    px_box: tuple[int, int, int, int],
    *,
    print_clean: bool = False,
) -> tuple[int, int]:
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
    return _sips_dimensions(dst)


def crop_region(
    src: Path,
    dst: Path,
    px_box: tuple[int, int, int, int],
    *,
    print_clean: bool = False,
    backend: str | None = None,
) -> dict[str, Any]:
    be = backend or detect_backend()
    if be == "pil":
        out_w, out_h = _crop_with_pil(src, dst, px_box, print_clean=print_clean)
    else:
        out_w, out_h = _crop_with_sips(src, dst, px_box, print_clean=print_clean)
    return {
        "path": str(dst.resolve()),
        "width": out_w,
        "height": out_h,
        "backend": be,
    }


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
    ap.add_argument("image", type=Path, help="原照片路径")
    ap.add_argument("--info", action="store_true", help="仅输出图片尺寸与后端信息 JSON")
    ap.add_argument("--box", default=None, help="单区归一化坐标 x1,y1,x2,y2（∈[0,1]）")
    ap.add_argument("--px", default=None, help="单区像素坐标 x,y,w,h")
    ap.add_argument("--crop", action="append", default=None, help="批量归一化裁剪 name=x1,y1,x2,y2（可重复）")
    ap.add_argument("--pad", type=float, default=0.0, help="归一化坐标四周外扩比例（默认 0.0）")
    ap.add_argument("--print-clean", action="store_true", help="黑白打印去灰底优化（仅 Pillow 后端）")
    ap.add_argument("-o", "--output", type=Path, default=None, help="输出文件路径（批量模式为输出目录）")
    return ap


def main() -> int:
    args = build_parser().parse_args()
    src = args.image
    if not src.exists():
        sys.exit(f"错误：图片文件不存在：{src}")

    modes = sum([bool(args.info), args.box is not None, args.px is not None, bool(args.crop)])
    if modes != 1:
        sys.exit("错误：请且仅请指定一种模式：--info、--box、--px 或 --crop")

    try:
        backend = detect_backend()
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
                res = crop_region(src, dst, px_box, print_clean=args.print_clean, backend=backend)
                results.append({"name": name, "path": res["path"], "width": res["width"], "height": res["height"]})
            print(json.dumps(results, ensure_ascii=False, indent=2))
            return 0

        if args.box is not None:
            nbox = parse_norm_box(args.box)
            px_box = norm_box_to_pixels(nbox, w, h, pad=args.pad)
        else:
            px_box = _resolve_px_box_from_px(args.px, w, h)

        dst = args.output or (src.parent / f"{src.stem}_crop.png")
        res = crop_region(src, dst, px_box, print_clean=args.print_clean, backend=backend)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, RuntimeError, FileNotFoundError) as e:
        sys.exit(f"错误：{e}")


if __name__ == "__main__":
    raise SystemExit(main())
