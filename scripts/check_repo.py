#!/usr/bin/env python3
"""仓库统一自检脚本：校验版本一致性、Pi 清单、Skill 体积预算、跨端可移植性及各插件测试。"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
MAX_MD_BYTES = 32000
MAX_SKILL_FILES = 50
MAX_DESCRIPTION_CHARS = 1024
PERCH_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
PLUGIN_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")
SURFACE_VALUES = {"supported", "limited", "unsupported"}
PORTABILITY_RE = re.compile(r"(/Users/|/home/|source\s+~/\.zprofile)")
PORTABLE_TEXT_EXTS = {".md", ".py", ".json", ".yml", ".yaml", ".sh"}


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _parse_frontmatter(skill_md: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Extract top-level scalar fields and nested metadata keys from SKILL.md YAML frontmatter."""
    lines = skill_md.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, {}
    data: dict[str, str] = {}
    meta: dict[str, str] = {}
    current_key: str | None = None
    current_meta_key: str | None = None
    in_metadata = False
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace() and ":" in line:
            key, val = line.split(":", 1)
            key = key.strip()
            val = val.strip()
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                val = val[1:-1]
            in_metadata = key == "metadata" and not val
            current_meta_key = None
            data[key] = val
            current_key = key
        elif in_metadata and line[0].isspace():
            stripped = line.strip()
            if ":" in stripped and (len(line) - len(line.lstrip()) <= 4):
                mkey, mval = stripped.split(":", 1)
                mkey = mkey.strip()
                mval = mval.strip().strip('"').strip("'")
                meta[mkey] = mval
                current_meta_key = mkey
            elif current_meta_key:
                meta[current_meta_key] = f"{meta[current_meta_key]} {stripped}".strip()
        elif current_key and line[0].isspace():
            data[current_key] = f"{data[current_key]} {line.strip()}".strip()
    return data, meta


def _cleanup_pycache(root: Path) -> None:
    """Remove any __pycache__ directories and .pyc files inside root (excluding .git)."""
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        if "__pycache__" in dirnames:
            shutil.rmtree(Path(dirpath) / "__pycache__", ignore_errors=True)
            dirnames.remove("__pycache__")
        for fname in filenames:
            if fname.endswith(".pyc"):
                (Path(dirpath) / fname).unlink(missing_ok=True)


def check_versions(repo_root: Path) -> tuple[bool, list[str]]:
    """Verify marketplace.json versions match every plugin's plugin.json."""
    marketplace_path = repo_root / ".claude-plugin" / "marketplace.json"
    if not marketplace_path.exists():
        return False, [f"缺少 {marketplace_path.relative_to(repo_root)}"]
    marketplace = _load_json(marketplace_path)
    plugins = marketplace.get("plugins", [])
    if not plugins:
        return False, ["marketplace.json 中未列出任何插件"]

    errors: list[str] = []
    details: list[str] = []
    for entry in plugins:
        name = entry.get("name", "<unknown>")
        m_ver = entry.get("version")
        source = entry.get("source", "")
        plugin_json = (repo_root / source / ".claude-plugin" / "plugin.json").resolve()
        if not plugin_json.exists():
            errors.append(f"{name}: 缺少 {plugin_json}")
            continue
        pdata = _load_json(plugin_json)
        p_ver = pdata.get("version")
        p_name = pdata.get("name")
        if p_name != name:
            errors.append(f"{name}: plugin.json name={p_name!r} 不匹配")
        elif not PLUGIN_NAME_RE.fullmatch(p_name) or len(p_name) > 64:
            errors.append(f"{name}: plugin.json name={p_name!r} 不符合命名规范")
        if pdata.get("$schema") != PERCH_SCHEMA:
            errors.append(f"{name}: plugin.json $schema={pdata.get('$schema')!r} != {PERCH_SCHEMA!r}")
        if not pdata.get("license") and not (repo_root / source / "LICENSE").exists():
            errors.append(f"{name}: plugin.json 缺少 license（且插件目录无 LICENSE）")
        if m_ver != p_ver or not m_ver:
            errors.append(f"{name}: marketplace={m_ver!r} != plugin.json={p_ver!r}")
        else:
            details.append(f"{name}=={m_ver}")
    return len(errors) == 0, errors if errors else [", ".join(details)]


def check_pi_skills(repo_root: Path) -> tuple[bool, list[str]]:
    """Verify package.json pi.skills lists all plugin skills/ directories and exists."""
    pkg_path = repo_root / "package.json"
    if not pkg_path.exists():
        return False, ["缺少 package.json"]
    pkg = _load_json(pkg_path)
    pi_skills = pkg.get("pi", {}).get("skills", [])
    norm_entries = {Path(p).as_posix().lstrip("./"): p for p in pi_skills}

    errors: list[str] = []
    for raw in pi_skills:
        target = (repo_root / raw).resolve()
        if not target.is_dir():
            errors.append(f"pi.skills 路径不存在: {raw}")

    marketplace = _load_json(repo_root / ".claude-plugin" / "marketplace.json")
    for entry in marketplace.get("plugins", []):
        source = Path(entry.get("source", "")).as_posix().lstrip("./")
        skills_dir = repo_root / source / "skills"
        if skills_dir.is_dir():
            expected = f"{source}/skills"
            if expected not in norm_entries:
                errors.append(f"package.json pi.skills 缺少 ./{expected}")

    return len(errors) == 0, errors if errors else [f"{len(pi_skills)} 条目有效"]


