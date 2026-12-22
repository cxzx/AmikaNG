"""数据文件分析：读取 CSV / JSON 表格，自动识别数值列与类别列，按用户指定或自动选择统计检验。"""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
from typing import Optional

from ..selfmodel import stats_core as st


def load_table(path) -> dict:
    """读取 CSV 或 JSON 表格，返回 {columns: [...], rows: [[...]], n}。"""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"数据文件不存在: {p}")
    suf = p.suffix.lower()
    if suf == ".json":
        obj = json.loads(p.read_text(encoding="utf-8-sig", errors="replace"))
        if isinstance(obj, dict):
            # {col: [values]} 或 {"data": [...]}
            if isinstance(obj.get("data"), list):
                obj = obj["data"]
            else:
                cols = list(obj.keys())
                rows = list(zip(*[v if isinstance(v, list) else [v] for v in obj.values()]))
                return {"columns": cols, "rows": [list(r) for r in rows], "n": len(rows)}
        if isinstance(obj, list) and obj and isinstance(obj[0], dict):
            cols: list = []
            for rec in obj:
                for k in rec.keys():
                    if k not in cols:
                        cols.append(k)
            rows = [[rec.get(c) for c in cols] for rec in obj]
            return {"columns": cols, "rows": rows, "n": len(rows)}
        raise ValueError("JSON 数据应为对象数组或列式对象")
    if suf in (".csv", ".tsv", ".txt"):
        text = None
        for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
            try:
                text = p.read_text(encoding=enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError("无法解码数据文件")
        delim = "\t" if suf == ".tsv" or ("\t" in text.splitlines()[0] if text.splitlines() else False) else ","
        rows = list(csv.reader(text.splitlines(), delimiter=delim))
        rows = [r for r in rows if any(str(c).strip() for c in r)]
        if not rows:
            raise ValueError("数据文件为空")
        cols = [str(c).strip() for c in rows[0]]
        data = [r + [""] * (len(cols) - len(r)) for r in rows[1:]]
        return {"columns": cols, "rows": [r[: len(cols)] for r in data], "n": len(data)}
    raise ValueError(f"不支持的数据格式: {suf}（支持 .csv / .tsv / .json）")


def _to_float(v) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("%", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _is_numeric_col(values: list) -> bool:
    vals = [v for v in values if str(v).strip() != ""]
    if not vals:
        return False
    nums = sum(1 for v in vals if _to_float(v) is not None)
    return nums >= max(1, int(0.8 * len(vals)))


def inspect_table(table: dict) -> dict:
    cols = table["columns"]
    colvals = {c: [r[i] for r in table["rows"]] for i, c in enumerate(cols)}
    numeric = [c for c in cols if _is_numeric_col(colvals[c])]
    categorical = [c for c in cols if c not in numeric]
    return {"columns": cols, "colvals": colvals, "numeric": numeric, "categorical": categorical}


def analyze_dataset(path, *, group_col: Optional[str] = None, value_col: Optional[str] = None,
                    alpha: float = 0.05, test: str = "auto") -> dict:
    """对数据文件做统计分析：自动 / 指定 检验。返回结构化结果（results: [stats结果...], lines: [中文结论]）。"""
    table = load_table(path)
    info = inspect_table(table)
    cols, colvals, numeric, categorical = info["columns"], info["colvals"], info["numeric"], info["categorical"]
    out: dict = {"file": str(Path(path)), "n_rows": table["n"], "columns": cols, "numeric_columns": numeric,
                 "categorical_columns": categorical, "alpha": alpha, "results": [], "lines": []}

    def numeric_values(col):
        return [x for x in (_to_float(v) for v in colvals[col]) if x is not None]

    def grouped(gcol, vcol):
        groups: dict = {}
        for g, v in zip(colvals[gcol], colvals[vcol]):
            f = _to_float(v)
            if f is None:
                continue
            key = str(g).strip() or "(空)"
            groups.setdefault(key, []).append(f)
        return {k: v for k, v in groups.items() if len(v) >= 2}

    def add(res: dict):
        out["results"].append(res)

    test = str(test or "auto").lower()
    gcol, vcol = group_col, value_col

    # 1) 明确指定了分组列 + 数值列，或测试类型要求分组
    if gcol and vcol:
        if gcol not in colvals or vcol not in colvals:
            out["error"] = f"列不存在：可用列 {cols}"
            return out
        if vcol in numeric and gcol in categorical:
            groups = grouped(gcol, vcol)
            if test in ("chi", "chi2", "chi_square"):
                res = st.chi_square(_contingency(colvals[gcol], colvals[vcol]))
            elif len(groups) == 2 and test in ("auto", "t", "ttest", "welch"):
                ks = list(groups.keys())
                res = st.welch_ttest(groups[ks[0]], groups[ks[1]], alpha)
                res["group_names"] = ks
            elif len(groups) >= 2:
                res = st.anova_oneway(*groups.values(), alpha=alpha)
                res["group_names"] = list(groups.keys())
                pairs = list(groups.keys())
                res["posthoc_bonferroni"] = []
                if res.get("p") is not None and res["p"] < alpha:
                    m = len(pairs)
                    for i in range(m):
                        for j in range(i + 1, m):
                            r2 = st.welch_ttest(groups[pairs[i]], groups[pairs[j]], alpha)
                            r2["p_bonferroni"] = round(min(1.0, float(r2.get("p", 1.0)) * m * (m - 1) / 2), 6)
                            r2["pair"] = [pairs[i], pairs[j]]
                            res["posthoc_bonferroni"].append(r2)
            else:
                res = {"error": f"分组 {gcol} 中可比较的组不足（需每组 ≥2 个数值观测）", "groups": {k: len(v) for k, v in groups.items()}}
            add(res)
        elif vcol in numeric and gcol in numeric:
            x, y = numeric_values(gcol), numeric_values(vcol)
            if test in ("reg", "regression", "ols"):
                add(st.ols(x, y))
            else:
                add(st.pearson(x, y, alpha))
                add(st.spearman(x, y, alpha))
        elif vcol in categorical and gcol in categorical:
            add(st.chi_square(_contingency(colvals[gcol], colvals[vcol]), alpha))
        else:
            out["error"] = "列类型不匹配"
            return out
        _finalize(out)
        return out

    # 2) 只指定了 value_col：数值 → 描述 + 正态近似单样本；类别 → 频数
    if vcol:
        if vcol not in colvals:
            out["error"] = f"列不存在：可用列 {cols}"
            return out
        if vcol in numeric:
            vals = numeric_values(vcol)
            add({"test": "describe", "describe": st.describe(vals), "column": vcol})
            add({"test": "bootstrap", **st.bootstrap_ci(vals)})
        else:
            cnt = Counter(str(v) for v in colvals[vcol])
            add({"test": "frequency", "column": vcol, "counts": dict(cnt)})
        _finalize(out)
        return out

    # 3) 自动模式
    if test in ("chi", "chi2", "chi_square") and len(categorical) >= 2:
        add(st.chi_square(_contingency(colvals[categorical[0]], colvals[categorical[1]]), alpha))
    elif test in ("t", "ttest", "welch"):
        if categorical and numeric:
            groups = grouped(categorical[0], numeric[0])
            ks = list(groups.keys())
            if len(ks) >= 2:
                add(st.welch_ttest(groups[ks[0]], groups[ks[1]], alpha))
    elif test in ("reg", "regression", "ols"):
        if len(numeric) >= 2:
            y = numeric_values(numeric[0])
            X = [numeric_values(c) for c in numeric[1:]]
            add(st.ols([[x[i] for x in X] for i in range(len(y))], y))
    elif test in ("corr", "correlation", "pearson"):
        if len(numeric) >= 2:
            add(st.pearson(numeric_values(numeric[0]), numeric_values(numeric[1]), alpha))
            add(st.spearman(numeric_values(numeric[0]), numeric_values(numeric[1]), alpha))
    else:
        for c in numeric[:4]:
            add({"test": "describe", "describe": st.describe(numeric_values(c)), "column": c})
        if len(numeric) >= 2:
            add({**st.pearson(numeric_values(numeric[0]), numeric_values(numeric[1]), alpha), "columns": numeric[:2]})
        if categorical and numeric:
            groups = grouped(categorical[0], numeric[0])
            ks = list(groups.keys())
            if len(ks) == 2:
                r = st.welch_ttest(groups[ks[0]], groups[ks[1]], alpha)
                r["group_names"] = ks
                r["value_column"] = numeric[0]
                add(r)
            elif len(ks) > 2:
                r = st.anova_oneway(*groups.values(), alpha=alpha)
                r["group_names"] = ks
                add(r)
        if len(categorical) >= 2 and not numeric:
            add(st.chi_square(_contingency(colvals[categorical[0]], colvals[categorical[1]]), alpha))
        elif len(categorical) >= 2 and test == "auto":
            r = st.chi_square(_contingency(colvals[categorical[0]], colvals[categorical[1]]), alpha)
            add(r)
    _finalize(out)
    return out


def _contingency(a: list, b: list) -> list[list[int]]:
    ra = sorted({str(x) for x in a})
    rb = sorted({str(x) for x in b})
    ia = {v: i for i, v in enumerate(ra)}
    ib = {v: i for i, v in enumerate(rb)}
    table = [[0] * len(rb) for _ in ra]
    for x, y in zip(a, b):
        table[ia[str(x)]][ib[str(y)]] += 1
    return table


def _finalize(out: dict) -> None:
    from .writer import format_result
    lines = []
    for r in out["results"]:
        t = r.get("test")
        if t == "describe":
            lines.append(f"[{r.get('column', '')}] " + format_result(r))
        elif t == "frequency":
            lines.append(f"[{r.get('column', '')}] 频数分布：" + "，".join(f"{k}={v}" for k, v in list((r.get("counts") or {}).items())[:12]))
        else:
            prefix = f"[{r.get('column', '')}] " if r.get("column") else ""
            lines.append(prefix + format_result(r))
            if t == "anova_oneway" and r.get("posthoc_bonferroni"):
                for ph in r["posthoc_bonferroni"]:
                    lines.append(f"  事后比较 {ph.get('pair')}: p={ph.get('p')}, Bonferroni p={ph.get('p_bonferroni')}, d={ph.get('cohen_d')}")
    out["lines"] = lines
    out["summary_line"] = "；".join(l[:160] for l in lines[:3])