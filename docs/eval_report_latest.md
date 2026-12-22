# AmikaNG 评测报告（自动生成）

种子：[20261222, 20261223, 20261224, 20261225, 20261226, 20261227]；步数：400；评测样例：8

## 各臂汇总（均值±跨种子极差）

- A_selflm: params=142144 语料val=3.6990(±0.2503) 评测集loss=4.8463(±0.0837) top1=0.0787 墙钟=84.6s
- B_latent: params=390252 语料val=3.8871(±0.0911) 评测集loss=4.6514(±0.1291) top1=0.1129 墙钟=87.7s
- C_latent_v3: params=390252 语料val=3.8559(±0.0828) 评测集loss=4.6413(±0.0638) top1=0.1111 墙钟=83.8s

## 红线门槛

- gradcheck: executed=True passed=True max_rel_err=6.04e-06
- no_external_ml: executed=True passed=True 
- eval_neutrality: executed=True passed=True 
- memory_retention: executed=False passed=None 
- mm_alignment: executed=True passed=True 

## 配对差值（正=新臂更好；ci95 不含 0 才显著）

- B_latent_vs_A: mean=0.1948 ci95=[0.1156,0.2802] n=48 direction=improvement
- B_latent_vs_A_top1: mean=0.0342 ci95=[0.0162,0.0522] n=48 direction=improvement
- B_latent_vs_A_corpusval: mean=-0.1881 ci95=[-0.2783,-0.0851] n=6 direction=regression
- C_latent_v3_vs_A: mean=0.2049 ci95=[0.1197,0.2993] n=48 direction=improvement
- C_latent_v3_vs_A_top1: mean=0.0324 ci95=[0.0160,0.0492] n=48 direction=improvement
- C_latent_v3_vs_A_corpusval: mean=-0.1570 ci95=[-0.2465,-0.0466] n=6 direction=regression

## 多模态对齐（自研 InfoNCE 双塔；hit@1 越高越好）

- seed20261222 image: hit1 0.062 → 0.875 (Δ+0.812) loss 4.240→0.000
- seed20261222 audio: hit1 0.094 → 1.000 (Δ+0.906) loss 5.307→0.000
- seed20261223 image: hit1 0.062 → 1.000 (Δ+0.938) loss 4.633→0.000
- seed20261223 audio: hit1 0.031 → 1.000 (Δ+0.969) loss 6.899→0.000
- seed20261224 image: hit1 0.125 → 0.719 (Δ+0.594) loss 3.441→0.001
- seed20261224 audio: hit1 0.094 → 0.844 (Δ+0.750) loss 6.182→0.000
- seed20261225 image: hit1 0.094 → 0.750 (Δ+0.656) loss 3.588→0.000
- seed20261225 audio: hit1 0.094 → 1.000 (Δ+0.906) loss 7.280→0.000
- seed20261226 image: hit1 0.062 → 0.812 (Δ+0.750) loss 3.256→0.000
- seed20261226 audio: hit1 0.062 → 0.812 (Δ+0.750) loss 5.278→0.000
- seed20261227 image: hit1 0.031 → 0.844 (Δ+0.812) loss 5.456→0.001
- seed20261227 audio: hit1 0.062 → 1.000 (Δ+0.938) loss 7.815→0.000

## 准出结论

- release_ok=True
- 已证明的配对收益：['B_latent_vs_A', 'B_latent_vs_A_top1', 'C_latent_v3_vs_A', 'C_latent_v3_vs_A_top1']
- 已证明的配对劣化：['B_latent_vs_A_corpusval', 'C_latent_v3_vs_A_corpusval']
- 语料 val 更差的臂：['B_latent_vs_A_corpusval', 'C_latent_v3_vs_A_corpusval']
- 主核建议：keep_baseline_pending_scale
- 红线失败：无
- 未执行：['长上下文(>max_seq)评测', 'GPU/云侧吞吐评测']
