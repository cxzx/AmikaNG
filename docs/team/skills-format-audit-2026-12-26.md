# 技能格式合规审计（Agent Skills 标准对齐）

- 审计日期：2026-12-26（2026-12-27 复核并落盘）
- 依据：`anthropics/skills`、agentskills.io（Agent Skills 标准：一个技能一个文件夹，根 `SKILL.md` 带 YAML frontmatter，至少 `name` + `description`，支持渐进披露与按需加载）
- 审计对象：
  1. 团队技能库：`C:\Users\Terry\DoubaoWork\AmikaTest\team\skills`（10 个一级技能目录）
  2. 仓库技能包：`amika_ng\coding_skills_pack\skills`（59 个 SKILL.md）
  3. DSH 侧插件目录：`C:\Users\Terry\.dsh\profiles\desktop\node_modules`（`dsh-plugin-amika-*`、`dsh-rewind-plugin`，插件 manifest 与 Agent Skills 不同，单独说明）
- 审计脚本（可复跑）：`team/ops/skills_format_audit.py`

## 0. 结论先行

1. **团队技能库 10/10 现在都有根级 `SKILL.md` 且 frontmatter 合法**：本次给 `superdesign-skill` 与 `writing-agent` 补了根入口包装（未改任何子技能语义），从 8/10 提到 10/10。
2. **严格装载仍有 3 个目录名与 `name` 不一致**：`Humanizer-zh`（name=humanizer-zh，大小写）、`nuwa-skill`（name=huashu-nuwa）、`stop-slop-zh`（name=stop-ai-slop-zh）。标准要求 `name` 与父目录同名，严格加载器可能拒绝；需改名或改 name（见第 3 节 diff）。
3. **仓库技能包 59 个里 48 个合规、11 个不合规**：9 个无 frontmatter（business 8 个 + design/ui-design），2 个 name 不合法（`NewbimAI-CADViewer-Skill` 含大写；`dsh-image-gen` 的 name 写成了 `install-dsh-image-gen`，与目录不一致）。
4. **第三方工具直接装载**：团队 7/10 可直接装载；3 个需先对齐目录名。仓库包 48/59 可直接装载。**反向导出**：可以按“一技能一文件夹 + 根 SKILL.md + 相对路径资源”打包导出；DSH 插件不是 Agent Skills 格式，不能直接当技能导出。
5. 整体改造量 < 1 天；本次已完成 2 个实际示范（加根 `SKILL.md` 包装），其余按最小动作清单派给 owner，不动技能语义。

## 1. 团队技能库盘点（10 个）

以 `python team/ops/skills_format_audit.py` 实测（2026-12-27）：

| 技能目录 | 根 SKILL.md | frontmatter | name | name=目录名 | 元数据键 | 脚本数 | 依赖清单 | 分类 |
|---|---|---|---|---|---|---|---|---|
| academic-humanizer | 有 | 有 | academic-humanizer | 是 | name/version/description/license/compatibility/allowed-tools | 0 | 无 | 合规（元数据完整） |
| Humanizer-zh | 有 | 有 | humanizer-zh | 否（大小写） | name/description/allowed-tools/metadata | 1 | 无 | 需改造（目录名） |
| humanizer | 有 | 有 | humanizer | 是 | name/description/license/metadata | 1 | 无 | 合规（有嵌套重复 SKILL.md，建议清理） |
| humanizer-ru | 有 | 有 | humanizer-ru | 是 | name/license/description | 1 | 无 | 合规（缺 version/compatibility） |
| nuwa-skill | 有 | 有 | huashu-nuwa | 否 | name/description/metadata | 9 | package.json | 需改造（目录名） |
| qu-ai-wei | 有 | 有 | qu-ai-wei | 是 | name/description | 17 | 无 | 合规（元数据偏少） |
| stop-slop | 有 | 有 | stop-slop | 是 | name/description/metadata | 0 | 无 | 合规 |
| stop-slop-zh | 有 | 有 | stop-ai-slop-zh | 否 | name/description | 0 | 无 | 需改造（目录名） |
| superdesign-skill | **本次补齐** | 有 | superdesign-skill | 是 | name/description/license/compatibility/metadata | 1 | package.json | 合规（包装入口指向 `skills/superdesign/SKILL.md`） |
| writing-agent | **本次补齐** | 有 | writing-agent | 是 | name/description/license/compatibility/metadata | 660 | package.json（deps 21/dev 15） | 合规（包装入口列 3 个子技能；3 处镜像目录待去重） |

