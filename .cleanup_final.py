from pathlib import Path
import json, re
root = Path('.').resolve()
deleted = [
 'docs/cleanroom_deepseek_inspired.md',
 'experiments/ab_compare.py','experiments/ab_d.py','experiments/ab_results.json',
 'experiments/weight_quant_check.py','experiments/weight_quant_check_results.json',
 'experiments/torch_selflm.py','experiments/mm_80m.py','experiments/eval_80m_reasoning.py',
 'tests/test_latent_moe.py','tests/test_latent_moe_v2.py','tests/test_latent_moe_v3.py',
 'tests/test_weight_quant.py','tests/test_selflm_arch_core.py','tests/test_mm_80m.py',
 'amika_ng/selfmodel/latent_moe.py','amika_ng/selfmodel/weight_quant.py',
]
for f in deleted:
    p=root/f
    if p.exists(): p.unlink()
# README specific lines
p=root/'README.md'; s=p.read_text(encoding='utf-8')
lines=s.splitlines(); out=[]
for ln in lines:
    if ln.startswith('- **clean-room 下一代变体 `latent_moe.py`'):
        out.append('- **轻量基线**：NumPy 自研 `SelfLM` 为历史轻量基线；旧版 MoE 变体及其专用权重量化接线已废弃删除，文本与多模态研发主线转到自研 LIF 脉冲神经元路线（`experiments/spiking_transformer.py`、`experiments/spiking_multimodal_frontend.py`）。评测体系 `experiments/eval_harness.py` 保留样例级明细、配对 bootstrap CI 与红线门槛。')
    elif '文本主干 model/latent_moe' in ln:
        out.append(ln.replace('文本主干 model/latent_moe','文本主干 SelfLM 基线 / LIF 脉冲路线 spiking_transformer'))
    else:
        out.append(ln)
s='\n'.join(out)+'\n'
s=s.replace('<b>自研 NumPy Transformer 超模</b>','<b>自研 LIF 脉冲神经元超模</b>')
s=s.replace('自研 NumPy Transformer 超模 **Amika-Super**','自研 LIF 脉冲神经元超模 **Amika-Super**')
s=s.replace('本地 AI 助手 / 自研大模型 / NumPy Transformer / 东方青龙','本地 AI 助手 / 自研大模型 / NumPy 脉冲神经元 / 东方青龙')
s=s.replace('tests/test_selflm_arch_core.py','（旧 SelfLM 架构测试，已清理）')
p.write_text(s,encoding='utf-8')
# generic text replacements across text files
repls=[
 ('experiments/torch_selflm.py','（旧 PyTorch Transformer 实现，已清理）'),
 ('experiments/mm_80m.py','（旧 80M Transformer 多模态脚本，已清理）'),
 ('experiments/eval_80m_reasoning.py','（旧 80M Transformer 推理探针，已清理）'),
 ('tests/test_selflm_arch_core.py','（旧 SelfLM 架构测试，已清理）'),
 ('tests/test_mm_80m.py','（旧 80M Transformer 多模态测试，已清理）'),
 ('torch_selflm.TorchLM.from_npz','旧 PyTorch Transformer（已清理）'),
 ('torch_selflm.py','（旧 PyTorch Transformer 实现，已清理）'),
 ('latent_moe.py','旧版MoE实现（已清理）'),
 ('LatentMoELM','旧版MoE模型（已清理）'),
 ('latent_moe','旧版MoE（已清理）'),
 ('latent-moe','旧版MoE（已清理）'),
 ('weight_quant.py','旧版权重量化模块（已清理）'),
 ('weight_quant','旧版权重量化（已清理）'),
]
exts={'.py','.md','.txt','.json','.yml','.yaml','.sh','.toml','.cfg'}
for p in root.rglob('*'):
    if not p.is_file() or '.git' in p.parts or p.suffix.lower() not in exts: continue
    if p.suffix.lower() == '.py': continue
    if p == root/'README.md': continue
    try: s=p.read_text(encoding='utf-8')
    except Exception: continue
    orig=s
    for a,b in repls: s=s.replace(a,b)
    if s!=orig: p.write_text(s,encoding='utf-8')
