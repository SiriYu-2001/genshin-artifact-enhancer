"""Transactional observation of manual reshapes. This module has no game input."""
from dataclasses import replace
from datetime import date,timedelta
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sqlite3
import tempfile
from contextlib import closing,nullcontext

from PIL import Image

from .capped import CappedInventory, _MAIN
from .dust import COST, observed_bases, transition
from .loadouts import fingerprint
from .model import Stat
from .resource_plan import PlanningInventory
from .reshape_ocr import capture, live_frames, read_frame


def feasible_bases(artifact, meta, *, selected=(), guarantee=0, observed_hits=None):
    """Joint initial tiers consistent with the observed values and hit counts."""
    stats=sorted(artifact.stats,key=lambda s:s.key)
    keys=[s.key for s in stats]
    known=meta.get("initial_values",{})
    supports=[observed_bases(s,Fraction(str(known[s.key])) if s.key in known else None)
              for s in stats]
    result=set()
    for hits in product(*(s.keys() for s in supports)):
        n=sum(hits)
        if observed_hits is not None and tuple(observed_hits[k] for k in keys)!=hits:continue
        if n not in (4,5) or meta.get("upgrade_rolls",n)!=n:continue
        if sum(h for k,h in zip(keys,hits) if k in selected)<guarantee:continue
        for bases in product(*(s[h] for s,h in zip(supports,hits))):
            result.add((n,*(int(b*100) for b in bases)))
    return result


def observation_update(stats, kind, cases, defined_pair, *, retained=None):
    keys=sorted(stats);bases=[list(row) for row in sorted(cases)]
    known={k:bases[0][i]/100 for i,k in enumerate(keys,1) if len({b[i] for b in bases})==1}
    meta={"initial_values":known}
    if len({b[0] for b in bases})==1:meta["upgrade_rolls"]=bases[0][0]
    if defined_pair:meta["defined_pair"]=defined_pair
    substats = ([s.observed_fields() for s in retained.stats] if retained is not None else
                [{"key":k,"value":stats[k]} for k in keys])
    return {"level":20,"substats":substats,
            "enhancement_kind":kind,"reshape_metadata":meta,"compatible_bases":bases}


def states_equal(frame,artifact,name):
    if (frame["name"],frame["slot"],frame["main"])!=(name,artifact.slot,artifact.main):
        return False
    main=_MAIN["5"][artifact.main][20]
    main=round(main*100,1) if artifact.main.endswith("_") else round(main)
    if abs(frame["main_value"]-main)>1e-6:return False
    return frame["stats"]=={s.key:round(float(s.value),1 if s.key.endswith("_") else 0)
                             for s in artifact.stats}


def binding_for(config,snapshot,demand,options):
    paths=sorted(Path(config).glob("*.json"))
    paths += [Path(snapshot["path"])/"enhancer-artifacts.json",Path(snapshot["path"])/"scan-count.json"]
    paths += list(Path(snapshot["path"]).glob("ownership-overrides.json"))
    if snapshot.get("updates"):paths.append(Path(snapshot["updates"]))
    return sha256(json.dumps([Path(snapshot["path"]).name,demand,options,snapshot.get("ownership_stale",False),
                              [(p.name,sha256(p.read_bytes()).hexdigest()) for p in paths]],
                             sort_keys=True).encode()).hexdigest()


def remaining_options(options,state):
    updated=options|{"dust":max(0,state["budget"]-state["spent"]),"points":state["points"],"phase":state["phase"]}
    if state.get("deadline"):
        updated["days"]=max(0,(date.fromisoformat(state["deadline"])-date.today()).days)
    return updated


