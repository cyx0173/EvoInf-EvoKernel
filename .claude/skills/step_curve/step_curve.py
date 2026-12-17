#!/usr/bin/env python3
"""step_curve: draw a three-panel PDF for every kernel task of a run (see SKILL.md here).

Panels 1/2: x = official best score (speedup_vs_sol and sol_score respectively),
y = investment. There is **only one step curve**; the three y axes are **three rulers**
for it: the left axis (wall time) is the curve's real coordinate, while the two right
axes draw no line of their own -- they only put ticks at the height of each step,
labelled with the cumulative output tokens / cumulative cost $ at that moment (all three
grow monotonically with time, so they are the same curve read differently).
Steps go **up-left**: the score stays flat while investment keeps rising (vertical
segment), until a submission pushes the score up (horizontal segment). The marker shape
shows which agent set the step; the faded tail = what was spent after the last score
gain without any further gain.
Panel 3: pie chart of cost share per agent (driver/model) for this task (percent and
absolute value).

Legends always show the **real driver/model**, never the role name from run.yaml
(large_model etc.) -- role names are config placeholders and tell the reader nothing.

Data discipline: scores come only from ledger/submissions.csv (official evals); tokens /
cost come from agent session logs, filtered to **this attempt's time window** -- if the
run directory had a failed launch, the old sessions share the task's cwd, and without
the filter their spend would be counted.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import pathlib
import re
import sys
from typing import Dict, List, Optional, Tuple

import matplotlib

matplotlib.use("Agg")
from urllib.parse import urlparse

import matplotlib.pyplot as plt
import yaml

# dataviz default categorical colors (the first validated slots of palette.md) + neutral ink
PALETTE = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4"]
INK, INK2, GRID = "#1a1a19", "#5f5e56", "#e5e4dc"
MARKERS = ["o", "s", "^", "D", "v"]
# Marker for the curve origin (seed = torch reference): a hollow green circle. It is not a
# step set by any agent; "hollow" distinguishes it from the agents' solid ink markers, and
# the green is the validated one from PALETTE.
SEED_COLOR = "#1baf7a"

# Display name in legends / labels: the internal agent key is "seed" (the starting kernel
# derived from the reference), but to the user it is the torch reference, the curve origin.
DISPLAY = {"seed": "torch reference"}

# Agent names in run.yaml are often role names (large_model / small_model), which tell the
# reader nothing. Legends always show the **real driver/model** (filled in from run.yaml by
# build_display()); role names are only internal keys.
_AGENT_LABEL: Dict[str, str] = {}


def build_display(agent_specs: List[dict], defaults: dict) -> None:
    """Fill _AGENT_LABEL with agent name -> "driver/model" display names."""
    for ag in agent_specs:
        driver = ag.get("driver") or defaults.get("driver") or "?"
        model = norm_model(ag.get("model", "")) or "?"
        _AGENT_LABEL[ag["name"]] = f"{driver}/{model}"


def disp(agent: str) -> str:
    if agent in DISPLAY:
        return DISPLAY[agent]
    return _AGENT_LABEL.get(agent, agent)


# Three y axes = three rulers for the same step curve. The first (wall time) is the curve's
# real coordinate; the other two only place ticks at each step's height, labelled with the
# cumulative tokens / cost at that moment -- all three grow monotonically with time, so
# three lines would be redundant (in practice they even overlap so one gets lost).
# Color is the **axis identity** (spine/ticks/label share it); the single curve is neutral
# ink so it does not compete with the axis colors.
SERIES = (
    ("time", "wall time (min)", "#2a78d6"),
    ("tok", "cumulative output tokens (k)", "#eb6834"),
    ("cost", "cumulative cost ($)", "#1baf7a"),
)

FLOWLOG_ROUND = re.compile(
    r"^\[flow (?P<ts>\S+)\] round (?P<n>\d+) agent=(?P<agent>\S+) ")
FLOWLOG_END = re.compile(r"^\[flow (?P<ts>\S+)\] round (?P<n>\d+) done")


def parse_ts(s: str) -> Optional[float]:
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    try:
        return dt.datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def norm_model(m: str) -> str:
    return (m or "").split("/")[-1]


def build_aliases(prices: dict, provs) -> Dict[str, str]:
    """When the model name a relay returns to the CLI != the name declared in run.yaml,
    map it back via the `_aliases` table in that host's section of api_price.json.

    Observed in practice: on one relay, sessions for a declared model always reported an
    internal code name in `message.model` (consistently across seven runs, while another
    model on the same relay reported its real name). Without the mapping there is no
    error but **silent distortion**: events find no price -> the whole cost ruler is
    marked "no data" and that agent vanishes from the pie, while the token ruler still
    has numbers, so it looks like "this model cost nothing".
    """
    out: Dict[str, str] = {}
    for prov in provs:
        for alias, canon in (prices.get(prov, {}).get("_aliases") or {}).items():
            out[norm_model(alias)] = norm_model(canon)
    return out


def provider_key(base_url: str) -> str:
    """base_url -> pricing provider key (host). Different relays price differently, so
    prices are kept per host; on one host claude (no /v1) and codex (with /v1) share an
    account and prices, so only the host is used."""
    if not base_url:
        return ""
    p = urlparse(base_url if "://" in base_url else "//" + base_url)
    return (p.netloc or p.path).split("/")[0].lower()


# ---------------------------------------------------------------- token events
def claude_events(projects: pathlib.Path) -> List[dict]:
    """[{ts, cwd, model, in, out, cache_r, cache_w}]; deduplicated by message.id, last wins."""
    by_msg: Dict[str, dict] = {}
    for f in sorted(projects.glob("*/*.jsonl")):
        with open(f, errors="replace") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("type") != "assistant":
                    continue
                m = d.get("message") or {}
                u = m.get("usage") or {}
                ts = parse_ts(d.get("timestamp", ""))
                model = norm_model(m.get("model", ""))
                if ts is None or model in ("", "<synthetic>"):
                    continue
                key = m.get("id") or f"{f}:{ts}"
                by_msg[key] = {
                    "ts": ts, "cwd": d.get("cwd", ""), "model": model,
                    "in": u.get("input_tokens") or 0, "out": u.get("output_tokens") or 0,
                    "cache_r": u.get("cache_read_input_tokens") or 0,
                    "cache_w": u.get("cache_creation_input_tokens") or 0,
                }
    return [e for e in by_msg.values()
            if e["in"] + e["out"] + e["cache_r"] + e["cache_w"] > 0]


def codex_events(sessions: pathlib.Path) -> List[dict]:
    """token_count's last_token_usage is incremental; cwd/model come from the session's
    turn_context."""
    out: List[dict] = []
    for f in sorted(sessions.rglob("rollout-*.jsonl")):
        cwd, model = "", ""
        with open(f, errors="replace") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                p = d.get("payload") or {}
                if d.get("type") == "turn_context":
                    cwd = p.get("cwd") or cwd
                    model = norm_model(p.get("model") or model)
                elif d.get("type") == "event_msg" and p.get("type") == "token_count":
                    u = (p.get("info") or {}).get("last_token_usage") or {}
                    ts = parse_ts(d.get("timestamp", ""))
                    if ts is None or not u:
                        continue
                    e = {
                        "ts": ts, "cwd": cwd, "model": model,
                        "in": (u.get("input_tokens") or 0) - (u.get("cached_input_tokens") or 0),
                        "out": u.get("output_tokens") or 0,
                        "cache_r": u.get("cached_input_tokens") or 0,
                        "cache_w": u.get("cache_write_input_tokens") or 0,
                    }
                    if e["in"] + e["out"] + e["cache_r"] + e["cache_w"] > 0:
                        out.append(e)
    return out


def in_workspace(cwd: str, submit_dir: pathlib.Path) -> bool:
    """Event attribution: a cwd of <task>/submit **or any subdirectory of it** counts
    toward this task. Exact matching bit us before: agents `cd` into subdirectories they
    create (one run spent 92 turns / $68.55 inside submit/dev), and an equality match
    dropped that real spend as stale, silently under-counting cost by 27%."""
    p = pathlib.Path(cwd)
    if p == submit_dir or submit_dir in p.parents:
        return True
    # When a run directory gets a slug added afterwards (`mv <old> <old>-<slug>`),
    # the cwd in the sessions still has the old name. Compare only the part
    # after runs/: the old name must be the new name minus "-<slug>", and the remaining
    # components must match. Missing this once turned the token / cost rulers of 24
    # renamed runs into "no session data".
    run_dir = submit_dir.parent.parent.parent
    if "runs" not in p.parts:
        return False
    i = len(p.parts) - 1 - p.parts[::-1].index("runs")
    if i + 1 >= len(p.parts):
        return False
    old = p.parts[i + 1]
    if not (run_dir.name == old or run_dir.name.startswith(old + "-")):
        return False
    rel = submit_dir.relative_to(run_dir)
    rest = pathlib.Path(*p.parts[i + 2:]) if len(p.parts) > i + 2 else pathlib.Path()
    return rest == rel or rel in rest.parents


def cost_of(e: dict, prices: dict, model2prov: Dict[str, str]) -> Optional[float]:
    """prices is layered by provider (host): prices[host][model]. Events only carry the
    model name; run.yaml's model -> provider mapping locates the right relay's price."""
    prov = model2prov.get(e["model"])
    table = prices.get(prov) if prov else None
    p = table.get(e["model"]) if table else None
    if not p:
        return None
    pin = p.get("input_per_mtok", 0.0)
    return (e["in"] * pin
            + e["out"] * p.get("output_per_mtok", 0.0)
            + e["cache_r"] * p.get("cached_input_per_mtok", pin)
            + e["cache_w"] * p.get("cache_write_per_mtok", pin)) / 1e6


# ---------------------------------------------------------------- steps and attribution
def read_steps(sub_csv: pathlib.Path):
    """The seed row is always the curve origin; after that only rows with eval_status=ok
    that improve the best score raise a step.

    Degraded mode: if the task has no ok submission at all (all partial_fail), ok-only
    filtering would reduce the curve to just the seed, hiding the task's only real
    results. In that case fall back to "all rows raise steps" and set degraded=True for
    the caller to annotate (partial_fail geomeans cover passing shapes only, so rows are
    not strictly comparable; for reference only).
    """
    with open(sub_csv) as fh:
        rows = list(csv.DictReader(fh))

    def _v(r):
        return float(r["speedup_vs_sol_geomean"]) if r.get("speedup_vs_sol_geomean") else None

    has_ok = any(r.get("ticket") != "seed" and r.get("eval_status") == "ok"
                 and _v(r) is not None for r in rows)
    has_sub = any(r.get("ticket") != "seed" and _v(r) is not None for r in rows)
    degraded = has_sub and not has_ok

    steps: List[dict] = []
    best = -1.0
    for r in rows:
        v = _v(r)
        if v is None:
            continue
        is_seed = r.get("ticket") == "seed"
        # Filter to ok rows when there are any; with no ok row at all, use every row
        if not is_seed and has_ok and r.get("eval_status") != "ok":
            continue
        if is_seed or v > best:
            best = max(best, v)
            steps.append({
                "speedup": v, "agent": r.get("agent", ""),
                # sol_score: 0.5 = matches baseline, 1.0 = SOL, failure = 0 (same
                # direction as speedup but a different scale -- the two panels use one
                # each as the x axis precisely to show that difference)
                "score": float(r["score_mean"]) if r.get("score_mean") else None,
                "t_end": parse_ts(r.get("ts_eval_end", "")),
                "t_submit": parse_ts(r.get("ts_submit", "")),
                "seed": is_seed,
            })
    t0 = min((parse_ts(r.get("ts_submit", "")) for r in rows
              if parse_ts(r.get("ts_submit", ""))), default=None)
    t_last = max((parse_ts(r.get("ts_eval_end", "")) for r in rows
                  if parse_ts(r.get("ts_eval_end", ""))), default=None)
    return steps, t0, t_last, degraded


def round_intervals(flow_log: pathlib.Path) -> List[Tuple[float, float, str]]:
    """flow.log -> [(start, end, agent)]; fallback attribution for old runs whose agent
    column is empty."""
    if not flow_log.exists():
        return []
    opens: Dict[str, Tuple[float, str]] = {}
    out: List[Tuple[float, float, str]] = []
    with open(flow_log, errors="replace") as fh:
        for line in fh:
            m = FLOWLOG_ROUND.match(line)
            if m:
                opens[m["n"]] = (parse_ts(m["ts"]) or 0, m["agent"])
                continue
            m = FLOWLOG_END.match(line)
            if m and m["n"] in opens:
                t1, agent = opens.pop(m["n"])
                out.append((t1, parse_ts(m["ts"]) or t1, agent))
        return sorted(out)


def attribute(t: Optional[float], rounds) -> str:
    if t is None:
        return ""
    for t1, t2, agent in rounds:
        if t1 - 5 <= t <= t2 + 30:
            return agent
    return ""


def cum_at(events: List[dict], prices: dict, model2prov: Dict[str, str],
           t: Optional[float]):
    tok, cost, priced = 0, 0.0, True
    for e in events:
        if t is not None and e["ts"] > t:
            break
        tok += e["out"]
        c = cost_of(e, prices, model2prov)
        if c is None:
            priced = False
        else:
            cost += c
    return tok, (cost if priced else None)


# ---------------------------------------------------------------- plotting
def _style_axes(ax):
    ax.grid(True, color=GRID, lw=0.8, zorder=0, axis="x")
    ax.tick_params(colors=INK2)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)


def _fmt_val(key: str, v: float) -> str:
    if key == "cost":
        return f"{v:.2f}"
    return f"{v:.0f}" if abs(v) >= 10 else f"{v:.1f}"


def _thin_ticks(pairs, span, min_gap=0.055):
    """Ticks sit at step heights, so labels overlap when two steps are close: keep only
    the **upper** one (the later step with more investment), which also guarantees the
    final tick is always present."""
    out: List[Tuple[float, str]] = []
    for p, label in pairs:
        if out and abs(p - out[-1][0]) < min_gap * span:
            out[-1] = (p, label)
        else:
            out.append((p, label))
    return out


def draw_panel(ax, xs, series, pts_agents, agent_style, xlabel, missing=(),
               tails=None):
    """One panel: **one step curve**, with three y axes as its three rulers.

    x = official score, y = investment. Step direction `where="pre"`: the score stays flat
    while investment keeps rising (vertical segment) until a submission pushes the score
    up (horizontal segment), so corners point **up-left**. Do not change it to "post":
    that would read as "score first, spend later", the opposite of what happened.

    The left axis (wall time) is the curve's real coordinate; the other two axes **draw
    no line**, they only place ticks at each step's height labelled with the cumulative
    tokens / cumulative cost at that moment -- the same curve read with another ruler.
    Spine/ticks/label share a color = axis identity; the curve itself is neutral ink and
    marker shapes distinguish agents.

    `series`: {key: [y...]}; missing keys (e.g. no price, so no cost) are listed in
    `missing` and get a one-line note instead of an empty axis. `tails`: {key: total at
    finish} -- time/tokens/money still burned after the last step without a further
    score gain, drawn as the faded vertical tail.
    """
    _style_axes(ax)
    ax.set_xlabel(xlabel, color=INK)
    shown = [t for t in SERIES if t[0] in series]
    if not shown:
        return {}
    base_key, base_label, base_col = shown[0]
    ys = series[base_key]

    ax.step(xs, ys, where="pre", color=INK, lw=1.6, zorder=2)
    tail = (tails or {}).get(base_key)
    has_tail = tail is not None and ys and tail > ys[-1]
    if has_tail:
        # The tail: spend after the last step with no score gain (score flat, investment rising)
        ax.plot([xs[-1], xs[-1]], [ys[-1], tail], color=INK, lw=1.4,
                ls=(0, (2, 2)), alpha=0.5, zorder=2)
    for x, y, agent in zip(xs, ys, pts_agents):
        st = agent_style.get(agent, {"marker": "o"})
        if agent == "seed":
            ax.scatter([x], [y], s=64, zorder=3, facecolors="none",
                       edgecolors=SEED_COLOR, linewidths=1.6, marker="o")
            continue
        ax.scatter([x], [y], s=64, zorder=3, color=INK, marker=st["marker"],
                   edgecolors="white", linewidths=1.2)
    ax.set_ylabel(base_label, color=base_col)
    ax.tick_params(axis="y", colors=base_col)
    ax.spines["left"].set_color(base_col)

    # Reading rails: a faint horizontal line at each step's height, extending to the
    # rightmost ruler. All three rulers put ticks at these heights; without the line the
    # eye has to track across unaided, and the offset rulers are fairly far apart.
    rails = list(ys) + ([tail] if has_tail else [])
    rail_x = 1.0 + 0.19 * max(0, len(shown) - 2)
    if len(rails) <= 12:
        for y in rails:
            ax.axhline(y, 0, rail_x, color=GRID, lw=0.8, zorder=0,
                       clip_on=False)

    lo, hi = ax.get_ylim()
    span = (hi - lo) or 1.0
    axes = {base_key: ax}
    for i, (key, label, col) in enumerate(shown[1:], start=1):
        a = ax.twinx()
        # rulers must share the curve's coordinates, or ticks will not line up with the steps
        a.set_ylim(lo, hi)
        # shift each extra ruler further right, or spines/ticks/labels overlap
        a.spines["right"].set_position(("axes", 1.0 + 0.19 * (i - 1)))
        a.spines["right"].set_visible(True)
        for s in ("top", "left", "bottom"):
            a.spines[s].set_visible(False)
        a.spines["right"].set_color(col)
        a.set_ylabel(f"{label} at each step", color=col)
        a.tick_params(axis="y", colors=col)
        pairs = [(y, _fmt_val(key, v)) for y, v in zip(ys, series[key])]
        t = (tails or {}).get(key)
        if has_tail and t is not None:
            pairs.append((tail, _fmt_val(key, t)))
        pairs = _thin_ticks(pairs, span)
        a.set_yticks([p for p, _ in pairs])
        a.set_yticklabels([label for _, label in pairs])
        axes[key] = a
    if missing:
        ax.text(0.5, 0.04, " / ".join(missing) + ": no data", ha="center",
                color=INK2, fontsize=8.5, transform=ax.transAxes)
    return axes


def plot_task(task_dir: pathlib.Path, events: List[dict], prices: dict,
              agent_style: dict, model2agent: Dict[str, str],
              model2prov: Dict[str, str]) -> Optional[pathlib.Path]:
    sub = task_dir / "ledger" / "submissions.csv"
    if not sub.exists():
        return None
    steps, t0, t_last, degraded = read_steps(sub)
    if not steps or t0 is None:
        return None
    rounds = round_intervals(task_dir / "logs" / "flow.log")
    for s in steps:
        if not s["agent"] or s["agent"] == "seed":
            s["agent"] = "seed" if s["seed"] else \
                (attribute(s["t_submit"], rounds) or s["agent"] or "?")
    # This attempt's time window: drop stale spend from older launches with the same path
    t_hi = max(t_last or t0, rounds[-1][1] if rounds else t0) + 60
    ev = sorted((e for e in events
                 if in_workspace(e["cwd"], task_dir / "submit")
                 and t0 - 60 <= e["ts"] <= t_hi),
                key=lambda e: e["ts"])

    # 1x3: two "score -> investment" panels (x = speedup / sol_score, one step curve with
    # three vertical rulers) + one cost pie. The two offset rulers extend about 38% of the
    # axes width to the right, so wspace must be generous; tight_layout ignores the space
    # taken by offset spines, so use subplots_adjust by hand.
    fig, axes = plt.subplots(1, 3, figsize=(19, 5.6),
                             gridspec_kw={"width_ratios": [1, 1, 0.85]})
    title = task_dir.name.replace("__", "/", 1)
    fig.suptitle(f"{title} — cost of each official best-score step", color=INK,
                 fontsize=12, y=0.975)
    if degraded:
        fig.text(0.5, 0.905,
                 "no fully-passing (ok) submission — steps include partial_fail; "
                 "geomean covers passing shapes only, cross-row comparison approximate",
                 ha="center", color=INK2, fontsize=8.5)

    agents_of = [s["agent"] for s in steps]

    # Three "investment" readings per step: wall time uses the confirmation time
    # ts_eval_end (the moment the better score was confirmed); tokens / cost use ts_submit
    # (what had been spent when that submission was made).
    series: Dict[str, List[float]] = {}
    missing: List[str] = []
    tails: Dict[str, Optional[float]] = {}
    series["time"] = [((s["t_end"] or s["t_submit"]) - t0) / 60 for s in steps]
    tails["time"] = (t_hi - t0) / 60
    if ev:
        tot_tok, tot_cost = cum_at(ev, prices, model2prov, None)
        toks, costs, priced = [], [], True
        for s in steps:
            tok, cost = cum_at(ev, prices, model2prov, s["t_submit"] or s["t_end"])
            toks.append(tok / 1000)
            if cost is None:
                priced = False
            costs.append(cost)
        series["tok"] = toks
        tails["tok"] = tot_tok / 1000
        if priced:
            series["cost"] = costs
            tails["cost"] = tot_cost
        else:
            missing.append("cost (missing model price)")
    else:
        missing.append("tokens / cost (no session data)")

    # Panels 1/2: x = speedup and sol_score respectively, identical y rulers -- the same
    # investment on a different score scale shows "how much pricier each gain gets once
    # the baseline is matched".
    draw_panel(axes[0], [s["speedup"] for s in steps], series, agents_of,
               agent_style, "best speedup vs SOL (1.0 = SOL)", missing, tails)
    if all(s["score"] is not None for s in steps):
        draw_panel(axes[1], [s["score"] for s in steps], series, agents_of,
                   agent_style, "sol_score (0.5 = baseline, 1.0 = SOL)",
                   missing, tails)
    else:
        _style_axes(axes[1])
        axes[1].text(0.5, 0.5, "no sol_score in ledger", ha="center",
                     color=INK2, transform=axes[1].transAxes)

    # 4) Cost share per agent (a pie, as requested; $ and % labelled directly, no legend needed)
    by_agent: Dict[str, float] = {}
    unpriced = False
    for e in ev:
        c = cost_of(e, prices, model2prov)
        if c is None:
            unpriced = True
            continue
        name = model2agent.get(e["model"]) or attribute(e["ts"], rounds) or e["model"]
        by_agent[name] = by_agent.get(name, 0.0) + c
    ax = axes[2]
    if by_agent:
        names = sorted(by_agent, key=by_agent.get, reverse=True)
        vals = [by_agent[n] for n in names]
        total = sum(vals)
        cols = [agent_style.get(n, {"color": INK2})["color"] for n in names]
        # A smaller radius leaves room for long labels such as claude/deepseek-flash.
        ax.pie(vals, colors=cols, startangle=90, counterclock=False,
               radius=0.82, labeldistance=1.08,
               wedgeprops={"linewidth": 2, "edgecolor": "white"},
               labels=[f"{disp(n)}\n${v:.2f} ({v / total * 100:.0f}%)" for n, v in
                       zip(names, vals)],
               textprops={"color": INK, "fontsize": 8.5})
        # Figure text is always English: the default matplotlib font in the container /
        # on the host has no CJK glyphs, so CJK text renders as a row of empty boxes.
        print(f"[step_curve] {task_dir.name} total cost ${total:.2f}"
              + "".join(f" | {disp(n)} ${v:.2f}" for n, v in zip(names, vals)))
        ax.set_title(f"cost by agent — total ${total:.2f}"
                     + (" (some events unpriced, excluded)" if unpriced else ""),
                     color=INK, fontsize=10)
    else:
        ax.text(0.5, 0.5, "no cost data", ha="center", color=INK2,
                transform=ax.transAxes)
        ax.set_axis_off()

    # Legend: **marker shape = which agent (real driver/model) set the step**; colors are
    # taken by the three y axes, so the shape legend is drawn in ink.
    seen, handles = set(), []
    for a in agents_of:
        label = disp(a or "?")
        if label in seen:
            continue
        seen.add(label)
        if a == "seed":
            handles.append(plt.Line2D(
                [], [], linestyle="none", marker="o", markersize=8,
                markerfacecolor="none", markeredgecolor=SEED_COLOR,
                markeredgewidth=1.6, label=label))
            continue
        handles.append(plt.Line2D(
            [], [], linestyle="none", color=INK2,
            marker=agent_style.get(a, {"marker": "o"})["marker"],
            markersize=8, markeredgecolor="white", label=label))
    if handles:
        fig.legend(handles, [h.get_label() for h in handles], loc="lower center",
                   ncol=max(1, len(handles)), frameon=False, fontsize=9,
                   labelcolor=INK, title="step set by", title_fontsize=9)
    fig.subplots_adjust(left=0.045, right=0.925, top=0.87, bottom=0.19, wspace=0.62)
    out = task_dir / "vis" / "step_curve.pdf"
    out.parent.mkdir(exist_ok=True)
    fig.savefig(out)
    plt.close(fig)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run_dir")
    ap.add_argument("--sessions", default=None,
                    help="session directory; defaults to <run_dir>/.agent-home (where the "
                         "per-run container mounts it). Also accepts an old docker cp "
                         "directory (with claude-projects/ and codex-sessions/)")
    ap.add_argument("--prices", required=True, help="path to api_price.json")
    a = ap.parse_args()

    run_dir = pathlib.Path(a.run_dir).resolve()
    raw = json.loads(pathlib.Path(a.prices).read_text() or "{}")
    # prices is layered by provider (host): {host: {_base_url, model: {...}}}; drop the
    # underscore metadata fields
    prices = {host: {k: v for k, v in table.items() if not k.startswith("_")}
              for host, table in raw.items() if not host.startswith("_")}
    # Session source: each run has one container that mounts /root/.claude/projects and
    # /root/.codex at <run_dir>/.agent-home/{claude/projects, codex}; they survive the
    # container, so read them directly. For old runs, point --sessions at the directory
    # produced by docker cp (claude-projects/codex-sessions).
    sess = pathlib.Path(a.sessions) if a.sessions else run_dir / ".agent-home"
    events: List[dict] = []
    for cand in (sess / "claude" / "projects", sess / "claude-projects"):
        if cand.is_dir():
            events += claude_events(cand)
            break
    for cand in (sess / "codex", sess / "codex-sessions"):
        if cand.is_dir():
            events += codex_events(cand)
            break
    events.sort(key=lambda e: e["ts"])

    cfg = yaml.safe_load((run_dir / "run.yaml").read_text()) or {}
    flow = cfg.get("flow") or {}
    defaults = flow.get("agent_defaults") or {}
    agent_specs = flow.get("agents") or []
    # Legends show the real driver/model, not run.yaml role names (large_model etc.)
    build_display(agent_specs, defaults)
    style = {"seed": {"color": INK2, "marker": "o"}}
    model2agent: Dict[str, str] = {}
    model2prov: Dict[str, str] = {}
    missing: List[str] = []
    for i, ag in enumerate(agent_specs):
        style[ag["name"]] = {"color": PALETTE[i % len(PALETTE)],
                             "marker": MARKERS[i % len(MARKERS)]}
        model = norm_model(ag.get("model", ""))
        prov = provider_key(ag.get("base_url") or defaults.get("base_url", ""))
        model2agent.setdefault(model, ag["name"])
        model2prov.setdefault(model, prov)
        if prov not in prices or model not in prices.get(prov, {}):
            missing.append(f"{model} @ {prov or '(no base_url)'}")
    if missing:
        # New relay / new model: per the SKILL.md protocol, WebSearch first, AskUserQuestion
        # if not found, then write it back into that host's section of api_price.json. Here
        # we only warn; the cost panel will say the price is missing.
        print("⚠️ api_price.json lacks prices for these (model@provider); cost uses known "
              "prices and excludes the missing ones:\n  "
              + "\n  ".join(missing), file=sys.stderr)

    # Relay alias -> name declared in run.yaml (see build_aliases: without it cost is
    # silently dropped). Pass `raw`, not `prices`: the latter has the underscore metadata
    # fields (including `_aliases`) filtered out.
    alias = build_aliases(raw, set(model2prov.values()))
    for e in events:
        e["model"] = alias.get(e["model"], e["model"])
    # Models that **actually appear** in the sessions without a price must be flagged
    # loudly. The check above only covers the line-up declared in run.yaml, while the
    # distortion comes exactly from "declared name != name reported in the session".
    seen = {e["model"] for e in events} - set(model2prov)
    if seen:
        print("⚠️ models seen in the sessions but not in run.yaml / the price table (cost "
              "excluded, the pie will miss them):\n  "
              + "\n  ".join(sorted(seen))
              + "\n  -> if it is a relay alias of a declared model, add it to that host's"
                " `_aliases` in api_price.json.", file=sys.stderr)

    made = []
    for td in sorted((run_dir / "tasks").glob("*")):
        if td.is_dir():
            p = plot_task(td, events, prices, style, model2agent, model2prov)
            if p:
                made.append(p)
                print(f"[step_curve] {p}")
    if not made:
        print("no PDF generated (check that submissions.csv exists)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
