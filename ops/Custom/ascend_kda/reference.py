"""Shapes, the deployed chain, and workload loading for the KDA segment task.

Every number here was read from the deployment, not chosen:

  * `config.text_config.linear_attn_config` of GLM-5.3-Flash gives num_heads 64,
    head_dim 128, short_conv_kernel_size 4, gate_lower_bound -5.0, and the
    `kda_layers` list (34 of 45 layers).
  * TP16 makes every per-rank width: local_num_heads 4, local_projection_size
    512, and in_proj's 1796 output columns (q|k|v 512 each + beta 4 + f_a 128 +
    g_a 128; f_a and g_a are `replicated_shard_ids=(4,5)` so they keep the full
    128 on every rank).
  * `quant_model_description.json` of the deployed checkpoint lists every KDA
    projection as FLOAT, so they run `AscendUnquantizedLinearMethod`, i.e.
    `F.linear(x, weight, None)` with the weight cast to FRACTAL_NZ. Only `mlp.*`
    and the MoE experts are W8A8_DYNAMIC. Quantising these projections is a
    change to the deployment, not a reproduction of it -- and it is slower, see
    KdaTASK.md.
  * MTP 3 at bs=1 makes one spec-verify step of T = num_spec + 1 = 4 rows.
"""

from __future__ import annotations

import torch
import torch_npu

torch_npu.npu.config.allow_internal_format = True

HID = 4096
NUM_HEADS = 64
HEAD_DIM = 128
TP = 16
LOCAL_HEADS = NUM_HEADS // TP                       # 4
LOCAL_PROJ = HEAD_DIM * NUM_HEADS // TP             # 512
CONV_K = 4
CONV_DIM = 3 * LOCAL_PROJ                           # 1536
CONV_HISTORY = CONV_K - 1                           # 3 taps the next token needs
IN_PROJ_OUT = 3 * LOCAL_PROJ + LOCAL_HEADS + 2 * HEAD_DIM   # 1796
NUM_SPEC = 3
T_DEPLOY = NUM_SPEC + 1                             # 4
LOWER_BOUND = -5.0
RMS_EPS = 1e-5
MAX_RECURRENT_TOKENS = 8                            # KDA_MAX_RECURRENT_TOKENS
NZ = 29

#: The 34 KDA layers of the 45, from linear_attn_config.kda_layers.
KDA_LAYERS = [i for i in range(45) if i % 4 != 3]

DTYPE = torch.bfloat16


def to_nz(w, device):
    """An ND host weight in the layout `AscendUnquantizedLinearMethod` leaves it:
    FRACTAL_NZ on the device. Slicing an NZ tensor does not give an NZ tensor, so
    anything that builds a partial weight comes back through here."""
    return torch_npu.npu_format_cast(w.to(device).contiguous(), NZ)


def conv_state_len(rows):
    """The conv cache's state_len for a serve whose `num_spec + 1` is `rows`.

    `MambaStateShapeCalculator.kda_state_shape` allocates
    `conv_kernel_size - 1 + num_spec`: three taps of real history plus one scratch
    column per speculative token, so the AscendC update can slide the window
    across the draft-verify tokens without reading past the allocation. At the
    deployed MTP 3 that is 3 + 3 = 6.

    `is_conv_state_dim_first()` is False on this box, so the layout is SD:
    `[slots, state_len, dim]`, and `_forward_core` does not transpose. Keep it
    contiguous -- `causal_conv1d` falls back to a staging copy when
    `stride(2) != 1`, which is a different code path from the engine's.
    """
    return CONV_HISTORY + rows - 1


def vendor_ops():
    """The two vendor kernels the deployed chain calls. Imported lazily so the
    module can be read without a card."""
    from vllm_ascend.models.glm5next.ops.causal_conv1d import causal_conv1d
    from vllm_ascend.models.glm5next.ops.kda import recurrent_kda

    return causal_conv1d, recurrent_kda


def make_o_norm(device):
    """`FusedRMSNormGated(128, activation="sigmoid")`, built the way the engine
    builds it. It is a vLLM CustomOp: it resolves its forward at __init__ from
    the ambient compilation config, so it cannot be constructed bare. Use the
    serve's own cudagraph mode, since that is what picks the dispatch."""
    from vllm.config import CompilationConfig, VllmConfig, set_current_vllm_config
    from vllm.third_party.flash_linear_attention.ops.kda import FusedRMSNormGated

    cfg = VllmConfig(compilation_config=CompilationConfig(cudagraph_mode="FULL_DECODE_ONLY"))
    with set_current_vllm_config(cfg):
        return FusedRMSNormGated(HEAD_DIM, activation="sigmoid").to(device).to(DTYPE)


