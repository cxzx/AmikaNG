# AmikaNG 评测报告（自动生成）

种子：[20261222, 20261223, 20261224]；步数：120；评测样例：8

## 各臂汇总（均值±跨种子极差）

- A_selflm: params=142144 语料val=5.1029(±0.0756) 评测集loss=5.5216(±0.0990) top1=0.0157 墙钟=86.0s
- B_latent: params=390252 语料val=5.4492(±0.0391) 评测集loss=5.3719(±0.1651) top1=0.0416 墙钟=164.5s
- C_latent_v3: params=390252 语料val=5.4492(±0.0612) 评测集loss=5.3621(±0.1243) top1=0.0366 墙钟=200.2s

## 红线门槛

- gradcheck: executed=True passed=True max_rel_err=6.04e-06
- no_external_ml: executed=True passed=True 
- eval_neutrality: executed=True passed=True 

## 配对差值（正=新臂更好；ci95 不含 0 才显著）

- B_latent_vs_A: mean=0.1497 ci95=[0.0935,0.2064] n=24 direction=improvement
- C_latent_v3_vs_A: mean=0.1595 ci95=[0.1103,0.2129] n=24 direction=improvement
- B_latent_vs_A_top1: mean=0.0259 ci95=[0.0110,0.0421] n=24 direction=improvement
- B_latent_vs_A_corpusval: mean=-0.3464 ci95=[-0.4172,-0.2776] n=3 direction=regression（低功效,仅描述）
- C_latent_v3_vs_A_top1: mean=0.0208 ci95=[0.0041,0.0393] n=24 direction=improvement
- C_latent_v3_vs_A_corpusval: mean=-0.3463 ci95=[-0.3846,-0.2984] n=3 direction=regression（低功效,仅描述）

## 准出结论

- release_ok=True
- 已证明的配对收益：['B_latent_vs_A', 'C_latent_v3_vs_A', 'B_latent_vs_A_top1', 'C_latent_v3_vs_A_top1']
- 已证明的配对劣化：无
- 语料 val 更差的臂：['B_latent_vs_A_corpusval', 'C_latent_v3_vs_A_corpusval']
- 主核建议：keep_baseline_pending_scale
- 红线失败：无
- 未执行：['长上下文(>max_seq)评测', '多模态对齐任务评测', 'GPU/云侧吞吐评测']
