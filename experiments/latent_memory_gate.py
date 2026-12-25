from torch import nn

class LatentMemoryGate(nn.Module):
  def __init__(self, hidden_size: int):
    super().__init__()
    self.gate = nn.Linear(hidden_size * 2, hidden_size)
    self.candidate = nn.Linear(hidden_size * 2, hidden_size)

  def forward(self, h_t, m_t):
    combined = torch.cat((h_t, m_t), dim=-1)
    g_t = torch.sigmoid(self.gate(combined))
    c_t = torch.tanh(self.candidate(combined))
    m_next = (1 - g_t) * m_t + g_t * c_t
    return m_next, g_t