class Session:
    def __init__(self, config, snapshot, demand, options, db, policy="joint", *, guided=False):
        if policy not in ("joint","greedy_after_farming"):raise ValueError("未知的重塑观察建议策略")
        self.policy=policy
        self.config,self.snapshot,self.demand,self.options=config,snapshot,demand,options
        binding=binding_for(config,snapshot,demand,options)
        db=Path(db);db.parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(db,timeout=10)
        try:
            self.db.execute("CREATE TABLE IF NOT EXISTS observation(id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)")
            self.db.execute("BEGIN IMMEDIATE")
            old=self.load()
            if old and old["binding"]!=binding:
                raise ValueError("会话绑定的库存、配置或预算已改变；请选择对应的会话文件")
            self.inventory=PlanningInventory(config,snapshot,demand,follow_dust_priority_setting=guided)
            self.cached_version=None
            if not old:
                self.planner,self.items,_=self.inventory.prepare(options)
                p=self.planner
                self.cached_version=(0,0,date.today())
                self.write({"binding":binding,"budget":p.opt["dust"],"spent":0,"points":p.opt["points"],
                            "origin_score":p.baseline,"deadline":(date.today()+timedelta(days=p.opt["days"])).isoformat(),
                            "phase":p.opt["phase"],"balance":None,"pending":None,"history":[],"overlay":{}})
            self.db.commit()
        except BaseException:
            self.db.rollback();self.db.close();raise
        self.refresh(self.load())

    def close(self):
        self.db.close()

    def load(self):
        row=self.db.execute("SELECT data FROM observation WHERE id=1").fetchone()
        return json.loads(row[0]) if row else None

    def write(self,state):
        self.db.execute("INSERT OR REPLACE INTO observation VALUES (1,?)",
                        (json.dumps(state,ensure_ascii=False,allow_nan=False),))

    def refresh(self,s):
        version=(len(s["history"]),s.get("revision",0),date.today())
        if version==self.cached_version:return
        options=remaining_options(self.options,s)
        if self.cached_version is not None:self.planner.clear_cache()
        self.planner,self.items,_=self.inventory.prepare(options,s["overlay"])
        self.planner.origin_score=s.get("origin_score",self.planner.baseline)
        self.cached_version=version

    def advice(self):
        a=self.planner.next_action(self.policy)
        if a.get("item") in self.items:a["name"]=self.items[a["item"]][1]
        if a["action"]=="farm_first":
            immediate=self.planner.next_action(self.policy,now=True)
            if immediate.get("item") in self.items:immediate["name"]=self.items[immediate["item"]][1]
            a["if_spending_now"]=immediate
        return a

    def feed(self,frame,*,recommend=True):
        # Only coherent evidence can change the durable journal. This transaction
        # also serializes two readers or a resumed replay of the same frames.
        if frame["stage"] not in ("ready","compare"):
            return frame
        self.db.execute("BEGIN IMMEDIATE")
        try:
            state=self.load()
            self.refresh(state)
            if frame["stage"]=="compare":
                event=self.compare(state,frame)
            else:
                event=self.ready(state,frame)
            self.write(state);self.db.commit()
        except BaseException:
            self.db.rollback();raise
        if recommend and (event["stage"]=="settled" or event.get("new_evidence")):
            self.refresh(state)
            event["next"]=self.advice()
        return event

    def ready(self,s,f):
        p=s["pending"]
        if p and p.get("result") is not None:
            return self.settle(s,f)
        if f["phase"] is None or (f["points"],f["phase"])!=(s["points"],s["phase"]):
            return {"stage":"needs_reconciliation","reason":"画面的实际解明进度与本轮记录不符"}
        if s["balance"] is not None and f["balance"]!=s["balance"]:
            return {"stage":"needs_reconciliation","reason":"余额已变化，缺少完整的新旧对比证据"}
        found=[a for a,name in self.items.values() if states_equal(f,a,name)]
        if len(found)!=1 or self.planner.identity_counts[fingerprint(found[0])]!=1:
            s["pending"]=None
            return {"stage":"unverified","reason":"当前物品与角色库存不能唯一匹配"}
        a=found[0];meta=self.planner.metadata.get(a.id)
        if meta is None:return {"stage":"unverified","reason":"该物品的底子记录存在冲突"}
        if f["cost"]!=COST[a.slot] or f["guarantee"]!=transition(s["points"],s["phase"],f["cost"])["guarantee"]:
            return {"stage":"unverified","reason":"费用或保底次数与实际部位、进度不符"}
        if a.special in ("ordinary","defined") and f["defined"]!=(a.special=="defined"):
            return {"stage":"unverified","reason":"库存定制标记与游戏证据不一致"}
        s["balance"]=f["balance"]
        if not f.get("pair"):
            s["pending"]=None
            return {"stage":"select_pair","item":a.id}
        if f["defined"] and meta.get("defined_pair") and set(f["pair"])!=set(meta["defined_pair"]):
            return {"stage":"unverified","reason":"定制锁定词条与已有记录冲突"}
        changed=False
        if f.get("hits") or f["defined"]:
            cases=feasible_bases(a,meta,observed_hits=f.get("hits"))
            prior=s["overlay"].get(a.id)
            if prior:cases &= set(map(tuple,prior["compatible_bases"]))
            if not cases:return {"stage":"unverified","reason":"观察到的强化次数与原始记录不相容"}
            update=observation_update(f["stats"],"defined" if f["defined"] else a.special,
                                      cases,f["pair"] if f["defined"] else None,retained=a)
            if update!=prior:
                s["overlay"][a.id]=update
                s["revision"]=s.get("revision",0)+1
                changed=True
        s["pending"]={"item":a.id,"before":f}
        return {"stage":"ready","item":a.id,"selected":f["pair"],"cost":f["cost"],"new_evidence":changed,
                "remaining":max(0,s["budget"]-s["spent"]),"within_budget":f["cost"]<=s["budget"]-s["spent"]}

    def compare(self,s,f):
        if f.get("frame_id") and any(h.get("compare_frame")==f["frame_id"] for h in s["history"]):
            return {"stage":"already_settled","reason":"此对比帧已完成结算"}
        pending=s["pending"]
        if not pending:return {"stage":"needs_reconciliation","reason":"未观察到本次重塑前的物品和余额"}
        item=pending["item"];a,name=self.items[item]
        before=pending["before"]
        if not states_equal(f,a,name) or f["pair"]!=before["pair"]:
            return {"stage":"unverified","reason":"旧件或选中词条与本次重塑前的记录不符"}
        if pending.get("result") is not None and f["new_stats"]!=pending["result"]:
            return {"stage":"needs_reconciliation","reason":"同一次重塑出现不同的新结果"}
        if pending.get("comparison_advice"):
            return pending["comparison_advice"]
        new=replace(a,stats=tuple(Stat.from_dict({"key":k,"value":v}) for k,v in f["new_stats"].items()))
        meta=self.planner.metadata[item]
        history=feasible_bases(a,meta) & feasible_bases(new,meta,selected=f["pair"],guarantee=before["guarantee"])
        if item in s["overlay"]:
            history &= set(map(tuple,s["overlay"][item]["compatible_bases"]))
        if not history:return {"stage":"unverified","reason":"新旧词条缺少同时符合底子和本次保底的历史"}
        old_pool=[entry for entry,_ in self.items.values()]
        profile=self.planner.model.profile
        old=CappedInventory(old_pool,profile).baseline
        if len(self.inventory.campaign.demands) > 1:
            # A better result can be claimed by a higher-priority character.
            # Compare the same allocation that will be used after settlement.
            from .batch import apply_updates
            from .campaign import allocate
            from .model import Profile
            pool = apply_updates(self.inventory.pool, s["overlay"])
            pool = [new if entry.id == item else entry for entry in pool]
            allocation = allocate(pool, self.inventory.campaign, self.inventory.names)
            profile = Profile(allocation["demands"][-1]["effective_profile"])
        else:
            pool = [new if entry.id == item else entry for entry in old_pool]
        updated=CappedInventory(pool,profile).baseline
        if updated is None or old.lo>updated.hi:suggestion="keep_old"
        elif updated.lo>old.hi:suggestion="adopt_new"
        elif f["new_stats"]==f["stats"]:suggestion="same_result"
        elif updated.lo==updated.hi==old.lo==old.hi:suggestion="keep_tie"
        else:suggestion="no_clear_gain"
        pending.update(result=f["new_stats"],bases=sorted(history),compare_frame=f.get("frame_id"))
        event={"stage":"compare","item":item,"old_score":[float(old.lo),float(old.hi)],
               "new_score":[float(updated.lo),float(updated.hi)] if updated else None,
               "suggestion":suggestion,"before":before["stats"],"offered":f["new_stats"],
               "cost_pending":before["cost"],"reason":"以确认后的物品和余额结算"}
        pending["comparison_advice"]=event
        return event

    def settle(self,s,f):
        pending=s["pending"];before=pending["before"];cost=before["cost"]
        step=transition(s["points"],s["phase"],cost)
        if (f["balance"],f["points"],f["phase"])!=(before["balance"]-cost,step["points"],step["phase"]):
            return {"stage":"needs_reconciliation","reason":"等待重塑后余额和解明进度同时核实"}
        if any(f[key]!=before[key] for key in ("name","slot","main","main_value","defined")):
            return {"stage":"needs_reconciliation","reason":"需在同一物品的重塑页核对最终保留结果"}
        if f["stats"]!=before["stats"] and f["stats"]!=pending["result"]:
            return {"stage":"unverified","reason":"当前词条与对比页的两个结果都不符"}
        if before["defined"] and f.get("pair")!=before["pair"]:
            return {"stage":"unverified","reason":"定制词条与重塑前不符"}
        item=pending["item"];a,_=self.items[item]
        final=replace(a,stats=tuple(Stat.from_dict({"key":k,"value":v}) for k,v in f["stats"].items()))
        sig=fingerprint(final)
        if self.planner.identity_counts[sig]>int(fingerprint(a)==sig):
            return {"stage":"needs_reconciliation","reason":"最终属性还匹配库存中的另一件物品，不能唯一核验"}
        result="same" if before["stats"]==pending["result"] else "new" if f["stats"]==pending["result"] else "old"
        s["overlay"][item]=observation_update(f["stats"],"defined" if before["defined"] else a.special,
                                              pending["bases"],before["pair"] if before["defined"] else None,
                                              retained=a if result=="old" else None)
        event={"stage":"settled","item":item,"kept":result,"cost":cost,"before":before["stats"],
               "offered":pending["result"],"retained":f["stats"],"selected":before["pair"],
               "balance":f["balance"],"points":f["points"],"phase":f["phase"],"compare_frame":pending.get("compare_frame")}
        s.update(balance=f["balance"],points=f["points"],phase=f["phase"],spent=s["spent"]+cost,pending=None)
        event["spent"]=s["spent"];event["remaining"]=max(0,s["budget"]-s["spent"])
        s["history"].append(event.copy())
        return event