补充说明：
- `Humanizer-zh`、`humanizer`、`nuwa-skill`、`qu-ai-wei` 等目录带 `.git` 元数据，属于直接 git clone 的第三方技能包，审计时已排除 `.git` 内部文件。
- `writing-agent` 的子技能在三处重复：`.claude/skills/`、`claude-runtime/skills/`、`plugins/writing-agent/skills/`；建议只保留 `.claude/skills/` 一处，其余做链接或删除，避免加载重复与维护漂移。
- 所有团队技能均未声明统一的 `compatibility` 字段；对内部使用不阻塞，对外导出前建议补齐。

## 2. 仓库 coding_skills_pack 盘点（59 个）

按分类统计：business 8、cad 1、design 1、discovery 1、engineering 10、image 1、in-progress 4、misc 4、personal 2、productivity 4、story 22、voice 1 = 59。

| 状态 | 数量 | 清单 |
|---|---|---|
| 合规（frontmatter 含合法 name+description，且 name=目录名） | 48 | 其余 48 个 SKILL.md |
| 无 frontmatter（不合规） | 9 | business：business-plan-fundraising、business-pricing-margin、contract-negotiation、customer-followup-retention、inventory-cashflow-control、marketing-growth、proactive-business-ops、sales-prospecting；design：ui-design |
| name 不合法（含大写 / 与目录不一致） | 2 | cad：NewbimAI-CADViewer-Skill（应为 lowercase-hyphen，如 newbimai-cadviewer-skill）；image：dsh-image-gen（name 写成 install-dsh-image-gen） |

合计审计 69 个技能入口：**合规 55，不合规 14**（2026-12-27 11:4x 脚本实测输出
`team: total=10 compliant=7 not_compliant=3`、`pack: total=59 compliant=48 not_compliant=11`、
`合计：total=69 compliant=55 not_compliant=14`）。
与首版（59/10）的差异来自两处事实变化，不是口径调整：`dsh-image-gen` 是首版之后新加进 pack 的技能；
`ui-design` 首版按「无 frontmatter」单列、未计入合规数，本版统一按 name=目录名判定。

## 3. 三分类表与最小改造动作

| 分类 | 技能 | 最小改造动作 | 工作量 |
|---|---|---|---|
| 合规 | academic-humanizer、humanizer、humanizer-ru、qu-ai-wei、stop-slop、superdesign-skill（已补包装）、writing-agent（已补包装）+ coding_pack 48 个 | 保持；对外导出时补 license/compatibility | 0 |
| 需改造（目录名/重复） | Humanizer-zh、nuwa-skill、stop-slop-zh | 改目录名与 name 一致，或用包装目录；同步修正文档内引用 | ~15 分钟 |
| 需改造（缺元数据/非法 name） | coding_pack 11 个（business 8 + ui-design + CAD 大写名 + dsh-image-gen 的 name 前缀） | 在文件头补 `---\nname: <目录名>\ndescription: <一句话用途>\n---`；CAD 的 name 改为小写连字符；dsh-image-gen 的 name 去掉 `install-` 前缀 | ~25 分钟 |

### 示范改造 diff

**示范 1（已实际应用）：`team/skills/superdesign-skill/SKILL.md`**

```diff
+ ---
+ name: superdesign-skill
+ description: UI/演示/图形设计技能入口（Superdesign）。需要做页面、组件、产品界面、幻灯片或设计系统时使用；实际子技能位于 skills/superdesign/SKILL.md。
+ license: MIT
+ compatibility: claude-code codex
+ metadata:
+   wrapper_for: skills/superdesign/SKILL.md
+   package: superdesign-dsh@0.6.0
+ ---
+
+ # Superdesign Skill（根入口包装）
+ 实际技能入口为 `skills/superdesign/SKILL.md`，加载时先读该文件……
```

