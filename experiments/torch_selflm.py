# -*- coding: utf-8 -*-
"""本地 PyTorch 加速训练器：结构与运行时 SelfLM 对齐，训练后导出 .npz 供纯 NumPy 推理。"""
from __future__ import annotations
import math, json
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

class Block(nn.Module):
    def __init__(self, d, ff, heads, eps=1e-5):
        super().__init__()
        self.d=d; self.h=heads; self.dh=d//heads; self.kv=heads//2; self.eps=eps
        self.ln1=nn.RMSNorm(d, eps=eps); self.ln2=nn.RMSNorm(d, eps=eps)
        self.wq=nn.Linear(d,d,bias=False); self.wk=nn.Linear(d,self.kv*self.dh,bias=False)
        self.wv=nn.Linear(d,self.kv*self.dh,bias=False); self.wo=nn.Linear(d,d,bias=False)
        self.w1=nn.Linear(d,ff,bias=False); self.wg=nn.Linear(d,ff,bias=False); self.w2=nn.Linear(ff,d,bias=False)
    def _rope(self,x,cos,sin):
        h=x.shape[-1]//2; x1,x2=x[...,:h],x[...,h:]
        return torch.cat([x1*cos-x2*sin,x1*sin+x2*cos],dim=-1)
    def forward(self,x,cos,sin):
        B,T,D=x.shape; H=self.h; Dh=self.dh; kv=self.kv
        h=self.ln1(x)
        q=self.wq(h).view(B,T,H,Dh).transpose(1,2)
        k=self.wk(h).view(B,T,kv,Dh).transpose(1,2)
        v=self.wv(h).view(B,T,kv,Dh).transpose(1,2)
        q=self._rope(q,cos,sin); k=self._rope(k,cos,sin)
        rep=H//kv; k=k.repeat_interleave(rep,dim=1); v=v.repeat_interleave(rep,dim=1)
        y=F.scaled_dot_product_attention(q,k,v,is_causal=True,dropout_p=0.0)
        y=y.transpose(1,2).reshape(B,T,D); x=x+self.wo(y)
        h2=self.ln2(x); x=x+self.w2(F.silu(self.w1(h2))*self.wg(h2))
        return x

