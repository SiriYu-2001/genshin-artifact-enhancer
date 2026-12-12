"""Single-character artifact outcomes for the one-version resource planner."""
from dataclasses import dataclass
from collections import defaultdict
from fractions import Fraction
from functools import lru_cache
from itertools import combinations, product

import numpy as np

from .capped import components, energy_bounds, main_crit
from .dust import COST as DUST_COST, infer_bases, observed_bases
from .elixir import COST as FROST_COST, DEFINITION_FOUR_LINE_PROBABILITY, TYPE_WEIGHT
from .longterm import Inventory, MAIN_PROBS, seed_for
from .model import MEANS, ROLLS, SLOTS

KEYS = tuple(ROLLS)
TIERS = np.array([[int(x * 100) for x in ROLLS[k]] for k in KEYS])
WEIGHTS = np.array([TYPE_WEIGHT[k] for k in KEYS])
CR = KEYS.index("critRate_")
ER = KEYS.index("enerRech_")


@dataclass(frozen=True)
class Base:
    keys: tuple
    initials: tuple       # hundredths, in the same order as keys
    upgrades: int
    fixed: tuple = ()     # indices into KEYS


@dataclass(frozen=True)
class Piece:
    id: str
    slot: str
    main: str
    in_set: bool
    row: tuple            # CR, weighted other, main CR, total ER
    base: Base | None
    certain_four: bool


@dataclass(frozen=True)
class Move:
    kind: str
    slot: str
    main: str
    pair: tuple
    item: str = ""

    @property
    def cost(self):
        return (DUST_COST if self.kind == "dust" else FROST_COST)[self.slot]

    def public(self):
        result = {"action": self.kind, "slot": self.slot, "main": self.main,
                  "selected": [KEYS[i] for i in self.pair], "cost": self.cost}
        if self.item:
            result["item"] = self.item
        return result


class Samples:
    def __init__(self, keys, initials, upgrades, rows, pair):
        self.keys, self.initials, self.upgrades, self.rows = keys, initials, upgrades, rows
        self.pair = pair

    def base(self, i):
        return Base(tuple(map(int, self.keys[i])), tuple(map(int, self.initials[i])),
                    int(self.upgrades[i]), self.pair)


