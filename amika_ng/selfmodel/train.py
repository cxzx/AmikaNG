"""自研模型训练：分词器学习 → 采样批次 → 反向传播 → AdamW 更新 → 验证集评估 → 保存权重。"""
from __future__ import annotations

import json
import math
import os
import shutil
import time
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from . import corpus as corpus_mod
from . import corpus_ext as corpus_ext_mod
from .model import DEFAULT_MODEL_CONFIG, IGNORE_INDEX, AdamW, SelfLM
from .latent_moe import DEFAULT_LM_CONFIG, LatentMoELM
from .tokenizer import END_ID, SelfTokenizer

MODEL_FILE = "model.npz"
TOKENIZER_FILE = "tokenizer.json"
META_FILE = "meta.json"
CONVERSATIONS_FILE = "conversations.jsonl"
OPT_STATE_FILE = "optimizer.npz"

DEFAULT_TRAIN = {
    "steps": 500,
    "batch": 8,
    "lr": 3e-3,
    "warmup": 30,
    "min_lr_ratio": 0.1,
    "seed": 20261220,
    "val_ratio": 0.08,
    "log_every": 25,
    "grad_clip": 1.0,
    "merges": 420,
}


def selfmodel_dir(cfg: Optional[dict] = None) -> Path:
    """自研模型数据目录：config.selfmodel.store_dir（相对配置文件目录）或默认 data/selfmodel。
    经磁盘守卫（storage.resolve_dir）：目标盘剩余空间不足时自动切换到其它盘保存。"""
    raw = ((cfg or {}).get("selfmodel") or {}).get("store_dir") or "data/selfmodel"
    p = Path(str(raw)).expanduser()
    if not p.is_absolute():
        base = None
        if cfg and cfg.get("_config_path"):
            base = Path(str(cfg["_config_path"])).resolve().parent
        p = ((base or Path.cwd()) / p).resolve()
    try:
        from .. import storage
        return storage.resolve_dir(cfg, p, purpose="selfmodel", create=True)
    except Exception:
        return p


def model_paths(cfg: Optional[dict] = None, store_dir=None) -> dict:
    d = Path(store_dir) if store_dir is not None else selfmodel_dir(cfg)
    return {
        "dir": d,
        "model": d / MODEL_FILE,
        "tokenizer": d / TOKENIZER_FILE,
        "meta": d / META_FILE,
        "conversations": d / CONVERSATIONS_FILE,
    }


def builtin_dir() -> Optional[Path]:
    """随程序分发的预训练自研模型目录（环境变量 AMIKA_SELFMODEL_BUILTIN 可覆盖；设为 off/none/空 可禁用）。"""
    raw = os.environ.get("AMIKA_SELFMODEL_BUILTIN")
    if raw is not None:
        raw = raw.strip()
        if raw.lower() in ("", "0", "off", "none", "false"):
            return None
        return Path(raw)
    return Path(__file__).resolve().parent / "builtin"


def _readable_dir(d: Optional[Path]) -> bool:
    return bool(d) and (d / MODEL_FILE).is_file() and (d / TOKENIZER_FILE).is_file()


def resolve_read_dir(cfg: Optional[dict] = None, store_dir=None) -> Optional[Path]:
    """读取模型时真正使用的目录：配置的数据目录里有模型就用它；否则回退到随程序附带的预训练模型。"""
    d = model_paths(cfg, store_dir)["dir"]
    if _readable_dir(d):
        return d
    b = builtin_dir()
    if _readable_dir(b):
        return b
    return None


def model_exists(cfg: Optional[dict] = None, store_dir=None) -> bool:
    return resolve_read_dir(cfg, store_dir) is not None


def seed_from_builtin(cfg: Optional[dict] = None, store_dir=None) -> bool:
    """数据目录里还没有模型、但程序自带预训练模型时，把它复制进数据目录（之后续训/进化都写这份副本）。"""
    paths = model_paths(cfg, store_dir)
    if _readable_dir(paths["dir"]):
        return False
    b = builtin_dir()
    if not _readable_dir(b):
        return False
    paths["dir"].mkdir(parents=True, exist_ok=True)
    for key, name in (("model", MODEL_FILE), ("tokenizer", TOKENIZER_FILE), ("meta", META_FILE)):
        src = b / name
        if src.is_file():
            shutil.copy2(src, paths["dir"] / name)
    return _readable_dir(paths["dir"])