class TorchLM(nn.Module):
    def __init__(self, V=860, d=384, L=6, ff=1024, heads=8, max_seq=320, rope_base=10000.0, rope_factor=1.0):
        super().__init__()
        self.cfg=dict(vocab_size=V,d_model=d,n_layers=L,n_heads=heads,d_ff=ff,max_seq=max_seq,rope_base=rope_base,rope_factor=float(rope_factor),eps=1e-5)
        self.wte=nn.Embedding(V,d)
        self.blocks=nn.ModuleList([Block(d,ff,heads) for _ in range(L)])
        self.lnf=nn.RMSNorm(d,eps=1e-5)
    def _rope_tables(self,T,device):
        Dh=self.cfg['d_model']//self.cfg['n_heads']; half=Dh//2
        inv=1.0/(self.cfg['rope_base']**(torch.arange(0,half,device=device,dtype=torch.float32)*2.0/Dh))
        pos=(torch.arange(T,device=device,dtype=torch.float32)/max(1e-6,float(self.cfg.get('rope_factor',1.0))))[:,None]
        ang=pos*inv[None,:]
        return ang.cos()[None,None],ang.sin()[None,None]
    def forward(self,ids):
        cos,sin=self._rope_tables(ids.shape[1],ids.device)
        x=self.wte(ids)
        for b in self.blocks: x=b(x,cos,sin)
        return self.lnf(x)@self.wte.weight.t()
    def export_npz(self,path,extra_meta=None):
        p=dict()
        p['wte']=self.wte.weight.detach().cpu().numpy().astype(np.float32)
        for i,b in enumerate(self.blocks):
            es=lambda x: np.ascontiguousarray(x.detach().cpu().numpy().T.astype(np.float32))
            p[f'l{i}.ln1']=b.ln1.weight.detach().cpu().numpy().astype(np.float32)
            p[f'l{i}.wq']=es(b.wq.weight); p[f'l{i}.wk']=es(b.wk.weight); p[f'l{i}.wv']=es(b.wv.weight); p[f'l{i}.wo']=es(b.wo.weight)
            p[f'l{i}.ln2']=b.ln2.weight.detach().cpu().numpy().astype(np.float32)
            p[f'l{i}.w1']=es(b.w1.weight); p[f'l{i}.wg']=es(b.wg.weight); p[f'l{i}.w2']=es(b.w2.weight)
        p['ln_f']=self.lnf.weight.detach().cpu().numpy().astype(np.float32)
        meta=dict(self.cfg); meta['n_kv_heads']=self.cfg['n_heads']//2
        if extra_meta: meta.update(extra_meta)
        p['__meta__']=np.array(json.dumps(meta,ensure_ascii=False))
        np.savez_compressed(str(path),**p)
    @classmethod
    def from_npz(cls, path, **overrides):
        z = np.load(str(path), allow_pickle=False)
        cfg = {}
        if '__meta__' in z.files:
            try:
                cfg = json.loads(str(z['__meta__'].item()))
            except Exception:
                cfg = {}
        cfg.update(overrides or {})
        kw = {}
        for meta_key, arg_key in (('vocab_size', 'V'), ('d_model', 'd'), ('n_layers', 'L'),
                                  ('d_ff', 'ff'), ('n_heads', 'heads'), ('max_seq', 'max_seq'),
                                  ('rope_base', 'rope_base'), ('rope_factor', 'rope_factor')):
            if meta_key in cfg:
                kw[arg_key] = cfg[meta_key]
        model = cls(**kw)
        model.load_numpy_params(path)
        return model
    def load_numpy_params(self,path):
        z=np.load(str(path),allow_pickle=False)
        if '__meta__' in z.files:
            try:
                meta=json.loads(str(z['__meta__'].item()))
            except Exception:
                meta={}
            want={'vocab_size':int(meta.get('vocab_size',self.cfg['vocab_size'])),
                  'd_model':int(meta.get('d_model',self.cfg['d_model'])),
                  'n_layers':int(meta.get('n_layers',self.cfg['n_layers'])),
                  'n_heads':int(meta.get('n_heads',self.cfg['n_heads'])),
                  'd_ff':int(meta.get('d_ff',self.cfg['d_ff'])),
                  'max_seq':int(meta.get('max_seq',self.cfg['max_seq'])),
                  'rope_base':float(meta.get('rope_base',self.cfg['rope_base'])),
                  'rope_factor':float(meta.get('rope_factor',self.cfg.get('rope_factor',1.0)))}
            if any(want[k]!=self.cfg.get(k) for k in ('vocab_size','d_model','n_layers','n_heads','d_ff','max_seq','rope_base','rope_factor')):
                self.__init__(V=want['vocab_size'],d=want['d_model'],L=want['n_layers'],
                              ff=want['d_ff'],heads=want['n_heads'],max_seq=want['max_seq'],
                              rope_base=want['rope_base'],rope_factor=want['rope_factor'])
        self.wte.weight.data.copy_(torch.from_numpy(z['wte']))
        for i,b in enumerate(self.blocks):
            b.ln1.weight.data.copy_(torch.from_numpy(z[f'l{i}.ln1']))
            b.wq.weight.data.copy_(torch.from_numpy(z[f'l{i}.wq'].T))
            b.wk.weight.data.copy_(torch.from_numpy(z[f'l{i}.wk'].T))
            b.wv.weight.data.copy_(torch.from_numpy(z[f'l{i}.wv'].T))
            b.wo.weight.data.copy_(torch.from_numpy(z[f'l{i}.wo'].T))
            b.ln2.weight.data.copy_(torch.from_numpy(z[f'l{i}.ln2']))
            b.w1.weight.data.copy_(torch.from_numpy(z[f'l{i}.w1'].T))
            b.wg.weight.data.copy_(torch.from_numpy(z[f'l{i}.wg'].T))
            b.w2.weight.data.copy_(torch.from_numpy(z[f'l{i}.w2'].T))
        self.lnf.weight.data.copy_(torch.from_numpy(z['ln_f']))
