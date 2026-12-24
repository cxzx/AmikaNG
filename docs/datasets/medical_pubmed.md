# PubMed 英文医学文摘语料（AmikaNG）

面向中文/英文医学领域训练的**开放元数据 + 摘要**集合，取自 NCBI PubMed 公共接口。

## 内容

- 记录数：**1782**（唯一 PMID 1782，重复 0）
- 主题分档：acupuncture 140、chinese_herbal 140、clinical_guideline 182、emergency_medicine 150、internal_medicine 204、nursing_care 209、oncology 73、pharmacology 209、radiology 178、surgery 199、tcm_general 98
- 期刊数：732
- 时间跨度：2013 – 2026
- MeSH 主题词覆盖率：**97.9%**
- 摘要字符数：p50 = 1631，p90 = 2517，最长 = 8148
- 空摘要：0

## 字段

| 字段 | 说明 |
|---|---|
| `pmid` | PubMed 唯一编号 |
| `title` | 标题 |
| `abstract` | 摘要（纯文本，去标签） |
| `journal` | 期刊名 |
| `year` | 发表年份 |
| `mesh` | MeSH 主题词数组 |
| `lang` | 语言，固定 `en` |
| `source` | 来源，固定 `PubMed` |
| `license` | 许可标记，`NCBI-public-abstract` |
| `ai_generated` | 是否 AI 生成，固定 `false` |
| `topic` | 抓取主题分档 |

## 来源与许可

数据经 NCBI E-utilities（`esearch` / `efetch`）公开接口获取，**仅含元数据与摘要**，不含论文正文、图表与补充材料。
摘要版权归原作者与出版方，这里按学术研究用途的合理引用发布；如需正文请回到 PubMed 或出版方获取授权。
转载/再分发前请自行确认目标用途是否落在合理使用范围内。

## 不能用来做什么

- **不能作为临床诊断或用药依据**；模型输出必须带“非医学建议”声明；
- 不含患者个体数据，也不得把外部病历数据混入本集；
- 不能当作“某疗法有效/无效”的证据来源——摘要只代表作者观点，不代表结论已确立。

## 复现

```bash
python scripts/fetch_pubmed_corpus.py --per-topic 150
python scripts/build_medical_dataset.py --src data/medical/en --stage build/kaggle/medical-pubmed-en
```

抓取端做了三件事：只取摘要、按 PMID 去重、断点续跑（中断不重抓）。

生成时间：2026-12-24 04:18 +0300
