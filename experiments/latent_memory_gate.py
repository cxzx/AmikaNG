class LatentMemoryGate(nn.Module):
  def __init__(self, hidden_dim: int, memory_dim: int):
    super().__init__()

    self.write_gate = nn.Linear(
      hidden_dim + memory_dim, memory_dim
    )
    self.candidate = nn.Linear(
      hidden_dim + memory_dim, memory_dim
    )

  def forward(self, h_t, m_t):
    x = torch.cat((h_t, m_t), dim=-1)

    g_t = torch.sigmoid(self.write_gate(x))
    c_t = torch.tanh(self.candidate(x))

    m_next = (1.0 - g_t) * m_t + g_t * c_t

    return m_next, g_t
