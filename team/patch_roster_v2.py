import json, shutil
from datetime import datetime
from pathlib import Path

P = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\roster.json")
shutil.copy(P, P.with_suffix(f".json.bak-{datetime.now():%m%d-%H%M}"))
d = json.loads(P.read_text(encoding="utf-8"))
ms = {m["id"]: m for m in d["members"]}

PRIMARY = "copilot"
CHAIN = ["deepseek-web-chat", "deepseek-web-reasoner", "amika-super-1",
         "deepseek-v4.1-flash-1214", "deepseek-v4-pro", "glm-5.3"]

# ① 主用通道改成包月免费通道；付费 API 退到队尾兜底
for m in d["members"]:
    m["model"] = PRIMARY
    m["code_model"] = PRIMARY
    m["model_fallbacks"] = list(CHAIN)
    m["fallback_note"] = ("2026-12-25：老板定调「付费 API 只是兜底」。主用通道改为 copilot（包月），"
                          "依次 deepseek 网页版 → 本机超模 → 付费 API；通道健康由 channel_health.py 每 45s 探活，"
                          "恢复即自动切回，无需手改。")

# ② 新岗位：开发线 2 人
new = [
    dict(id="zhushan", name="铸山", post="开发负责人（交付与发版）",
         model=PRIMARY, concurrent=["发版裁决", "交付质量否决"],
         style="只认能装、能跑、能回滚；交不出产物就等于没做完。",
         code_model=PRIMARY,
         duties=["量产交付与版本节奏", "发版清单与回滚演练",
                 "把研究与研发成果转成可安装产物", "端到端验收与发布把关"],
         perms=["code", "review", "git", "ci", "release", "deploy", "dispatch",
                "report", "issue", "github", "gui", "meet"],
         model_fallbacks=list(CHAIN), joined="2026-12-25"),
    dict(id="shiqu", name="石渠", post="开发工程师（安装包与客户端交付）",
         model=PRIMARY, concurrent=["安装包编译"],
         style="先跑通再说话，命令、产物、哈希一个不少。",
         code_model=PRIMARY,
         duties=["Inno Setup 安装包编译与签名", "一键安装/卸载脚本",
                 "客户端兼容与升级路径", "安装包从零安装自测"],
         perms=["code", "git", "ci", "release", "deploy", "report", "gui"],
         model_fallbacks=list(CHAIN), joined="2026-12-25"),
    # ③ 学术线：独立、自主、主动
    dict(id="guanlan", name="观澜", post="学术研究负责人",
         model=PRIMARY, concurrent=["学术选题", "证据分级"],
         style="没有出处的结论不写；先给证据等级，再给判断。",
         code_model=PRIMARY,
         duties=["论文扫描与选题（arXiv/OpenAlex 主动巡检）", "学术综述与技术报告",
                 "把论文思想映射到自研路线", "学术产出登记与引用核验"],
         perms=["code", "review", "train", "report", "dispatch", "academic",
                "paper", "dataset", "meet", "github"],
         model_fallbacks=list(CHAIN), joined="2026-12-25"),
    dict(id="xinhui", name="薪火", post="科研工程师（论文复现与实验）",
         model=PRIMARY, concurrent=["实验复现"],
         style="复现不复述：跑不出数字就不算复现。",
         code_model=PRIMARY,
         duties=["论文实验复现", "对照实验与消融", "复现结果登记与偏差归因",
                 "把复现结论交给研发落地"],
         perms=["code", "train", "dataset", "academic", "paper", "report"],
         model_fallbacks=list(CHAIN), joined="2026-12-25"),
    # ④ HR 增编：招聘专员
    dict(id="caiwei", name="采薇", post="招聘与编制专员（HR）",
         model=PRIMARY, concurrent=["招聘执行"],
         style="先把岗位缺口算清楚，再去要人；每个候选人都要有跟进记录。",
         code_model=PRIMARY,
         duties=["招聘画像与渠道执行", "简历筛选与面试安排", "编制缺口评估",
                 "入职/试用跟踪与台账"],
         perms=["hire", "dispatch", "report", "review", "roster", "meet"],
         model_fallbacks=list(CHAIN), joined="2026-12-25"),
]
for m in new:
    if m["id"] not in ms:
        d["members"].append(m)
        ms[m["id"]] = m

# ⑤ 权限补发：HR 拿到花名册权，学术岗拿到学术权
for mid, extra in {"zhiwei": ["roster", "academic_audit"],
                   "xuanpu": ["academic", "paper", "dataset"],
                   "songjian": ["academic", "paper"]}.items():
    if mid in ms:
        for p in extra:
            if p not in ms[mid]["perms"]:
                ms[mid]["perms"].append(p)

d["perm_grants"].append({
    "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    "by": "MainAgent（老板指令：增加开发岗、HR 主动履职、学术科研自主、下放权限）",
    "action": "grant_roles_v2",
    "new_members": [m["id"] for m in new],
    "grants": {"zhushan": "release/deploy/ci 发版权", "shiqu": "release/deploy 发版权",
               "guanlan": "academic/paper/dataset 学术权", "xinhui": "train/dataset 科研权",
               "caiwei": "hire/roster 招聘与编制权", "zhiwei": "roster 花名册权",
               "xuanpu": "academic/paper/dataset", "songjian": "academic/paper"},
    "note": "代码入库仍走 review 闸门；release 只出 draft；月费类支出仍需老板确认",
})
d["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
P.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

print("成员数:", len(d["members"]))
for m in d["members"]:
    print(f"  {m['id']:9s} {m['name']:4s} {m['post'][:22]:24s} model={m['model']:8s} perms={len(m['perms'])}")