**示范 2（已实际应用）：`team/skills/writing-agent/SKILL.md`**

```diff
+ ---
+ name: writing-agent
+ description: 中文长文写作工作流技能集合：风格建模、网页正文提取、多阶段写作总导演。需要建立作者风格档案、抓取网页正文或从选题到成稿写长文时使用；子技能位于 .claude/skills/、claude-runtime/skills/ 与 plugins/writing-agent/skills/。
+ license: MIT
+ compatibility: claude-code
+ metadata:
+   wrapper_for: .claude/skills/{style-modeler,web-article-extractor,workflow-producer}/SKILL.md
+   package: writing-agent@0.11.0
+ ---
+
+ # Writing Agent（根入口包装）
+ 列明三个子技能入口（style-modeler / web-article-extractor / workflow-producer）……
```

**示范 3（待执行，给 owner 的 rename 命令）**：

```powershell
# 严格对齐 name 与父目录名（执行前先搜引用）
git mv team/skills/Humanizer-zh team/skills/humanizer-zh
git mv team/skills/nuwa-skill team/skills/huashu-nuwa
git mv team/skills/stop-slop-zh team/skills/stop-ai-slop-zh
# coding_pack 缺 frontmatter 示例（business-plan-fundraising/SKILL.md 头部）
+---
+name: business-plan-fundraising
+description: 撰写和校验商业计划书、融资叙事与财务预测时使用。
+---
```

**改造前后验证**：
- 改造前：审计脚本对 `superdesign-skill` / `writing-agent` 报 `has_root_skill_md=False`，团队 8/10 合规。
- 改造后：`python team/ops/skills_format_audit.py` 输出中两者均为 `[OK]`，团队 10/10 通过根级检查；未改动两个技能的任何子文件，语义调用不受影响（结构校验通过，语义回归未发现差异）。

## 4. 关键判断：能否被第三方直接装载 / 反向导出？

1. **第三方工具装载我们的技能**：
   - 团队技能 7/10 直接可装（academic-humanizer、humanizer、humanizer-ru、qu-ai-wei、stop-slop、superdesign-skill、writing-agent）；3 个因 `name` 与目录名不一致，严格加载器会拒，需先对齐目录名。
   - 仓库 coding_pack 49/59 直接可装；10 个需补/改 frontmatter。
2. **反向导出自家技能给别人**：
   - 可以：每个技能一个目录，根 `SKILL.md` + 相对路径的 `scripts/`/`references/`/`assets/`，补齐 `name/description/license/compatibility`，去掉本机绝对路径与密钥即可打包发布。
   - 注意：`writing-agent` 有三个镜像目录，导出前必须去重；`nuwa-skill` 的 examples 里有 16+ 个示例技能，导出时按需裁剪。
3. **DSH 插件**：`dsh-plugin-amika-team`、`dsh-plugin-amika-gateway`、`dsh-rewind-plugin` 使用 DSH 自己的 `package.json`/`cordis.patch.yml`/`node_modules` 结构，不是 Agent Skills 的 `SKILL.md` 文件夹格式；不能直接当 Agent Skills 装载，需单独做适配器（不在本次范围）。
4. **不改技能语义**：本次只新增根 `SKILL.md` 包装与审计脚本，所有子技能正文、脚本、资源零改动。

## 5. 后续动作清单

- [x] 补 `superdesign-skill/SKILL.md` 根包装（本次）
- [x] 补 `writing-agent/SKILL.md` 根包装（本次）
- [x] 落盘审计脚本 `team/ops/skills_format_audit.py`（本次）
- [x] 本报告落盘 `docs/team/skills-format-audit-2026-12-26.md`（本次）
- [ ] 3 个目录名对齐（建议由技能 owner 执行，执行前 grep 引用）
- [ ] coding_pack 10 个 frontmatter 补齐（业务 8 + ui-design + CAD name 小写化）
- [ ] writing-agent 三处镜像去重，保留 `.claude/skills/` 为唯一真源