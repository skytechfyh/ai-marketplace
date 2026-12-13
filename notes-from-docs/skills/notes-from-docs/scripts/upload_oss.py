#!/usr/bin/env python3
"""
Upload a directory of images to Aliyun OSS (or prepare a portable local assets
copy with `--local`) and output a URL / relative-path mapping JSON.

Usage:
    python3 upload_oss.py <images_dir> [--output <mapping.json>] [--local] [--assets-dir <dir>]

Outputs:
    <images_dir>/url_mapping.json  (or --output path)
    Format: {"image001.png": "https://..." | "assets/doc_md5.png", ...}

Requires (for OSS mode): oss2  (pip install oss2)
"""

from __future__ import annotations

import sys
import os
import json
import shutil
import hashlib
import argparse
from pathlib import Path

_DEFAULT_BUCKET_NAME = "sky-obsidian-images"
_DEFAULT_ENDPOINT = "https://oss-cn-shanghai.aliyuncs.com"
_DEFAULT_PATH_PREFIX = "images/"
_DEFAULT_CUSTOM_DOMAIN = "sky-obsidian-images.oss-cn-shanghai.aliyuncs.com"

_SUPPORTED_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"}


def _oss_config() -> dict:
    """Resolve OSS configuration from environment variables with defaults."""
    prefix = os.environ.get("OSS_PATH_PREFIX", _DEFAULT_PATH_PREFIX).lstrip("/")
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    bucket_name = os.environ.get("OSS_BUCKET_NAME", _DEFAULT_BUCKET_NAME).strip() or _DEFAULT_BUCKET_NAME
    endpoint = os.environ.get("OSS_ENDPOINT", _DEFAULT_ENDPOINT).strip() or _DEFAULT_ENDPOINT
    custom_domain = os.environ.get("OSS_CUSTOM_DOMAIN", "").strip()
    if not custom_domain:
        host = endpoint.replace("https://", "").replace("http://", "").rstrip("/")
        if bucket_name == _DEFAULT_BUCKET_NAME and host == "oss-cn-shanghai.aliyuncs.com":
            custom_domain = _DEFAULT_CUSTOM_DOMAIN
        else:
            custom_domain = f"{bucket_name}.{host}"
    return {
        "access_key_id": os.environ.get("OSS_ACCESS_KEY_ID", "").strip(),
        "access_key_secret": os.environ.get("OSS_ACCESS_KEY_SECRET", "").strip(),
        "bucket_name": bucket_name,
        "endpoint": endpoint,
        "path_prefix": prefix,
        "custom_domain": custom_domain,
    }


def get_bucket():
    """Lazily import oss2 and construct an OSS Bucket, failing fast on missing deps/creds."""
    try:
        import oss2
    except ImportError:
        sys.exit(
            "[ERROR] oss2 not installed (run: pip install oss2), "
            "or re-run with --local to use local asset links instead of OSS."
        )

    cfg = _oss_config()
    if not cfg["access_key_id"] or not cfg["access_key_secret"]:
        sys.exit(
            "[ERROR] OSS credentials missing: set OSS_ACCESS_KEY_ID and "
            "OSS_ACCESS_KEY_SECRET, or re-run with --local for offline assets."
        )

    auth = oss2.Auth(cfg["access_key_id"], cfg["access_key_secret"])
    return oss2.Bucket(auth, cfg["endpoint"], cfg["bucket_name"])