class ArtifactModel:
    def __init__(self, profile):
        self.profile = profile
        self.cap = profile.data.get("artifact_crit_rate_cap")
        self.cap = 100000. if self.cap is None else float(self.cap)
        self.er_floor = float(profile.data.get("artifact_energy_recharge_min", 0))
        self.cr_floor = float(profile.data.get("artifact_crit_rate_min", 0))
        self.coeffs = np.array([float(profile.weight(k) / MEANS[k]) for k in KEYS])
        self.cr_weight = self.coeffs[CR]
        self.coeffs[CR] = 0.
        self.empty = {(s, t): np.empty((0, 4 if self.er_floor else 3))
                      for s in SLOTS for t in (True, False)}
        self.ceilings = lru_cache(maxsize=4096)(self._ceilings)

    def _ceilings(self, base, main):
        # Upper envelope before imposing a selected pair. Fix CR/ER hit counts;
        # all remaining hits may take their maximum tier on the best other stat.
        start = np.zeros(len(KEYS))
        start[list(base.keys)] = np.asarray(base.initials)/100
        cr_max = TIERS[CR,-1]/100
        er_max = TIERS[ER,-1]/100
        best = max((self.coeffs[k]*TIERS[k,-1]/100 for k in base.keys if k not in (CR,ER)),default=0.)
        n = base.upgrades
        rows=[]
        for c in range(n+1 if CR in base.keys else 1):
            for e in range(n-c+1 if ER in base.keys else 1):
                rows.append((start[CR]+c*cr_max, start@self.coeffs+(n-c-e)*best+e*er_max*self.coeffs[ER],
                             31.1 if main=="critRate_" else 0., start[ER]+e*er_max+(51.8 if main=="enerRech_" else 0.)))
        return np.array(rows)

    def inventory(self, pieces):
        rows = {k: [] for k in self.empty}
        for p in pieces:
            point = p.row if self.er_floor else p.row[:3]
            rows[p.slot, False].append(point)
            if p.in_set:
                rows[p.slot, True].append(point)
        buckets = {k: np.asarray(v).reshape(-1, self.empty[k].shape[1]) for k, v in rows.items()}
        return Inventory(buckets, self.empty, self.cap, self.cr_weight, self.er_floor, self.cr_floor)

    def current_piece(self, artifact, meta):
        cr, other = components(artifact, self.profile)
        row = tuple(map(float, (cr.lo, other.lo, main_crit(artifact), energy_bounds(artifact).lo)))
        base = None
        reason = None
        four = False
        try:
            cases = infer_bases(artifact, meta)
            four = all(n == 5 for n, _ in cases)
            pair = meta.get("defined_pair")
            if artifact.special != "ordinary" and (not pair or len(set(pair)) != 2
                    or not set(pair) <= {s.key for s in artifact.stats}):
                raise ValueError("定制状态或固定词条待核验")
            # Choose one *jointly feasible* conservative history for rollout. Marginal
            # minima attained by mutually exclusive hit counts must not be combined.
            n, bounds = cases[0]
            keys = tuple(KEYS.index(k) for k in bounds)
            if meta.get("compatible_bases"):
                rows=meta["compatible_bases"]
                four=all(r[0]==5 for r in rows);n=min(r[0] for r in rows)
                order=[sorted(bounds).index(k)+1 for k in bounds]
                candidates=(tuple(r[j] for j in order) for r in rows if r[0]==n)
            elif all(v.lo==v.hi for v in bounds.values()):
                candidates=[tuple(int(v.lo*100) for v in bounds.values())]
            else:
                initials=meta.get("initial_values",{})
                supports=[observed_bases(s,Fraction(str(initials[s.key])) if s.key in initials else None)
                          for s in artifact.stats]
                candidates=(tuple(int(min(s[h])*100) for s,h in zip(supports,counts))
                            for counts in product(*(s.keys() for s in supports)) if sum(counts)==n)
            weights=[float(self.profile.weight(k)/MEANS[k]) for k in bounds]
            initial=min(candidates,key=lambda v:(sum(x*w for x,w in zip(v,weights)),v))
            base = Base(keys, initial, n,
                        tuple(KEYS.index(k) for k in pair) if artifact.special != "ordinary" else ())
            if len(cases) > 1 or any(v.lo != v.hi for v in bounds.values()):
                reason = "初值采用保守情景"
        except ValueError as exc:
            reason = str(exc)
        return Piece(artifact.id, artifact.slot, artifact.main,
                     artifact.set_key == self.profile.data["set_key"], row, base, four), reason

    def crafts(self):
        for s in SLOTS:
            for main in self.profile.data["main_stats"][s]:
                for pair in combinations((i for i, k in enumerate(KEYS) if k != main), 2):
                    yield Move("frost", s, main, pair)

    def _draws(self, kind, main, pair, base, guarantee, n, seed):
        rng = np.random.default_rng(seed)
        if base is None:
            keys = np.empty((n, 4), dtype=int)
            keys[:, :len(pair)] = pair
            weights = np.tile(WEIGHTS, (n, 1))
            if main in KEYS:
                weights[:, KEYS.index(main)] = 0
            weights[:, list(pair)] = 0
            idx = np.arange(n)
            for j in range(len(pair), 4):
                sums = np.cumsum(weights, axis=1)
                chosen = (rng.random((n, 1)) * sums[:, -1:] >= sums).sum(axis=1)
                keys[:, j] = chosen
                weights[idx, chosen] = 0
            initials = TIERS[keys, rng.integers(4, size=(n, 4))]
            p_four = float(DEFINITION_FOUR_LINE_PROBABILITY) if kind == "frost" else .2
            counts = 4 + (rng.random(n) < p_four)
        else:
            order = [base.keys.index(k) for k in pair] + [j for j,k in enumerate(base.keys) if k not in pair]
            keys = np.tile([base.keys[j] for j in order], (n, 1))
            initials = np.tile([base.initials[j] for j in order], (n, 1))
            counts = np.full(n, base.upgrades)
        values = initials.copy()
        hits = np.zeros(n, int)
        for step in range(5):
            active = counts > step
            forced = active & (counts - step <= guarantee - hits)
            line = rng.integers(4, size=n)
            line[forced] = rng.integers(2, size=forced.sum())
            idx = np.flatnonzero(active)
            values[idx, line[idx]] += TIERS[keys[idx, line[idx]], rng.integers(4, size=len(idx))]
            hits += active & (line < 2)
        values = values / 100
        rows = np.column_stack(((values * (keys == CR)).sum(axis=1),
                                (values * self.coeffs[keys]).sum(axis=1),
                                np.full(n, 31.1 if main == "critRate_" else 0.),
                                (values * (keys == ER)).sum(axis=1) + (51.8 if main == "enerRech_" else 0.)))
        return Samples(keys, initials, counts, rows, pair if kind == "frost" else ())

    def farm(self, runs, seed, rate):
        rng = np.random.default_rng(seed)
        total = runs + rng.binomial(runs, rate - 1)
        drops = []
        for s, count in zip(SLOTS, rng.multinomial(total, [0.2]*5)):
            mains = MAIN_PROBS[s]
            for main, num in zip(mains, rng.multinomial(count, list(mains.values()))):
                if not num or main not in self.profile.data["main_stats"][s]:
                    continue
                samples = self._draws("drop", main, (), None, 0, num, seed_for(seed, s, main))
                in_set = rng.random(num) < .5
                for i in range(num):
                    base = samples.base(i)
                    drops.append(Piece(f"farm:{len(drops)}", s, main, bool(in_set[i]),
                                       tuple(samples.rows[i]), base, base.upgrades == 5))
        return tuple(drops)

    def forced_scores(self, inv, slot, in_set, rows):
        points = inv.frontier(slot, in_set)
        # Reuse the same four-slot complement for the whole outcome distribution.
        best = np.full(len(rows), -np.inf)
        constrained = self.cr_floor or self.er_floor
        for p in points:
            cr = p[0] + rows[:, 0]
            main = p[2] + rows[:, 2]
            score = p[1] + rows[:, 1] + self.cr_weight * np.minimum(cr, np.maximum(0, self.cap - main))
            if constrained:
                allowed = cr + main >= self.cr_floor - 1e-10
                if self.er_floor:
                    allowed &= p[3] + rows[:, 3] >= self.er_floor - 1e-10
                score[~allowed] = -np.inf
            np.maximum(best, score, out=best)
        return best

    def score_batches(self, inv, batches):
        """Share a complement even for different numbers of possible CR/ER hits."""
        groups = defaultdict(list)
        result = [None] * len(batches)
        for i, (slot, in_set, rows) in enumerate(batches):
            groups[slot, in_set].append(i)
        for (slot, in_set), indices in groups.items():
            start = 0
            while start < len(indices):
                end = start + 1
                size = len(batches[indices[start]][2])
                while end < len(indices) and size + len(batches[indices[end]][2]) <= 32768:
                    size += len(batches[indices[end]][2])
                    end += 1
                ids = indices[start:end]
                rows = np.concatenate([batches[i][2] for i in ids])
                scores = self.forced_scores(inv, slot, in_set, rows)
                offset = 0
                for i in ids:
                    width = len(batches[i][2])
                    result[i] = scores[offset:offset+width]
                    offset += width
                start = end
        return result
