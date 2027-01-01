#!/usr/bin/env python3
"""Unit and smoke tests for notes-from-docs scripts and markdown docs."""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "skills" / "notes-from-docs"
SCRIPTS_DIR = SKILL_DIR / "scripts"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import check_mermaid  # noqa: E402

# Valid 1x1 transparent PNG
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def _run_script(script_name: str, args: list[str], env: dict[str, str] | None = None):
    merged_env = os.environ.copy()
    merged_env["PYTHONDONTWRITEBYTECODE"] = "1"
    if env is not None:
        merged_env = env.copy()
        merged_env["PYTHONDONTWRITEBYTECODE"] = "1"
    cmd = [sys.executable, "-B", str(SCRIPTS_DIR / script_name), *args]
    return subprocess.run(cmd, capture_output=True, text=True, env=merged_env, timeout=30)


class TestCheckMermaid(unittest.TestCase):
    def _check_text(self, content: str) -> list[tuple]:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sample.md"
            p.write_text(content, encoding="utf-8")
            return check_mermaid.check_file(str(p))

    def test_e1_unquoted_edge_label_fails_quoted_passes(self):
        bad = "```mermaid\nflowchart TD\nA -->|line1<br/>line2| B\n```\n"
        good = '```mermaid\nflowchart TD\nA -->|"line1<br/>line2"| B\n```\n'
        self.assertIn("E1", [x[1] for x in self._check_text(bad)])
        self.assertEqual([], [x for x in self._check_text(good) if x[0] == "ERROR"])

    def test_e2_unclosed_fence_fails(self):
        bad = "```mermaid\nflowchart TD\nA --> B\n"
        self.assertIn("E2", [x[1] for x in self._check_text(bad)])

    def test_e3_invalid_diagram_type_fails(self):
        bad = "```mermaid\nunknownDiagram\nA --> B\n```\n"
        self.assertIn("E3", [x[1] for x in self._check_text(bad)])

    def test_e4_dataview_inline_and_backtick_fences(self):
        bad_inline = "示例 `=this.title` 和 `$= dv.current()` 以及 <code>=dv</code>。\n"
        codes_bad = [x[1] for x in self._check_text(bad_inline)]
        self.assertEqual(codes_bad.count("E4"), 3)

        good_wrapped = (
            "正确写法 `` `=this.title` `` 或 '==='。\n\n"
            "> [!TIP]\n>\n> ```markdown\n> `=this.title`\n> ```\n\n"
            "```markdown\n<code>=dv</code>\n```\n"
        )
        self.assertEqual([], [x for x in self._check_text(good_wrapped) if x[0] == "ERROR"])

    def test_e5_html_div_followed_by_quote_fails(self):
        bad = "<div>hi</div>\n> [!NOTE]\n> body\n"
        good = "<div>hi</div>\n\n> [!NOTE]\n> body\n"
        self.assertIn("E5", [x[1] for x in self._check_text(bad)])
        self.assertEqual([], [x for x in self._check_text(good) if x[0] == "ERROR"])

    def test_e6_bare_generic_fails_safe_cases_pass(self):
        bad = "返回类型是 List<Agent> 对象。\n"
        self.assertIn("E6", [x[1] for x in self._check_text(bad)])

        good = (
            "包裹后是 `List<Agent>`，标签 <details> 正常，链接 <https://example.com>。\n\n"
            "- 外层\n  1. 嵌套代码块\n\n     ```bash\n     for d in <VAULT_ROOT>/notes; do echo \"$d\"; done\n     ```\n"
        )
        self.assertEqual([], [x for x in self._check_text(good) if x[0] == "ERROR"])

    def test_warnings_w1_to_w6(self):
        sample = (
            "```mermaid\nmindmap\n  root((标题<br/>副标题))\n```\n\n"
            "```mermaid\nflowchart TD\nA[\"x\\ny<br />z\"] --> B\n```\n\n"
            "```mermaid\ntimeline\n  2024 : 事件<br/>详情\n```\n\n"
            "  ```bash\n  echo 2-space-indent\n  ```\n\n"
            "> [!INFO]\n> 紧跟代码块\n> ```text\n> hi\n> ```\n"
        )
        warns = {x[1] for x in self._check_text(sample) if x[0] == "WARN"}
        self.assertTrue({"W1", "W2", "W3", "W4", "W5", "W6"}.issubset(warns), f"got {warns}")

    def test_warnings_w7_and_w8_budget(self):
        big_bytes = "测试内容。" * 10000  # ~150 KB UTF-8
        issues_bytes = self._check_text(big_bytes)
        self.assertEqual([], [x for x in issues_bytes if x[0] == "ERROR"])
        self.assertIn("W7", {x[1] for x in issues_bytes if x[0] == "WARN"})

        many_lines = "\n".join(f"line {i}" for i in range(3005))
        issues_lines = self._check_text(many_lines)
        self.assertEqual([], [x for x in issues_lines if x[0] == "ERROR"])
        self.assertIn("W7", {x[1] for x in issues_lines if x[0] == "WARN"})

        many_mermaid = "\n\n".join(
            "```mermaid\nflowchart TD\nA --> B\n```" for _ in range(11)
        )
        issues_mermaid = self._check_text(many_mermaid)
        self.assertEqual([], [x for x in issues_mermaid if x[0] == "ERROR"])
        self.assertIn("W8", {x[1] for x in issues_mermaid if x[0] == "WARN"})

        many_code = "\n\n".join("```python\nprint(1)\n```" for _ in range(101))
        issues_code = self._check_text(many_code)
        self.assertEqual([], [x for x in issues_code if x[0] == "ERROR"])
        self.assertIn("W8", {x[1] for x in issues_code if x[0] == "WARN"})

        small = (
            "```mermaid\nflowchart TD\nA --> B\n```\n\n"
            "```mermaid\nflowchart LR\nC --> D\n```\n\n"
            + "\n\n".join("```bash\necho ok\n```" for _ in range(5))
        )
        small_warns = {x[1] for x in self._check_text(small) if x[0] == "WARN"}
        self.assertNotIn("W7", small_warns)
        self.assertNotIn("W8", small_warns)

    def test_self_scan_skill_docs_zero_errors(self):
        proc = _run_script("check_mermaid.py", [str(SKILL_DIR)])
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)


