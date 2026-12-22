"""clean-room 自研大模型架构原语（第三批：mHC / GDN / Engram 条件记忆）。

全部代码为手写 NumPy 前向/反向，只借鉴公开论文描述的方法思想，未复制任何第三方源码：
  * ManifoldHyperConnection —— mHC（arXiv:2512.24880）：残差映射投影到双随机矩阵流形（Sinkhorn-Knopp），
    pre/post 映射用 sigmoid 限幅（0,1）；前向/反向完整展开 Sinkhorn 迭代。
  * GatedDeltaNet —— Gated DeltaNet（arXiv:2412.06464）：带衰减门的 delta-rule 线性注意力递推，
    逐头状态 S_t = α_t (I - β_t k_t k_tᵀ) S_{t-1} + β_t k_t v_tᵀ，o_t = S_tᵀ q_t。
  * EngramMemory —— Engram（arXiv:2601.07372）：N-gram 多哈希头查表（确定性 multiplicative-XOR 哈希）+
    上下文门控融合 α_t = σ(RMSNorm(h_t)·RMSNorm(k_t)/√d)，输出 h_t + α_t·v_t。
"""
from __future__ import annotations

from typing import Optional, Sequence, Tuple

import numpy as np

from .nn import Module, Param, xavier_uniform


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -60.0, 60.0)))


def _l2norm(x: np.ndarray, eps: float = 1e-8) -> Tuple[np.ndarray, np.ndarray]:
    n = np.sqrt(np.sum(x * x, axis=-1, keepdims=True)) + eps
    return x / n, n


def _l2norm_backward(dy: np.ndarray, y: np.ndarray, norm: np.ndarray) -> np.ndarray:
    dot = np.sum(y * dy, axis=-1, keepdims=True)
    return (dy - y * dot) / norm


