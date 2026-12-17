"""Baseline implementation: a one-row-per-program Triton RMSNorm.

hiker times this once per task (before the agents start) and uses it as the speedup
anchor; it is never shown to the agent.
"""
import torch
import triton
import triton.language as tl


@triton.jit
def _rmsnorm_kernel(x_ptr, w_ptr, y_ptr, n_cols, eps, BLOCK: tl.constexpr):
    row = tl.program_id(0)
    cols = tl.arange(0, BLOCK)
    mask = cols < n_cols
    x = tl.load(x_ptr + row * n_cols + cols, mask=mask, other=0.0).to(tl.float32)
    w = tl.load(w_ptr + cols, mask=mask, other=0.0).to(tl.float32)
    rstd = tl.rsqrt(tl.sum(x * x, axis=0) / n_cols + eps)
    tl.store(y_ptr + row * n_cols + cols, (x * rstd * w).to(tl.bfloat16), mask=mask)


def run(x, weight, eps):
    x = x.contiguous()
    y = torch.empty_like(x)
    rows, hidden = x.shape
    block = triton.next_power_of_2(hidden)
    _rmsnorm_kernel[(rows,)](x, weight, y, hidden, eps, BLOCK=block,
                             num_warps=min(max(block // 256, 1), 16))
    return y
