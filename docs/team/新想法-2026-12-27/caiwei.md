# 采薇（招聘与编制专员（HR））· 新想法
- 一句话主张：给每个代理建结构化"上岗档案"（onboarding 卡），入职即登记可访问路径、可调用工具、验收样例，并用脚本强制校验，缺字段不许领任务——把 HR 的入职流程做成机器可查的仓库资产。
- 落点（文件/函数）：新建 `D:\AmikaNG\docs\team\agents\onboarding\schema.json`（定义必填字段：name、role、accessible_paths、tools、acceptance_case）+ `D:\AmikaNG\docs\team\agents\onboarding\check_onboarding.py`（校验函数 `validate(card_path) -> list[missing_fields]`）。
- 怎么做（3 步内）：①写 schema.json 定必填字段；②为现有代理各生成一张卡片 `agents/onboarding/<agent>.md`（front-matter 按 schema）；③写 check 脚本扫描目录、输出缺失字段清单。
- 怎么验证（可执行命令或指标）：`python D:\AmikaNG\docs\team\agents\onboarding\check_onboarding.py` 退出码 0=全部合格；对现有代理跑一遍，预期首次会列出缺失字段清单（指标：缺失项数）。
- 与纪要已有的区别：纪要只谈技术侧（记忆压缩、子代理拆分、技能固化），没有任何"代理入职信息结构化+自动校验"项；我这条比它多走一步在：技能固化是"会做什么"，上岗卡是"被授权做什么、能访问什么"，两者互补且我的部分可被 CI 直接拦截不合格代理领单。

说明：纪要中未见到现有 onboarding 目录或类似校验机制的记载（快照未贴全，标"待核实"），落地前需先确认该目录是否已存在。