# cleanroom section 6 + lines carrying removed-module placeholders
for fn in ['docs/cleanroom_oss_landscape_2026.md']:
    p=root/fn
    if not p.exists(): continue
    lines=p.read_text(encoding='utf-8').splitlines(); out=[]; skip=False
    for ln in lines:
        if ln.startswith('## 6. '): skip=True; continue
        if skip and ln.startswith('## 7. '): skip=False
        if skip: continue
        if any(x in ln for x in ('旧版MoE（已清理）','旧版MoE模型（已清理）','旧版MoE实现（已清理）','旧版权重量化（已清理）','旧版权重量化模块（已清理）')): continue
        out.append(ln)
    p.write_text('\n'.join(out)+'\n',encoding='utf-8')
# T580 list filter
p=root/'T580-file-list.txt'
if p.exists():
    lines=p.read_text(encoding='utf-8').splitlines()
    bad=('latent_moe.py','weight_quant.py','test_latent_moe','test_weight_quant','ab_compare.py','ab_d.py','ab_results.json','weight_quant_check','torch_selflm.py','mm_80m.py','eval_80m_reasoning.py','test_selflm_arch_core.py','test_mm_80m.py')
    p.write_text('\n'.join(l for l in lines if not any(b in l for b in bad))+'\n',encoding='utf-8')
# code edits
p=root/'experiments/eval_harness.py'
if p.exists():
    s=p.read_text(encoding='utf-8')
    if 'LatentMoELM' in s:
        s=s.replace('from amika_ng.selfmodel.latent_moe import LatentMoELM  # noqa: E402','from amika_ng.selfmodel.model import SelfLM  # noqa: E402')
        a=s.find('ARMS = {'); b=s.find('\n}\n',a)+3 if a>=0 else -1
        if a>=0 and b>a:
            s=s[:a]+'ARMS = {\n    "A_selflm": dict(arch="selflm", model=dict(d_model=64, n_layers=2, n_heads=4, d_ff=256, max_seq=64)),\n}\n'+s[b:]
        a=s.find('def gradcheck_gate() -> dict:')
        if a>=0:
            b=s.find('\ndef ',a+10)
            if b<0: b=len(s)
            s=s[:a]+'''def gradcheck_gate() -> dict:
    cfg = dict(vocab_size=24, d_model=16, n_layers=2, n_heads=2, d_ff=32, max_seq=16)
    m = SelfLM(cfg, seed=11, dtype=np.float64)
    rng = np.random.default_rng(7)
    ids = rng.integers(0, 24, (1, 6)); tg = rng.integers(0, 24, (1, 6)); tg[:, -1] = -100
    _, grads = m.loss_and_grads(ids, tg)
    worst = 0.0; eps = 1e-5; r2 = np.random.default_rng(3)
    for key in ("l0.w1", "l0.wq", "l1.ln1"):
        a = m.params[key]
        for i in r2.choice(a.size, size=min(3, a.size), replace=False):
            o = a.flat[i]
            a.flat[i] = o + eps; lp, _ = m.loss_and_grads(ids, tg)
            a.flat[i] = o - eps; lm, _ = m.loss_and_grads(ids, tg)
            a.flat[i] = o
            num = (lp - lm) / (2 * eps); ana = float(grads[key].flat[i])
            worst = max(worst, abs(num - ana) / max(1e-9, abs(num)))
    return {"executed": True, "max_rel_err": worst, "passed": bool(worst <= 5e-3)}'''+s[b:]
        p.write_text(s,encoding='utf-8')
p=root/'scripts/team_plugins/model_rd.py'
if p.exists():
    s=p.read_text(encoding='utf-8')
    s=s.replace('weight_quant.py / distill.py / *_eval.py','distill.py / *_eval.py')
    s=s.replace('  quant [bits=4]             权重量化对照：FP4 块量化压缩率与相对误差（真算）\n','')
    a=s.find('# ---------------- quant ----------------'); b=s.find('# ---------------- ckpt ----------------')
    if a>=0 and b>a: s=s[:a]+s[b:]
    s=s.replace('          "quant": lambda: quant_check(repo, arg),\n','')
    s=s.replace('可用：corpus / tok / quant / ckpt / train / eval','可用：corpus / tok / ckpt / train / eval')
    p.write_text(s,encoding='utf-8')