class ManifoldHyperConnection(Module):
    """mHC 双随机超连接：n 条残差流 X∈(B,T,n,d)，X' = H_res X + h_postᵀ F(h_pre X)。

    project(X) -> x_in（送进层函数 F）；combine(X, f_out) -> X_next；backward(dX_next, dx_in) -> (dX, df_out)。
    H_res = Sinkhorn(exp(W_res + W_res_dyn·RMSNorm(vec(X)) + b_res))，20 轮行列交替归一，近似双随机；
    h_pre / h_post = sigmoid(动态投影 + 偏置)，非负且有界。
    """

    def __init__(self, d_model: int, num_streams: int = 4, sinkhorn_iters: int = 20,
                 eps: float = 1e-5, rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.d = int(d_model)
        self.n = int(num_streams)
        self.iters = int(sinkhorn_iters)
        self.eps = float(eps)
        self.W_res = Param(np.zeros((self.n, self.n)), "W_res")
        self.W_res_dyn = Param(rng.normal(0.0, 0.02, size=(self.n * self.d, self.n * self.n)), "W_res_dyn")
        self.b_res = Param(np.zeros(self.n * self.n), "b_res")
        self.W_pre = Param(rng.normal(0.0, 0.02, size=(self.n * self.d, self.n)), "W_pre")
        self.b_pre = Param(np.zeros(self.n), "b_pre")
        self.W_post = Param(rng.normal(0.0, 0.02, size=(self.n * self.d, self.n)), "W_post")
        self.b_post = Param(np.zeros(self.n), "b_post")
        self._cache = None

    def local_parameters(self):
        return [("W_res", self.W_res), ("W_res_dyn", self.W_res_dyn), ("b_res", self.b_res),
                ("W_pre", self.W_pre), ("b_pre", self.b_pre),
                ("W_post", self.W_post), ("b_post", self.b_post)]

    def project(self, X: np.ndarray) -> np.ndarray:
        X = np.asarray(X, dtype=np.float64)
        b, t, n, d = X.shape
        vec = X.reshape(b, t, n * d)
        inv = 1.0 / np.sqrt(np.mean(vec * vec, axis=-1, keepdims=True) + self.eps)
        xhat = vec * inv
        z_pre = xhat @ self.W_pre.data + self.b_pre.data
        h_pre = _sigmoid(z_pre)
        z_post = xhat @ self.W_post.data + self.b_post.data
        h_post = _sigmoid(z_post)
        logits = (xhat @ self.W_res_dyn.data + self.b_res.data
                  + self.W_res.data.reshape(1, 1, n * n)).reshape(b, t, n, n)
        logits = logits - logits.max(axis=(-1, -2), keepdims=True)
        M = np.exp(logits)
        P = M
        hist = []
        for _ in range(self.iters):
            r = P.sum(axis=-1, keepdims=True)
            P_r = P / r
            hist.append(("row", P_r, r))
            c = P_r.sum(axis=-2, keepdims=True)
            P_c = P_r / c
            hist.append(("col", P_c, c))
            P = P_c
        H = P
        x_in = np.einsum("btn,btnd->btd", h_pre, X)
        self._cache = (X, vec, inv, xhat, M, hist, H, h_pre, h_post, x_in)
        return x_in

    def combine(self, X: np.ndarray, f_out: np.ndarray) -> np.ndarray:
        if self._cache is None:
            raise RuntimeError("ManifoldHyperConnection.combine 之前必须先调用 project(X)")
        _, _, _, _, _, _, H, _, h_post, _ = self._cache
        X = np.asarray(X, dtype=np.float64)
        f_out = np.asarray(f_out, dtype=np.float64)
        self._cache = self._cache + (f_out,)
        return np.einsum("btij,btjd->btid", H, X) + h_post[..., None] * f_out[:, :, None, :]

    def backward(self, dX_next: np.ndarray, dx_in: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        X, vec, inv, xhat, M, hist, H, h_pre, h_post, x_in, f_out = self._cache
        dX_next = np.asarray(dX_next, dtype=np.float64)
        dx_in = np.asarray(dx_in, dtype=np.float64)
        b, t, n, d = X.shape
        # 1) H_res 流混合路径 + Sinkhorn 反向
        dH = np.einsum("btid,btjd->btij", dX_next, X)
        dP = dH
        for kind, y, norm in reversed(hist):
            if kind == "col":
                s = np.sum(dP * y, axis=-2, keepdims=True)
                dP = (dP - s) / norm
            else:
                s = np.sum(dP * y, axis=-1, keepdims=True)
                dP = (dP - s) / norm
        dlog = dP * M
        dlog_flat = dlog.reshape(b, t, n * n)
        g_res = dlog_flat.sum(axis=(0, 1))
        self.b_res.grad += g_res
        self.W_res.grad += g_res.reshape(n, n)
        self.W_res_dyn.grad += xhat.reshape(-1, n * d).T @ dlog_flat.reshape(-1, n * n)
        dxhat = dlog_flat @ self.W_res_dyn.data.T
        # 2) pre/post 门
        dh_pre = np.einsum("btd,btnd->btn", dx_in, X)
        dz_pre = dh_pre * h_pre * (1.0 - h_pre)
        dh_post = np.einsum("btid,btd->bti", dX_next, f_out)
        dz_post = dh_post * h_post * (1.0 - h_post)
        xhat2 = xhat.reshape(-1, n * d)
        self.W_pre.grad += xhat2.T @ dz_pre.reshape(-1, n)
        self.b_pre.grad += dz_pre.sum(axis=(0, 1))
        self.W_post.grad += xhat2.T @ dz_post.reshape(-1, n)
        self.b_post.grad += dz_post.sum(axis=(0, 1))
        dxhat = dxhat + dz_pre @ self.W_pre.data.T + dz_post @ self.W_post.data.T
        # 3) 输入侧路径
        dX = np.einsum("btij,btid->btjd", H, dX_next)
        dX = dX + h_pre[..., None] * dx_in[:, :, None, :]
        dxhat_rms = inv * (dxhat - xhat * np.mean(dxhat * xhat, axis=-1, keepdims=True))
        dX = dX + dxhat_rms.reshape(b, t, n, d)
        df_out = np.einsum("btn,btnd->btd", h_post, dX_next)
        return dX, df_out


class GatedDeltaNet(Module):
    """Gated DeltaNet 线性注意力序列混合层（逐头 delta-rule 递推，显式 BPTT 反向）。

    每头：q,k L2 归一化，α_t=σ(xW_a) 衰减门，β_t=σ(xW_b) 写入门
      S_t = α_t (I - β_t k_t k_tᵀ) S_{t-1} + β_t k_t v_tᵀ ,  o_t = S_tᵀ q_t ,  y = o W_o
    """

    def __init__(self, d_model: int, num_heads: int, eps: float = 1e-8,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        if d_model % num_heads != 0:
            raise ValueError("d_model 必须能被 num_heads 整除")
        rng = rng or np.random.default_rng(0)
        self.d = int(d_model)
        self.h = int(num_heads)
        self.dh = self.d // self.h
        self.eps = float(eps)
        self.Wq = Param(xavier_uniform((self.d, self.d), rng), "Wq")
        self.Wk = Param(xavier_uniform((self.d, self.d), rng), "Wk")
        self.Wv = Param(xavier_uniform((self.d, self.d), rng), "Wv")
        self.Wo = Param(xavier_uniform((self.d, self.d), rng), "Wo")
        self.W_a = Param(xavier_uniform((self.d, self.h), rng), "W_a")
        self.W_b = Param(xavier_uniform((self.d, self.h), rng), "W_b")
        self._cache = None

    def local_parameters(self):
        return [("Wq", self.Wq), ("Wk", self.Wk), ("Wv", self.Wv), ("Wo", self.Wo),
                ("W_a", self.W_a), ("W_b", self.W_b)]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        old_shape = x.shape
        d = self.d
        x2 = x.reshape(-1, d)
        b, tlen = old_shape[:-1]
        q_raw = (x2 @ self.Wq.data).reshape(b, tlen, self.h, self.dh)
        k_raw = (x2 @ self.Wk.data).reshape(b, tlen, self.h, self.dh)
        v = (x2 @ self.Wv.data).reshape(b, tlen, self.h, self.dh)
        alpha = _sigmoid((x2 @ self.W_a.data).reshape(b, tlen, self.h))
        beta = _sigmoid((x2 @ self.W_b.data).reshape(b, tlen, self.h))
        qn, qnorm = _l2norm(q_raw, self.eps)
        kn, knorm = _l2norm(k_raw, self.eps)
        S = np.zeros((b, self.h, self.dh, self.dh), dtype=np.float64)
        o = np.zeros((b, tlen, self.h, self.dh), dtype=np.float64)
        states = []
        for t in range(tlen):
            Sa = alpha[:, t, :, None, None] * S
            kt = kn[:, t]
            vt = v[:, t]
            pred = np.einsum("bhij,bhi->bhj", Sa, kt)       # (Saᵀ k)_j
            r = vt - pred
            S_new = Sa + beta[:, t, :, None, None] * np.einsum("bhi,bhj->bhij", kt, r)
            o[:, t] = np.einsum("bhij,bhi->bhj", S_new, qn[:, t])
            states.append((S, S_new, kt, qn[:, t], r, Sa))
            S = S_new
        o_flat = o.reshape(b * tlen, self.h * self.dh)
        y = (o_flat @ self.Wo.data).reshape(old_shape)
        self._cache = (x2, old_shape, q_raw, k_raw, v, alpha, beta, qn, kn, qnorm, knorm,
                       o_flat, states, b, tlen)
        return y

    def backward(self, dout: np.ndarray) -> np.ndarray:
        (x2, old_shape, q_raw, k_raw, v, alpha, beta, qn, kn, qnorm, knorm,
         o_flat, states, b, tlen) = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        d2 = dout.reshape(b * tlen, self.d)
        self.Wo.grad += o_flat.T @ d2
        do = (d2 @ self.Wo.data.T).reshape(b, tlen, self.h, self.dh)
        dq_n = np.zeros_like(qn)
        dk_n = np.zeros_like(kn)
        dv = np.zeros_like(v)
        dalpha = np.zeros_like(alpha)
        dbeta = np.zeros_like(beta)
        dS = np.zeros((b, self.h, self.dh, self.dh), dtype=np.float64)
        for t in range(tlen - 1, -1, -1):
            S_prev, S_new, kt, qt, r, Sa = states[t]
            do_t = do[:, t]
            dS = dS + np.einsum("bhi,bhj->bhij", qt, do_t)
            dq_n[:, t] = np.einsum("bhij,bhj->bhi", S_new, do_t)
            beta_t = beta[:, t]
            alpha_t = alpha[:, t]
            db = np.einsum("bhij,bhi,bhj->bh", dS, kt, r)
            dk_t = beta_t[..., None] * np.einsum("bhij,bhj->bhi", dS, r)
            dr = beta_t[..., None] * np.einsum("bhij,bhi->bhj", dS, kt)
            dv_t = dr.copy()
            dk_t = dk_t - np.einsum("bhij,bhj->bhi", Sa, dr)
            dSa = dS - np.einsum("bhi,bhj->bhij", kt, dr)
            da_t = np.einsum("bhij,bhij->bh", dSa, S_prev)
            dS_prev = alpha_t[..., None, None] * dSa
            dalpha[:, t] += da_t
            dbeta[:, t] += db
            dk_n[:, t] += dk_t
            dv[:, t] += dv_t
            dS = dS_prev
        dq_raw = _l2norm_backward(dq_n, qn, qnorm)
        dk_raw = _l2norm_backward(dk_n, kn, knorm)
        dalpha_log = dalpha * alpha * (1.0 - alpha)
        dbeta_log = dbeta * beta * (1.0 - beta)
        dq2 = dq_raw.reshape(b * tlen, self.d)
        dk2 = dk_raw.reshape(b * tlen, self.d)
        dv2 = dv.reshape(b * tlen, self.d)
        da2 = dalpha_log.reshape(b * tlen, self.h)
        db2 = dbeta_log.reshape(b * tlen, self.h)
        self.Wq.grad += x2.T @ dq2
        self.Wk.grad += x2.T @ dk2
        self.Wv.grad += x2.T @ dv2
        self.W_a.grad += x2.T @ da2
        self.W_b.grad += x2.T @ db2
        dx = (dq2 @ self.Wq.data.T + dk2 @ self.Wk.data.T + dv2 @ self.Wv.data.T
              + da2 @ self.W_a.data.T + db2 @ self.W_b.data.T)
        return dx.reshape(old_shape)


class EngramMemory(Module):
    """Engram 条件记忆层：N-gram 多哈希头静态查表 + 上下文门控融合。

    对每个位置 t 取 n∈orders 的后缀 N-gram，每阶 heads 个确定性 multiplicative-XOR 哈希头查表
    （每张表 n_slots×d，未做分词器等价类压缩），拼接得 e_t；k_t = Wk e_t，v_t = Wv e_t；
    α_t = σ( RMSNorm(h_t)·RMSNorm(k_t) / √d )；输出 h_t + α_t·v_t。
    """

    def __init__(self, d_model: int, n_slots: int = 97, orders: Sequence[int] = (2, 3),
                 heads: int = 2, eps: float = 1e-5,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.d = int(d_model)
        self.n_slots = int(n_slots)
        self.orders = tuple(int(o) for o in orders)
        self.heads = int(heads)
        self.eps = float(eps)
        self.tables = [Param(rng.normal(0.0, 0.02, size=(self.n_slots, self.d)), f"E{i}")
                       for i in range(len(self.orders) * self.heads)]
        dm = len(self.tables) * self.d
        self.Wk = Param(xavier_uniform((dm, self.d), rng), "Wk")
        self.Wv = Param(xavier_uniform((dm, self.d), rng), "Wv")
        self._cache = None

    def local_parameters(self):
        return [(p.name, p) for p in self.tables] + [("Wk", self.Wk), ("Wv", self.Wv)]

    def _slots(self, token_ids: np.ndarray) -> np.ndarray:
        ids = np.asarray(token_ids, dtype=np.int64)
        b, tlen = ids.shape
        out = np.zeros((len(self.tables), b, tlen), dtype=np.int64)
        ti = 0
        mask = 0x7FFFFFFF
        for n in self.orders:
            pad = np.zeros((b, n - 1), dtype=np.int64)
            padded = np.concatenate([pad, ids], axis=1)
            for k in range(self.heads):
                z = np.zeros((b, tlen), dtype=np.int64)
                for j in range(n):
                    tok = padded[:, j:j + tlen]
                    z = (z * 1000003 + tok + 1) & mask
                z = (z * 2654435761 + (k + 1) * 97) & mask
                out[ti] = z % self.n_slots
                ti += 1
        return out

    def forward(self, x: np.ndarray, token_ids: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        b, tlen, d = x.shape
        slots = self._slots(token_ids)
        e = np.zeros((b, tlen, len(self.tables), d), dtype=np.float64)
        for i, tab in enumerate(self.tables):
            e[:, :, i, :] = tab.data[slots[i]]
        ef = e.reshape(b, tlen, -1)
        k = ef @ self.Wk.data
        v = ef @ self.Wv.data
        inv_x = 1.0 / np.sqrt(np.mean(x * x, axis=-1, keepdims=True) + self.eps)
        inv_k = 1.0 / np.sqrt(np.mean(k * k, axis=-1, keepdims=True) + self.eps)
        xhat = x * inv_x
        khat = k * inv_k
        z = np.sum(xhat * khat, axis=-1) / np.sqrt(float(d))
        alpha = _sigmoid(z)
        out = x + alpha[..., None] * v
        self._cache = (x, ef, slots, inv_x, inv_k, xhat, khat, v, alpha)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x, ef, slots, inv_x, inv_k, xhat, khat, v, alpha = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        b, tlen, d = x.shape
        dv = dout * alpha[..., None]
        dz = np.sum(dout * v, axis=-1) * alpha * (1.0 - alpha)
        inv_sqrt = 1.0 / np.sqrt(float(d))
        dxhat = dz[..., None] * khat * inv_sqrt
        dkhat = dz[..., None] * xhat * inv_sqrt
        dx = dout + inv_x * (dxhat - xhat * np.mean(dxhat * xhat, axis=-1, keepdims=True))
        dk = inv_k * (dkhat - khat * np.mean(dkhat * khat, axis=-1, keepdims=True))
        dk2 = dk.reshape(-1, d)
        dv2 = dv.reshape(-1, d)
        ef2 = ef.reshape(-1, ef.shape[-1])
        self.Wk.grad += ef2.T @ dk2
        self.Wv.grad += ef2.T @ dv2
        de = (dk2 @ self.Wk.data.T + dv2 @ self.Wv.data.T).reshape(b, tlen, len(self.tables), d)
        for i, tab in enumerate(self.tables):
            np.add.at(tab.grad, slots[i].reshape(-1), de[:, :, i, :].reshape(-1, d))
        return dx


__all__ = ["ManifoldHyperConnection", "GatedDeltaNet", "EngramMemory"]