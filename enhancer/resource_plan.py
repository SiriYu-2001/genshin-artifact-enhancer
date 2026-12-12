"""One character, one version, two independent budgets. Read-only policy evaluation."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import combinations
from pathlib import Path
import json
import math

import numpy as np

from .dust import COST as DUST_COST, transition
from .elixir import COST as FROST_COST
from .longterm import seed_for, summary
from .resource_model import ArtifactModel, Move, Piece


def settings(value=None):
    out = dict(dust=2, frost=2, crafts=2, points=0, phase=0, days=0, daily_resin=180,
               four_line_only=True, draws=96, trials=24, branches=3, seed=2718,
               dust_price=0., frost_price=0., drop_rate=1.065, objective="score")
    value = {} if value is None else value
    if not isinstance(value, dict) or set(value)-out.keys():
        raise ValueError("未知的联合规划参数")
    out.update(value)
    for k, low, high in (("dust",0,999),("frost",0,999),("crafts",0,2),("points",0,5),
                         ("phase",0,2),("days",0,365),("daily_resin",0,1440),
                         ("draws",8,16384),("branches",1,128),("trials",2,4096),("seed",0,2**32-1)):
        if type(out[k]) is not int or not low <= out[k] <= high:
            raise ValueError(f"{k} 必须是 {low}–{high} 的整数")
    for k in ("dust_price","frost_price","drop_rate"):
        if type(out[k]) not in (int,float) or not math.isfinite(out[k]) or out[k] < 0:
            raise ValueError(f"{k} 无效")
    if not 1 <= out["drop_rate"] <= 2 or type(out["four_line_only"]) is not bool:
        raise ValueError("掉落率或初始四词条选项无效")
    if out["objective"] not in ("score","probability"):
        raise ValueError("目标必须为 score 或 probability")
    return out


@dataclass(frozen=True)
class Funds:
    dust: int
    frost: int
    crafts: int
    points: int
    phase: int

    def after(self, move):
        if move.kind == "frost":
            if self.crafts < 1 or self.frost < move.cost:
                raise ValueError("定制额度不足")
            return replace(self, frost=self.frost-move.cost, crafts=self.crafts-1), 2
        if self.dust < move.cost:
            raise ValueError("尘预算不足")
        g = transition(self.points, self.phase, move.cost)
        return replace(self, dust=self.dust-move.cost, points=g["points"], phase=g["phase"]), g["guarantee"]


@dataclass
class Estimate:
    move: Move
    objective_gain: float
    score_gain: float
    success: float
    samples: object
    idx: int
    old_forced: float
    new_scores: np.ndarray


class Planner:
    def __init__(self, model, pieces, options):
        self.model, self.initial, self.opt = model, pieces, settings(options)
        if getattr(model,"draw_count",None)!=self.opt["draws"]:
            model.draw_count=self.opt["draws"]
            bank_capacity = max(1, min(8192, (64 * 1024**2) // (112 * model.draw_count + 1024)))
            model.draws = lru_cache(maxsize=bank_capacity)(model._draws)
        self.funds = Funds(**{k:self.opt[k] for k in ("dust","frost","crafts","points","phase")})
        self.baseline = self.score(pieces)
        self.origin_score = self.baseline
        if not math.isfinite(self.baseline):
            raise ValueError("该角色缺少满足主属性、暴击和充能下限的满级基准配装")
        self.crafts = tuple(model.crafts())
        self._decision = lru_cache(maxsize=96)(self._choose)
        self._seed = lru_cache(maxsize=8192)(self._planning_seed)

    def score(self, pieces):
        inv = self.model.inventory(pieces)
        return inv.score(inv.frontier())

    def clear_cache(self):
        self._decision.cache_clear()
        self._seed.cache_clear()

    def utility(self, score):
        if self.opt["objective"] == "score":
            return score
        target = self.model.profile.data.get("resource_target_score")
        return np.asarray(score >= target-1e-10 if target is not None else score > self.origin_score+1e-10, dtype=float)

    def _planning_seed(self, kind, main, pair, base, guarantee):
        return seed_for(self.opt["seed"], "planning", kind, main, pair, base, guarantee)

    @staticmethod
    def terms(funds):
        # One-step estimates only depend on affordable actions and their actual
        # guarantees. Future decisions still need the full balance and pity state.
        frost = min(funds.frost, max(FROST_COST.values())) if funds.crafts else 0
        guarantees = tuple(transition(funds.points, funds.phase, cost)["guarantee"]
                           if funds.dust >= cost else 0 for cost in (1, 2))
        return frost, guarantees

    def choose(self, pieces, funds, lookahead):
        frost, guarantees = self.terms(funds)
        return self._decision(pieces, frost, guarantees, funds if lookahead else None)

    def estimates(self, pieces, funds):
        return self._estimates(pieces, *self.terms(funds))

    def _estimates(self, pieces, frost, guarantees):
        if not frost and not any(guarantees):
            return []
        inv = self.model.inventory(pieces)
        current = inv.score(inv.frontier())
        choices = [(m, -1) for m in self.crafts if m.cost <= frost]
        fillers={}
        candidates=[]
        for i, p in enumerate(pieces):
            if not p.base or (self.opt["four_line_only"] and not p.certain_four):
                continue
            if not guarantees[DUST_COST[p.slot]-1]:
                continue
            candidates.append((i,p))
        ceilings=self.model.score_batches(inv,[(p.slot,p.in_set,self.model.ceilings(p.base,p.main)) for _,p in candidates])
        for (i,p),ceiling in zip(candidates,ceilings):
            pairs = [p.base.fixed] if p.base.fixed else combinations(p.base.keys, 2)
            if ceiling.max()<=current+1e-10:
                m=Move("dust",p.slot,p.main,tuple(next(iter(pairs))),p.id)
                fillers.setdefault(m.cost,(m,i))
                continue
            choices.extend((Move("dust", p.slot, p.main, tuple(pair), p.id),i) for pair in pairs)
        seen_costs={m.cost for m,i in choices if m.kind=="dust"}
        choices.extend(v for cost,v in fillers.items() if cost not in seen_costs)

        ids=list(dict.fromkeys(idx for _,idx in choices if idx>=0))
        old=self.model.score_batches(inv,[(pieces[i].slot,pieces[i].in_set,np.array([pieces[i].row])) for i in ids])
        old_scores={i:s[0] for i,s in zip(ids,old)}
        if not choices:
            return []
        banks = []
        batches = []
        for m, idx in choices:
            base = pieces[idx].base if idx >= 0 else None
            in_set = idx < 0 or pieces[idx].in_set
            g = 2 if idx < 0 else guarantees[m.cost-1]
            # Shared planning banks across inventories. Evaluation uses an independent stream.
            seed = self._seed(m.kind, m.main, m.pair, base, g)
            bank = self.model.draws(m.kind, m.main, m.pair, base, g, self.opt["draws"], seed)
            banks.append(bank);batches.append((m.slot,in_set,bank.rows))
        scores = self.model.score_batches(inv, batches)
        # All moves have the same number of draws. Reduce one contiguous row
        # per move and bound scratch memory even for large sampling budgets.
        options = []
        block = max(1, 131072 // self.opt["draws"])
        for start in range(0, len(choices), block):
            best = np.maximum(current, np.stack(scores[start:start+block]))
            improvement = best - current
            gains = improvement.mean(axis=1)
            success = (improvement > 1e-10).mean(axis=1)
            utility = gains
            if self.opt["objective"] == "probability":
                utility = (self.utility(best) - self.utility(current)).mean(axis=1)
            for offset, (m, idx) in enumerate(choices[start:start+block]):
                pos = start + offset
                net = float(utility[offset]) - self.opt[m.kind+"_price"] * m.cost
                options.append(Estimate(m, net, float(gains[offset]), float(success[offset]),
                                        banks[pos], idx, old_scores.get(idx, -math.inf), scores[pos]))
        return options

    @staticmethod
    def greedy(options):
        # Within one currency compare return per unit. Across currencies compare the
        # champions' absolute objective gains; no implicit dust/frost exchange rate.
        champions = []
        for kind in ("dust","frost"):
            same = [a for a in options if a.move.kind == kind and a.objective_gain > 1e-10]
            if same:
                champions.append(max(same,key=lambda a:(a.objective_gain/a.move.cost,a.score_gain,-a.move.cost)))
        return max(champions,key=lambda a:(a.objective_gain,a.score_gain),default=None)

    @staticmethod
    def apply(pieces, a, samples, i, score, identifier):
        if a.idx >= 0:
            if score <= a.old_forced + 1e-10:
                return pieces
            return pieces[:a.idx]+(replace(pieces[a.idx],row=tuple(samples.rows[i])),)+pieces[a.idx+1:]
        base = samples.base(i)
        p = Piece(identifier,a.move.slot,a.move.main,True,tuple(samples.rows[i]),base,base.upgrades==5)
        return pieces+(p,)

    def _choose(self, pieces, frost, guarantees, funds):
        options = self._estimates(pieces, frost, guarantees)
        greedy = self.greedy(options)
        if funds is None or not options:
            return greedy
        # Preserve a candidate per cost/pity transition even when its immediate EV
        # vanishes. New crafted bases are available to the second decision.
        shortlist = {a.move:a for a in sorted(options,key=lambda a:-a.objective_gain)[:3]}
        for kind, cost in sorted({(a.move.kind,a.move.cost) for a in options}):
            group = [a for a in options if (a.move.kind,a.move.cost)==(kind,cost)]
            candidate = max(group,key=lambda a:(a.objective_gain,a.score_gain,a.success))
            shortlist[candidate.move] = candidate
        if greedy:
            shortlist[greedy.move] = greedy
        best = greedy
        best_value = ((round(greedy.objective_gain,10),-greedy.move.cost*(greedy.move.kind=="frost"),
                       -greedy.move.cost*(greedy.move.kind=="dust"),greedy.score_gain)
                      if greedy else (1e-10,0.,0.,0.))
        for a in shortlist.values():
            remaining, _ = funds.after(a.move)
            extra=0.
            costs={"frost":0.,"dust":0.};costs[a.move.kind]=a.move.cost
            if remaining.dust or (remaining.frost and remaining.crafts):
                count = min(self.opt["branches"],len(a.new_scores))
                # Equal-mass stratification by first-hand score; sample the
                # accompanying base, retaining its correlation with the terminal score.
                order = np.argsort(a.new_scores,kind="stable")
                indices = order[((np.arange(count)+.5)*len(order)/count).astype(int)]
                for i in indices:
                    new = self.apply(pieces,a,a.samples,i,a.new_scores[i],"future-craft")
                    follow = self.choose(new,remaining,False)
                    if follow:
                        extra += follow.objective_gain / count
                        costs[follow.move.kind] += follow.move.cost / count
            value = (round(a.objective_gain+extra,10), -costs["frost"], -costs["dust"], a.score_gain)
            if value > best_value:
                best_value, best = value, a
        return best

    def spend(self, pieces, funds, mode, trial, counters):
        while funds.dust or (funds.frost and funds.crafts):
            a = self.choose(pieces,funds,mode=="joint")
            if a is None:
                break
            m = a.move
            funds,g = funds.after(m)
            ordinal = counters[m]
            counters[m] += 1
            seed = seed_for(self.opt["seed"],"held-out",trial,m,ordinal)
            base = pieces[a.idx].base if a.idx >= 0 else None
            draw = self.model._draws(m.kind,m.main,m.pair,base,g,1,seed)
            inv = self.model.inventory(pieces)
            score = self.model.forced_scores(inv,m.slot,a.idx<0 or pieces[a.idx].in_set,draw.rows)[0]
            identifier = f"crafted:{m.slot}:{m.main}:{m.pair}:{ordinal}"
            pieces = self.apply(pieces,a,draw,0,score,identifier)
        return pieces,funds

    def next_action(self, policy="joint", *, now=False):
        o = self.opt
        runs = o["days"]*o["daily_resin"]//20
        if ((not self.model.cr_weight and not np.any(self.model.coeffs))
                or (self.funds.dust==0 and (self.funds.frost==0 or self.funds.crafts==0))
                or (o["objective"]=="probability" and self.utility(self.baseline)==1)):
            return {"action":"stop"}
        if runs and not now:
            return {"action":"farm_first","runs":runs,
                    "reason":"只评价本期末；先观察独立掉落，额度在期末仍可使用"}
        a = self.choose(self.initial,self.funds,policy=="joint")
        if a is None:
            return {"action":"stop","reason":"当前采样与向前两步估值没有找到正收益"}
        return a.move.public() | {"probability":a.success,"expected_gain":a.score_gain,
                                  "guarantee":self.funds.after(a.move)[1]}

    def compare(self, progress=lambda x:None):
        modes = ("stop","greedy_now","greedy_after_farming","joint","only_dust","only_frost")
        records = {m:[] for m in modes}
        o = self.opt
        runs = o["days"]*o["daily_resin"]//20
        # Select between two adaptive policies on a separate pilot. Per-policy
        # comparison below uses held-out paths, never used to select a first move.
        pilot_size=min(16,max(4,o["trials"]//4))
        pilot={"greedy_after_farming":[],"joint":[]}
        for t in range(-pilot_size,o["trials"]):
            drops = self.model.farm(runs,seed_for(o["seed"],"natural",t),o["drop_rate"])
            output=pilot if t<0 else records
            for mode in output:
                pieces, funds = self.initial, self.funds
                initial = funds
                if mode=="only_dust":funds=initial=replace(funds,frost=0)
                if mode=="only_frost":funds=initial=replace(funds,dust=0)
                counters = Counter()
                if mode=="greedy_now":
                    pieces,funds=self.spend(pieces,funds,"greedy",t,counters)
                pieces += drops
                if mode!="stop":
                    pieces,funds=self.spend(pieces,funds,mode,t,counters)
                output[mode].append((self.score(pieces),initial.frost-funds.frost,initial.dust-funds.dust))
            progress({"phase":"resource-plan","done":t+pilot_size+1,"total":o["trials"]+pilot_size})
        def pilot_values(rows):
            score,frost,dust=np.array(rows).T
            utility=self.utility(score)-o["frost_price"]*frost-o["dust_price"]*dust
            return utility,frost.mean(),dust.mean()
        u0,f0,d0=pilot_values(pilot["greedy_after_farming"])
        u1,f1,d1=pilot_values(pilot["joint"])
        diff=u1-u0
        lower=diff.mean()-1.96*diff.std(ddof=1)/math.sqrt(pilot_size)
        saves_on_tie=(np.all(np.abs(diff)<1e-10) and f1<=f0 and d1<=d0 and (f1<f0 or d1<d0))
        policy="joint" if lower>1e-10 or saves_on_tie else "greedy_after_farming"
        return {"recommended_policy":policy,"pilot_trials":pilot_size,"pilot_joint_minus_greedy":float(diff.mean()),
                **summarize(records,self.baseline,self.model.profile.data.get("resource_target_score"),self.origin_score)}


def summarize(records, baseline, target=None, origin=None):
    reports = {}
    means = {}
    greedy = np.array(records["greedy_now"])
    for name, records_here in records.items():
        a = np.array(records_here)
        means[name] = a.mean(axis=0)
        # Positive cost differences denote resources SAVED.
        differences = (a-greedy) * np.array([1.,-1.,-1.])
        paired = {}
        for key,values in zip(("score_change","frost_saved","dust_saved"),differences.T):
            avg = float(values.mean())
            half = float(1.96*values.std(ddof=1)/math.sqrt(len(values)))
            paired[key] = {"mean":avg,"mc95":[avg-half,avg+half] if half or name=="greedy_now" else None}
        reports[name] = {"end_score":means[name][0],"gain":means[name][0]-baseline,
                         "frost_used":means[name][1],"dust_used":means[name][2],
                         "improvement":summary(a[:,0]>(baseline if origin is None else origin)+1e-10,True),"vs_greedy":paired}
        if target is not None:
            reports[name]["target_probability"]=summary(a[:,0]>=target-1e-10,True)
    front = []
    for name,(score,frost,dust) in means.items():
        if not any(s>=score and f<=frost and d<=dust and (s>score or f<frost or d<dust)
                   for s,f,d in means.values()):
            front.append(name)
    return {"policies":reports,"empirical_pareto":front}


class PlanningInventory:
    """One bound snapshot. Reuse projections while applying successive confirmed overlays."""
    def __init__(self, config_dir, snapshot, demand_id, *, follow_dust_priority_setting=False):
        from .batch import apply_updates
        from .campaign import Campaign
        from .import_inventory import imported_metadata
        from .loadouts import fingerprint
        from .report import load_scan
        config_dir=Path(config_dir)
        cfg=json.loads((config_dir/"config.json").read_text(encoding="utf-8-sig"))
        if cfg["equipment"]=="protected" and snapshot.get("ownership_stale"):
            raise ValueError("快照装备归属已过期")
        pool,self.names,coverage=load_scan(snapshot["path"])
        if not coverage["complete"]:raise ValueError("库存快照不完整")
        if snapshot.get("updates"):
            pool=apply_updates(pool,json.loads(Path(snapshot["updates"]).read_text(encoding="utf-8-sig")))
        self.pool=tuple(pool)
        imported=imported_metadata(snapshot["path"])
        dust=cfg.get("dust",{})
        self.signatures={a.id:fingerprint(a) for a in pool}
        counts=Counter(self.signatures.values())
        self.identities=Counter(self.signatures[a.id] for a in pool if a.level==20)
        self.metadata={a.id:(imported.get(a.id,{}),dust.get("metadata",{}).get(self.signatures[a.id],{}),
                             counts[self.signatures[a.id]]) for a in pool}
        campaign=Campaign.load(config_dir/"campaign.json")
        if follow_dust_priority_setting and not dust.get("respect_priority", True):
            campaign.allocation = "independent"
        index=next((i for i,d in enumerate(campaign.demands) if d.id==demand_id),None)
        if index is None:raise ValueError("角色需求不存在")
        campaign.demands=campaign.demands[:index+1] if campaign.allocation=="priority" else [campaign.demands[index]]
        self.campaign=campaign
        p=campaign.demands[-1].profile
        if p.data.get('set_requirement')=='2+2':
            raise ValueError("霜尘联合规划暂只支持四件套")
        self.defaults={"dust":dust.get("budget",0),"points":dust.get("points",0),"phase":dust.get("phase",0),
                       "four_line_only":dust.get("four_line_only",True),"frost":cfg.get("elixir",{}).get("budget",0),
                       "crafts":cfg.get("elixir",{}).get("remaining_by_set",{}).get(p.data["set_key"],2)}
        self.model=None
        self.previous_pool=None
        self.projected={}

    def prepare(self, supplied=None, overlay=None):
        from .batch import apply_updates
        from .campaign import allocate
        from .dust_report import merge_bases
        from .loadouts import fingerprint
        from .model import Profile
        overlay=overlay or {}
        pool=tuple(apply_updates(self.pool,overlay)) if overlay else self.pool
        # Higher priority characters can claim a different piece after a reshape.
        if self.model is None or (len(self.campaign.demands)>1 and pool!=self.previous_pool):
            profile=Profile(allocate(pool,self.campaign,self.names)["demands"][-1]["effective_profile"])
            if self.model is None or profile.data!=self.model.profile.data:
                self.model=ArtifactModel(profile)
                self.projected.clear()
        self.previous_pool=pool
        model=self.model
        opts=settings(self.defaults | (supplied or {}))
        pieces=[];reasons=Counter();eligible={};evidence={}
        identities=self.identities.copy()
        for original,a in zip(self.pool,pool):
            change=overlay.get(a.id)
            if change:
                if original.level==20:identities.subtract([self.signatures[a.id]])
                if a.level==20:identities.update([fingerprint(a)])
            if a.level!=20:continue
            if not model.profile.allows(a):continue
            cached=self.projected.get(a.id)
            if cached is None or cached[0]!=a or cached[1]!=change:
                history,manual,same=self.metadata[a.id]
                meta=None
                try:
                    if manual and same>1:raise ValueError("相同属性物品的手动记录待核验")
                    meta=merge_bases(history,manual)
                    if change:
                        meta=merge_bases(meta,change.get("reshape_metadata",{}))
                        meta["compatible_bases"]=change.get("compatible_bases",[])
                    piece,reason=model.current_piece(a,meta)
                except ValueError as exc:
                    piece,_=model.current_piece(a,{})
                    piece,reason=replace(piece,base=None),str(exc)
                cached=(a,deepcopy(change),piece,reason,meta)
                self.projected[a.id]=cached
            _,_,piece,reason,meta=cached
            if meta is not None:evidence[a.id]=meta
            pieces.append(piece)
            eligible[a.id]=(a,self.names[a.id])
            if reason:reasons[reason]+=1
        planner=Planner(model,tuple(pieces),opts)
        planner.metadata=evidence
        planner.identity_counts=identities
        return planner,eligible,dict(reasons)


def prepare(config_dir,snapshot,demand_id,supplied=None,overlay=None):
    return PlanningInventory(config_dir,snapshot,demand_id).prepare(supplied,overlay)


def calculate(config_dir,snapshot,demand_id,options=None,progress=lambda x:None,*,session=None):
    state=None
    if session:
        from .reshape_observer import binding_for,read_session,remaining_options
        state=read_session(session)
        if state["binding"]!=binding_for(config_dir,snapshot,demand_id,options or {}):
            raise ValueError("会话与此次规划的库存、配置或初始预算不符")
        options=remaining_options(options or {},state)
    planner,items,reasons=prepare(config_dir,snapshot,demand_id,options,state["overlay"] if state else None)
    if state:planner.origin_score=state.get("origin_score",planner.baseline)
    comparison=planner.compare(progress)
    move=planner.next_action(comparison["recommended_policy"])
    if state and state["pending"] and "result" in state["pending"]:
        move={"action":"observe","reason":"规划采用最后确认的库存；先在重塑观察会话中核实当前画面"}
    if move.get("item") in items:move["name"]=items[move["item"]][1]
    return {"kind":"resource-plan","status":"completed","character":planner.model.profile.data["character"],
            "demand_name":planner.model.profile.data.get("name"),
            "options":planner.opt,"baseline":planner.baseline,"next":move,"base_notes":reasons,
            "inventory":{"mature":len(items),"dust_eligible":sum(p.base is not None and
                         (not planner.opt["four_line_only"] or p.certain_four) for p in planner.initial)},
            **comparison,
            "scope":"单版本期末目标；已满级基准，模拟新件升至+20。固定树脂、无期中收益和额外补给。每手据实重算；实际库存用抽样两步前瞻，初值未知采用低档情景。帕累托前沿限于被评估策略。"}
