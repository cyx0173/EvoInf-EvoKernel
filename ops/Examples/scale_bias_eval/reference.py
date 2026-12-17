import torch


def get_inputs(axes_and_scalars, device):
    """Build the inputs for one workload. Called with a fixed seed, once per correctness round."""
    n = axes_and_scalars["n"]
    return {
        "x": torch.randn(n, dtype=torch.float32, device=device),
        "scale": 2.0,
        "bias": 0.5,
    }


def run(x, scale, bias):
    """Ground truth for the correctness check. Argument order = definition.json inputs."""
    return x * scale + bias