def check_skills_budgets(repo_root: Path) -> tuple[bool, list[str]]:
    """Verify SKILL.md frontmatter, <=32000B md budget, <=50 files, and portability."""
    marketplace = _load_json(repo_root / ".claude-plugin" / "marketplace.json")
    errors: list[str] = []
    checked = 0

    for entry in marketplace.get("plugins", []):
        plugin_dir = (repo_root / entry.get("source", "")).resolve()
        skills_root = plugin_dir / "skills"
        if not skills_root.is_dir():
            continue
        for skill_dir in sorted(p for p in skills_root.iterdir() if p.is_dir()):
            checked += 1
            rel_skill = skill_dir.relative_to(repo_root)
            skill_md = skill_dir / "SKILL.md"
            if not skill_md.exists():
                errors.append(f"{rel_skill}: 缺少 SKILL.md")
                continue
            fm, meta = _parse_frontmatter(skill_md)
            if fm.get("name") != skill_dir.name:
                errors.append(
                    f"{rel_skill}/SKILL.md: frontmatter name={fm.get('name')!r} != {skill_dir.name!r}"
                )
            desc = fm.get("description", "")
            if not desc:
                errors.append(f"{rel_skill}/SKILL.md: 缺少 description")
            elif len(desc) > MAX_DESCRIPTION_CHARS:
                errors.append(
                    f"{rel_skill}/SKILL.md: description 长度 {len(desc)} > {MAX_DESCRIPTION_CHARS}"
                )
            for skey in ("surface-gui", "surface-cli"):
                sval = meta.get(skey, "")
                if sval not in SURFACE_VALUES:
                    errors.append(
                        f"{rel_skill}/SKILL.md: metadata.{skey}={sval!r} 不在 {sorted(SURFACE_VALUES)}"
                    )
            if not meta.get("trigger-hints", "").strip():
                errors.append(f"{rel_skill}/SKILL.md: metadata.trigger-hints 缺失或为空")

            files = [
                p
                for p in skill_dir.rglob("*")
                if p.is_file()
                and "__pycache__" not in p.parts
                and p.suffix != ".pyc"
                and p.name != ".DS_Store"
            ]
            perch_resources = [
                p
                for p in files
                if p.name != "SKILL.md" and len(p.relative_to(skill_dir).parts) <= 3
            ]
            if len(perch_resources) > MAX_SKILL_FILES:
                errors.append(
                    f"{rel_skill}: 深度<=3资源文件数 {len(perch_resources)} > {MAX_SKILL_FILES}"
                )

            for md_file in sorted(skill_dir.rglob("*.md")):
                size = md_file.stat().st_size
                if size > MAX_MD_BYTES:
                    errors.append(
                        f"{md_file.relative_to(repo_root)}: {size}B > {MAX_MD_BYTES}B"
                    )

            for code_file in sorted(files):
                if code_file.suffix not in {".md", ".py"}:
                    continue
                content = code_file.read_text(encoding="utf-8", errors="ignore")
                for lineno, line in enumerate(content.splitlines(), 1):
                    if PORTABILITY_RE.search(line):
                        errors.append(
                            f"{code_file.relative_to(repo_root)}:{lineno}: 含个人硬编码路径/zprofile"
                        )

    if checked == 0:
        errors.append("未发现任何 skill 目录")
    return len(errors) == 0, errors if errors else [f"{checked} 个 skill 全部达标"]


def _tracked_files(repo_root: Path) -> list[Path]:
    """List git-tracked files (excluding deleted working-tree entries), falling back to rglob."""
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=str(repo_root),
        capture_output=True,
    )
    if proc.returncode == 0 and proc.stdout:
        out: list[Path] = []
        for raw in proc.stdout.decode("utf-8", errors="ignore").split("\0"):
            if not raw:
                continue
            p = repo_root / raw
            if p.is_file():
                out.append(p)
        return out
    return [
        p
        for p in sorted(repo_root.rglob("*"))
        if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts
    ]


def _has_pep604_bitor(tree: ast.AST) -> list[int]:
    """Find line numbers using PEP 604 `X | Y` inside type annotations."""
    lines: list[int] = []
    for node in ast.walk(tree):
        annos: list[ast.expr] = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
            annos.extend(a.annotation for a in args if a.annotation is not None)
            if node.args.vararg and node.args.vararg.annotation is not None:
                annos.append(node.args.vararg.annotation)
            if node.args.kwarg and node.args.kwarg.annotation is not None:
                annos.append(node.args.kwarg.annotation)
            if node.returns is not None:
                annos.append(node.returns)
        elif isinstance(node, ast.AnnAssign) and node.annotation is not None:
            annos.append(node.annotation)
        for ann in annos:
            for sub in ast.walk(ann):
                if isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr):
                    lines.append(getattr(sub, "lineno", node.lineno))
    return sorted(set(lines))