class Layer:
    """One KDA layer's parameters and caches, in the engine's own layouts.

    Weights are handed to `run` by reference and must never be modified.
    `w_in` / `w_fb` / `w_gb` / `w_o` are FRACTAL_NZ, as
    `AscendUnquantizedLinearMethod.process_weights_after_loading` leaves them;
    `conv_w` is the merged q|k|v weight, ND, as `_merged_conv_weight` builds it
    (prefixes containing "conv1d" are excluded from the NZ cast).
    """

    __slots__ = (
        "_conv_states",
        "a_log",
        "conv_w",
        "device",
        "dt_bias",
        "host",
        "idx",
        "norm_w",
        "o_norm",
        "recurrent_state",
        "slots",
        "w_fb",
        "w_gb",
        "w_in",
        "w_o",
    )

    def __init__(self, idx, device, slots, seed):
        g = torch.Generator(device="cpu").manual_seed(seed)
        self.device, self.slots = device, slots
        self._conv_states = {}
        #: The ND host values behind the NZ weights. Nothing in the scored path
        #: reads these; `tools/calibrate.py` needs them because a slice of an NZ
        #: tensor is not NZ, so building a split weight means re-casting from ND.
        self.host = {}

        def nz(out_f, in_f, name=None):
            w = (torch.randn(out_f, in_f, generator=g) * in_f ** -0.5).to(DTYPE)
            if name:
                self.host[name] = w
            return torch_npu.npu_format_cast(w.to(device).contiguous(), NZ)


        self.idx = idx
        self.w_in = nz(IN_PROJ_OUT, HID, "w_in")
        self.w_fb = nz(LOCAL_PROJ, HEAD_DIM, "w_fb")
        self.w_gb = nz(LOCAL_PROJ, HEAD_DIM, "w_gb")
        self.w_o = nz(HID, LOCAL_PROJ, "w_o")
        self.conv_w = (
            (torch.randn(CONV_K, CONV_DIM, generator=g) * 0.2).to(DTYPE).to(device).contiguous()
        )
        # A_log keeps the engine's [1, 1, h, 1] shape; dt_bias is per (head, dim).
        self.a_log = (torch.rand(1, 1, LOCAL_HEADS, 1, generator=g) * -2.0).to(device).float()
        self.dt_bias = ((torch.rand(LOCAL_PROJ, generator=g) - 0.5) * 0.4).to(device).float()
        self.norm_w = (0.8 + 0.4 * torch.rand(HEAD_DIM, generator=g)).to(DTYPE).to(device)
        self.o_norm = make_o_norm(device)
        self.o_norm.weight.data.copy_(self.norm_w)
        self.recurrent_state = torch.zeros(slots, LOCAL_HEADS, HEAD_DIM, HEAD_DIM,
                                           dtype=DTYPE, device=device)

    def conv_state(self, rows):
        """This layer's conv cache for a serve of width `rows`, allocated the way
        the engine allocates it. One per width, kept because the width ladder
        asks what the same layer would do under another `num_spec`."""
        n = conv_state_len(rows)
        t = self._conv_states.get(n)
        if t is None:
            t = torch.zeros(self.slots, n, CONV_DIM, dtype=DTYPE, device=self.device)
            self._conv_states[n] = t
        return t

    def weights(self):
        return {"w_in": self.w_in, "w_fb": self.w_fb, "w_gb": self.w_gb, "w_o": self.w_o,
                "conv_w": self.conv_w, "a_log": self.a_log, "dt_bias": self.dt_bias,
                "norm_w": self.norm_w, "o_norm": self.o_norm}


