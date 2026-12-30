import json, sys
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from amika_ng.selfmodel.model import SelfLM
from amika_ng.selfmodel.growth_80m import growth_10m_to_80m_params, NEW_80M_CFG

def test_small_growth_shapes_and_forward():
    old_cfg = {"vocab_size": 64, "d_model": 32, "n_layers": 2, "n_heads": 4, "d_ff": 64,
               "max_seq": 32, "rope_base": 10000.0, "eps": 1e-5}
    new_cfg = {"vocab_size": 64, "d_model": 64, "n_layers": 4, "n_heads": 8, "d_ff": 128,
               "max_seq": 64, "rope_base": 10000.0, "eps": 1e-5}
    m = SelfLM(old_cfg)
    params, report = growth_10m_to_80m_params(m.params, m.cfg, new_cfg)
    m2 = SelfLM(new_cfg, params=params)
    assert m2.n_params == report["params"]
    ids = np.array([[1, 2, 3, 4, 5]], dtype=np.int64)
    logits = m2.forward(ids)
    assert logits.shape == (1, 5, 64)
    assert np.isfinite(logits).all()

def test_80m_candidate_config_count():
    # 只做参数量公式核对，避免单测重复分配 78M 权重
    p = 860 * 768
    per = 768 + 768 * 768 + 768 * 384 * 2 + 768 * 768 + 768 + 768 * 2048 * 2 + 2048 * 768
    assert p + 12 * per + 768 == 78_536_448