def check_repo_portability_and_python(repo_root: Path) -> tuple[bool, list[str]]:
    """Scan all tracked text files for personal paths and validate Python 3.9 compatibility."""
    files = _tracked_files(repo_root)
    errors: list[str] = []
    py_count = 0
    text_count = 0
    self_rel = Path("scripts/check_repo.py")

    for path in files:
        rel = path.relative_to(repo_root)
        if path.suffix.lower() in PORTABLE_TEXT_EXTS and rel != self_rel:
            text_count += 1
            content = path.read_text(encoding="utf-8", errors="ignore")
            for lineno, line in enumerate(content.splitlines(), 1):
                if PORTABILITY_RE.search(line):
                    errors.append(f"{rel}:{lineno}: 含个人硬编码路径/zprofile")

        if path.suffix == ".py":
            py_count += 1
            src = path.read_text(encoding="utf-8")
            try:
                tree = ast.parse(src, filename=str(rel))
            except SyntaxError as exc:
                errors.append(f"{rel}:{exc.lineno}: 语法错误 ({exc.msg})")
                continue
            has_future = any(
                isinstance(n, ast.ImportFrom)
                and n.module == "__future__"
                and any(alias.name == "annotations" for alias in n.names)
                for n in tree.body
            )
            if not has_future:
                bad_lines = _has_pep604_bitor(tree)
                if bad_lines:
                    errors.append(
                        f"{rel}:{bad_lines[:5]}: 含 X | Y 注解但缺少 from __future__ import annotations"
                    )

    return len(errors) == 0, errors if errors else [f"{text_count} 个文本/{py_count} 个 Python 文件全通过"]


def _run_suite(name: str, cmd: list[str], cwd: Path, verbose: bool) -> tuple[bool, str]:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
    )
    output = (proc.stdout + "\n" + proc.stderr).strip()
    if proc.returncode != 0:
        tail = "\n".join(output.splitlines()[-25:])
        return False, f"exit={proc.returncode}\n{tail}"
    if verbose and output:
        return True, output
    last_line = output.splitlines()[-1] if output else "OK"
    return True, last_line


def run_all_checks(no_pdf: bool = False, verbose: bool = False) -> int:
    """Run all static checks and plugin test suites, cleaning __pycache__ afterwards."""
    results: list[tuple[str, bool, list[str]]] = []
    try:
        for label, fn in (
            ("版本一致性 (marketplace.json <-> plugin.json)", check_versions),
            ("Pi 清单完整性 (package.json pi.skills)", check_pi_skills),
            ("Skill 预算与跨端路径 (<=32KB / <=50 文件 / <=1024 desc)", check_skills_budgets),
            ("全仓可移植性与 Python 3.9 AST 校验", check_repo_portability_and_python),
        ):
            ok, msgs = fn(REPO_ROOT)
            results.append((label, ok, msgs))

        py = [sys.executable, "-B"]
        suites: list[tuple[str, list[str]]] = [
            (
                "notes-from-docs check_mermaid",
                py
                + [
                    "notes-from-docs/skills/notes-from-docs/scripts/check_mermaid.py",
                    "notes-from-docs/skills/notes-from-docs/",
                ],
            ),
            (
                "notes-from-docs unittest",
                py
                + ["-m", "unittest", "discover", "-s", "notes-from-docs/tests"]
                + (["-v"] if verbose else []),
            ),
            (
                "primary-exam-maker check_portability",
                py
                + [
                    "primary-exam-maker/skills/primary-exam-maker/scripts/check_portability.py",
                ],
            ),
            (
                "primary-exam-maker run_golden",
                py
                + ["primary-exam-maker/skills/primary-exam-maker/scripts/run_golden.py"]
                + (["--no-pdf"] if no_pdf else []),
            ),
        ]
        for label, cmd in suites:
            ok, msg = _run_suite(label, cmd, REPO_ROOT, verbose)
            results.append((label, ok, [msg]))
    finally:
        _cleanup_pycache(REPO_ROOT)

    failed = 0
    for label, ok, msgs in results:
        tag = "PASS" if ok else "FAIL"
        if not ok:
            failed += 1
        if len(msgs) == 1 and "\n" not in msgs[0]:
            print(f"[{tag}] {label}: {msgs[0]}")
        else:
            print(f"[{tag}] {label}")
            for line in msgs:
                for sub in line.splitlines():
                    print(f"       {sub}")

    print(f"\n总计: {len(results) - failed}/{len(results)} 项通过")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ai-marketplace 仓库统一自检脚本")
    parser.add_argument(
        "--no-pdf",
        action="store_true",
        help="传给 primary-exam-maker/run_golden.py，跳过 PDF 渲染检查",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="输出每个子测试的完整日志",
    )
    args = parser.parse_args(argv)
    return run_all_checks(no_pdf=args.no_pdf, verbose=args.verbose)


if __name__ == "__main__":
    raise SystemExit(main())
