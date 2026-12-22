"""AmikaNG 超模下一代变体：潜在 KV 注意力 + 细粒度 MoE + 无辅助损失均衡 + 顺序 MTP + 可选稀疏 top-k。

clean-room 声明：本模块**只借鉴公开论文/公开仓库 README 的思想**，**全部公式推导与 NumPy
实现均为本工程自研**；未复制、未翻译、未逐行参考 DeepSeek 任何代码源。思想来源登记：
- MLA 低秩联合 KV 压缩 + 解耦 RoPE 键：arXiv:2405.04434、arXiv:2412.19437；FlashMLA 仓库（思想：缓存潜变量而非全量 KV）
- 细粒度专家分割 + 共享专家隔离 + sigmoid 亲和归一化 top-K 门控：arXiv:2401.06066、arXiv:2412.19437
- 无辅助损失负载均衡（偏置只参与 top-K 选择、门控值用原始亲和度、按批负载 ±gamma）：arXiv:2408.15664
- 顺序 MTP 保持因果链、共享词表头：arXiv:2412.19437 §2.2
- DSA 稀疏注意力（lightning indexer 打分 + top-k 选择 + 索引分布向注意力分布对齐的辅助训练）：
  DeepSelect 仓库思想 + arXiv:2612.01233 / vLLM 2025-09-29 博客（概念）
系统层思想（DeepEP 专家并行通信重叠、3FS 检查点存储、DeepJIT/TileKernels 内核 JIT）登记于
docs/cleanroom_deepseek_inspired.md，属云端/原生算子路线图，不在本 NumPy 变体实现。

默认关闭本变体；主超模 SelfLM 行为不变。配置 arch="latent_moe" 时由训练器选用本类。
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

from .model import (_gelu, _gelu_backward, _rmsnorm, _rmsnorm_backward, _rope,
                    _rope_backward, _rope_tables, _softmax, IGNORE_INDEX)

DEFAULT_LM_CONFIG = {
    "vocab_size": 512, "d_model": 64, "n_layers": 2, "n_heads": 4,
    "d_ff": 128, "max_seq": 64, "rope_base": 10000.0, "eps": 1e-5,
    # 潜在 KV（MLA 思想）
    "kv_latent_dim": 16, "rope_key_dim": 8,
    # MoE（DeepSeekMoE 思想）
    "n_routed_experts": 8, "n_shared_experts": 1, "top_k_experts": 2, "expert_seg": 4,
    # 无辅助损失均衡
    "bias_update_speed": 0.01,
    # 顺序 MTP
    "mtp_depth": 1, "mtp_lambda": 0.1,
    # 稀疏 top-k（DSA 思想；0=关闭）
    "index_topk": 0, "index_heads": 4, "index_dim": 16, "index_kl_lambda": 0.05,
    # 局部/全局交错 + 双 RoPE 基频 + QK-norm（Gemma 3 思想，clean-room 自研实现）
    "local_window": 0, "local_every": 5, "rope_base_global": 1e6, "qk_norm": True,
}


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30, 30)))


class LatentMoELM:
    """潜在 KV + 细粒度 MoE + 无辅助损失均衡 + 顺序 MTP + 可选稀疏 top-k 的自研变体。"""

    def __init__(self, config: Optional[dict] = None, *, seed: int = 20261222,
                 dtype=np.float32, params: Optional[dict] = None):
        cfg = dict(DEFAULT_LM_CONFIG)
        cfg.update({k: v for k, v in (config or {}).items() if k in DEFAULT_LM_CONFIG})
        for k in ("vocab_size", "d_model", "n_layers", "n_heads", "d_ff", "max_seq",
                  "kv_latent_dim", "rope_key_dim", "n_routed_experts", "n_shared_experts",
                  "top_k_experts", "expert_seg", "mtp_depth", "index_topk", "index_heads",
                  "index_dim"):
            cfg[k] = int(cfg[k])
        if cfg["d_model"] % cfg["n_heads"]:
            raise ValueError("d_model 必须能被 n_heads 整除")
        if cfg["rope_key_dim"] % 2 or cfg["index_dim"] % 2:
            raise ValueError("rope_key_dim / index_dim 必须为偶数")
        self.cfg = cfg
        self.dtype = dtype
        self.dh = cfg["d_model"] // cfg["n_heads"]
        self.dr = cfg["rope_key_dim"]
        self.dkv = cfg["kv_latent_dim"]
        self.cos, self.sin = _rope_tables(self.dh, max(cfg["max_seq"], 1), cfg["rope_base"], dtype)
        self.cosr, self.sinr = _rope_tables(self.dr, max(cfg["max_seq"], 1), cfg["rope_base"], dtype)
        self.cosi, self.sini = _rope_tables(cfg["index_dim"], max(cfg["max_seq"], 1), cfg["rope_base"], dtype)
        self.cosg, self.sing = _rope_tables(self.dh, max(cfg["max_seq"], 1), cfg["rope_base_global"], dtype)
        self.cosrg, self.sinrg = _rope_tables(self.dr, max(cfg["max_seq"], 1), cfg["rope_base_global"], dtype)
        # 每层注意力元信息：局部滑窗层用低基频+窗口掩码，全局层用高基频（Gemma3 思想）
        self._attn_meta = {}
        period = max(1, cfg["local_every"]) + 1
        for i in range(cfg["n_layers"]):
            is_local = cfg["local_window"] > 0 and (i % period) != (period - 1)
            self._attn_meta[f"l{i}."] = self._mk_meta(is_local)
        for k in range(cfg["mtp_depth"]):
            self._attn_meta[f"m{k}.b."] = self._mk_meta(cfg["local_window"] > 0)
        self.meta: dict = {}
        self.expert_bias = np.zeros(cfg["n_routed_experts"], dtype=np.float64)
        self.last_load: Optional[np.ndarray] = None
        self._idx_scale = 0.0
        self.params: dict[str, np.ndarray] = {}
        if params is not None:
            self.params = {k: np.asarray(v, dtype=dtype) for k, v in params.items()}
        else:
            self._init_params(seed)

    # ------------------------------------------------------------------ 初始化
    def _mk_meta(self, is_local: bool) -> dict:
        w = self.cfg["local_window"] if is_local else 0
        if is_local:
            return {"cos": self.cos, "sin": self.sin, "cosr": self.cosr, "sinr": self.sinr,
                    "window": w, "local": True}
        return {"cos": self.cosg, "sin": self.sing, "cosr": self.cosrg, "sinr": self.sinrg,
                "window": 0, "local": False}

    def _layer_params(self, rng, pre, d, out_std):
        c = self.cfg
        p = {pre + "ln1": np.ones(d, dtype=self.dtype),
             pre + "wq": rng.normal(0, 0.02, (d, d)).astype(self.dtype),
             pre + "wqr": rng.normal(0, 0.02, (d, c["n_heads"] * self.dr)).astype(self.dtype),
             pre + "wdkv": rng.normal(0, 0.02, (d, self.dkv)).astype(self.dtype),
             pre + "wuk": rng.normal(0, 0.02, (self.dkv, d)).astype(self.dtype),
             pre + "wuv": rng.normal(0, 0.02, (self.dkv, d)).astype(self.dtype),
             pre + "wkr": rng.normal(0, 0.02, (d, self.dr)).astype(self.dtype),
             pre + "wo": rng.normal(0, out_std, (d, d)).astype(self.dtype),
             pre + "ln2": np.ones(d, dtype=self.dtype),
             pre + "wr": rng.normal(0, 0.02, (d, c["n_routed_experts"])).astype(self.dtype)}
        if c["qk_norm"]:
            p[pre + "qn_q"] = np.ones(self.dh, dtype=self.dtype)
            p[pre + "qn_k"] = np.ones(self.dh, dtype=self.dtype)
        fe = max(4, c["d_ff"] // c["expert_seg"])
        for e in range(c["n_routed_experts"]):
            p[pre + f"e{e}.w1"] = rng.normal(0, 0.02, (d, fe)).astype(self.dtype)
            p[pre + f"e{e}.w2"] = rng.normal(0, out_std, (fe, d)).astype(self.dtype)
        for s in range(c["n_shared_experts"]):
            p[pre + f"s{s}.w1"] = rng.normal(0, 0.02, (d, c["d_ff"])).astype(self.dtype)
            p[pre + f"s{s}.w2"] = rng.normal(0, out_std, (c["d_ff"], d)).astype(self.dtype)
        if c["index_topk"] > 0:
            hi, di = c["index_heads"], c["index_dim"]
            p[pre + "wqi"] = rng.normal(0, 0.02, (d, hi * di)).astype(self.dtype)
            p[pre + "wki"] = rng.normal(0, 0.02, (self.dkv, di)).astype(self.dtype)
            p[pre + "wwi"] = rng.normal(0, 0.02, (d, hi)).astype(self.dtype)
        return p

    def _init_params(self, seed):
        rng = np.random.default_rng(int(seed))
        c = self.cfg
        d, L = c["d_model"], c["n_layers"]
        out_std = 0.02 / math.sqrt(max(1, 2 * L))
        p = {"wte": rng.normal(0, 0.02, (c["vocab_size"], d)).astype(self.dtype)}
        for i in range(L):
            p.update(self._layer_params(rng, f"l{i}.", d, out_std))
        for k in range(c["mtp_depth"]):
            pre = f"m{k}."
            p[pre + "wproj"] = rng.normal(0, 0.02, (2 * d, d)).astype(self.dtype)
            p[pre + "lnp"] = np.ones(d, dtype=self.dtype)
            p.update(self._layer_params(rng, pre + "b.", d, out_std))
        p["ln_f"] = np.ones(d, dtype=self.dtype)
        self.params = p

    @property
    def n_params(self) -> int:
        return int(sum(int(v.size) for v in self.params.values()))

    def kv_cache_elems_per_token(self) -> int:
        """每 token 每层 KV 缓存元素数（潜变量+解耦键）；SelfLM 为 2*d_model。"""
        return self.dkv + self.dr

    # ------------------------------------------------------------------ 注意力
    def _attn_fwd(self, pre, h, B, T, start_pos, cache, tape):
        c, P = self.cfg, self.params
        d, H, Dh, dr = c["d_model"], c["n_heads"], self.dh, self.dr
        meta = self._attn_meta[pre]
        q_raw = (h @ P[pre + "wq"]).reshape(B, T, H, Dh).transpose(0, 2, 1, 3)
        qn_c = None
        if c["qk_norm"]:
            q_raw, qn_c = _rmsnorm(q_raw, P[pre + "qn_q"], c["eps"])
        q = _rope(q_raw, meta["cos"], meta["sin"], start_pos)
        qr = _rope((h @ P[pre + "wqr"]).reshape(B, T, H, dr).transpose(0, 2, 1, 3),
                   meta["cosr"], meta["sinr"], start_pos)
        lat = h @ P[pre + "wdkv"]
        kr = h @ P[pre + "wkr"]
        if cache is not None:
            CL, KR = cache
            CL[:, start_pos:start_pos + T, :] = lat
            KR[:, start_pos:start_pos + T, :] = kr
            lat_all, kr_all = CL[:, :start_pos + T, :], KR[:, :start_pos + T, :]
        else:
            lat_all, kr_all = lat, kr
        Tk = lat_all.shape[1]
        kn_raw = (lat_all @ P[pre + "wuk"]).reshape(B, Tk, H, Dh).transpose(0, 2, 1, 3)
        kn_c = None
        if c["qk_norm"]:
            kn_raw, kn_c = _rmsnorm(kn_raw, P[pre + "qn_k"], c["eps"])
        kn = kn_raw
        v = (lat_all @ P[pre + "wuv"]).reshape(B, Tk, H, Dh).transpose(0, 2, 1, 3)
        kr_r = _rope(kr_all[:, None, :, :], meta["cosr"], meta["sinr"], 0)
        scale = 1.0 / math.sqrt(Dh + dr)
        scores = (np.einsum("bhtd,bhsd->bhts", q, kn)
                  + np.einsum("bhtd,bhsd->bhts", qr, kr_r)) * scale
        qpos = start_pos + np.arange(T)[:, None]
        kpos = np.arange(Tk)[None, :]
        causal = kpos > qpos
        keep = ~causal[None, None, :, :]
        win = meta["window"]
        if win > 0:
            keep = keep & (kpos >= qpos - win + 1)[None, None, :, :]
        idx_info = None
        topk = c["index_topk"]
        if topk > 0 and Tk > topk:
            hi, di = c["index_heads"], c["index_dim"]
            qi = _rope((h @ P[pre + "wqi"]).reshape(B, T, hi, di).transpose(0, 2, 1, 3),
                       self.cosi, self.sini, start_pos)              # (B,hi,T,di)
            ki = _rope((lat_all @ P[pre + "wki"])[:, None, :, :], self.cosi, self.sini, 0)  # (B,1,Tk,di)
            wi = h @ P[pre + "wwi"]                                   # (B,T,hi)
            dot = np.einsum("bjtd,bjsd->bjts", qi, ki)                # (B,hi,T,Tk)
            relu = np.maximum(dot, 0.0)
            I = np.einsum("btj,bjts->bts", wi, relu)                  # (B,T,Tk)
            I = np.where(causal[None, :, :], -1e9, I)
            sel = np.argsort(-I, axis=-1)[..., :topk]                 # (B,T,topk)
            selmask = np.zeros((B, T, Tk), dtype=bool)
            np.put_along_axis(selmask, sel, True, axis=-1)
            keep = keep & selmask[:, None, :, :]
            idx_info = {"qi": qi, "ki": ki, "wi": wi, "dot": dot, "relu": relu, "I": I,
                        "selmask": selmask}
        scores = np.where(keep, scores, -1e9)
        p = _softmax(scores, axis=-1)
        ctx = np.einsum("bhts,bhsd->bthd", p, v).reshape(B, T, d)
        if tape is not None:
            tape.update({"h": h, "q": q, "qr": qr, "lat": lat, "kr": kr, "lat_all": lat_all,
                         "kr_all": kr_all, "kn": kn, "v": v, "kr_r": kr_r, "p": p, "ctx": ctx,
                         "scale": scale, "Tk": Tk, "idx": idx_info, "keep": keep,
                         "qn_c": qn_c, "kn_c": kn_c, "meta": meta})
        return ctx

    def _attn_bwd(self, pre, t, dx_ctx, B, T, grads):
        c, P = self.cfg, self.params
        d, H, Dh, dr = c["d_model"], c["n_heads"], self.dh, self.dr
        Tk = t["Tk"]
        if Tk != T:
            raise ValueError("带 KV 缓存的前向不支持反向（训练请不用 cache）")
        p, v, kn = t["p"], t["v"], t["kn"]
        q, qr, kr_r = t["q"], t["qr"], t["kr_r"]
        dctx = dx_ctx.reshape(B, T, H, Dh).transpose(0, 2, 1, 3)
        dp = np.einsum("bhtd,bhsd->bhts", dctx, v)
        dsc = p * (dp - np.sum(dp * p, axis=-1, keepdims=True)) * t["scale"]
        meta = t["meta"]
        dq = _rope_backward(np.einsum("bhts,bhsd->bhtd", dsc, kn), meta["cos"], meta["sin"], 0)
        dqn_q = dqn_k = None
        if c["qk_norm"]:
            dq, dqn_q = _rmsnorm_backward(dq, t["qn_c"])
        dqr = _rope_backward(np.einsum("bhts,bhsd->bhtd", dsc, kr_r), meta["cosr"], meta["sinr"], 0)
        dkn = np.einsum("bhts,bhtd->bhsd", dsc, q)
        if c["qk_norm"]:
            dkn, dqn_k = _rmsnorm_backward(dkn, t["kn_c"])
        dv = np.einsum("bhts,bhtd->bhsd", p, dctx)
        dkr_r = np.einsum("bhts,bhtd->bhsd", dsc, qr).sum(axis=1, keepdims=True)
        dkr = _rope_backward(dkr_r, meta["cosr"], meta["sinr"], 0)[:, 0, :, :]
        dq_f = dq.transpose(0, 2, 1, 3).reshape(B, T, d)
        dqr_f = dqr.transpose(0, 2, 1, 3).reshape(B, T, H * dr)
        dkn_f = dkn.transpose(0, 2, 1, 3).reshape(B, Tk, d)
        dv_f = dv.transpose(0, 2, 1, 3).reshape(B, Tk, d)
        h = t["h"]
        hf = h.reshape(-1, d)
        grads[pre + "wq"] += hf.T @ dq_f.reshape(-1, d)
        grads[pre + "wqr"] += hf.T @ dqr_f.reshape(-1, H * dr)
        grads[pre + "wuk"] += t["lat_all"].reshape(-1, self.dkv).T @ dkn_f.reshape(-1, d)
        grads[pre + "wuv"] += t["lat_all"].reshape(-1, self.dkv).T @ dv_f.reshape(-1, d)
        dlat_all = dkn_f @ P[pre + "wuk"].T + dv_f @ P[pre + "wuv"].T
        grads[pre + "wdkv"] += hf.T @ dlat_all.reshape(-1, self.dkv)
        grads[pre + "wkr"] += hf.T @ dkr.reshape(-1, dr)
        if dqn_q is not None:
            grads[pre + "qn_q"] += dqn_q
        if dqn_k is not None:
            grads[pre + "qn_k"] += dqn_k
        dh = (dq_f @ P[pre + "wq"].T + dqr_f @ P[pre + "wqr"].T
              + dlat_all @ P[pre + "wdkv"].T + dkr @ P[pre + "wkr"].T)
        # ---- 稀疏索引器辅助训练：索引分布向（停梯度的）平均注意力分布对齐 ----
        ix = t["idx"]
        lam = self._idx_scale
        if ix is not None and lam > 0:
            hi, di = c["index_heads"], c["index_dim"]
            p_t = t["p"].mean(axis=1)                       # (B,T,Tk) 停梯度目标
            pi = _softmax(ix["I"], axis=-1)
            n = B * T
            dI = (pi - p_t) * (lam / n)   # 选择掩码离散停梯度；KL 对 I 的梯度在全域有效
            dwi = np.einsum("bts,bjts->btj", dI, ix["relu"])
            drelu = np.einsum("btj,bts->bjts", ix["wi"], dI)
            ddot = drelu * (ix["dot"] > 0)
            dqi = _rope_backward(np.einsum("bjts,bjsd->bjtd", ddot, ix["ki"]),
                                 self.cosi, self.sini, 0)
            dki = _rope_backward(np.einsum("bjts,bjtd->bjsd", ddot, ix["qi"]),
                                 self.cosi, self.sini, 0).sum(axis=1)   # 共享键：对索引头求和
            grads[pre + "wqi"] += hf.T @ dqi.transpose(0, 2, 1, 3).reshape(-1, hi * di)
            grads[pre + "wki"] += t["lat_all"].reshape(-1, self.dkv).T @ dki.reshape(-1, di)
            grads[pre + "wwi"] += hf.T @ dwi.reshape(-1, hi)
            dh = dh + (dqi.transpose(0, 2, 1, 3).reshape(B, T, hi * di) @ P[pre + "wqi"].T
                       + dwi @ P[pre + "wwi"].T
                       + dki @ P[pre + "wki"].T @ P[pre + "wdkv"].T)
        return dh

    # ------------------------------------------------------------------ MoE FFN
    def _ffn_fwd(self, pre, h2, B, T, tape):
        c, P = self.cfg, self.params
        d = c["d_model"]
        Nr, K = c["n_routed_experts"], c["top_k_experts"]
        s = _sigmoid(h2 @ P[pre + "wr"])
        idx = np.argsort(-(s + self.expert_bias[None, None, :]), axis=-1)[..., :K]
        gs = np.take_along_axis(s, idx, axis=-1)
        gsum = np.maximum(gs.sum(axis=-1, keepdims=True), 1e-9)
        gates = gs / gsum
        load = np.zeros(Nr, dtype=np.float64)
        np.add.at(load, idx.reshape(-1), 1.0)
        self.last_load = load
        out = np.zeros_like(h2)
        ex = []
        for e in range(Nr):
            mask = (idx == e)
            w = (gates * mask).sum(axis=-1)
            sel = w > 0
            if not sel.any():
                ex.append(None)
                continue
            a = h2[sel] @ P[pre + f"e{e}.w1"]
            u = _gelu(a)
            ye = u @ P[pre + f"e{e}.w2"]
            out[sel] += w[sel][:, None] * ye
            ex.append({"sel": sel, "w": w, "a": a, "u": u, "ye": ye, "mask": mask})
        sh = []
        for si in range(c["n_shared_experts"]):
            a = h2 @ P[pre + f"s{si}.w1"]
            u = _gelu(a)
            out = out + u @ P[pre + f"s{si}.w2"]
            sh.append({"a": a, "u": u})
        if tape is not None:
            tape.update({"s": s, "idx": idx, "gates": gates, "gsum": gsum, "ex": ex,
                         "sh": sh, "h2": h2})
        return out

    def _ffn_bwd(self, pre, t, dout, B, T, grads):
        c, P = self.cfg, self.params
        d, fe = c["d_model"], max(4, c["d_ff"] // c["expert_seg"])
        h2 = t["h2"]
        dh2 = np.zeros_like(h2)
        for si, st in enumerate(t["sh"]):
            grads[pre + f"s{si}.w2"] += st["u"].reshape(-1, c["d_ff"]).T @ dout.reshape(-1, d)
            da = _gelu_backward(st["a"], dout @ P[pre + f"s{si}.w2"].T)
            grads[pre + f"s{si}.w1"] += h2.reshape(-1, d).T @ da.reshape(-1, c["d_ff"])
            dh2 += da @ P[pre + f"s{si}.w1"].T
        dg = np.zeros_like(t["gates"])                      # (B,T,K)
        for e, et in enumerate(t["ex"]):
            if et is None:
                continue
            sel, w = et["sel"], et["w"]
            dye = dout[sel] * w[sel][:, None]
            grads[pre + f"e{e}.w2"] += et["u"].T @ dye
            da = _gelu_backward(et["a"], dye @ P[pre + f"e{e}.w2"].T)
            grads[pre + f"e{e}.w1"] += h2[sel].T @ da
            dh2[sel] += da @ P[pre + f"e{e}.w1"].T
            dw = np.sum(dout[sel] * et["ye"], axis=-1)
            # 将 dw 写回对应 (b,t,k) 槽位（nonzero 行主序与 sel 行主序一致）
            bt, tt, kk = np.nonzero(et["mask"])
            dg[bt, tt, kk] = dw
        gsum = t["gsum"]
        dgs = dg / gsum - (np.sum(dg * t["gates"], axis=-1, keepdims=True) / gsum)
        ds = np.zeros_like(t["s"])
        np.add.at(ds, (np.arange(B)[:, None, None], np.arange(T)[None, :, None], t["idx"]), dgs)
        dlogits = ds * t["s"] * (1 - t["s"])
        grads[pre + "wr"] += h2.reshape(-1, d).T @ dlogits.reshape(-1, c["n_routed_experts"])
        dh2 += dlogits @ P[pre + "wr"].T
        return dh2

    # ------------------------------------------------------------------ 层
    def _layer_fwd(self, pre, x, B, T, start_pos, cache, tape):
        P, eps = self.params, self.cfg["eps"]
        h, ln1c = _rmsnorm(x, P[pre + "ln1"], eps)
        at = {} if tape is not None else None
        ctx = self._attn_fwd(pre, h, B, T, start_pos, cache, at)
        x_mid = x + ctx @ P[pre + "wo"]
        h2, ln2c = _rmsnorm(x_mid, P[pre + "ln2"], eps)
        ft = {} if tape is not None else None
        fout = self._ffn_fwd(pre, h2, B, T, ft)
        if tape is not None:
            tape.append({"pre": pre, "ln1c": ln1c, "ln2c": ln2c, "at": at, "ft": ft})
        return x_mid + fout

    def _layer_bwd(self, t, dx, B, T, grads):
        pre, P, d = t["pre"], self.params, self.cfg["d_model"]
        dh2 = self._ffn_bwd(pre, t["ft"], dx, B, T, grads)
        dxff, dln2 = _rmsnorm_backward(dh2, t["ln2c"])
        grads[pre + "ln2"] += dln2
        dx_mid = dx + dxff
        grads[pre + "wo"] += t["at"]["ctx"].reshape(-1, d).T @ dx_mid.reshape(-1, d)
        dh = self._attn_bwd(pre, t["at"], dx_mid @ P[pre + "wo"].T, B, T, grads)
        dxprev, dln1 = _rmsnorm_backward(dh, t["ln1c"])
        grads[pre + "ln1"] += dln1
        return dx_mid + dxprev

    # ------------------------------------------------------------------ 前向 / 损失
    def forward(self, ids, *, cache=None, start_pos: int = 0, tape=None):
        ids = np.asarray(ids, dtype=np.int64)
        if ids.ndim == 1:
            ids = ids[None, :]
        B, T = ids.shape
        c, P = self.cfg, self.params
        x = P["wte"][ids]
        for li in range(c["n_layers"]):
            x = self._layer_fwd(f"l{li}.", x, B, T, start_pos,
                                cache[li] if cache is not None else None, tape)
        xf, lnfc = _rmsnorm(x, P["ln_f"], c["eps"])
        logits = xf @ P["wte"].T
        if tape is not None:
            tape.append({"final": True, "xf": xf, "lnfc": lnfc, "ids": ids, "x_final": x})
        return logits

    def _ce(self, logits, tg):
        V = logits.shape[-1]
        l2 = logits.reshape(-1, V)
        tgf = tg.reshape(-1)
        valid = tgf != IGNORE_INDEX
        n = int(valid.sum())
        if n == 0:
            return 0.0, np.zeros_like(l2), 0
        probs = _softmax(l2[valid], -1)
        rows = np.arange(n)
        loss = float(-np.mean(np.log(np.maximum(probs[rows, tgf[valid]], 1e-12))))
        dl = probs
        dl[rows, tgf[valid]] -= 1.0
        dl /= n
        d = np.zeros_like(l2)
        d[valid] = dl
        return loss, d.reshape(logits.shape), n

    def loss_and_grads(self, ids, targets) -> tuple[float, dict]:
        ids = np.asarray(ids, dtype=np.int64)
        targets = np.asarray(targets, dtype=np.int64)
        if ids.ndim == 1:
            ids, targets = ids[None, :], targets[None, :]
        B, T = ids.shape
        c, P = self.cfg, self.params
        d, V = c["d_model"], c["vocab_size"]
        tape: list = []
        logits = self.forward(ids, tape=tape)
        final = tape[-1]
        loss, dlogits, n = self._ce(logits, targets)
        grads = {k: np.zeros_like(v) for k, v in P.items()}
        self._idx_scale = 0.0
        if n == 0:
            return 0.0, grads
        xf = final["xf"]
        grads["wte"] += dlogits.reshape(-1, V).T @ xf.reshape(-1, d)
        dx, dlnf = _rmsnorm_backward(dlogits @ P["wte"], final["lnfc"])
        grads["ln_f"] += dlnf
        # ---- 顺序 MTP：深度 k 的输入隐藏 = 深度 k-1 的块输出（k=0 为主隐藏） ----
        lam, D = c["mtp_lambda"], c["mtp_depth"]
        depths = []
        h_prev = final["x_final"]
        mtp_sum = 0.0
        for k in range(D):
            pre = f"m{k}."
            tg_k = np.full_like(targets, IGNORE_INDEX)
            if k + 1 < T:
                tg_k[:, :T - k - 1] = targets[:, k + 1:]
            emb_next = P["wte"][np.clip(targets, 0, V - 1)]
            concat = np.concatenate([h_prev, emb_next], axis=-1)
            u = concat @ P[pre + "wproj"]
            hn, lnp_c = _rmsnorm(u, P[pre + "lnp"], c["eps"])
            mtape: list = []
            hl = self._layer_fwd(pre + "b.", hn, B, T, 0, None, mtape)
            hlf, lnfc2 = _rmsnorm(hl, P["ln_f"], c["eps"])
            lk_loss, dlk, nk = self._ce(hlf @ P["wte"].T, tg_k)
            mtp_sum += lk_loss
            depths.append({"pre": pre, "concat": concat, "lnp_c": lnp_c, "mtape": mtape,
                           "lnfc2": lnfc2, "hlf": hlf, "dlk": dlk, "nk": nk, "hl": hl})
            h_prev = hl
        if D > 0 and lam > 0:
            loss += lam * mtp_sum / D
        # 稀疏索引器辅助损失：索引分布向停梯度的平均注意力分布对齐（主层+MTP 层平均）
        self._idx_scale = 0.0
        kls = []
        recs = list(tape[:-1])
        for rec in depths:
            recs.extend(rec["mtape"])
        for rec in recs:
            ix = rec["at"]["idx"]
            if ix is None:
                continue
            p_t = rec["at"]["p"].mean(axis=1)
            pi = _softmax(ix["I"], axis=-1)
            kl = np.sum(p_t * (np.log(np.maximum(p_t, 1e-12))
                               - np.log(np.maximum(pi, 1e-12))), axis=-1)
            kls.append(float(kl.mean()))
        if kls and c["index_kl_lambda"] > 0:
            self._idx_scale = c["index_kl_lambda"] / len(kls)
            loss += self._idx_scale * sum(kls)
        carry = None
        for k in range(D - 1, -1, -1):
            rec = depths[k]
            w = lam / D if (D > 0 and lam > 0) else 0.0
            dxl = np.zeros_like(dx) if carry is None else carry
            if rec["nk"] > 0 and w > 0:
                grads["wte"] += w * (rec["dlk"].reshape(-1, V).T @ rec["hlf"].reshape(-1, d))
                dhlf = w * rec["dlk"] @ P["wte"]
                dxl2, dlnf2 = _rmsnorm_backward(dhlf, rec["lnfc2"])
                grads["ln_f"] += dlnf2
                dxl = dxl + dxl2
            for li in range(len(rec["mtape"]) - 1, -1, -1):
                dxl = self._layer_bwd(rec["mtape"][li], dxl, B, T, grads)
            dhnp, dlnp = _rmsnorm_backward(dxl, rec["lnp_c"])
            grads[rec["pre"] + "lnp"] += dlnp
            grads[rec["pre"] + "wproj"] += rec["concat"].reshape(-1, 2 * d).T @ dhnp.reshape(-1, d)
            dconcat = dhnp @ P[rec["pre"] + "wproj"].T
            demb = dconcat[..., d:]
            np.add.at(grads["wte"], np.clip(targets, 0, V - 1).reshape(-1), demb.reshape(-1, d))
            carry = dconcat[..., :d]
        if D > 0:
            dx = dx + carry
        for li in range(c["n_layers"] - 1, -1, -1):
            dx = self._layer_bwd(tape[li], dx, B, T, grads)
        np.add.at(grads["wte"], ids.reshape(-1), dx.reshape(-1, d))
        self.balance_step()
        return float(loss), grads

    def balance_step(self, gamma: Optional[float] = None):
        """无辅助损失均衡：按最近批负载 ±gamma 更新专家偏置（不产生梯度）。"""
        if self.last_load is None:
            return
        g = self.cfg["bias_update_speed"] if gamma is None else gamma
        load = self.last_load
        self.expert_bias += np.where(load > load.mean(), -g, g)
        self.expert_bias -= self.expert_bias.mean()
        self.last_load = None

    # ------------------------------------------------------------------ 推理 / 存档
    def _new_cache(self, batch: int = 1):
        c = self.cfg
        return [[np.zeros((batch, c["max_seq"], self.dkv), dtype=self.dtype),
                 np.zeros((batch, c["max_seq"], self.dr), dtype=self.dtype)]
                for _ in range(c["n_layers"])]

    def generate(self, prompt_ids, *, max_new_tokens: int = 32, temperature: float = 0.0,
                 top_k: int = 1, seed: Optional[int] = None) -> dict:
        ids = [int(i) for i in prompt_ids] or [0]
        cache = self._new_cache(1)
        logits = self.forward(np.array([ids]), cache=cache, start_pos=0)
        pos = len(ids)
        out = []
        rng = np.random.default_rng(seed)
        for _ in range(max_new_tokens):
            cur = logits[0, -1]
            if temperature <= 0 or top_k <= 1:
                nxt = int(np.argmax(cur))
            else:
                tk = np.argsort(-cur)[:top_k]
                nxt = int(rng.choice(tk, p=_softmax(cur[tk] / temperature, -1)))
            out.append(nxt)
            ids.append(nxt)
            if pos >= self.cfg["max_seq"]:
                break
            logits = self.forward(np.array([[nxt]]), cache=cache, start_pos=pos)
            pos += 1
        return {"ids": ids, "new_ids": out, "prompt_tokens": len(prompt_ids)}

    def save(self, path, *, extra_meta=None) -> str:
        import json
        meta = dict(self.meta)
        meta.update(extra_meta or {})
        meta["config"] = self.cfg
        meta["arch"] = "latent_moe"
        meta["expert_bias"] = self.expert_bias.tolist()
        np.savez_compressed(path, **self.params,
                            __meta__=np.array(json.dumps(meta, ensure_ascii=False)))
        return str(path)

    @classmethod
    def load(cls, path, *, dtype=np.float32) -> "LatentMoELM":
        import json
        z = np.load(path, allow_pickle=False)
        meta = json.loads(str(z["__meta__"]))
        m = cls(meta.get("config"), dtype=dtype,
                params={k: z[k] for k in z.files if k != "__meta__"})
        m.meta = meta
        m.expert_bias = np.array(meta.get("expert_bias", [0.0] * m.cfg["n_routed_experts"]),
                                 dtype=np.float64)
        return m