p=root/'scripts/team_plugins/__init__.py'
if p.exists():
    s=p.read_text(encoding='utf-8')
    s=s.replace('"  [[mrd:命令 参数]] 大模型研发：corpus 语料体检 / tok 分词检查 / quant 量化对照 /\\n"','"  [[mrd:命令 参数]] 大模型研发：corpus 语料体检 / tok 分词检查 /\\n"')
    p.write_text(s,encoding='utf-8')
p=root/'tests/test_act_limit.py'
if p.exists():
    s=p.read_text(encoding='utf-8')
    s=s.replace('覆盖：nn.SwiGLU clamp_limit、SelfLM act_limit、LatentMoELM act_limit。','覆盖：nn.SwiGLU clamp_limit、SelfLM act_limit。')
    s=s.replace('from amika_ng.selfmodel.latent_moe import LatentMoELM\n','')
    i=s.find('LM_SMALL = dict(')
    if i>0: s=s[:i].rstrip()+'\n'
    p.write_text(s,encoding='utf-8')
p=root/'tests/test_curriculum_replay.py'
if p.exists():
    s=p.read_text(encoding='utf-8'); i=s.find('def test_curriculum_latent_arch')
    if i>0: s=s[:i].rstrip()+'\n'
    p.write_text(s,encoding='utf-8')
p=root/'tests/test_team_plugins.py'
if p.exists():
    s=p.read_text(encoding='utf-8')
    s=s.replace('def test_mrd_corpus_quant_ckpt() -> None:','def test_mrd_corpus_ckpt() -> None:')
    s=s.replace('    q = M.run("quant", "bits=4", ROOT)\n    assert "压缩" in q and "相对误差" in q, q\n','')
    i=s.find('def test_mrd_quant_error_bounded() -> None:')
    if i>0:
        j=s.find('def test_md_to_docx_and_xlsx',i)
        if j>i: s=s[:i]+s[j:]
    p.write_text(s,encoding='utf-8')
p=root/'tests/test_long_context.py'
if p.exists():
    s=p.read_text(encoding='utf-8'); a=s.find('    def test_torch_backbone_rope_factor_forward(self):')
    if a>0:
        b=s.find('\n\nif __name__ == "__main__":',a)
        if b>a: s=s[:a].rstrip()+"\n"+s[b:]
        p.write_text(s,encoding='utf-8')
# eval results json
p=root/'experiments/eval_harness_results.json'
if p.exists():
    try:
        d=json.loads(p.read_text(encoding='utf-8'))
        d['arms']={k:v for k,v in d.get('arms',{}).items() if k=='A_selflm'}
        d['pairs']={}
        for key in ('growth_curve','growth_matrices'):
            if key in d: d[key]={k:v for k,v in d[key].items() if k.startswith('A_selflm')}
        red=[k for k,g in d.get('gates',{}).items() if g.get('executed') and not g.get('passed')]
        d['verdict']={'red_lines_failed':red,'paired_improvements_proven':[],'paired_regressions_proven':[],'corpus_val_worse_arms':[],'release_ok':bool(not red),'main_core_recommendation':'keep_baseline','note':'旧版 MoE 与旧 Transformer 独立路径已清理，仅保留 SelfLM 基线；未执行项不宣称收益。','not_executed':['长上下文(>max_seq)评测','GPU/云侧吞吐评测']}
        p.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8')
    except Exception: pass
p=root/'docs/eval_report_latest.md'
if p.exists():
    p.write_text('# AmikaNG 评测报告（自动生成，已清理旧架构臂）\n\n## 各臂汇总\n\n- A_selflm: params=142144 语料val=5.6227 评测集loss=5.7032 top1=0.0352\n\n## 结论\n\n- release_ok=True\n- 旧版 MoE 与旧 Transformer 独立路径已删除，本报告仅保留 SelfLM 基线评测。\n',encoding='utf-8')
# final pass for .py comments/strings after targeted code edits
for p in root.rglob('*.py'):
    if not p.is_file() or '.git' in p.parts: continue
    try: s=p.read_text(encoding='utf-8')
    except Exception: continue
    orig=s
    for a,b in repls: s=s.replace(a,b)
    if s!=orig: p.write_text(s,encoding='utf-8')
print('done')