class TestExtractBatch(unittest.TestCase):
    def test_help_mentions_html_and_slice_list(self):
        proc = _run_script("extract_batch.py", ["--help"])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn(".html", proc.stdout)
        self.assertIn("--list", proc.stdout)
        self.assertIn("--slice", proc.stdout)

    def test_list_shows_file_sizes_in_kb(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "01-第一讲.html").write_text("<html><body><p>" + "A" * 2048 + "</p></body></html>", encoding="utf-8")
            (root / "02-第二讲.html").write_text("<html><body><p>" + "B" * 1024 + "</p></body></html>", encoding="utf-8")
            proc = _run_script("extract_batch.py", [str(root), "--list"])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("01-第一讲.html", proc.stdout)
            self.assertIn("02-第二讲.html", proc.stdout)
            self.assertIn("KB", proc.stdout)

    def test_suggest_slices_respects_budget_and_oversized_single(self):
        import extract_batch

        stats = [
            (1, 200, 30 * 1024),
            (2, 200, 30 * 1024),
            (3, 250, 35 * 1024),
            (4, 600, 95 * 1024),  # single oversized file stays alone
            (5, 100, 10 * 1024),
        ]
        slices = extract_batch._suggest_slices(stats)
        self.assertEqual(slices, [
            (1, 2, 400, 60 * 1024),
            (3, 3, 250, 35 * 1024),
            (4, 4, 600, 95 * 1024),
            (5, 5, 100, 10 * 1024),
        ])

    @unittest.skipUnless(importlib.util.find_spec("bs4") is not None, "bs4 is required for html batch test")
    def test_oversized_batch_emits_warn_and_slice_suggestions(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "lectures"
            src.mkdir()
            para = "技术架构详解与代码实践说明。" * 600  # ~25 KB UTF-8 per file
            for i in range(1, 5):
                (src / f"0{i}-第{i}讲.html").write_text(
                    f"<html><body><h2>第{i}讲</h2><p>{para}</p></body></html>",
                    encoding="utf-8",
                )
            out = root / "out"
            proc = _run_script("extract_batch.py", [str(src), "--output-dir", str(out)])
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            self.assertTrue((out / "manifest.json").is_file())
            self.assertIn("[WARN]", proc.stderr)
            self.assertIn("--slice", proc.stderr)


@unittest.skipUnless(importlib.util.find_spec("bs4") is not None, "bs4 is required for extract_html.py")
class TestExtractHtml(unittest.TestCase):
    def test_extract_html_creates_manifest_and_images(self):
        import extract_html

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "dot.png").write_bytes(_PNG_1X1)
            html_file = root / "sample.html"
            html_file.write_text(
                "<html><head><title>测试课程</title></head><body>"
                "<h1>第一章 架构概览</h1>"
                "<p>这是一个包含架构流程的段落文本内容。</p>"
                "<ul><li>条目一</li><li>条目二</li></ul>"
                "<table><tr><th>名称</th><th>说明</th></tr><tr><td>A</td><td>B</td></tr></table>"
                "<pre><code>print('hello')</code></pre>"
                "<img src='dot.png' alt='dot'/>"
                "</body></html>",
                encoding="utf-8",
            )
            out_dir = root / "out"
            proc = _run_script("extract_html.py", [str(html_file), "--output-dir", str(out_dir)])
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            manifest = out_dir / "manifest.json"
            self.assertTrue(manifest.is_file())
            data = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertGreaterEqual(data.get("total_sections", 0), 1)
            self.assertEqual(data.get("total_images"), 1)
            self.assertTrue(any((out_dir / "images").iterdir()))


