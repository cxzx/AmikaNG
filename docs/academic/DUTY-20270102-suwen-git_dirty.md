# DUTY-20270102-suwen 岗位探针巡检报告（git_dirty / 综述与技术报告）

## 0. 结论与指令冲突说明

- **本轮结论：git_dirty 探针真实输出「未验证·待执行」，不能对 6 个仓库给出 PASS 或 FAIL 结论。** 本报告不引用、不复制任何历史 DUTY 巡检报告充当证据。
- **指令冲突（按团队事实库既定口径处理）**：L1 前段要求「必须执行本轮探针并贴真实输出」，末段【纯模型推理服务】又规定「本次只做一次推理……不要写 [[read:]]/[[shell:]]/[[grep:]] 等工具标签」。两者同属 L1，本轮按更具体的末段单次推理约束执行；因此下列探针命令只照贴原文，输出如实标「未验证·待执行」，不伪造结果。
- 证据分级采用 `team/role_skills.py` 通用底座口径（快照 L65–L72 附近，具体行号以全文复核为准；规则原文为 A=有路径/命令/日志，B=有数字没出处，C=裸断言）：
  - **A（只读源码快照可核对）**：下文引用的 `role_skills.py`、`git_dirty.py` 静态代码事实。
  - **推断（未实测）**：由代码静态行为推导出的风险，均已显式标注。
  - **未验证**：探针运行结果、规范路径脚本是否存在、S25/S28 原书页码。

## 一、岗位使命

按 `role_skills.py` 快照 L8–L11 的目标与本轮 L1 岗位技能卡，做全流程学术检索与证据分级：写综述先有证据账，不做二手转述；本轮以「综述与技术报告」组织巡检证据（主题聚类 / 时间线 / 方法对比 / 共识与争议 / 空白转问题），并落实「一手来源与引用审计」的出处核查。

## 二、检查范围