# ---------------------------------------------------------------------------- 批处理
def _make_batch(tok: SelfTokenizer, pairs: list[tuple[str, str]], idx: np.ndarray, max_seq: int):
    rows_ids, rows_tg = [], []
    for i in idx:
        u, a = pairs[int(i) % len(pairs)]
        ids, tg = corpus_mod.encode_sample(tok, u, a, max_seq)
        rows_ids.append(ids)
        rows_tg.append(tg)
    T = max(len(r) for r in rows_ids)
    B = len(rows_ids)
    ids_arr = np.full((B, T), END_ID, dtype=np.int64)
    tg_arr = np.full((B, T), IGNORE_INDEX, dtype=np.int64)
    for b, (r, t) in enumerate(zip(rows_ids, rows_tg)):
        ids_arr[b, : len(r)] = r
        tg_arr[b, : len(t)] = t
    return ids_arr, tg_arr


def evaluate(model: SelfLM, tok: SelfTokenizer, pairs: list[tuple[str, str]], max_seq: int) -> float:
    """在给定对话集合上的平均交叉熵（每 token 平均）。

    0.41.15 修复：原先一次性把全部样本做成一个大 batch（样本数×seq×hidden），
    语料上千条时直接 MemoryError（实测 1477×159×240 float32 ≈215MiB 分配失败）。
    改为分块小批评估 + 按有效 token 数加权平均；遇 MemoryError 自动减半块大小。
    """
    if not pairs:
        return float("nan")
    total_loss = 0.0
    total_tok = 0
    chunk = 32
    s = 0
    n = len(pairs)
    while s < n:
        e = min(s + chunk, n)
        idx = np.arange(s, e)
        try:
            ids_arr, tg_arr = _make_batch(tok, pairs, idx, max_seq)
            ntok = int(np.sum(tg_arr != IGNORE_INDEX))
            if ntok == 0:
                s = e
                continue
            loss, _ = model.loss_and_grads(ids_arr, tg_arr)
        except MemoryError:
            if chunk <= 1:
                raise
            chunk = max(1, chunk // 2)
            continue
        total_loss += float(loss) * ntok
        total_tok += ntok
        s = e
    return float(total_loss / total_tok) if total_tok else float("nan")


def grad_norm(grads: dict) -> float:
    total = 0.0
    for g in grads.values():
        total += float(np.sum(np.square(g.astype(np.float64))))
    return math.sqrt(total)


def _clip_grads(grads: dict, max_norm: float) -> float:
    norm = grad_norm(grads)
    if max_norm and norm > max_norm:
        scale = max_norm / (norm + 1e-12)
        for k in grads:
            grads[k] *= scale
    return norm


# ---------------------------------------------------------------------------- 训练主入口
def _load_any(path):
    """按权重内登记的 arch 选择自研模型类（默认 SelfLM，latent_moe 为 clean-room 变体）。"""
    arch = None
    try:
        z = np.load(path, allow_pickle=False)
        arch = json.loads(str(z["__meta__"])).get("arch")
        z.close()
    except Exception:
        arch = None
    if arch == "latent_moe":
        return LatentMoELM.load(path)
    return SelfLM.load(path)


def collect_train_pairs(paths: dict, *, conversations=None, extra_pairs=None, use_extended: bool = True):
    """训练语料汇总：种子 + 扩展 + 真实对话 + 论文问答（<store>/paper_corpus/paper_pairs.jsonl）+ 额外传入。

    论文问答由 `amika portal --export-qa`（或 `--qa-out`）产出；文件不存在时为空，不影响既有训练。
    返回 (pairs, n_conv, n_paper, n_ext)。
    """
    ext_pairs = corpus_ext_mod.extended_pairs() if use_extended else []
    seed_pairs = list(corpus_mod.SEED_DIALOGUES) + list(ext_pairs)
    try:
        conv_pairs = corpus_mod.load_conversations(paths["conversations"]) if paths["conversations"].exists() else []
    except Exception:
        conv_pairs = []
    paper_pairs: list[tuple[str, str]] = []
    fulltext_pairs: list[tuple[str, str]] = []
    store_dir = paths.get("dir")
    if store_dir is not None:
        paper_path = Path(store_dir) / "paper_corpus" / "paper_pairs.jsonl"
        if paper_path.exists():
            from .training_data import load_text_jsonl_pairs
            paper_pairs = load_text_jsonl_pairs(paper_path)
        fulltext_path = Path(store_dir) / "paper_corpus" / "fulltext_pairs.jsonl"
        if fulltext_path.exists():
            from .training_data import load_text_jsonl_pairs
            fulltext_pairs = load_text_jsonl_pairs(fulltext_path)
    extra_all: list[tuple[str, str]] = []
    if conversations:
        extra_all += [(str(u), str(a)) for u, a in conversations if u and a]
    if extra_pairs:
        extra_all += [(str(u), str(a)) for u, a in extra_pairs if u and a]
    pairs = seed_pairs + conv_pairs + paper_pairs + fulltext_pairs + extra_all
    return pairs, len(conv_pairs), len(paper_pairs), len(fulltext_pairs), len(ext_pairs)


def _jsonable(obj):
    """把 numpy 标量转成 Python 原生类型，保证 random state 能写进 meta.json。"""
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    return obj


def _save_opt_state(opt: AdamW, dir_path: Path) -> Path:
    """把 AdamW 的步数 + 一阶/二阶矩写成 optimizer.npz（与 model.npz 同目录、同寿命）。"""
    data = {f"m__{k}": v for k, v in opt.m.items()}
    data.update({f"v__{k}": v for k, v in opt.v.items()})
    data["step"] = np.asarray(int(opt.t), dtype=np.int64)
    path = Path(dir_path) / OPT_STATE_FILE
    np.savez_compressed(path, **data)
    return path


def _restore_opt_state(opt: AdamW, dir_path: Path, prev: dict) -> tuple[int, bool]:
    """读回 optimizer.npz。成功返回 (已完成步数, True)；文件缺失/形状不符返回 (0, False)。

    只要有一个参数的形状对不上就整份不接（load_state_dict 返回 False），宁可退化成
    新训也不让半套矩估计混进来——那样会得到"表面续训、实际错位"的假成功。
    """
    path = Path(dir_path) / OPT_STATE_FILE
    if not path.is_file():
        return 0, False
    with np.load(path) as z:
        keys = list(z.keys())
        m = {k[3:]: z[k] for k in keys if k.startswith("m__")}
        v = {k[3:]: z[k] for k in keys if k.startswith("v__")}
        step = int(z["step"]) if "step" in keys else int(prev.get("steps") or 0)
    if not opt.load_state_dict({"step": step, "m": m, "v": v}):
        return 0, False
    return int(opt.t), True


CKPT_DIR_NAME = "ckpt"


def _save_rolling_checkpoint(model, tok, opt, paths: dict, *, step: int, total: int,
                             best_val: float, best_steps: int, rng) -> Path:
    """滚动检查点：把权重、优化器、随机数、进度写到 <store>/ckpt/。

    训练进程被杀（断电、桌面会话回收、内存压力）时，最多只丢一个 ckpt_every 的窗口；
    此前 275 步成果因为只在末尾落盘而整段丢过一次。
    """
    ck = Path(paths["dir"]) / CKPT_DIR_NAME
    ck.mkdir(parents=True, exist_ok=True)
    model.save(ck / "model.npz")
    _save_opt_state(opt, ck)
    meta = {
        "step": int(step),
        "total": int(total),
        "best_val": float(best_val) if best_val is not None else None,
        "best_steps": int(best_steps),
        "rng_state": _jsonable(rng.bit_generator.state),
        "ts": time.time(),
    }
    (ck / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return ck


def _load_rolling_checkpoint(paths: dict, tok, max_seq: int, model_cls, mc: dict, seed: int):
    """找 <store>/ckpt/ 的滚动检查点。返回 (model, prev_meta, ck_meta) 或 (None, None, None)。"""
    ck = Path(paths["dir"]) / CKPT_DIR_NAME
    w, m = ck / "model.npz", ck / "meta.json"
    if not (w.is_file() and m.is_file()):
        return None, None, None
    try:
        model = _load_any(w)
        if model.cfg["vocab_size"] != tok.vocab_size or model.cfg["max_seq"] != max_seq:
            return None, None, None
        return model, dict(model.meta or {}), json.loads(m.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None, None, None


class DistillRequiredError(RuntimeError):
    """训练必须包含蒸馏阶段，但没找到任何蒸馏语料。"""


def distill_stage_pairs(cfg=None, paths=None, *, min_pairs: int = 40,
                        required: bool = True, log=None) -> tuple:
    """**训练必经阶段：教师蒸馏。**

    教师（云端 key / Copilot 直连 / 本地大模型）只服务研发与训练，蒸馏产物落盘成语料，
    再并进自研超模的训练集；推理链路里永远不调用教师。

    蒸馏语料来源（合并去重）：
      1. `conversations.jsonl` 里 `source` 以 `distill` 开头的样本（distill_data 的产物）；
      2. `<store>/distill/*.jsonl`（外部导出的教师对话，逐行 {user,assistant} 或 {instruction,output}）；
      3. `supertrain.TEACHER_PAIRS`（教师示范语料，覆盖身份/多模态/记忆/语音/工具调用）。

    返回 (pairs, meta)。`required=True` 且一条蒸馏语料都没有时抛 DistillRequiredError，
    不做"没蒸馏也当训练过"的含糊处理。
    """
    pairs: list = []
    seen = set()
    counts = {"conversations": 0, "files": 0, "teacher_pairs": 0, "selfmade": 0}

    def _add(u, a, bucket):
        u = str(u or "").strip()
        a = str(a or "").strip()
        if len(u) < 2 or len(a) < 2:
            return
        key = (u, a)
        if key in seen:
            return
        seen.add(key)
        pairs.append((u, a))
        counts[bucket] += 1

    paths = paths if isinstance(paths, dict) else model_paths(cfg)
    conv = paths.get("conversations")
    try:
        if conv is not None and Path(conv).is_file():
            for line in Path(conv).read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if not isinstance(row, dict):
                    continue
                if not str(row.get("source") or "").startswith("distill"):
                    continue
                _add(row.get("user"), row.get("assistant"), "conversations")
    except Exception:
        pass

    try:
        ddir = Path(paths.get("dir") or ".")
        for f in sorted((ddir / "distill").glob("*.jsonl")) if (ddir / "distill").is_dir() else []:
            for line in f.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if not isinstance(row, dict):
                    continue
                _add(row.get("user") or row.get("instruction") or row.get("prompt"),
                     row.get("assistant") or row.get("output") or row.get("response"), "files")
    except Exception:
        pass

    try:
        from ..supertrain import TEACHER_PAIRS  # 延迟导入，避免循环依赖
        for u, a in TEACHER_PAIRS:
            _add(u, a, "teacher_pairs")
    except Exception:
        pass

    try:
        from . import selfmade_corpus  # 自造语料：规则生成，可复现、不含第三方内容
        for u, a in selfmade_corpus.all_pairs():
            _add(u, a, "selfmade")
    except Exception:
        pass

    meta = {"stage": "distill", "required": bool(required), "pairs": len(pairs),
            "sources": counts, "min_pairs": int(min_pairs)}
    if log:
        log(f"蒸馏阶段：并入教师示范语料 {len(pairs)} 条 {counts}")
    if required and len(pairs) < int(min_pairs):
        raise DistillRequiredError(
            f"训练必须包含蒸馏阶段，但只找到 {len(pairs)} 条蒸馏语料（门槛 {min_pairs}）。"
            "请先跑 `amika-ng selfmodel distill`（教师可用云端 key / Copilot 直连 / 本地模型，"
            "仅研发训练用），或把合法导出的教师对话放进 store/distill/*.jsonl。")
    return pairs, meta


def train_from_config(cfg: Optional[dict], *, steps: Optional[int] = None, lr: Optional[float] = None,
                      batch: Optional[int] = None, conversations: Optional[list] = None,
                      store_dir=None, fresh: bool = False, seed: Optional[int] = None,
                      verbose: bool = True, log_fn: Optional[Callable[[str], None]] = None,
                      extra_pairs: Optional[list] = None, resume: bool = False,
                      tokenizer_path=None) -> dict:
    sc = dict((cfg or {}).get("selfmodel") or {})
    tr = dict(DEFAULT_TRAIN)
    tr.update({k: v for k, v in (sc.get("train") or {}).items() if v is not None})
    arch = str(sc.get("arch") or "selflm").lower()
    lm_arch = arch in ("latent_moe", "latent-moe", "lm")
    mc = dict(DEFAULT_LM_CONFIG if lm_arch else DEFAULT_MODEL_CONFIG)
    mc.update({k: v for k, v in (sc.get("model") or {}).items() if v is not None})
    cls = LatentMoELM if lm_arch else SelfLM
    paths = model_paths(cfg, store_dir)
    paths["dir"].mkdir(parents=True, exist_ok=True)
    if not fresh:
        try:
            seed_from_builtin(cfg, store_dir)
        except Exception:
            pass

    def log(msg: str) -> None:
        if verbose:
            if log_fn is not None:
                log_fn(msg)
            else:
                print(msg, flush=True)

    total_steps = int(steps if steps is not None else tr["steps"])
    lr0 = float(lr if lr is not None else tr["lr"])
    B = int(batch if batch is not None else tr["batch"])
    rng = np.random.default_rng(int(seed if seed is not None else tr["seed"]))

    # 1) 语料：**先过蒸馏阶段**（教师示范语料必须并进来），再叠种子语料 + 扩展语料 + 真实对话
    dcfg = tr.get("distill") if isinstance(tr.get("distill"), dict) else {}
    distill_required = dcfg.get("required", True) is not False
    distill_pairs, distill_meta = distill_stage_pairs(
        cfg, paths, min_pairs=int(dcfg.get("min_pairs", 40)),
        required=distill_required, log=log)
    merged_extra = list(extra_pairs or []) + list(distill_pairs)
    use_extended = bool(tr.get("use_extended_corpus", True))
    pairs, n_conv, n_paper, n_fulltext, n_ext = collect_train_pairs(paths, conversations=conversations,
                                                                    extra_pairs=merged_extra, use_extended=use_extended)
    ext_pairs = [None] * n_ext  # 仅用于日志/元数据里的计数（保持既有字段名）

    # 2) 分词器：续训且已有分词器时直接复用；全新训练则在当前语料上学习 BPE 合并
    all_pairs = pairs
    extra_var_train, extra_var_val = corpus_mod.split_augmented(all_pairs, n_variants=3)
    aug_pairs = extra_var_train + extra_var_val
    if tokenizer_path and Path(tokenizer_path).is_file():
        # 显式指定分词器：用于"词表、参数、语料三项一起抬"的重建训练。
        # 不指定时行为完全不变（续训复用、全新训练现学），避免影响既有调用方。
        tok = SelfTokenizer.load(Path(tokenizer_path))
        tok_learned = False
    elif (not fresh) and paths["tokenizer"].is_file() and paths["model"].is_file():
        tok = SelfTokenizer.load(paths["tokenizer"])
        tok_learned = False
    else:
        merges = int(tr.get("merges") or 420)
        tok = SelfTokenizer().train(corpus_mod.dialogues_as_text(pairs + aug_pairs), vocab_size=260 + merges, min_pair_count=2)
        tok_learned = True
    max_seq = int(mc.get("max_seq") or 128)

    # 3) 固定留出验证集：每条对话的「最后一种新问法」永远不进训练（答案本身在训练集里见过），
    #    验证损失衡量的就是「换个问法还认不认得」。每次训练的验证集完全相同，
    #    所以可以在不同训练轮次/不同语料规模之间直接比较，早停与自动回滚才有意义。
    val_pairs = list(extra_var_val)
    train_pairs = list(all_pairs) + list(extra_var_train)

    # 3.5) 课程学习 + 防遗忘回放（clean-room 自研，默认关闭）：
    #      难度=样本 token 长度；按"学期"逐步放开更难样本；回放=混入上一学期样本池，
    #      使旧知识不被新难度冲掉（虚拟学生"成长但不遗忘"）。
    cur_cfg = tr.get("curriculum") or {}
    stages = int(cur_cfg.get("stages", 0)) if isinstance(cur_cfg, dict) else int(cur_cfg or 0)
    # 兼容两种键路径：training.curriculum.{replay_ratio,snapshot_steps}（growth.growth_hint()
    # 返回的 curriculum_hint 就是扁平一层的结构，直觉上会整体塞进 curriculum）与旧写法
    # training.{replay_ratio,snapshot_steps}。历史行为（缺省 0.0）保持不变。
    _cur = cur_cfg if isinstance(cur_cfg, dict) else {}
    replay_ratio = float(tr.get("replay_ratio") or _cur.get("replay_ratio") or 0.0)
    _snap_raw = tr.get("snapshot_steps") or _cur.get("snapshot_steps") or []
    snap_steps = {int(s) for s in _snap_raw if 0 < int(s) <= total_steps}
    difficulty = np.asarray([len(tok.encode(u + " " + a)) for u, a in train_pairs], dtype=np.int64)
    order = np.argsort(difficulty, kind="stable")
    reservoir = np.empty(0, dtype=np.int64)
    last_stage = -1
    replay_used = 0
    snapshots: list = []
    # 保留集（retention）必须来自「本轮训练没见过的样本」，否则量到的是训练集拟合度、
    # 不是遗忘。旧实现取 train_pairs 里最短 1/4（训练集自身子集），于是出现
    # growth_ledger 里 BWT 为正而 retention 归零的自相矛盾。默认改用固定留出集
    # val_pairs（"每条对话换一种新问法"，训练语义上不进梯度）；确实要复现旧口径时
    # 显式传 training.retention_source="train_short"。
    _ret_src = str(tr.get("retention_source") or "holdout")
    if _ret_src == "train_short" or len(val_pairs) < 4:
        retention_pairs = [train_pairs[i] for i in order[:max(4, len(order) // 4)]]
        _ret_src = "train_short"
    else:
        retention_pairs = list(val_pairs)
        _ret_src = "holdout_val"

    # 4) 模型：续训则加载旧权重（要求配置一致），否则新建
    base_val = None
    ck_model = ck_meta = None
    model = None
    if resume and not fresh:
        ck_model, ck_prev, ck_meta = _load_rolling_checkpoint(paths, tok, max_seq, cls, mc, int(tr["seed"]))
        if ck_model is not None:
            model = ck_model
            base_val = evaluate(model, tok, val_pairs, max_seq - 1)
            log(f"[selfmodel] 发现滚动检查点：已训 {ck_meta.get('step')} 步、best_val={ck_meta.get('best_val')}，从这个点接续")
    if model is None and (not fresh) and paths["model"].is_file() and (not tok_learned):
        model = _load_any(paths["model"])
        if (model.cfg["vocab_size"] != tok.vocab_size or model.cfg["max_seq"] != max_seq):
            model = cls({**mc, "vocab_size": tok.vocab_size}, seed=int(tr["seed"]))
        else:
            base_val = evaluate(model, tok, val_pairs, max_seq - 1)
    elif model is None:
        model = cls({**mc, "vocab_size": tok.vocab_size}, seed=int(tr["seed"]))
    prev = dict(model.meta or {})
    if ck_meta:
        # 检查点里的进度信息优先（meta.json 里可能是更早一次完整落盘的记录）
        prev["steps"] = max(int(prev.get("steps") or 0), int(ck_meta.get("step") or 0))
    t0 = time.time()
    opt = AdamW(model.params, lr=lr0)
    # 5) 断点续训：把优化器一阶/二阶矩、更新步数、随机数状态一起接回来。
    #    只接模型权重不接优化器 = 每轮都要重新暖机，等于半程重启（这是 T150 要修的点）。
    start_step = 0
    resumed = False
    if resume and not fresh:
        opt_dir = (Path(paths["dir"]) / CKPT_DIR_NAME) if ck_meta else paths["dir"]
        try:
            start_step, resumed = _restore_opt_state(opt, opt_dir, prev)
        except Exception as exc:  # noqa: BLE001
            log(f"[selfmodel] 续训状态读取失败，按新训继续：{exc}")
            start_step, resumed = 0, False
        if resumed:
            rng_state = (ck_meta or {}).get("rng_state") or prev.get("rng_state")
            if isinstance(rng_state, dict):
                try:
                    rng.bit_generator.state = rng_state
                except Exception:  # noqa: BLE001
                    pass
            log(f"[selfmodel] 续训：接回优化器状态，已完成 {start_step} 步，本轮到 {start_step + total_steps} 步")
    log(f"[selfmodel] 开始训练: 参数={model.n_params} 词表={tok.vocab_size} 对话={len(pairs)}（扩展语料 {len(ext_pairs)}，真实收集 {n_conv}，论文问答 {n_paper}，正文级 {n_fulltext}） "
        f"训练样本={len(train_pairs)} 验证样本={len(val_pairs)} steps={total_steps} batch={B} lr={lr0} 多模态={use_extended}")
    if base_val is not None:
        log(f"[selfmodel] 续训前验证损失: {base_val:.4f}")

    history = list(prev.get("history") or [])
    losses: list[float] = []
    warmup = max(1, int(tr["warmup"]))
    val_every = max(1, int(tr.get("val_every") or 25))
    best_val = base_val if base_val is not None else float("inf")
    if ck_meta and ck_meta.get("best_val") is not None:
        best_val = min(best_val, float(ck_meta["best_val"]))
    best_params = {k: v.copy() for k, v in model.params.items()} if base_val is not None else None
    best_steps = int(prev.get("steps") or 0)
    ckpt_every = max(1, int(tr.get("ckpt_every") or 25))
    sched_total = start_step + total_steps  # 续训时学习率按"全程步数"退火，不从头再来一遍
    for step in range(1, total_steps + 1):
        gstep = start_step + step
        # 学习率：线性预热 + 余弦退火（按全局步数算，续训能无缝接上）
        if gstep <= warmup:
            lr = lr0 * gstep / warmup
        else:
            frac = (gstep - warmup) / max(1, sched_total - warmup)
            lr = lr0 * (float(tr["min_lr_ratio"]) + (1.0 - float(tr["min_lr_ratio"])) * 0.5 * (1.0 + math.cos(math.pi * frac)))
        if stages > 1:
            s = min(stages - 1, (gstep - 1) * stages // max(1, sched_total))
            pool = order[:max(B, int(math.ceil((s + 1) / stages * len(order))))]
            if s != last_stage:
                if s > 0:
                    prev_pool = order[:max(B, int(math.ceil(s / stages * len(order))))]
                    reservoir = rng.choice(prev_pool, size=min(1024, prev_pool.size), replace=False)
                last_stage = s
        else:
            pool = order
        n_rep = min(int(round(B * replay_ratio)), B - 1) if (reservoir.size and B > 1) else 0
        idx_main = rng.choice(pool, size=B - n_rep, replace=True)
        if n_rep:
            idx = np.concatenate([idx_main, rng.choice(reservoir, size=n_rep, replace=True)])
            replay_used += 1
        else:
            idx = idx_main
        ids_arr, tg_arr = _make_batch(tok, train_pairs, idx, max_seq - 1)
        loss, grads = model.loss_and_grads(ids_arr, tg_arr)
        _clip_grads(grads, float(tr["grad_clip"]))
        opt.step(model.params, grads, lr=lr)
        losses.append(float(loss))
        if step in snap_steps:
            sp = paths["dir"] / f"snap_{step}.npz"
            model.save(sp)
            tok.save(paths["dir"] / f"snap_{step}_tokenizer.json")
            sv = evaluate(model, tok, val_pairs, max_seq - 1)
            rv = evaluate(model, tok, retention_pairs, max_seq - 1)
            snapshots.append({"step": step, "val_loss": sv, "retention_loss": rv,
                              "model_path": str(sp)})
            log(f"[selfmodel]   snapshot step={step} val={sv:.4f} retention={rv:.4f}")
        log_now = (step % max(1, int(tr["log_every"])) == 0 or step == 1 or step == total_steps)
        if log_now:
            avg = float(np.mean(losses[-max(1, int(tr["log_every"])):]))
            log(f"[selfmodel] step {step}/{total_steps} loss={loss:.4f} avg={avg:.4f} lr={lr:.5f} ({time.time() - t0:.1f}s)")
        # 验证 + 早停：只保留验证损失最优的权重，避免小语料上过拟合把验证集背坏
        if val_every and (step % val_every == 0 or step == total_steps):
            cur_val = evaluate(model, tok, val_pairs, max_seq - 1)
            if cur_val < best_val - 1e-4:
                best_val = cur_val
                best_params = {k: v.copy() for k, v in model.params.items()}
                best_steps = int(prev.get("steps") or 0) + step
            if log_now:
                log(f"[selfmodel]   val_loss={cur_val:.4f} best={best_val:.4f}")
        # 滚动检查点：与验证同频（默认 25 步），被杀最多回退一个窗口
        if step % ckpt_every == 0 or step == total_steps:
            try:
                _save_rolling_checkpoint(model, tok, opt, paths, step=start_step + step,
                                         total=sched_total, best_val=best_val,
                                         best_steps=best_steps, rng=rng)
            except Exception as exc:  # noqa: BLE001
                log(f"[selfmodel] 检查点写入失败（不影响训练）：{exc}")
    if best_params is not None and best_val < float("inf"):
        model.params = best_params
    cur_val_after = evaluate(model, tok, val_pairs, max_seq - 1)

    val_loss = cur_val_after
    train_loss = float(np.mean(losses[-max(1, min(50, len(losses))):])) if losses else float("nan")
    total_steps_done = best_steps if best_params is not None else int(prev.get("steps") or 0) + total_steps
    model.meta = {
        **prev,
        "version": "1.0",
        "steps": total_steps_done,
        "best_val": best_val,
        "trained_at": time.time(),
        "train_loss": train_loss,
        "val_loss": val_loss,
        "corpus_pairs": len(pairs),
        "collected_pairs": n_conv,
        "paper_pairs": n_paper,
        "fulltext_pairs": n_fulltext,
        "extended_pairs": len(ext_pairs),
        "multimodal": use_extended,
        "modalities": ["text", "image_condition"] if use_extended else ["text"],
        "corpus_stats": corpus_ext_mod.corpus_stats() if use_extended else {},
        "distill": distill_meta,
        "vocab_size": tok.vocab_size,
        "arch": "amika-latent-moe-v1" if lm_arch else "amika-self-transformer-v1",
        "origin": "original numpy implementation",
        "history": (history + [{"ts": time.time(), "steps": total_steps, "train_loss": train_loss, "val_loss": val_loss, "pairs": len(pairs)}])[-20:],
        # 续训所需的三样东西：优化器状态文件、随机数状态、本轮配置摘要（按这些字段能复原同一训练）
        "optimizer": {"file": OPT_STATE_FILE, "step": int(opt.t),
                      "betas": [opt.b1, opt.b2], "weight_decay": opt.wd, "lr0": lr0},
        "rng_state": _jsonable(rng.bit_generator.state),
        "resumed_from": start_step if resumed else 0,
        "train_config": {"steps": total_steps, "batch": B, "lr0": lr0, "warmup": warmup,
                         "grad_clip": float(tr["grad_clip"]), "arch": arch,
                         "seed": int(tr["seed"])},
    }
    model.save(paths["model"])
    tok.save(paths["tokenizer"])
    _save_opt_state(opt, paths["dir"])
    summary = {
        "model_path": str(paths["model"]), "tokenizer_path": str(paths["tokenizer"]),
        "params": model.n_params, "vocab_size": tok.vocab_size, "steps": total_steps,
        "steps_total": total_steps_done, "train_loss": train_loss, "val_loss": val_loss,
        "val_loss_before": base_val, "pairs": len(pairs), "train_pairs": len(train_pairs), "val_pairs": len(val_pairs),
        "collected_pairs": n_conv,
        "paper_pairs": n_paper,
        "fulltext_pairs": n_fulltext,
        "extended_pairs": len(ext_pairs), "multimodal": use_extended,
        "modalities": ["text", "image_condition"] if use_extended else ["text"],
        "corpus_stats": corpus_ext_mod.corpus_stats() if use_extended else {},
        "distill": distill_meta,
        "elapsed_s": round(time.time() - t0, 1), "config": {**mc, "vocab_size": tok.vocab_size},
        "curriculum": {"stages": stages, "replay_ratio": replay_ratio,
                       "replay_batches": replay_used, "snapshot_steps": sorted(snap_steps)},
        "snapshots": snapshots, "retention_pairs": len(retention_pairs),
        "retention_source": _ret_src,
        # 续训可复原信息（与 model.meta 同步，读 meta.json 就能判断能不能接着练）
        "optimizer": {"file": OPT_STATE_FILE, "step": int(opt.t),
                      "betas": [opt.b1, opt.b2], "weight_decay": opt.wd, "lr0": lr0},
        "rng_state": _jsonable(rng.bit_generator.state),
        "resumed_from": start_step if resumed else 0,
        "train_config": {"steps": total_steps, "batch": B, "lr0": lr0, "warmup": warmup,
                         "grad_clip": float(tr["grad_clip"]), "arch": arch,
                         "seed": int(tr["seed"])},
    }
    paths["meta"].write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"[selfmodel] 完成: 验证损失={val_loss:.4f} 用时={summary['elapsed_s']}s 权重={paths['model']}")
    return summary


def load_model(cfg_or_dir=None, *, store_dir=None):
    """按配置或目录加载 (model, tokenizer)；不存在返回 None。"""
    if isinstance(cfg_or_dir, (str, Path)):
        paths = model_paths(None, cfg_or_dir)
        active = paths["dir"] if _readable_dir(paths["dir"]) else None
    else:
        paths = model_paths(cfg_or_dir, store_dir)
        active = resolve_read_dir(cfg_or_dir, store_dir)
    if active is None:
        return None
    paths = model_paths(None, active)
    model = _load_any(paths["model"])
    tok = SelfTokenizer.load(paths["tokenizer"])
    if tok.vocab_size != model.cfg["vocab_size"]:
        raise ValueError(f"分词器词表({tok.vocab_size})与模型({model.cfg['vocab_size']})不一致，请重新训练")
    return model, tok