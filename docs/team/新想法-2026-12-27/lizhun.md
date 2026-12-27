# 立准（科研方法学研究员（可验证性与复现设计））· 新想法
- 一句话主张：实验结论必须附“可复算回执”，没有原始逐样本数据与单变量对照就不许写“有效”。
- 落点（文件/函数）：新增 `team/experiment_receipt.py` 的 `verify_receipt(path)`，并配 `tests/test_experiment_receipt.py`。
- 怎么做（3 步内）：① 回执 JSON 记录命令、种子、基线/实验配置 diff、原始结果路径及 SHA256；② 函数重算配对均值差与 95% 区间，配置 diff 超出声明因素或文件哈希不符即拒绝；③ 报告引用其 PASS/FAIL 输出。
- 怎么验证（可执行命令或指标）：`C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe -m pytest tests/test_experiment_receipt.py -q`；篡数、缺对照、双变量三组夹具须 100% 拒绝。
- 与纪要已有的区别：纪要已提“评测驱动验收”；本想法多走一步，把验收落到原始证据哈希、单变量约束和效应区间重算，而非只看汇总指标。会议纪要其余未贴部分是否已有同类项：未验证。
