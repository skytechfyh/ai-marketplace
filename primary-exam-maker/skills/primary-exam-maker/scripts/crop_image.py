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


def _apply_remove_red(img):
    """在 RGB 空间清除红笔批改像素（红叉/红圈/批注），保留黑白印刷与铅笔线条。"""
    rgb = img.convert("RGB")
    pixels = rgb.load()
    w, h = rgb.size
    for y in range(h):
        for x in range(w):
            r, g, b = pixels[x, y]
            if r > 130 and (r - max(g, b)) > 45 and r > g * 1.25 and r > b * 1.25:
                pixels[x, y] = (255, 255, 255)
    return rgb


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
    remove_red: bool = False,
    print_clean: bool = False,
) -> tuple[int, int]:
    img = _load_pil_image(src) if isinstance(src, Path) else src
    cropped = img.crop(px_box)
    # 顺序固定：先在 RGB 空间去红笔，再转灰度去灰底，避免红笔变成深灰痕迹
    if remove_red:
        cropped = _apply_remove_red(cropped)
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
    remove_red: bool = False,
    print_clean: bool = False,
) -> tuple[int, int]:
    if remove_red:
        print("WARN: 当前使用 sips 后端，不支持 --remove-red 去红笔优化，已原样裁剪", file=sys.stderr)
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
    remove_red: bool = False,
    print_clean: bool = False,
    backend: str | None = None,
    pil_image: Any = None,
) -> dict[str, Any]:
    be = backend or detect_backend()
    if be == "pil":
        out_w, out_h = _crop_with_pil(
            pil_image if pil_image is not None else src,
            dst,
            px_box,
            remove_red=remove_red,
            print_clean=print_clean,
        )
    else:
        out_w, out_h = _crop_with_sips(src, dst, px_box, remove_red=remove_red, print_clean=print_clean)
    return {
        "path": str(dst.resolve()),
        "width": out_w,
        "height": out_h,
        "backend": be,
    }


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
    default_print_clean: bool = False,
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
        print_clean = bool(entry.get("print_clean", default_print_clean))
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
            remove_red=remove_red,
            print_clean=print_clean,
            backend=be,
            pil_image=pil_img,
        )
        results.append({"name": name, "path": res["path"], "width": res["width"], "height": res["height"]})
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
    ap.add_argument("--remove-red", action="store_true", help="清除红笔批改像素（仅 Pillow，在 --print-clean 前执行）")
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
                default_print_clean=args.print_clean,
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
                    remove_red=args.remove_red,
                    print_clean=args.print_clean,
                    backend=backend,
                )
                results.append({"name": name, "path": res["path"], "width": res["width"], "height": res["height"]})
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
            remove_red=args.remove_red,
            print_clean=args.print_clean,
            backend=backend,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, RuntimeError, FileNotFoundError) as e:
        sys.exit(f"错误：{e}")


if __name__ == "__main__":
    raise SystemExit(main())
