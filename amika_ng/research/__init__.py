"""Amika 独立学术 + 独立科研模块（0.11.0 起，0.12.0 深化）。

  * stats      — 本地统计分析引擎：描述统计、t 检验(Welch/配对/单样本)、ANOVA、卡方、Pearson/Spearman、
                 OLS 回归、Bootstrap CI、Cohen's d、统计功效与样本量（纯 math + numpy 手写，无 scipy）
  * store      — 科研项目台账：问题/文献/证据台账/假设/实验/分析/报告/日志（JSON 落盘）
  * literature — 文献检索（arXiv / Semantic Scholar）与 APA / GB / BibTeX 引用格式化
  * paper      — 论文精读：章节切分、关键词、贡献/方法/数据集/发现/局限抽取、多文献对比表
  * design     — 研究问题锐化（PICO）、假设生成、实验方案设计（变量/对照/随机化/盲法/样本量/统计计划/效度威胁/伦理）
  * data       — CSV/JSON 数据文件自动统计分析
  * writer     — 研究报告撰写（严格来自台账，不编造数字）+ 启发式同行评议自查 + IMRaD 大纲
  * pipeline   — 自主研究循环 run_research_cycle / research_brief / analyze_and_record
  * self_study — 自我科研：研究自研模型的失败样本并合成训练对话，驱动自进化
  * meta       — 高级统计：元分析（固定/随机效应、Q/I²/τ²、预测区间、文本森林图）、多重比较校正、非参数检验、蒙特卡洛功效模拟
  * citations  — 参考文献管理：BibTeX/RIS 解析导出、本地文献库、正文引用核查（防幽灵引用）
  * draft      — 学术写作：IMRaD 论文初稿、中英双语摘要、LaTeX 导出、投稿前自查、审稿意见逐条回复
  * appraisal  — 证据评价与研究规划：PRISMA 筛选、GRADE 式证据分级、下一步研究议程
  * viz        — 零依赖 SVG 图表：柱状图、散点图、箱线图、直方图、元分析森林图
"""
from ..selfmodel import stats_core as stats
from . import store, literature, paper, design, data, writer, pipeline
from . import self_study as self_study_mod
from ..selfmodel import stats_meta as meta
from . import citations, draft, appraisal, viz
from .self_study import self_study
from ..selfmodel.stats_core import (
    describe, one_sample_ttest, welch_ttest, paired_ttest, anova_oneway, chi_square, pearson, spearman,
    ols, bootstrap_ci, cohen_d, sample_size_two_means, sample_size_two_proportions, auto_test, interpret_p,
)
from .store import ResearchProject, create_project, load_project, list_projects, research_dir
from .literature import search_literature, search_arxiv, format_citation, bibtex, references_markdown
from .paper import analyze_paper, split_sections, compare_sources
from .design import sharpen_question, design_experiment, design_to_markdown, power_analysis
from .writer import build_report, peer_review, format_result, outline_paper
from .pipeline import run_research_cycle, research_brief, analyze_and_record
from ..selfmodel.stats_meta import (pool_effects, format_meta, forest_text, multiple_comparisons, format_multiple,
                   mann_whitney_u, wilcoxon_signed_rank, kruskal_wallis, simulate_two_means,
                   simulate_correlation, format_sim, chi2_sf)
from .citations import (parse_bibtex, to_bibtex, parse_ris, to_ris, CitationLibrary, library_path,
                        extract_cite_keys, verify_citations, format_verification, write_bibtex_file,
                        references_with_keys, source_key_map)
from .draft import (draft_paper, abstract_bilingual, markdown_to_latex, submission_checklist,
                    checklist_markdown, rebuttal, export_manuscript)
from .appraisal import (screen_sources, format_screening, prisma_flow, prisma_markdown,
                        grade_evidence, grade_project, grade_markdown, next_questions, agenda_markdown)
from .viz import svg_bar, svg_scatter, svg_box, svg_hist, svg_forest, save_svg

__all__ = [
    "stats", "store", "literature", "paper", "design", "data", "writer", "pipeline", "self_study_mod", "self_study",
    "describe", "one_sample_ttest", "welch_ttest", "paired_ttest", "anova_oneway", "chi_square",
    "pearson", "spearman", "ols", "bootstrap_ci", "cohen_d", "sample_size_two_means",
    "sample_size_two_proportions", "auto_test", "interpret_p",
    "ResearchProject", "create_project", "load_project", "list_projects", "research_dir",
    "search_literature", "search_arxiv", "format_citation", "bibtex", "references_markdown",
    "analyze_paper", "split_sections", "compare_sources",
    "sharpen_question", "design_experiment", "design_to_markdown", "power_analysis",
    "build_report", "peer_review", "format_result", "outline_paper",
    "run_research_cycle", "research_brief", "analyze_and_record",
    "meta", "citations", "draft", "appraisal", "viz",
    "pool_effects", "format_meta", "forest_text", "multiple_comparisons", "format_multiple",
    "mann_whitney_u", "wilcoxon_signed_rank", "kruskal_wallis", "simulate_two_means", "simulate_correlation",
    "format_sim", "chi2_sf",
    "parse_bibtex", "to_bibtex", "parse_ris", "to_ris", "CitationLibrary", "library_path",
    "extract_cite_keys", "verify_citations", "format_verification", "write_bibtex_file",
    "references_with_keys", "source_key_map",
    "draft_paper", "abstract_bilingual", "markdown_to_latex", "submission_checklist", "checklist_markdown",
    "rebuttal", "export_manuscript",
    "screen_sources", "format_screening", "prisma_flow", "prisma_markdown", "grade_evidence", "grade_project",
    "grade_markdown", "next_questions", "agenda_markdown",
    "svg_bar", "svg_scatter", "svg_box", "svg_hist", "svg_forest", "save_svg",
]