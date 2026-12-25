"""Trainable latent-state memory write gate.

Core module (LatentMemoryGate) is importable directly:
    from experiments.latent_memory_gate import LatentMemoryGate
"""
import torch
from torch import nn


class LatentMemoryGate(nn.Module):
    """m_next = (1 - g_t) * m_t + g_t * c_t, g_t and c_t both trainable."""

    def __init__(self, hidden_size: int):
        super().__init__()
        self.hidden_size = hidden_size
        self.gate = nn.Linear(hidden_size * 2, hidden_size)
        self.candidate = nn.Linear(hidden_size * 2, hidden_size)

    def forward(self, h_t, m_t):
        # h_t, m_t: (batch, hidden) or (batch, seq, hidden)
        combined = torch.cat((h_t, m_t), dim=-1)
        g_t = torch.sigmoid(self.gate(combined))
        c_t = torch.tanh(self.candidate(combined))
        m_next = (1.0 - g_t) * m_t + g_t * c_t
        return m_next, g_t


def run_sequence(gate: LatentMemoryGate, states: torch.Tensor, m0: torch.Tensor):
    """Multi-step forward with explicit state passing.
    states: (batch, seq, hidden); m0: (batch, hidden)
    Returns final memory, all gates, and per-step delta norms."""
    m_t = m0
    gates, deltas = [], []
    for t in range(states.shape[1]):
        m_next, g_t = gate(states[:, t, :], m_t)
        gates.append(g_t)
        deltas.append((m_next - m_t).norm(dim=-1))
        m_t = m_next
    return m_t, torch.stack(gates, dim=1), torch.stack(deltas, dim=1)


def main():
    torch.manual_seed(42)
    hidden, batch, seq_len = 16, 8, 10
    gate = LatentMemoryGate(hidden)

    # Two synthetic sequence classes:
    #  - "retain": random noise tokens, memory should stay near m0
    #  - "update": tokens carry a strong fixed signal, memory should move toward it
    key_signal = torch.randn(hidden)
    noise_states = torch.randn(batch, seq_len, hidden)
    update_states = key_signal.view(1, 1, hidden).expand(batch, seq_len, hidden) \
        + 0.05 * torch.randn(batch, seq_len, hidden)
    m0 = torch.zeros(batch, hidden)

    def loss_on(states):
        m_final, _, _ = run_sequence(gate, states, m0)
        return m_final

    # Before training: measure both errors
    m_noise_before = loss_on(noise_states).detach()
    m_upd_before = loss_on(update_states).detach()
    retain_error_before = m_noise_before.norm(dim=-1).mean().item()
    update_error_before = (m_upd_before - key_signal).norm(dim=-1).mean().item()

    optimizer = torch.optim.Adam(gate.parameters(), lr=5e-3)
    loss_before = None
    for step in range(300):
        m_noise = loss_on(noise_states)
        m_upd = loss_on(update_states)
        loss = m_noise.norm(dim=-1).mean() + (m_upd - key_signal).norm(dim=-1).mean()
        if loss_before is None:
            loss_before = loss.item()
        optimizer.zero_grad()
        loss.backward()
        grad_norm = sum(p.grad.norm().item() for p in gate.parameters()
                        if p.grad is not None)
        optimizer.step()
    loss_after = loss.item()

    # Post-training evaluation (detached, gates must have participated in graph)
    m_noise_after = loss_on(noise_states).detach()
    m_upd_after = loss_on(update_states).detach()
    retain_error = m_noise_after.norm(dim=-1).mean().item()
    update_error = (m_upd_after - key_signal).norm(dim=-1).mean().item()

    with torch.no_grad():
        m_final, gates, deltas = run_sequence(gate, update_states, m0)
    grad_check = torch.autograd.grad(
        loss_on(update_states).sum(), gate.gate.weight,
        allow_unused=True)[0]

    print(f"memory_shape: {tuple(m_final.shape)}")
    print(f"write_gate_values (update seq, mean per step): "
          f"{gates.mean(dim=0).mean(dim=-1).tolist()}")
    print(f"memory_delta (update seq, mean per step): "
          f"{deltas.mean(dim=0).mean().item():.6f}")
    print(f"retain_error: {retain_error:.6f} (before: {retain_error_before:.6f})")
    print(f"update_error: {update_error:.6f} (before: {update_error_before:.6f})")
    print(f"loss_before: {loss_before:.6f}")
    print(f"loss_after: {loss_after:.6f}")
    print(f"grad_norm: {grad_norm:.6f}")
    print(f"gate_weight_grad_nonzero: {grad_check is not None and grad_check.abs().sum().item() > 0}")
    assert retain_error < retain_error_before, "retain did not improve"
    assert update_error < update_error_before, "update did not improve"
    print("OK: gate participates in computation graph; controlled memory updates learned.")


if __name__ == "__main__":
    main()
