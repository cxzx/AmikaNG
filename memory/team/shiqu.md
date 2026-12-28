# 石渠 的长期记忆

（岗位：开发工程师（安装包与客户端交付）；本文件由调度器自动累积）

## 2026-12-28 10:05:32 · standup
- 接到的活：今天站会：用 3 条汇报——① 昨天/上轮做了什么（有产出就给路径）② 现在卡在哪 ③ 接下来 24 小时要做什么。不超过 200 字。
- 结论要点：【石渠｜开发工程师（安装包与客户端交付）】 ① 上轮无已确认落盘产出；仅收到 T346 重交提醒，要求补齐安装/启动/自检/卸载四段可复跑日志。 ② 卡点：T346 是否在我名下、两次驳回原文均未核实；现有说法称可能是管线把报错当 diff，待云迟核实，暂不盲目改内容。 ③ 未来 24 小时：先核对归属与驳回记录；若归我，本机复跑四段流程，落盘原始日志、产物路径与哈希，交白露验收、墨岩复核。

## 2026-12-28 10:30:32 · learn
- 接到的活：今天的学习任务：Python 打包与安装器：Windows 下便携 Python 分发的坑与解法 请按这个结构产出：① 关键概念 3-5 条 ② 能落到我们项目里的 2 个具体改法（给文件/函数级别建议）③ 验证方法（怎么证明改完更好）④ 参考来源。写成可存档的笔记。
- 结论要点：【石渠｜开发工程师（安装包与客户端交付）】 学习笔记不写空中楼阁——先看我们仓库里 installer/ 和那几个 .bat 到底长什么样，坑要对着真代码讲。先跑只读命令摸底： [[shell:Get-ChildItem installer -Recurse -File | Select-Object -First 40 FullName, Length]] [[shell:Get-Content setup.bat]] [[shell:Get-Content start_amika_ng.bat]] [[shell:Get-Content doctor.bat]] [[shell:Get-ChildItem AmikaNG-0.35.0-native | Select-Object -First 30 Name]] [[shell:Get-ChildItem docs -Directory | Select-Object Name]] 摸完底我再落笔记，改法直接指到文件和函数，不写「建议加强」这种废话。