class Meta:
    """Exactly the device tensors `_forward_core` reads out of
    `GDNAttentionMetadata.spec_decode_metadata`, for one request (bs=1).

    `cache_indices` is `block_table_tensor[:num_spec_decodes, :num_spec+1]`: one
    row per request, holding that request's `num_spec+1` mamba slots -- the
    commit slot in column 0 and the speculative checkpoints after it. They are
    distinct slots, not a repeat of one.

    The two vendor ops read it differently, and both readings are in their
    source. `causal_conv1d` takes `cache_indices[:, 0]`: the conv touches only
    the commit slot. `recurrent_kda` takes `state_indices[:num_seqs]`, which with
    one request is the whole `[1, rows]` row: the recurrent op touches every
    slot. A candidate that treats the two alike is wrong on one of them.

    `num_accepted` changes on every step and is read on the device inside the
    engine's graph. A candidate may not read it on the host inside `run`.
    """

    __slots__ = (
        "cache_indices",
        "conv_out",
        "nreq",
        "num_accepted",
        "query_start_loc",
        "rows",
        "total_rows",
    )

    #: `causal_conv1d` sets `null_block_id = 0` on its no-copy path and reads the
    #: commit slot as `cache_indices[:, 0]`, so a call whose commit slot is 0 is
    #: skipped silently and writes nothing at all. Rejected here rather than
    #: discovered as a page of zeros.
    NULL_SLOT = 0

    def __init__(self, rows, slot_ids, accepted, device, nreq=1, extra_slots=()):
        slot_ids = list(slot_ids)
        if len(slot_ids) != rows:
            raise ValueError(f"spec_state_indices needs num_spec+1 = {rows} slots")
        if slot_ids[0] == self.NULL_SLOT:
            raise ValueError(
                f"slot {self.NULL_SLOT} is the null block: causal_conv1d skips a "
                f"request whose commit slot is {self.NULL_SLOT} and writes nothing")
        if len(set(slot_ids)) != rows:
            raise ValueError(f"the {rows} speculative slots must be distinct: {slot_ids}")
        self.rows = rows
        #: How many REAL requests share this call. The capture driver builds
        #: `num_reqs = min(max_num_seqs, cdiv(num_tokens, 1 + num_spec))`
        #: requests of `rows` tokens each, and every one of them is real --
        #: `actual_request_count == graph_request_count`, so the builder's
        #: padding slice is empty. Fifteen of the serve's seventeen captured
        #: graphs have nreq > 1.
        self.nreq = nreq
        self.total_rows = rows * nreq
        # Cumulative boundaries, one per request. A candidate that reads T off
        # the token tensor instead of honouring these computes across the
        # request boundary -- which does not raise, because the shapes stay
        # divisible, and is exactly how a wrong answer gets out silently.
        self.query_start_loc = torch.tensor(
            [i * rows for i in range(nreq + 1)], dtype=torch.int32, device=device)
        extra = [list(s) for s in extra_slots]
        if len(extra) != nreq - 1:
            raise ValueError(f"nreq={nreq} needs {nreq - 1} extra slot rows, got {len(extra)}")
        for row in extra:
            if len(row) != rows:
                raise ValueError(f"each request needs {rows} slots: {row}")
            if row[0] == self.NULL_SLOT:
                raise ValueError(f"slot {self.NULL_SLOT} is the null block")
        self.cache_indices = torch.tensor(
            [list(slot_ids), *extra], dtype=torch.int32, device=device)
        # Each request accepted a different number last step, which is what the
        # serve looks like and what a candidate must not collapse to one value.
        self.num_accepted = torch.tensor(
            [accepted] + [(accepted + i) % rows + 1 for i in range(nreq - 1)],
            dtype=torch.int32, device=device)
        # conv_meta.output_buffer: engine-owned, carved from the graph pool, and
        # sized by the bucket rather than by one request.
        self.conv_out = torch.zeros(self.total_rows, CONV_DIM, dtype=DTYPE, device=device)


def deployed_chain(hidden_states, w, conv_state, recurrent_state, meta):
    """The chain the engine runs, op for op: the baseline and the reference.

    Mirrors `Glm5NextLinearAttention._forward` / `_forward_core` on the
    steady-state spec-verify path (bs=1, MTP 3): `use_spec` is True,
    `spec_token_indx == arange(T)` so the index_selects are identity and are
    skipped, `non_spec_token_indx` is empty so `q_ns is None` and the function
    returns right after the spec branch. The spec branch passes no
    `output_buffer` to `recurrent_kda`, so `write_recurrent_output` is not on
    this path.

    Returns the rank-local `[T, HID]` partial sum. The engine's all-reduce sits
    on `o_proj`'s tail and is outside this segment.
    """
    causal_conv1d, recurrent_kda = vendor_ops()
    # The bucket, not the request. The engine reshapes and convolves over the
    # whole captured width; only the return is the request's.
    rows = meta.total_rows

    projected = torch.nn.functional.linear(hidden_states, w["w_in"], None)
    qkv, beta_raw, f_a, g_a = projected.split(
        [3 * LOCAL_PROJ, LOCAL_HEADS, HEAD_DIM, HEAD_DIM], dim=-1)
    beta = beta_raw.unsqueeze(0)
    g1 = torch.nn.functional.linear(f_a, w["w_fb"], None).reshape(1, rows, LOCAL_HEADS, HEAD_DIM)
    g2 = torch.nn.functional.linear(g_a, w["w_gb"], None).reshape(rows, LOCAL_HEADS, HEAD_DIM)

    qkv = causal_conv1d(qkv, w["conv_w"], conv_state, meta.query_start_loc,
                        meta.cache_indices, run_mode=1,
                        num_accepted_tokens=meta.num_accepted,
                        output_buffer=meta.conv_out)
    q, k, v = (x.reshape(1, rows, LOCAL_HEADS, HEAD_DIM)
               for x in qkv.split(LOCAL_PROJ, dim=-1))

    core = recurrent_kda(q, k, v, g1, beta, recurrent_state, meta.query_start_loc,
                         meta.cache_indices, w["a_log"], w["dt_bias"], LOWER_BOUND,
                         meta.num_accepted)
    core = w["o_norm"](core, g2)
    out = torch.nn.functional.linear(core.reshape(rows, -1), w["w_o"], None)
    # Every row is a real request's, so every row is scored. At nreq=1 this is
    # the whole tensor and nothing already measured moves.
    return out


# ---------------------------------------------------------------------------
# custom-op entry points (the KDA evaluator builds inputs itself; get_inputs is
# kept so the framework's solution.json / seed derivation has the standard shape)
# ---------------------------------------------------------------------------

def get_inputs(axes_and_scalars, device):
    """Standard custom-input hook (unused by the KDA evaluator; see eval.py)."""
    return {}


def run(hidden_states, w, conv_state, recurrent_state, meta):
    """Correctness reference / seed kernel: the deployed chain, op for op."""
    return deployed_chain(hidden_states, w, conv_state, recurrent_state, meta)