1. 探针代码快照：`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py`（本轮 L1 注入全文，2040 字；仅作代码证据，不作历史巡检结论）。
2. 岗位技能层快照：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`（本轮 L1 仅注入前 11000 字；`PROFILES["suwen"]` 段未出现在快照中，相关行号标「待核实」）。
3. 仓库范围（依据 `git_dirty.py` L17–L24 与 L1 任务描述）：
   - `D:\AmikaNG`
   - `D:\AmikaRepos\AmikaCore`
   - `D:\AmikaRepos\AmikaQinglong`
   - `D:\AmikaRepos\AmikaTeam`
   - `D:\AmikaRepos\AmikaAssistant`
   - `D:\AmikaRepos\AmikaDSH`

### 本轮应执行但未执行的命令（输出均为「未验证·待执行」）

1. git_dirty 探针（直接运行本轮快照对应脚本）：
   `& "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe" "C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py" --json`
   预期真实输出：6 个仓的 JSON 数组及退出码（通过线为 `git status --porcelain` 0 行，见 `git_dirty.py` L8、L36–L41、L60）。**实际输出：未验证·待执行；实际退出码：未验证。**
2. 规范路径核对（相对仓库根）：
   `git ls-files --error-unmatch team/probes/git_dirty.py`
   **实际输出：未验证·待执行。**
3. 岗位技能卡核对（工作目录 `C:\Users\Terry\DoubaoWork\AmikaTest\team`）：
   `& "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe" role_skills.py show suwen`
   **实际输出：未验证·待执行。**

## 三、证据

### 3.1 已核对的源码事实（证据等级 A，仅限静态快照）

- `git_dirty.py` L17–L24：硬编码检查 `D:\AmikaNG` 与 5 个拆分仓，符合 2026-12-28 拆分后的检查范围。
- `git_dirty.py` L30–L33：实际调用 `git -C <repo> status --porcelain`，未传 `-z`、`--untracked-files=all` 或 `--ignore-submodules` 参数。
- `git_dirty.py` L35、L37–L41：git 执行异常、超时或非零退出码均返回 `pass: False`，不会把报错静默判为清洁。
- `git_dirty.py` L48–L60：支持文本与 `--json` 两种输出；只有所有仓 `pass` 才返回退出码 0。空 `results` 不在硬编码调用路径中出现（L48 固定遍历 `REPOS`）。
- 探针快照路径位于 `team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py`，而其自身用法说明（L5–L6）写的是相对路径 `python team/probes/git_dirty.py`。
- `role_skills.py` L14–L15：提供 `show <id>` 命令行入口。
- `role_skills.py` L8–L11：声明技能方法提炼自 29 份 PDF，并规定每条技能写来源编号 S01–S29、方法、步骤、验收等字段。
- `role_skills.py` L34–L47：`SOURCES` 将编号映射到 PDF 简称；其中 S25 对应「大规模语言模型：从理论到实践」（L44），S28 对应「NLP白皮书与发展现状」（L45），未在该字典中给出作者、出版年、版次或页码。L34 注释指向汇总文档 `docs/团队资料研读-29份PDF-方法与团队改进-2026-12-28.md`。

### 3.2 综述结构盘点（按「综述与技术报告」技能组织）

- **主题聚类**：证据聚成两类——①仓库工作区清洁度（`git_dirty.py` 的 porcelain 判定）；②技能方法与文献出处的可追溯性（`role_skills.py` 的 S 编号映射）。
- **时间线**：2026-12-28 仓库拆分及岗位技能层定稿（`role_skills.py` L2；任务描述拆分口径）→ 本轮 2027-01-02 巡检要求重新跑 `git_dirty` 与 `show suwen`（L1）。
- **方法对比**：工作区清洁度是布尔门（porcelain 是否为空），综述/引用审计是逐断言追溯门（原文、数字、页码）；前者 PASS 不能推出后者 PASS。
- **共识与争议**：共识是「命令报错不得静默通过」（`git_dirty.py` L34–L40 已落实）；争议是本轮 L1 内「必须执行探针」与「禁工具标签单次交付」互相冲突，当前以末段约束处理，导致运行证据仍空缺。
- **空白转成问题**：
  - Q1：6 个仓库当前 porcelain 的真实行数与退出码是多少？（未验证，需执行第 2 节命令 1）
  - Q2：仓库根 `team/probes/git_dirty.py` 是否已被 Git 跟踪，且与 outbox 快照一致？（未验证，需执行命令 2 并 diff）
  - Q3：S25、S28 在「综述与技术报告」技能中的具体原书章节/页码是什么？（未拿到原文页码，需读汇总文档与原 PDF）

## 四、问题清单（1–3 个，含路径与行号）

### 问题 1：本轮探针真实运行证据缺失，且已见脚本位于 outbox 快照路径

- **证据**：本轮注入的 `git_dirty.py` 完整路径为 `C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py`，而其 L5 写的运行路径是 `python team/probes/git_dirty.py`；第 2 节命令 1、2 的真实输出均为「未验证·待执行」。
- **影响**：不能判断 6 仓工作区是否清洁，也不能直接假定 outbox 副本与仓库内正式脚本一致。
- **状态**：快照位置与 L5 文本为已核对事实（A）；规范路径脚本是否存在、仓库是否脏，均为未验证。

### 问题 2：`git status --porcelain` 输出未做机器稳定编码与未跟踪文件全展开

- **证据**：`git_dirty.py` L31 仅传 `["git", "-C", repo, "status", "--porcelain"]`；L36 按行过滤；L57–L58 原样逐行打印 `dirty`。
- **影响（推断，未实测）**：该写法不影响「空/非空」的 PASS/FAIL 门，但当 `core.quotepath` 为默认配置且存在非 ASCII 文件名时，porcelain v1 可能输出带引号的转义路径；未跟踪目录默认也可能折叠成单条目。结果是判脏仍有效，但人工定位脏文件和直接做路径集合比对会多出解释成本。
- **待核实**：本机各仓 `git config core.quotepath` 与真实 dirty 条目格式（未验证）。

### 问题 3：技能来源只到 PDF 简称，综述引用尚不能核对到原书页码

- **证据**：`role_skills.py` L34–L47 的 `SOURCES` 只有简称（S25、S28 见 L44–L45），L8 声明提炼自 PDF，但快照中未附作者/年份/页码；L1 给出本轮技能来源为「NLP白皮书与发展现状、大规模语言模型：从理论到实践」。S25/S28 原书页码目前「未拿到」。
- **影响**：按「一手来源与引用审计」标准，方法思想可追溯到内部编号 S25/S28，但还不能满足外部文献级的页码/章节核验；不能编造页码补齐。
- **状态**：编号与简称映射为 A；页码缺失为「未拿到」；不据此断言原 PDF 内容有误。

## 五、下一步动作（最小改进行动，按优先级）

1. **先补真实探针闭环（不改代码）**：由具备本轮 shell 往返的执行轮依次运行第 2 节命令 1–3，将命令原文、stdout、stderr、退出码与执行时间原样追加到本报告「证据」节；只有拿到真实输出后才填写各仓 PASS/FAIL。
2. **核对正式探针与 outbox 快照一致性（最小核对动作）**：若命令 2 成功，运行 `git diff --no-index -- team/probes/git_dirty.py "C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py"`（退出码 0 为一致，1 为有差异）；本轮不盲改未读取的 `team/probes/git_dirty.py`。
3. **若后续确认需要提升脏文件可读性（推断方案，未实施）**：先读取正式 `team/probes/git_dirty.py` 及其测试，再评估在 `git_dirty.py` L31 增加 `--untracked-files=all`、输出层做路径规范化，并配套单元测试；不在本轮盲写代码。
4. **补引用账页码**：读取 `docs/团队资料研读-29份PDF-方法与团队改进-2026-12-28.md`（路径出处：`role_skills.py` L34）与 S25/S28 原 PDF，登记书名/作者或机构/年份/章节/页码；找不到的条目继续标「未拿到」。

## 六、自检结果

- **结构完整**：含岗位使命、检查范围、证据、问题清单、下一步动作、自检结果，并按主题聚类/时间线/方法对比/共识与争议/空白转问题盘点（已做）。
- **引用与断言对齐**：代码行号均来自本轮注入快照；探针运行结果未写成 PASS/FAIL，未引用历史 DUTY 报告（已核对）。
- **空白转成问题**：Q1–Q3 均对应具体命令或文献核对动作（已做）。
- **区分已核对/推断/未验证**：静态代码事实=已核对（A）；porcelain 路径转义与目录折叠影响=推断（未实测）；探针输出、正式脚本存在性、S25/S28 页码=未验证/未拿到。
- **本轮是否改代码**：否。原因是不在缺少正式文件快照与测试上下文时盲改探针；最小改进先闭合命令证据。
- **技能使用与成稿改前改后差异**：本轮使用岗位技能「综述与技术报告」及通用底座「事实核查与幻觉分型」，未声称使用未读取全文的 Humanizer-zh 或 academic-humanizer。相对改前（只有任务参数、未运行命令与分散代码快照）：
  1. 改前只有 `git_dirty` 名称；改后按 6 仓范围和 PASS/FAIL 判据聚类，并给出可直接执行的命令。
  2. 改前 S25/S28 只是来源标签；改后区分了「编号映射已核对（A）」与「原书页码未拿到」。
  3. 改前证据空白容易被误写成仓库健康结论；改后全部收敛为 Q1–Q3 和「未验证·待执行」，未给仓库健康下 PASS 结论。