def read_session(path):
    path=Path(path)
    if not path.is_file():raise ValueError("观察会话不存在")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observation'").fetchone():
            raise ValueError("观察会话尚未就绪")
        row=db.execute("SELECT data FROM observation WHERE id=1").fetchone()
    if row is None:raise ValueError("观察会话尚未就绪")
    return json.loads(row[0])


def session_status(path):
    state=read_session(path);pending=state["pending"]
    return {"spent":state["spent"],"remaining":max(0,state["budget"]-state["spent"]),
            "points":state["points"],"phase":state["phase"],"balance":state["balance"],
            "pending":"compare_seen" if pending and "result" in pending else "ready_seen" if pending else None,
            "history":state["history"],"game_input":False}


def watch(config,snapshot,demand,options,db,replay=None,once=False,emit=None,policy="joint"):
    if emit is None:emit=lambda e:print(json.dumps(e,ensure_ascii=False),flush=True)
    frames=live_frames() if not replay and not once else nullcontext(None)
    with frames as stream, closing(Session(config,snapshot,demand,options,db,policy)) as session:
        state=session.load()
        if state["pending"]:
            emit({"stage":"pending","reason":"继续核实上次实际保留的结果"})
        else:emit({"stage":"advice","next":session.advice()})
        last=None
        with tempfile.TemporaryDirectory(prefix="workbench-reshape-") as tmp:
            def observe(im):
                nonlocal last
                event=session.feed(read_frame(im,tmp)) if im is not None else {"stage":"waiting_for_game"}
                if event!=last:emit(event);last=event
            if replay:
                for path in replay:
                    with Image.open(path) as im:observe(im)
            elif once:observe(capture())
            else:
                for image in stream:observe(image)
        return {"kind":"reshape-watch","status":"completed","spent":session.load()["spent"],"game_input":False}
