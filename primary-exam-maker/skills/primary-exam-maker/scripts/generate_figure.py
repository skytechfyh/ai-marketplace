#!/usr/bin/env python3
"""AI 配图提示词生成、跨端可选 API 生图与单元素精准拼排工具。

定位：配合 L1 矢量 SVG（directives.py）与 L3 原图裁剪（crop_image.py），
专门解决小学试卷/错题重做单中具象插画模糊、被涂改或 AI 生图易数错个数的问题。

子命令：
  1. prompt   生成标准「小学试卷黑白线稿」提示词（供宿主原生生图工具或外部 API 复用）
  2. generate 调用可选环境变量 API（Gemini / OpenAI）生图（支持 --dry-run 校验）
  3. compose  将单元素线稿图片按精确数量/顺序拼排为整图（彻底杜绝 AI 数错个数）

用法示例：
  python3 generate_figure.py prompt --desc "一只正面朝前蹲坐的小青蛙" --preset icon --json
  python3 generate_figure.py generate --desc "公交车、动车、飞机三选一" --preset lineart --dry-run -o che.png
  python3 generate_figure.py compose --item frog=frog.png --seq "frog*6" --trim --clean-bg -o frogs6.png
"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

PRESETS: dict[str, dict[str, Any]] = {
    "lineart": {
        "label": "通用黑白线稿",
        "prefix": (
            "为小学二、三年级打印试卷绘制清晰的黑白简洁线稿插图。"
            "纯白背景（#FFFFFF），黑色均匀轮廓线，无灰影、无渐变照片质感、"
            "适合 A4 黑白激光打印；风格友好明朗，线条闭合干净。"
        ),
        "negative": [
            "不要灰底、纸张纹理、折痕或拍照阴影",
            "不要手写笔记、铅笔涂改、红笔批改、圈画或水印",
            "不要彩色填充（若需区分明暗仅用纯白/浅灰网点）",
            "不要生成无关文字、题号、拼音或错别字",
        ],
        "checklist": [
            "纯白背景、线条清晰锐利，缩小/打印不糊",
            "无任何手写涂改、红笔痕迹或多余文字",
            "物体形态正确、方向端正（未倒置或侧翻）",
        ],
    },
    "icon": {
        "label": "单元素图标（供 compose 拼排）",
        "prefix": (
            "为小学数学试卷绘制**恰好 1 个**独立简洁的黑白线稿图标。"
            "物体居中、四周留有适度纯白边距（#FFFFFF），黑色清晰轮廓线，"
            "无阴影、无复杂背景、适合后续脚本按精确数量拼排。"
        ),
        "negative": [
            "严禁出现 2 个及以上同类物体或成群背景元素",
            "严禁出现任何文字、数字、序号、箭头或外边框",
            "不要灰底、阴影、照片质感、手写或水印",
        ],
        "checklist": [
            "画面中**恰好只有 1 个**主体物体",
            "主体完整未切边，居中且背景纯白",
            "无文字、数字、外框或额外装饰",
        ],
    },
    "redraw": {
        "label": "参考原图清洁重绘",
        "prefix": (
            "参考提供的试卷原图，忠实重绘为清晰、整洁的小学试卷黑白线稿插图。"
            "彻底去除原图的模糊、倾斜、折痕、灰暗纸底、铅笔涂改与红笔批改痕迹；"
            "保持原图物体种类、关键特征与相对布局一致，纯白背景（#FFFFFF）。"
        ),
        "negative": [
            "严禁保留原图中的手写答案、铅笔线、红叉红圈或阴影污渍",
            "严禁擅自增减物体数量或改动关键结构",
            "不要照片质感、噪点或多余文字水印",
        ],
        "checklist": [
            "物体种类、特征与数量同原图完全一致",
            "所有涂改、红笔、纸皱、黑边均已彻底清除",
            "线条清晰、纯白背景、方向正确",
        ],
    },
    "preserve-ratio": {
        "label": "保结构比例参考重绘（估算题专用）",
        "prefix": (
            "严格参考原图的矩形外框长宽比、内部构图、空白缺口位置与面积占比，"
            "将其重绘为干净清晰的小学数学试卷黑白印刷图（#FFFFFF 纯白背景）。"
            "仅做清晰化、扶正与去污去涂改，**严禁改变图形比例、缺口大小或颗粒密度**。"
        ),
        "negative": [
            "严禁缩放、移动或改变空白缺口区域占比（会影响估算答案）",
            "严禁裁掉原图边框或擅自改变元素密集度",
            "不要黑边、拍照阴影、铅笔涂改或红笔痕迹",
        ],
        "checklist": [
            "外框比例与原图一致",
            "空白缺口位置与占比同原图一致，估算答案未变化",
            "颗粒/网格清晰干净，无四周黑边与涂改",
        ],
    },
    "scene": {
        "label": "生活情境图 / 看图写话",
        "prefix": (
            "绘制小学二、三年级课本风格的黑白简洁线稿生活情境插图。"
            "纯白背景（#FFFFFF），人物表情自然友好，动作与情节清晰易懂，"
            "线条疏密适中，无杂乱背景，适合黑白打印供孩子观察写话或解题。"
        ),
        "negative": [
            "不要暗沉背景、复杂写实光影或照片质感",
            "不要生成错别字、对话框乱码、题号或水印",
            "不要出现超出题意的多余人物或物品",
        ],
        "checklist": [
            "人物数量、动作和道具与题干描述严格对应",
            "画面无乱码文字或多余装饰",
            "纯白背景、黑白打印层次分明",
        ],
    },
}

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash-image"
DEFAULT_OPENAI_MODEL = "gpt-image-1"


def build_prompt_payload(desc: str, preset: str = "lineart", ref: str | None = None) -> dict[str, Any]:
    if preset not in PRESETS:
        raise ValueError(f"未知 preset={preset!r}，可选：{sorted(PRESETS)}")
    clean_desc = desc.strip()
    if not clean_desc:
        raise ValueError("desc 不能为空")
    cfg = PRESETS[preset]
    neg_text = "；".join(cfg["negative"]) + "。"
    full_prompt = f"{cfg['prefix']}\n\n画面要求：{clean_desc}\n\n禁止事项：{neg_text}"
    return {
        "preset": preset,
        "preset_label": cfg["label"],
        "prompt": full_prompt,
        "negative_constraints": list(cfg["negative"]),
        "verify_checklist": list(cfg["checklist"]),
        "ref_image": ref,
    }


def _resolve_provider(requested: str) -> tuple[str, str, str]:
    """返回 (provider, api_key, model)。未配置时抛出 RuntimeError。"""
    gemini_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""
    openai_key = os.environ.get("OPENAI_API_KEY") or ""
    gemini_model = os.environ.get("GEMINI_IMAGE_MODEL", DEFAULT_GEMINI_MODEL)
    openai_model = os.environ.get("OPENAI_IMAGE_MODEL", DEFAULT_OPENAI_MODEL)

    if requested == "gemini":
        if not gemini_key:
            raise RuntimeError("未设置 GEMINI_API_KEY 或 GOOGLE_API_KEY")
        return "gemini", gemini_key, gemini_model
    if requested == "openai":
        if not openai_key:
            raise RuntimeError("未设置 OPENAI_API_KEY")
        return "openai", openai_key, openai_model
    if requested == "auto":
        if gemini_key:
            return "gemini", gemini_key, gemini_model
        if openai_key:
            return "openai", openai_key, openai_model
        raise RuntimeError(
            "未检测到 GEMINI_API_KEY / GOOGLE_API_KEY / OPENAI_API_KEY。"
            "推荐优先使用宿主原生生图工具（配合 `generate_figure.py prompt` 生成规范提示词），"
            "或在环境中配置上述任一 API Key 后重试。"
        )
    raise ValueError(f"未知 provider={requested!r}，可选：auto/gemini/openai")


def _encode_multipart(fields: dict[str, str], files: list[tuple[str, Path]]) -> tuple[bytes, str]:
    boundary = f"----pem-fig-{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode("utf-8"))
        chunks.append(f"{v}\r\n".encode("utf-8"))
    for field_name, fpath in files:
        mime = mimetypes.guess_type(fpath.name)[0] or "image/png"
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{fpath.name}"\r\n'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {mime}\r\n\r\n".encode("utf-8"))
        chunks.append(fpath.read_bytes())
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _aspect_to_openai_size(aspect: str | None) -> str:
    if not aspect:
        return "1024x1024"
    a = aspect.strip()
    mapping = {
        "1:1": "1024x1024",
        "4:3": "1536x1024",
        "3:2": "1536x1024",
        "16:9": "1536x1024",
        "3:4": "1024x1536",
        "2:3": "1024x1536",
        "9:16": "1024x1536",
    }
    return mapping.get(a, "1024x1024")


def _call_gemini(api_key: str, model: str, prompt: str, ref_path: Path | None, aspect: str | None) -> bytes:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    parts: list[dict[str, Any]] = []
    if ref_path is not None:
        mime = mimetypes.guess_type(ref_path.name)[0] or "image/png"
        b64 = base64.b64encode(ref_path.read_bytes()).decode("ascii")
        parts.append({"inline_data": {"mime_type": mime, "data": b64}})
    parts.append({"text": prompt})
    gen_cfg: dict[str, Any] = {"responseModalities": ["IMAGE", "TEXT"]}
    if aspect:
        gen_cfg["imageConfig"] = {"aspectRatio": aspect}
    body = json.dumps({"contents": [{"parts": parts}], "generationConfig": gen_cfg}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="ignore")[:500]
        raise RuntimeError(f"Gemini API 请求失败 (HTTP {e.code})：{detail}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Gemini API 网络错误：{e.reason}") from None

    for cand in data.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                return base64.b64decode(inline["data"])
    raise RuntimeError(f"Gemini 响应中未找到图片数据：{json.dumps(data, ensure_ascii=False)[:400]}")


def _call_openai(api_key: str, model: str, prompt: str, ref_path: Path | None, aspect: str | None) -> bytes:
    base_url = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    size = _aspect_to_openai_size(aspect)
    if ref_path is not None:
        url = f"{base_url}/images/edits"
        body, ctype = _encode_multipart(
            {"model": model, "prompt": prompt, "size": size},
            [("image", ref_path)],
        )
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": ctype}
    else:
        url = f"{base_url}/images/generations"
        payload: dict[str, Any] = {"model": model, "prompt": prompt, "size": size}
        if not model.startswith("gpt-image-"):
            payload["response_format"] = "b64_json"
        body = json.dumps(payload).encode("utf-8")
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="ignore")[:500]
        raise RuntimeError(f"OpenAI API 请求失败 (HTTP {e.code})：{detail}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"OpenAI API 网络错误：{e.reason}") from None

    items = data.get("data") or []
    if items and isinstance(items[0], dict):
        if items[0].get("b64_json"):
            return base64.b64decode(items[0]["b64_json"])
        if items[0].get("url"):
            with urllib.request.urlopen(items[0]["url"], timeout=60) as img_resp:
                return img_resp.read()
    raise RuntimeError(f"OpenAI 响应中未找到图片数据：{json.dumps(data, ensure_ascii=False)[:400]}")


def _post_clean_pil_image(img, *, trim: bool = True, clean_bg: bool = True, margin: int = 12):
    """对单元素/生成图做轻量洁白背景处理与多余白边裁剪。"""
    from PIL import Image, ImageOps

    rgb = img.convert("RGB")
    if clean_bg:
        gray = rgb.convert("L")
        gray = ImageOps.autocontrast(gray, cutoff=1)
        lut = [255 if v >= 235 else min(255, int(v * 255 / 235)) for v in range(256)]
        rgb = gray.point(lut).convert("RGB")
    if trim:
        gray = rgb.convert("L")
        mask = gray.point(lambda v: 0 if v >= 245 else 255)
        bbox = mask.getbbox()
        if bbox is not None:
            l, t, r, b = bbox
            w, h = rgb.size
            l = max(0, l - margin)
            t = max(0, t - margin)
            r = min(w, r + margin)
            b = min(h, b + margin)
            if r > l and b > t:
                rgb = rgb.crop((l, t, r, b))
    # 确保返回纯白底 RGB
    if rgb.mode != "RGB":
        out = Image.new("RGB", rgb.size, (255, 255, 255))
        out.paste(rgb)
        return out
    return rgb


def expand_sequence(seq_str: str, valid_items: set[str] | None = None, *, max_count: int = 30) -> list[str]:
    """解析 'frog*6' 或 'd*2,l*3,d*2,l*3' 序列并校验上限与别名。"""
    out: list[str] = []
    for raw in [t.strip() for t in seq_str.split(",") if t.strip()]:
        if "*" in raw:
            name, _, raw_n = raw.partition("*")
            name = name.strip()
            if not name:
                raise ValueError(f"序列项缺少元素名：{raw!r}")
            try:
                cnt = int(raw_n.strip())
            except ValueError:
                raise ValueError(f"序列重复次数不是整数：{raw!r}") from None
            if cnt < 1 or cnt > max_count:
                raise ValueError(f"序列重复次数须为 1..{max_count}：{raw!r}")
            out.extend([name] * cnt)
        else:
            out.append(raw)
    if not out:
        raise ValueError("seq 不能为空")
    if len(out) > max_count:
        raise ValueError(f"seq 展开后数量 {len(out)} 超过上限 {max_count}")
    if valid_items is not None:
        unknown = [n for n in out if n not in valid_items]
        if unknown:
            raise ValueError(f"seq 引用了未定义的 --item 别名：{sorted(set(unknown))}（已定义：{sorted(valid_items)}）")
    return out


def _load_cjk_font(size: int):
    from PIL import ImageFont

    candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/Library/Fonts/Songti.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _load_rgb_on_white(path: Path):
    from PIL import Image, ImageOps

    im = ImageOps.exif_transpose(Image.open(path))
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        return bg
    return im.convert("RGB")


def compose_images(
    items: dict[str, Path],
    sequence: list[str],
    out_path: Path,
    *,
    cell_height: int = 180,
    gap: int = 24,
    pad: int = 20,
    cols: int | None = None,
    labels: list[str] | None = None,
    frame: bool = False,
    ellipsis: bool = False,
    trim: bool = False,
    clean_bg: bool = False,
) -> dict[str, Any]:
    """将单元素图片按精确数量与顺序拼排到纯白画布，输出 PNG。"""
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise RuntimeError("compose 拼排功能需要安装 Pillow（pip install pillow）") from exc

    if cell_height < 20 or cell_height > 1200:
        raise ValueError(f"cell_height 须在 20..1200 之间，实际：{cell_height}")
    if gap < 0 or pad < 0:
        raise ValueError("gap 和 pad 不能为负数")
    if labels is not None and len(labels) != len(sequence):
        raise ValueError(f"labels 数量 {len(labels)} 与展开后 seq 数量 {len(sequence)} 不一致")

    # 预处理并缓存每个唯一元素
    resample = getattr(Image, "Resampling", Image).LANCZOS
    prepared: dict[str, Any] = {}
    for name in set(sequence):
        src = items[name]
        if not src.is_file():
            raise FileNotFoundError(f"元素图片不存在：{name}={src}")
        im = _load_rgb_on_white(src)
        if clean_bg:
            im = im.point(lambda v: 255 if v >= 240 else v)
        if trim:
            gray = im.convert("L")
            mask = gray.point(lambda v: 0 if v >= 245 else 255)
            bbox = mask.getbbox()
            if bbox is not None:
                l, t, r, b = bbox
                if r > l and b > t:
                    im = im.crop((l, t, r, b))
        w, h = im.size
        target_h = cell_height
        target_w = max(1, int(round(w * target_h / max(1, h))))
        im_scaled = im.resize((target_w, target_h), resample)
        prepared[name] = im_scaled

    frame_pad = 10 if frame else 0
    cell_ws = [prepared[n].size[0] + frame_pad * 2 for n in sequence]
    cell_hs = [cell_height + frame_pad * 2 for _ in sequence]

    label_font_size = max(18, min(36, cell_height // 6))
    font = _load_cjk_font(label_font_size) if labels is not None else None
    label_area_h = (label_font_size + 14) if labels is not None else 0

    n_total = len(sequence)
    n_cols = cols if (cols is not None and cols >= 1) else n_total
    n_rows = (n_total + n_cols - 1) // n_cols
    col_widths = [0] * n_cols
    for idx, cw in enumerate(cell_ws):
        c = idx % n_cols
        col_widths[c] = max(col_widths[c], cw)

    ellipsis_w = int(max(44, cell_height * 0.34)) if ellipsis else 0
    grid_w = sum(col_widths) + (n_cols - 1) * gap
    row_h = cell_hs[0] + label_area_h
    grid_h = n_rows * row_h + (n_rows - 1) * gap

    canvas_w = pad * 2 + grid_w + (gap + ellipsis_w if ellipsis and n_rows == 1 else (ellipsis_w + gap if ellipsis else 0))
    canvas_h = pad * 2 + grid_h
    canvas = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    last_right_x = pad
    last_cy = pad + cell_hs[0] // 2
    for idx, name in enumerate(sequence):
        r = idx // n_cols
        c = idx % n_cols
        x_cell = pad + sum(col_widths[:c]) + c * gap
        y_cell = pad + r * (row_h + gap)
        cw = col_widths[c]
        ch = cell_hs[idx]
        im = prepared[name]
        px = x_cell + (cw - im.size[0]) // 2
        py = y_cell + frame_pad
        canvas.paste(im, (px, py))
        if frame:
            draw.rectangle(
                [x_cell, y_cell, x_cell + cw - 1, y_cell + ch - 1],
                outline=(0, 0, 0),
                width=2,
            )
        if labels is not None and font is not None:
            text = labels[idx]
            try:
                tb = draw.textbbox((0, 0), text, font=font)
                tw = tb[2] - tb[0]
                th = tb[3] - tb[1]
                ty = y_cell + ch + (label_area_h - th) // 2 - tb[1]
                tx = x_cell + (cw - tw) // 2 - tb[0]
            except AttributeError:
                tw, th = draw.textsize(text, font=font)
                tx = x_cell + (cw - tw) // 2
                ty = y_cell + ch + (label_area_h - th) // 2
            draw.text((tx, ty), text, fill=(0, 0, 0), font=font)
        last_right_x = x_cell + cw
        last_cy = y_cell + ch // 2

    if ellipsis:
        dot_r = max(4, cell_height // 32)
        dot_gap = dot_r * 3
        start_x = last_right_x + gap + dot_r
        for k in range(3):
            dx = start_x + k * dot_gap
            draw.ellipse([dx - dot_r, last_cy - dot_r, dx + dot_r, last_cy + dot_r], fill=(0, 0, 0))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, format="PNG")
    return {
        "path": str(out_path.resolve()),
        "width": canvas_w,
        "height": canvas_h,
        "count": len(sequence),
        "sequence": sequence,
    }


def _cmd_prompt(args: argparse.Namespace) -> int:
    ref_str = str(args.ref.resolve()) if args.ref else None
    payload = build_prompt_payload(args.desc, preset=args.preset, ref=ref_str)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[{payload['preset']} · {payload['preset_label']}]")
        if ref_str:
            print(f"参考图：{ref_str}")
        print()
        print(payload["prompt"])
        print()
        print("回检清单：")
        for item in payload["verify_checklist"]:
            print(f"  - {item}")
    return 0


def _cmd_generate(args: argparse.Namespace) -> int:
    ref_path = args.ref.resolve() if args.ref else None
    if ref_path is not None and not ref_path.is_file():
        sys.exit(f"错误：参考图不存在：{ref_path}")

    payload = build_prompt_payload(args.desc, preset=args.preset, ref=str(ref_path) if ref_path else None)
    if args.dry_run:
        prov_hint = args.provider
        if prov_hint == "auto":
            if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
                prov_hint = "gemini"
            elif os.environ.get("OPENAI_API_KEY"):
                prov_hint = "openai"
            else:
                prov_hint = "none (需配置 GEMINI_API_KEY/OPENAI_API_KEY 或改用宿主原生生图)"
        model_hint = args.model or (
            os.environ.get("GEMINI_IMAGE_MODEL", DEFAULT_GEMINI_MODEL)
            if prov_hint == "gemini"
            else os.environ.get("OPENAI_IMAGE_MODEL", DEFAULT_OPENAI_MODEL)
            if prov_hint == "openai"
            else ""
        )
        summary = {
            "dry_run": True,
            "provider": prov_hint,
            "model": model_hint,
            "preset": args.preset,
            "aspect": args.aspect,
            "output": str(args.output),
            "ref_image": str(ref_path) if ref_path else None,
            "post_clean": bool(args.post_clean),
            "prompt": payload["prompt"],
            "verify_checklist": payload["verify_checklist"],
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    try:
        provider, api_key, default_model = _resolve_provider(args.provider)
    except RuntimeError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2

    model = args.model or default_model
    if provider == "gemini":
        img_bytes = _call_gemini(api_key, model, payload["prompt"], ref_path, args.aspect)
    else:
        img_bytes = _call_openai(api_key, model, payload["prompt"], ref_path, args.aspect)

    out_path = args.output
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(img_bytes)

    post_cleaned = False
    if args.post_clean:
        try:
            from PIL import Image  # noqa: F401
        except ImportError:
            print("WARN: 未安装 Pillow，跳过 --post-clean 后处理", file=sys.stderr)
        else:
            cleaned = _post_clean_pil_image(_load_rgb_on_white(out_path))
            cleaned.save(out_path, format="PNG")
            post_cleaned = True

    print(json.dumps({
        "path": str(out_path.resolve()),
        "provider": provider,
        "model": model,
        "preset": args.preset,
        "post_cleaned": post_cleaned,
    }, ensure_ascii=False, indent=2))
    return 0


def _parse_item_arg(spec: str) -> tuple[str, Path]:
    if "=" not in spec:
        raise ValueError(f"--item 格式应为 name=path，实际：{spec!r}")
    name, _, raw_path = spec.partition("=")
    name = name.strip()
    raw_path = raw_path.strip()
    if not name or not raw_path:
        raise ValueError(f"--item 别名或路径为空：{spec!r}")
    if not re.fullmatch(r"[0-9A-Za-z_\-\u4e00-\u9fff]+", name):
        raise ValueError(f"--item 别名含非法字符：{name!r}")
    return name, Path(raw_path).resolve()


def _cmd_compose(args: argparse.Namespace) -> int:
    items: dict[str, Path] = {}
    for spec in args.item:
        name, path = _parse_item_arg(spec)
        items[name] = path
    seq = expand_sequence(args.seq, set(items.keys()))
    labels = None
    if args.labels is not None:
        labels = [lb.strip() for lb in args.labels.split(",")]
    res = compose_images(
        items,
        seq,
        args.output,
        cell_height=args.cell_height,
        gap=args.gap,
        pad=args.pad,
        cols=args.cols,
        labels=labels,
        frame=args.frame,
        ellipsis=args.ellipsis,
        trim=args.trim,
        clean_bg=args.clean_bg,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_prompt = sub.add_parser("prompt", help="生成标准小学试卷黑白线稿提示词")
    p_prompt.add_argument("--desc", required=True, help="画面内容描述")
    p_prompt.add_argument("--preset", choices=sorted(PRESETS), default="lineart", help="预设风格")
    p_prompt.add_argument("--ref", type=Path, default=None, help="可选参考原图路径")
    p_prompt.add_argument("--json", action="store_true", help="输出结构化 JSON")
    p_prompt.set_defaults(func=_cmd_prompt)

    p_gen = sub.add_parser("generate", help="通过可选 API（Gemini/OpenAI）生图")
    p_gen.add_argument("--desc", required=True, help="画面内容描述")
    p_gen.add_argument("--preset", choices=sorted(PRESETS), default="lineart", help="预设风格")
    p_gen.add_argument("--ref", type=Path, default=None, help="可选参考原图路径（图生图/清洁重绘）")
    p_gen.add_argument("--provider", choices=["auto", "gemini", "openai"], default="auto", help="生图服务商")
    p_gen.add_argument("--model", default=None, help="覆盖默认模型名")
    p_gen.add_argument("--aspect", default=None, help="宽高比（如 1:1, 4:3, 16:9）")
    p_gen.add_argument("--post-clean", action="store_true", help="生图后自动拉白背景并裁多余白边（需 Pillow）")
    p_gen.add_argument("--dry-run", action="store_true", help="仅校验参数并输出请求摘要 JSON，不联网")
    p_gen.add_argument("-o", "--output", type=Path, required=True, help="输出 PNG 路径")
    p_gen.set_defaults(func=_cmd_generate)

    p_comp = sub.add_parser("compose", help="按精确数量与顺序拼排单元素图片（防 AI 数错）")
    p_comp.add_argument("--item", action="append", required=True, help="元素映射 name=path（可重复）")
    p_comp.add_argument("--seq", required=True, help="拼排序列，支持 name*N（如 frog*6 或 d*2,l*3）")
    p_comp.add_argument("--cell-height", type=int, default=180, help="每个元素目标高度 px（默认 180）")
    p_comp.add_argument("--gap", type=int, default=24, help="元素间距 px（默认 24）")
    p_comp.add_argument("--pad", type=int, default=20, help="画布四周留白 px（默认 20）")
    p_comp.add_argument("--cols", type=int, default=None, help="可选：每行最多元素数（默认单行）")
    p_comp.add_argument("--labels", default=None, help="可选：逗号分隔标签（如 ①,②,③），置于各元素下方")
    p_comp.add_argument("--frame", action="store_true", help="为每个元素绘制简洁黑框")
    p_comp.add_argument("--ellipsis", action="store_true", help="在末尾绘制黑色省略号 …")
    p_comp.add_argument("--trim", action="store_true", help="拼排前裁掉各单元素多余白边")
    p_comp.add_argument("--clean-bg", action="store_true", help="拼排前将单元素近白背景（>=240）拉纯白")
    p_comp.add_argument("-o", "--output", type=Path, required=True, help="输出 PNG 路径")
    p_comp.set_defaults(func=_cmd_compose)

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        return int(args.func(args))
    except (ValueError, RuntimeError, FileNotFoundError) as e:
        sys.exit(f"错误：{e}")


if __name__ == "__main__":
    raise SystemExit(main())
