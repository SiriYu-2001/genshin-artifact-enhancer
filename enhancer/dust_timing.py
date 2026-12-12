"""Paired, single-use Dust timing comparison for a character and inventory snapshot."""
from collections import Counter
from math import sqrt

import numpy as np

from .dust import DustAdvisor, NoComplement
from .longterm import seed_for
from .resource_model import KEYS
from .resource_plan import PlanningInventory


def checked_days(values):
    if (not isinstance(values, list) or not 1 <= len(values) <= 2 or
            any(type(day) is not int or not 0 <= day <= 365 for day in values)):
        raise ValueError("请选择一或两个 0–365 天的刷取期限")
    return sorted(set(values))


def mean_interval(values):
    mean = float(np.mean(values))
    margin = 1.96 * float(np.std(values, ddof=1)) / sqrt(len(values))
    return {"mean": mean, "mc95": [mean - margin, mean + margin]}


def immediate_choice(planner, inventory, items):
    """Use the conservative single-action expectation shown on the Dust page."""
    options = planner.estimates(planner.initial, planner.funds)
    advisor = DustAdvisor(inventory.pool, planner.model.profile)
    by_item = {}
    best, best_rank = None, (0., 0)
    for option in options:
        move = option.move
        if move.item not in by_item:
            try:
                record = advisor.evaluate(items[move.item][0], planner.metadata[move.item])
            except NoComplement:
                # A zero-gain pity filler has no use in this one-hand comparison.
                continue
            by_item[move.item] = {frozenset(a["selected"]): a for a in record["actions"]}
        pair = frozenset(KEYS[k] for k in move.pair)
        g = str(planner.funds.after(move)[1])
        result = by_item[move.item][pair]["guarantees"][g]
        rank = (result["expected_gain_lower"] / move.cost, -move.cost)
        if rank[0] > 0 and rank > best_rank:
            best, best_rank = option, rank
    return best


def outcome_rows(planner, option, pieces, trial):
    move = option.move
    base = pieces[option.idx].base
    guarantee = planner.funds.after(move)[1]
    seed = seed_for(planner.opt["seed"], "single-hand-independent", trial, move, base)
    return planner.model._draws("dust", move.main, move.pair, base, guarantee, 4096, seed).rows


def horizon(planner, today, days, notify):
    initial, model = planner.initial, planner.model
    initial_inventory = model.inventory(initial)
    n = planner.opt["trials"]
    runs = days * planner.opt["daily_resin"] // 20
    rows = []
    choices = Counter()
    for trial in range(n):
        drops = model.farm(runs, seed_for(planner.opt["seed"], "natural", trial), planner.opt["drop_rate"])
        full = initial + drops
        inventory = model.inventory(full)
        farm_score = inventory.score(inventory.frontier())
        now_scores = later_scores = np.array([farm_score])
        now_draws = None
        if today is not None:
            piece = initial[today.idx]
            now_draws = outcome_rows(planner, today, initial, trial)
            # Keep/adopt today using only today's inventory. The original and
            # replacement of a physical artifact cannot coexist after farming.
            adopt = model.forced_scores(initial_inventory, piece.slot, piece.in_set, now_draws) > planner.baseline + 1e-10
            without_old = planner.score(full[:today.idx] + full[today.idx + 1:])
            future = model.forced_scores(inventory, piece.slot, piece.in_set, now_draws)
            now_scores = np.where(adopt, np.maximum(without_old, future), farm_score)
        # With zero runs the two policies have exactly the same information.
        later = planner.greedy(planner.estimates(full, planner.funds)) if runs else today
        if later is None:
            choices["stop"] += 1
        else:
            piece = full[later.idx]
            same_move = today is not None and later.move == today.move
            draws = now_draws if same_move else outcome_rows(planner, later, full, trial)
            future = model.forced_scores(inventory, piece.slot, piece.in_set, draws)
            later_scores = np.maximum(farm_score, future)
            origin = "fresh" if later.idx >= len(initial) else "different_old"
            choices["same_piece" if today is not None and today.idx == later.idx else origin] += 1
        rows.append((farm_score, now_scores.mean(), later_scores.mean(), today.move.cost if today else 0,
                     later.move.cost if later else 0, (now_scores > farm_score+1e-10).mean(),
                     (later_scores > farm_score+1e-10).mean()))
        if (trial+1) % 8 == 0 or trial+1 == n:
            notify(trial+1)
    free, now, wait, now_cost, wait_cost, now_p, wait_p = np.asarray(rows).T
    return {"days": days, "trials": n, "now_extra": mean_interval(now-free), "wait_extra": mean_interval(wait-free),
            "now_extra_probability": mean_interval(now_p), "wait_extra_probability": mean_interval(wait_p),
            "current_dust": mean_interval(now_cost), "delayed_dust": mean_interval(wait_cost),
            "wait_minus_now": mean_interval(wait-now), "choices": dict(choices)}


def calculate(config, snapshot, demand, options, days, progress=lambda x: None):
    days = checked_days(days)
    inventory = PlanningInventory(config, snapshot, demand, follow_dust_priority_setting=True)
    p, items, _ = inventory.prepare(dict(options, frost=0, crafts=0, objective="score", dust_price=0.))
    today = immediate_choice(p, inventory, items)
    action = today.move.public() | {"name": items[today.move.item][1]} if today else {"action": "stop"}
    profile = p.model.profile.data
    rows = []
    for i, day in enumerate(days):
        def notify(n):
            progress({"phase": "dust-timing", "days": day, "done": i*p.opt["trials"]+n,
                      "total": len(days)*p.opt["trials"]})
        rows.append(horizon(p, today, day, notify))
    return {"kind": "dust-timing", "status": "completed", "character": profile["character"],
            "demand_name": profile.get("name"), "options": p.opt, "today": action, "horizons": rows}
