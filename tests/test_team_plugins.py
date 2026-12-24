"""团队插件层回归：补丁改码、长文摘要、记忆索引、正文抽取、交付物生成。

这层是"用本地工具补聊天模型短板"的地基，坏了会让全员改码再次退化成
整份重写（T140 那次 SyntaxError 的根源），所以每条都要有断言。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from team_plugins import deliver, fetcher, longdoc, memindex, patcher  # noqa: E402


# ---------------- patcher ----------------
def test_patch_applies_single_hunk(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text("def add(a, b):\n    return a - b\n\n\nx = 1\n", encoding="utf-8")
    diff = """@@ -1,3 +1,4 @@
 def add(a, b):
-    return a - b
+    total = a + b
+    return total
"""
    report = patcher.apply_patch_text(f"```patch:m.py\n{diff}```", tmp_path)
    body = f.read_text(encoding="utf-8")
    assert "total = a + b" in body and "a - b" not in body
    assert report["files"] == ["m.py"] and report["hunks"] == 1


def test_patch_rejects_syntax_error_and_rolls_back(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    original = "def f():\n    return 1\n"
    f.write_text(original, encoding="utf-8")
    diff = """@@ -1,2 +1,2 @@
 def f():
-    return 1
+    return (
"""
    with pytest.raises(ValueError, match="语法错误"):
        patcher.apply_patch_text(f"```patch:m.py\n{diff}```", tmp_path)
    assert f.read_text(encoding="utf-8") == original


def test_patch_context_mismatch_reports_line(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text("a = 1\nb = 2\n", encoding="utf-8")
    diff = """@@ -1,2 +1,2 @@
 a = 999
-b = 2
+b = 3
"""
    with pytest.raises(ValueError, match="没匹配"):
        patcher.apply_patch_text(f"```patch:m.py\n{diff}```", tmp_path)


# ---------------- longdoc ----------------
def test_digest_keeps_outline_and_keys(tmp_path: Path) -> None:
    body = "# 预算规则\n\n" + "\n".join(
        f"- 第{i}条：单日花费超过 5 元触发 budget_pause，调度器停止领新活。" for i in range(400)
    )
    p = tmp_path / "long.md"
    p.write_text(body, encoding="utf-8")
    out = longdoc.digest(p)
    assert "大纲" in out and "关键句" in out
    assert "budget_pause" in out
    assert len(out) < len(body) * 0.9, "摘要没真正压缩"


def test_read_any_docx(tmp_path: Path) -> None:
    from docx import Document
    d = Document()
    d.add_paragraph("青龙研发组编制 12 人")
    p = tmp_path / "a.docx"
    d.save(str(p))
    assert "12 人" in longdoc.read_any(p)


def test_read_any_pdf(tmp_path: Path) -> None:
    """PDF 路径：装得上 pypdf 就必须真的抽得出字。"""
    pytest.importorskip("pypdf")
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    p = tmp_path / "b.pdf"
    with open(p, "wb") as f:
        w.write(f)
    text = longdoc.read_any(p)   # 空白页没字，但不允许抛异常
    assert "第 1 页" in text


# ---------------- memindex ----------------
def test_index_then_search(tmp_path: Path) -> None:
    db = tmp_path / "idx.db"
    doc = tmp_path / "mem.md"
    doc.write_text("## 2026-12-24 特惠档\n- learn 与 long 默认走特惠档，折扣 0.05，失败升级到稳定档。\n",
                   encoding="utf-8")
    other = tmp_path / "other.md"
    other.write_text("## 前端\n- 面板组件颜色统一走主题变量。\n", encoding="utf-8")
    idx = memindex.MemoryIndex(db)
    idx.add_file(doc, "memory")
    idx.add_file(other, "memory")
    idx.db.commit()
    hits = idx.search("特惠档 折扣")
    assert hits and "特惠档" in hits[0]["body"]
    assert idx.stats()["files"] == 2


def test_index_incremental_skip(tmp_path: Path) -> None:
    db = tmp_path / "idx.db"
    doc = tmp_path / "m.md"
    doc.write_text("记忆一条\n", encoding="utf-8")
    idx = memindex.MemoryIndex(db)
    assert idx.add_file(doc, "memory") == 1
    assert idx.add_file(doc, "memory") == 0, "mtime 未变应跳过"


# ---------------- fetcher ----------------
def test_extract_html_strips_scripts() -> None:
    html = "<html><body><script>alert(1)</script><nav>菜单</nav><main><p>正文结论：网关 18 个模型</p></main></body></html>"
    text = fetcher.extract_html(html)
    assert "18 个模型" in text and "alert" not in text and "菜单" not in text


def test_fetch_blocks_private_host() -> None:
    with pytest.raises(ValueError):
        fetcher.fetch("http://127.0.0.1:5800/v1/models", "cache")


# ---------------- model_rd（大模型研发插件） ----------------
def test_mrd_corpus_quant_ckpt() -> None:
    from team_plugins import model_rd as M
    corpus = M.run("corpus", "", ROOT)
    assert "mrd corpus" in corpus and "对话" in corpus
    q = M.run("quant", "bits=4", ROOT)
    assert "压缩" in q and "相对误差" in q, q
    ckpt = M.run("ckpt", "", ROOT)
    assert "目录" in ckpt and "- model:" in ckpt
    assert "未知命令" in M.run("nope", "", ROOT)


def test_mrd_quant_error_bounded() -> None:
    """FP4 量化必须真算出误差，且不能是 0（0 就是没量化）。"""
    from team_plugins import model_rd as M
    out = M.run("quant", "", ROOT)
    err = float(out.split("相对误差 L2：")[1].split("%")[0])
    assert 0.0 < err < 60.0, out
def test_md_to_docx_and_xlsx(tmp_path: Path) -> None:
    md = "# 周报\n\n- 完成 3 项\n\n| 姓名 | 任务 |\n|---|---|\n| 停云 | 前端 |\n"
    docx = tmp_path / "a.docx"
    deliver.md_to_docx(md, docx)
    assert docx.stat().st_size > 5000
    from docx import Document
    text = "\n".join(p.text for p in Document(str(docx)).paragraphs)
    assert "周报" in text

    xlsx = tmp_path / "a.xlsx"
    deliver.md_tables_to_xlsx(md, xlsx)
    from openpyxl import load_workbook
    wb = load_workbook(str(xlsx))
    assert wb.sheetnames and wb[wb.sheetnames[0]]["A2"].value == "停云"