class TestVerifyContent(unittest.TestCase):
    def test_verify_content_pass_and_fail(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = root / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "source": "demo.pdf",
                        "sections": [
                            {
                                "type": "paragraph",
                                "text": (
                                    "核心架构包含感知、规划、记忆、执行四大模块，"
                                    "实测吞吐达到 1280 req/s，延迟降低 35%。"
                                ),
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            good_md = root / "good.md"
            good_md.write_text(
                "# Ch1\n\n核心架构包含感知、规划、记忆、执行四大模块，实测吞吐达到 1280 req/s，延迟降低 35%。\n",
                encoding="utf-8",
            )
            bad_md = root / "bad.md"
            bad_md.write_text("# Ch1\n\n太短了。\n", encoding="utf-8")

            p_good = _run_script("verify_content.py", [str(manifest), str(good_md), "--type", "conceptual"])
            self.assertEqual(p_good.returncode, 0, msg=p_good.stderr)
            self.assertIn("PASS", p_good.stdout)

            p_bad = _run_script("verify_content.py", [str(manifest), str(bad_md), "--type", "conceptual"])
            self.assertEqual(p_bad.returncode, 0, msg=p_bad.stderr)
            self.assertIn("FAIL", p_bad.stdout)
            self.assertIn("[MISSING] 1280", p_bad.stdout)


class TestExtractNoteClaims(unittest.TestCase):
    def test_extract_claims_json(self):
        with tempfile.TemporaryDirectory() as td:
            note = Path(td) / "note.md"
            note.write_text(
                "---\n"
                "title: LangGraph 实战笔记\n"
                "tags:\n  - langgraph\n  - python\n"
                "current_version: v0.2.5\n"
                "date: 2026-01-15\n"
                "---\n\n"
                "使用 `StateGraph` 编排工作流：\n\n"
                "```python\n"
                "graph = StateGraph(State)\n"
                "app = graph.compile()\n"
                "```\n",
                encoding="utf-8",
            )
            proc = _run_script("extract_note_claims.py", [str(note), "--output", "json"])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["note_version"], "0.2.5")
            self.assertIn("StateGraph", data["classes"])
            self.assertIn("compile", data["methods"])


class TestSuggestDiagrams(unittest.TestCase):
    def test_suggest_diagrams_json(self):
        with tempfile.TemporaryDirectory() as td:
            manifest = Path(td) / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "heading": "第1章 系统流程",
                        "sections": [
                            {
                                "type": "paragraph",
                                "text": "整体架构分为客户端、网关、调度器三层，首先接收请求，然后路由分发，最后异步落库返回结果。",
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proc = _run_script("suggest_diagrams.py", [str(manifest), "--json"])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            items = json.loads(proc.stdout)
            self.assertTrue(len(items) >= 1)
            self.assertIn("diagram_type", items[0])
            self.assertIn("scaffold", items[0])


class TestUploadOssAndOrganize(unittest.TestCase):
    def test_upload_oss_local_and_missing_creds_fail_fast(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            imgs = root / "images"
            imgs.mkdir()
            (imgs / "fig1.png").write_bytes(_PNG_1X1)
            assets = root / "note_assets"
            mapping_out = root / "url_mapping.json"

            proc_local = _run_script(
                "upload_oss.py",
                [str(imgs), "--local", "--assets-dir", str(assets), "--output", str(mapping_out)],
            )
            self.assertEqual(proc_local.returncode, 0, msg=proc_local.stderr)
            mapping = json.loads(mapping_out.read_text(encoding="utf-8"))
            self.assertIn("fig1.png", mapping)
            self.assertTrue(mapping["fig1.png"].startswith("assets/") or mapping["fig1.png"].startswith("note_assets/"))
            self.assertTrue(any(assets.iterdir()))

            clean_env = os.environ.copy()
            for k in ("OSS_ACCESS_KEY_ID", "OSS_ACCESS_KEY_SECRET"):
                clean_env.pop(k, None)
            proc_fail = _run_script("upload_oss.py", [str(imgs)], env=clean_env)
            self.assertNotEqual(proc_fail.returncode, 0)

    def test_organize_help_and_local_mode(self):
        proc_help = _run_script("organize.py", ["--help"])
        self.assertEqual(proc_help.returncode, 0)
        self.assertIn("--local", proc_help.stdout)
        self.assertIn("--assets-dir", proc_help.stdout)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pkg = root / "01_测试资料包"
            md_dir = pkg / "md版"
            img_dir = md_dir / "images"
            img_dir.mkdir(parents=True)
            (img_dir / "demo.png").write_bytes(_PNG_1X1)
            (md_dir / "01_task.md").write_text(
                "# 实操一\n\n步骤说明：\n\n![示例](images/demo.png)\n",
                encoding="utf-8",
            )
            out_dir = root / "out"
            assets_dir = out_dir / "assets"

            clean_env = os.environ.copy()
            for k in ("OSS_ACCESS_KEY_ID", "OSS_ACCESS_KEY_SECRET"):
                clean_env.pop(k, None)
            proc = _run_script(
                "organize.py",
                [str(pkg), str(out_dir), "--local", "--assets-dir", str(assets_dir), "--filename", "Merged"],
                env=clean_env,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            merged_md = out_dir / "Merged.md"
            self.assertTrue(merged_md.is_file())
            content = merged_md.read_text(encoding="utf-8")
            self.assertIn("assets/", content)
            self.assertTrue(any(assets_dir.iterdir()))


class TestCheckEnv(unittest.TestCase):
    def test_check_env_json_never_leaks_secrets(self):
        env = os.environ.copy()
        env["OSS_ACCESS_KEY_ID"] = "SENTINEL_AK_DO_NOT_LEAK_9911"
        env["OSS_ACCESS_KEY_SECRET"] = "SENTINEL_SK_DO_NOT_LEAK_8822"
        proc = _run_script("check_env.py", ["--json"], env=env)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        combined = proc.stdout + proc.stderr
        self.assertNotIn("SENTINEL_", combined)
        report = json.loads(proc.stdout)
        self.assertTrue(report["ok"])
        self.assertTrue(report["python"]["ok"])
        self.assertIs(report["oss_env"]["OSS_ACCESS_KEY_ID"], True)
        self.assertIs(report["oss_env"]["OSS_ACCESS_KEY_SECRET"], True)
        self.assertIn("capabilities", report)
        self.assertIn("packages", report)


class TestCheckLinks(unittest.TestCase):
    def test_is_oss_url_defaults_and_custom_env(self):
        import check_links

        orig = {k: os.environ.get(k) for k in ("OSS_BUCKET_NAME", "OSS_ENDPOINT", "OSS_CUSTOM_DOMAIN")}
        try:
            for k in orig:
                os.environ.pop(k, None)
            self.assertTrue(check_links.is_oss_url("https://sky-obsidian-images.oss-cn-shanghai.aliyuncs.com/a.png"))
            self.assertFalse(check_links.is_oss_url("https://example.com/a.png"))

            os.environ["OSS_BUCKET_NAME"] = "my-notes-bucket"
            os.environ["OSS_ENDPOINT"] = "https://oss-cn-beijing.aliyuncs.com"
            self.assertTrue(check_links.is_oss_url("https://my-notes-bucket.oss-cn-beijing.aliyuncs.com/img/1.png"))
            self.assertFalse(check_links.is_oss_url("https://sky-obsidian-images.oss-cn-shanghai.aliyuncs.com/a.png"))

            os.environ["OSS_CUSTOM_DOMAIN"] = "cdn.example-notes.cn"
            self.assertTrue(check_links.is_oss_url("https://cdn.example-notes.cn/img/1.png"))
            self.assertFalse(check_links.is_oss_url("https://example.com/a.png"))
        finally:
            for k, v in orig.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
