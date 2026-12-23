# AmikaNG 评测报告（自动生成）

种子：[20261222]；步数：40；评测样例：8

## 各臂汇总（均值±跨种子极差）

- A_selflm: params=142144 语料val=5.6227(±0.0000) 评测集loss=5.7032(±0.0000) top1=0.0352 墙钟=39.2s
- B_latent: params=390252 语料val=6.1702(±0.0000) 评测集loss=5.6665(±0.0000) top1=0.0352 墙钟=67.3s
- C_latent_v3: params=390252 语料val=6.1622(±0.0000) 评测集loss=5.6791(±0.0000) top1=0.0117 墙钟=70.8s

## 红线门槛

- gradcheck: executed=True passed=True max_rel_err=6.04e-06
- no_external_ml: executed=True passed=True 
- eval_neutrality: executed=True passed=True 
- memory_retention: executed=True passed=True 
- mm_alignment: executed=True passed=True 

## 配对差值（正=新臂更好；ci95 不含 0 才显著）

- B_latent_vs_A: mean=0.0367 ci95=[-0.0206,0.0877] n=8 direction=ns
- B_latent_vs_A_top1: mean=0.0000 ci95=[0.0000,0.0000] n=8 direction=ns
- B_latent_vs_A_corpusval: mean=-0.5475 ci95=[-0.5475,-0.5475] n=1 direction=regression（低功效,仅描述）
- C_latent_v3_vs_A: mean=0.0242 ci95=[-0.0132,0.0603] n=8 direction=ns
- C_latent_v3_vs_A_top1: mean=-0.0235 ci95=[-0.0513,0.0000] n=8 direction=ns
- C_latent_v3_vs_A_corpusval: mean=-0.5394 ci95=[-0.5394,-0.5394] n=1 direction=regression（低功效,仅描述）

## 成长曲线（课程学习+回放；eval/ret 越低越好）

- A_selflm seed20261222: s10:6.422/ret6.218 → s20:6.188/ret5.907 → s30:5.828/ret5.567 → s40:5.703/ret5.282
- B_latent seed20261222: s10:6.450/ret6.211 → s20:6.122/ret6.041 → s30:5.808/ret5.271 → s40:5.678/ret5.115
- C_latent_v3 seed20261222: s10:6.453/ret6.206 → s20:6.112/ret5.820 → s30:5.838/ret5.304 → s40:5.679/ret5.128

## 成长阶段×任务矩阵与迁移指标（top1 越高越好）

- A_selflm:s20261222: tasks=['eval', 'retention'] steps=[10, 40] matrix=[0.025,0.281] / [0.035,0.000] bwt=0.010657051282051286 forgetting=0.0
- B_latent:s20261222: tasks=['eval', 'retention'] steps=[10, 40] matrix=[0.034,0.281] / [0.021,0.000] bwt=-0.01297696504311946 forgetting=0.01297696504311946
- C_latent_v3:s20261222: tasks=['eval', 'retention'] steps=[10, 40] matrix=[0.034,0.281] / [0.012,0.000] bwt=-0.022592349658504075 forgetting=0.022592349658504075

## 多模态对齐（自研 InfoNCE 双塔；hit@1 越高越好）

- seed20261222 image: hit1 0.062 → 0.875 (Δ+0.812) loss 4.240→0.000
- seed20261222 audio: hit1 0.094 → 1.000 (Δ+0.906) loss 5.307→0.000

## 准出结论

- release_ok=True
- 已证明的配对收益：无（不宣称收益）
- 已证明的配对劣化：无
- 语料 val 更差的臂：['B_latent_vs_A_corpusval', 'C_latent_v3_vs_A_corpusval']
- 主核建议：keep_baseline_pending_scale
- 红线失败：无
- 未执行：['长上下文(>max_seq)评测', 'GPU/云侧吞吐评测']
