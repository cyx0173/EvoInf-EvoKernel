import torch


def get_inputs(axes_and_scalars, device):
    """Inputs for one workload (called with a fixed seed, once per correctness round)."""
    rows, hidden = axes_and_scalars["rows"], axes_and_scalars["hidden"]
    return {
        "x": torch.randn(rows, hidden, dtype=torch.bfloat16, device=device),
        "weight": (1.0 + 0.1 * torch.randn(hidden, device=device)).to(torch.bfloat16),
        "eps": 1e-6,
    }


def run(x, weight, eps):
    """Ground truth: plain eager torch, fp32 accumulation."""
    xf = x.float()
    y = xf * torch.rsqrt(xf.pow(2).mean(dim=-1, keepdim=True) + eps)
    return (y * weight.float()).to(x.dtype)
