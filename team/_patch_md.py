# -*- coding: utf-8 -*-
"""把第 6/7 坑补进交付文档的链路说明表。"""
p = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\build_delivery_md.py"
s = open(p, encoding="utf-8").read()

old4 = 'A("| 4 | 模型在 code 模式拒绝输出整文件 | 3 轮 BLOCKED，称「缺少完整方法体」 | 改方案制（text 模式），产出定位/改法/验收/风险 |")'
new4 = ('A("| 4 | 模型在 code 模式拒绝输出整文件 | 3 轮 BLOCKED，称「缺少完整方法体」——'
        '真因见第 6 条，它确实没有文件 | 修好第 6 条后 code 模式恢复可用，T187 实测已落盘 |")')
s = s.replace(old4, new4)

old5 = 'A("| 5 | 模型把占位符当路径 | `src/<CI入口文件>` → Windows `OSError 22` 炸整条任务 | `code_targets` 过滤 `<>*?\\"|` 并记账 |")'
new5 = old5 + '\n' + (
    'A("| 6 | 团队成员跑在远端沙箱（工作目录 `/mnt/data`） | 它调 read 得到 '
    '`Path filter had no matches.`，本机 os/ 目录它根本看不见——此前所有「缺少源码」都是真的没有文件，'
    '不是偷懒 | `task_text` 支持目录挂载，把源码按文件注入任务简报；测试文件与小文件优先排序，'
    '避免 decision_hub.py(25K)/e2e_adapter.py(35K) 这类大文件先把预算吃光 |")\n'
    'A("| 7 | 审核用 `git diff HEAD` 判空 | 新增未跟踪文件（REALITY.md）被判「diff 为空」驳回 | '
    '审核前 `git add -A -- <files>`，改对索引做 `diff --cached` |")')
s = s.replace(old5, new5)

open(p, "w", encoding="utf-8").write(s)
print("补丁应用:", new4[:20] in s, new5[:20] in s)