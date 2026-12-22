# AmikaNG 评测报告（自动生成）

种子：[20261222, 20261223, 20261224]；步数：120；评测样例：8

## 各臂汇总（均值±跨种子极差）

- A_selflm: params=142144 语料val=5.0089(±0.0260) 评测集loss=5.4569(±0.0456) top1=0.0287 墙钟=51.7s
- B_latent: params=390252 语料val=5.4833(±0.0319) 评测集loss=5.3757(±0.0405) top1=0.0309 墙钟=95.5s
- C_latent_v3: params=390252 语料val=5.4832(±0.0386) 评测集loss=5.3592(±0.0183) top1=0.0357 墙钟=103.5s

## 红线门槛

- gradcheck: executed=True passed=True max_rel_err=6.04e-06
- no_external_ml: executed=True passed=True 
- eval_neutrality: executed=True passed=True 
- memory_retention: executed=True passed=True 
- mm_alignment: executed=True passed=True 

## 配对差值（正=新臂更好；ci95 不含 0 才显著）

- B_latent_vs_A: mean=0.0812 ci95=[0.0270,0.1399] n=24 direction=improvement
- B_latent_vs_A_top1: mean=0.0022 ci95=[-0.0153,0.0201] n=24 direction=ns
- B_latent_vs_A_corpusval: mean=-0.4744 ci95=[-0.5035,-0.4414] n=3 direction=regression（低功效,仅描述）
- C_latent_v3_vs_A: mean=0.0977 ci95=[0.0360,0.1609] n=24 direction=improvement
- C_latent_v3_vs_A_top1: mean=0.0070 ci95=[-0.0146,0.0277] n=24 direction=ns
- C_latent_v3_vs_A_corpusval: mean=-0.4743 ci95=[-0.5111,-0.4394] n=3 direction=regression（低功效,仅描述）

## 成长曲线（课程学习+回放；eval/ret 越低越好）

- A_selflm seed20261222: s30:6.248/ret5.628 → s60:5.761/ret5.133 → s90:5.573/ret5.060 → s120:5.407/ret5.015
- A_selflm seed20261223: s30:5.963/ret5.604 → s60:5.853/ret5.009 → s90:5.508/ret4.871 → s120:5.466/ret4.921
- A_selflm seed20261224: s30:6.847/ret6.850 → s60:5.769/ret5.302 → s90:5.599/ret4.894 → s120:5.498/ret4.762
- B_latent seed20261222: s30:5.874/ret5.257 → s60:5.691/ret4.780 → s90:5.436/ret4.784 → s120:5.327/ret4.656
- B_latent seed20261223: s30:5.800/ret5.225 → s60:5.636/ret4.898 → s90:5.490/ret4.707 → s120:5.396/ret4.701
- B_latent seed20261224: s30:5.839/ret5.361 → s60:5.742/ret4.715 → s90:5.501/ret4.268 → s120:5.402/ret4.213
- C_latent_v3 seed20261222: s30:5.878/ret5.299 → s60:5.718/ret4.748 → s90:5.462/ret4.685 → s120:5.367/ret4.673
- C_latent_v3 seed20261223: s30:5.805/ret5.197 → s60:5.664/ret4.865 → s90:5.468/ret4.685 → s120:5.358/ret4.771
- C_latent_v3 seed20261224: s30:5.853/ret5.307 → s60:5.698/ret4.578 → s90:5.520/ret4.373 → s120:5.385/ret4.280

## 多模态对齐（自研 InfoNCE 双塔；hit@1 越高越好）

- seed20261222 image: hit1 0.062 → 0.875 (Δ+0.812) loss 4.240→0.000
- seed20261222 audio: hit1 0.094 → 1.000 (Δ+0.906) loss 5.307→0.000
- seed20261223 image: hit1 0.062 → 1.000 (Δ+0.938) loss 4.633→0.000
- seed20261223 audio: hit1 0.031 → 1.000 (Δ+0.969) loss 6.899→0.000
- seed20261224 image: hit1 0.125 → 0.719 (Δ+0.594) loss 3.441→0.001
- seed20261224 audio: hit1 0.094 → 0.844 (Δ+0.750) loss 6.182→0.000

## 准出结论

- release_ok=True
- 已证明的配对收益：['B_latent_vs_A', 'C_latent_v3_vs_A']
- 已证明的配对劣化：无
- 语料 val 更差的臂：['B_latent_vs_A_corpusval', 'C_latent_v3_vs_A_corpusval']
- 主核建议：keep_baseline_pending_scale
- 红线失败：无
- 未执行：['长上下文(>max_seq)评测', 'GPU/云侧吞吐评测']