def content_key(local_path: str) -> str:
    """
    Deterministic content-md5 key for idempotent OSS uploads & local asset dedup.
    """
    h = hashlib.md5()
    with open(local_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def upload_image(bucket, local_path: str):
    """
    Upload single image keyed by content md5.
    Returns (url, status) where status is 'uploaded' | 'skipped' | None (failure).
    """
    if not os.path.exists(local_path):
        print(f"  [WARN] Not found: {local_path}", file=sys.stderr)
        return (None, None)

    cfg = _oss_config()
    ext = Path(local_path).suffix.lower()
    oss_key = f"{cfg['path_prefix']}doc_{content_key(local_path)}{ext}"
    url = f"https://{cfg['custom_domain']}/{oss_key}"
    try:
        # Skip re-upload if object already exists (idempotent across runs)
        if bucket.object_exists(oss_key):
            return (url, "skipped")
        bucket.put_object_from_file(oss_key, local_path)
        return (url, "uploaded")
    except Exception as e:
        print(f"  [ERROR] Upload failed for {local_path}: {e}", file=sys.stderr)
        return (None, None)


def copy_local_image(local_path: str, assets_dir: Path, base_dir: Path | None = None) -> tuple[str | None, str | None]:
    """
    Copy single image into assets_dir keyed by content md5 (unless already inside
    assets_dir, in which case keep it in place). Returns (rel_link, status).
    """
    src = Path(local_path)
    if not src.exists():
        print(f"  [WARN] Not found: {local_path}", file=sys.stderr)
        return (None, None)

    assets_dir.mkdir(parents=True, exist_ok=True)
    if src.resolve().parent == assets_dir.resolve():
        dest = src
        status = "skipped"
    else:
        ext = src.suffix.lower()
        dest = assets_dir / f"doc_{content_key(str(src))}{ext}"
        if dest.exists():
            status = "skipped"
        else:
            shutil.copy2(src, dest)
            status = "copied"

    rel_base = base_dir if base_dir is not None else assets_dir.parent
    try:
        rel_path = os.path.relpath(dest.resolve(), rel_base.resolve()).replace(os.sep, "/")
    except ValueError:
        rel_path = dest.name
    return (rel_path, status)


def upload_directory(
    images_dir: str,
    output_path: str | None = None,
    *,
    local: bool = False,
    assets_dir: str | None = None,
) -> dict:
    """
    Upload all images in images_dir to OSS (or prepare local copies with local=True).
    Returns mapping: {filename: url_or_relative_path}
    """
    images_dir_path = Path(images_dir)
    if not images_dir_path.is_dir():
        sys.exit(f"[ERROR] Not a directory: {images_dir_path}")

    # Collect image files
    image_files = sorted(
        f for f in images_dir_path.iterdir()
        if f.is_file() and f.suffix.lower() in _SUPPORTED_EXTS
    )

    if not image_files:
        print(f"[WARN] No images found in {images_dir_path}")
        return {}

    mapping = {}
    if output_path is None:
        output_file = images_dir_path / "url_mapping.json"
    else:
        output_file = Path(output_path)

    if local:
        target_assets = Path(assets_dir).expanduser().resolve() if assets_dir else images_dir_path.resolve()
        rel_base = output_file.resolve().parent
        copied = skipped = failed = 0
        print(f"Preparing {len(image_files)} local images from {images_dir_path} → {target_assets} ...")
        for img_file in image_files:
            print(f"  → {img_file.name}", end=" ", flush=True)
            rel_link, status = copy_local_image(str(img_file), target_assets, base_dir=rel_base)
            if rel_link:
                mapping[img_file.name] = rel_link
                if status == "skipped":
                    skipped += 1
                    print(f"• {rel_link}")
                else:
                    copied += 1
                    print(f"✓ {rel_link}")
            else:
                failed += 1
                print("✗ FAILED")
        print(f"\nDone (local): {copied} copied, {skipped} already existed, {failed} failed")
    else:
        bucket = get_bucket()
        uploaded = skipped = failed = 0
        print(f"Processing {len(image_files)} images from {images_dir_path} ...")
        for img_file in image_files:
            print(f"  → {img_file.name}", end=" ", flush=True)
            url, status = upload_image(bucket, str(img_file))
            if url:
                mapping[img_file.name] = url
                if status == "skipped":
                    skipped += 1
                    print("• already on OSS")
                else:
                    uploaded += 1
                    print(f"✓ {url}")
            else:
                failed += 1
                print("✗ FAILED")
        print(f"\nDone: {uploaded} uploaded, {skipped} already existed, {failed} failed")

    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Mapping saved: {output_file}")

    return mapping


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Upload images to Aliyun OSS (or prepare local assets)")
    parser.add_argument("images_dir", help="Directory containing images to upload")
    parser.add_argument("--output", default=None, help="Output path for url_mapping.json")
    parser.add_argument("--local", action="store_true", help="Copy images locally and emit relative paths (no OSS)")
    parser.add_argument("--assets-dir", default=None, help="Local assets directory when --local is set")
    args = parser.parse_args()

    upload_directory(args.images_dir, args.output, local=args.local, assets_dir=args.assets_dir)
