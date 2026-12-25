import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import torch
from experiments.latent_memory_gate import LatentMemoryGate, run_sequence


def test_batch_and_state_passing():
    gate = LatentMemoryGate(8)
    states = torch.randn(4, 6, 8)
    m0 = torch.zeros(4, 8)
    m_final, gates, deltas = run_sequence(gate, states, m0)
    assert m_final.shape == (4, 8)
    assert gates.shape == (4, 6, 8)
    assert (gates > 0).all() and (gates < 1).all()


def test_gradient_flows():
    gate = LatentMemoryGate(8)
    states = torch.randn(2, 3, 8)
    m_final, _, _ = run_sequence(gate, states, torch.zeros(2, 8))
    m_final.sum().backward()
    assert gate.gate.weight.grad is not None
    assert gate.gate.weight.grad.abs().sum() > 0
