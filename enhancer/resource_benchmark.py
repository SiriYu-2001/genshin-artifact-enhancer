"""Exhaustive small-budget reference with real roll tiers and pity transitions.

One contested slot, one scoring substat, the other four equipped pieces fixed.
The best retained score and best initial tier for each roll count are sufficient:
a reshape changes neither the base nor the line count. No score discretization.
"""
from collections import Counter
from fractions import Fraction
from functools import lru_cache

from .dust import COST as DUST_COST, transition
from .elixir import COST as FROST_COST, DEFINITION_FOUR_LINE_PROBABILITY, roll_sums, upgrade_counts
from .model import MEANS, ROLLS


@lru_cache(maxsize=64)
def single_stat(key, n, guarantee):
    hit_mass = Counter()
    for counts,p in upgrade_counts(n,guarantee):
        hit_mass[counts[0]] += p
    mass=Counter()
    for hits,p in hit_mass.items():
        sums,den = roll_sums(key,hits)
        for total,count in sums:
            mass[total] += p*count/den
    return tuple((v,float(p)) for v,p in mass.items())


def exact_comparison(*, slot="sands", key="critDMG_", old=2020, initial=544, initial_four=False,
                     dust=2, frost=2, crafts=1, points=4, phase=2, four_line_only=False,
                     farm_chance=.6, fixed_score=25., objective="score", forced_first=None):
    """Farm offers at most one qualifying drop (explicit conditional benchmark)."""
    if not 0<=farm_chance<=1 or objective not in ("score","probability"):
        raise ValueError("Invalid benchmark model")
    tiers=tuple(int(v*100) for v in ROLLS[key])
    if initial not in tiers or not any(old==initial+v for v,_ in single_stat(key,5 if initial_four else 4,0)):
        raise ValueError("基准物品不能由给定初值和强化次数产生")
    mean=float(MEANS[key])*100
    fc,dc=FROST_COST[slot],DUST_COST[slot]

    @lru_cache(None)
    def fresh(craft):
        chance=float(DEFINITION_FOUR_LINE_PROBABILITY) if craft else .2
        return tuple((tier+v,tier,n,float(p_n)*p/4)
                     for n,p_n in ((4,1-chance),(5,chance)) for tier in tiers
                     for v,p in single_stat(key,n,2 if craft else 0))

    def terminal(best):
        return (best/mean,float(best>old),0.,0.)

    def avg(branches):
        ans=[0.]*4
        for p,v in branches:
            for i in range(4):ans[i]+=p*v[i]
        return tuple(ans)

    @lru_cache(None)
    def optimum(policy,best,b4,b5,d,f,quota,pts,ph,farm):
        stop=terminal(best)
        def visit(h,k4,k5,nd,nf,nq,np_,nph,nfarm):
            continuation="optimal" if policy.startswith("force:") else policy
            return optimum(continuation,h,k4,k5,nd,nf,nq,np_,nph,nfarm)[0]
        if farm:
            at_end = visit(best,b4,b5,d,f,quota,pts,ph,False)
            wait = avg([(1-farm_chance,at_end)]+[
                (farm_chance*p,visit(max(best,s),max(b4,b) if n==4 else b4,max(b5,b) if n==5 else b5,
                                     d,f,quota,pts,ph,False))
                for s,b,n,p in fresh(False)])
            # Stop spending still benefits from the same natural drops.
            stop=avg([(1-farm_chance,terminal(best))]+[(farm_chance*p,terminal(max(best,s))) for s,b,n,p in fresh(False)])
        options=[("stop",stop,0.)]
        if farm:options.append(("farm_first",wait,0.))
        def immediate(s):
            return (s-best)/mean if objective=="score" else float(s>old)-float(best>old)
        if d>=dc:
            step=transition(pts,ph,dc)
            for n,b in ((4,b4),(5,b5)):
                if b<0 or (four_line_only and n!=5):continue
                branches=[];gain=0.
                for v,p in single_stat(key,n,step["guarantee"]):
                    s=max(best,b+v)
                    branches.append((p,visit(s,b4,b5,d-dc,f,quota,step["points"],step["phase"],farm)))
                    gain+=p*immediate(s)
                sc,pr,cf,cd=avg(branches)
                options.append((f"dust_{n-1}_lines",(sc,pr,cf,cd+dc),gain/dc))
        if f>=fc and quota:
            branches=[];gain=0.
            for s,b,n,p in fresh(True):
                h=max(best,s)
                branches.append((p,visit(h,max(b4,b) if n==4 else b4,max(b5,b) if n==5 else b5,
                                         d,f-fc,quota-1,pts,ph,farm)))
                gain+=p*immediate(h)
            sc,pr,cf,cd=avg(branches)
            options.append(("frost",(sc,pr,cf+fc,cd),gain/fc))
        if policy.startswith("force:"):
            first=policy.split(":",1)[1]
            best_option=next(a for a in options if a[0]==first)
        elif policy=="greedy":
            available=[a for a in options if a[2]>1e-12]
            best_option=max(available,key=lambda a:a[2]) if available else options[1 if farm else 0]
        else:
            idx=0 if objective=="score" else 1
            # Lexicographic tie breaks avoid spending gratuitously at saturation.
            best_option=max(options,key=lambda a:(round(a[1][idx],11),-round(a[1][2],11),-round(a[1][3],11)))
        return best_option[1],best_option[0]

    start=(old,initial if not initial_four else -1,initial if initial_four else -1,
           dust,frost,crafts,points,phase,farm_chance>0)
    results={}
    for name in ("greedy","optimal"):
        (score,p,f,d),action=optimum(name,*start)
        results[name]={"first_action":action,"end_score":fixed_score+score,"improvement_probability":p,
                       "frost_used":f,"dust_used":d}
    g,a=results["greedy"],results["optimal"]
    results["vs_greedy"]={"score_change":a["end_score"]-g["end_score"],
                          "frost_saved":g["frost_used"]-a["frost_used"],"dust_saved":g["dust_used"]-a["dust_used"]}
    if forced_first:
        (score,p,f,d),action=optimum("force:"+forced_first,*start)
        results["fixed_first_then_optimal"]={"first_action":action,"end_score":fixed_score+score,
                                            "regret":a["end_score"]-(fixed_score+score)}
    results["states"]=optimum.cache_info().currsize
    optimum.cache_clear()
    return results


def rollout_check():
    from .model import Profile,SLOTS
    from .resource_model import ArtifactModel,Base,KEYS,Move,Piece
    from .resource_plan import Planner
    main=dict(zip(SLOTS,("hp","atk","atk_","atk_","critDMG_")))
    profile=Profile({"weights":{"critDMG_":1},"main_stats":{s:[m] for s,m in main.items()}})
    model=ArtifactModel(profile)
    keys=tuple(KEYS.index(k) for k in ("critDMG_","def","eleMas","hp"))
    base=Base(keys,(544,1620,1632,20913),4,keys[:2])
    pieces=tuple(Piece(s,s,main[s],True,(0.,20.2/float(MEANS["critDMG_"]) if s=="sands" else 6.25,0.,0.),
                       base if s=="sands" else None,False) for s in SLOTS)
    p=Planner(model,pieces,{"dust":2,"frost":2,"crafts":1,"points":4,"phase":2,"draws":1024,"branches":24})
    p.crafts=(Move("frost","sands","atk_",keys[:2]),)
    first=p.next_action()["action"]
    checked=exact_comparison(farm_chance=0,forced_first="dust_3_lines" if first=="dust" else first)
    return {"sampled_first":first,"oracle_first":checked["optimal"]["first_action"],
            "first_action_regret_with_optimal_continuation":checked["fixed_first_then_optimal"]["regret"]}


def benchmark():
    cases={}
    for strict in (False,True):
        for farm in (0.,.6):
            cases[f"four_only={strict}, farm={farm}"]=exact_comparison(four_line_only=strict,farm_chance=farm)
    cases["maximize_probability"]=exact_comparison(objective="probability")
    timing={}
    for wait in (False,True):
        gain=spent=Fraction(0)
        for natural,p in ((False,Fraction(2,5)),(True,Fraction(3,5))):
            for succeeds in (False,True):
                craft=not wait or not natural
                gain+=p/2*int(natural or craft and succeeds)
                spent+=p/2*2*craft
        timing["farm_first" if wait else "greedy_now"]={"gain":float(gain),"frost_used":float(spent)}
    return {"method":"exhaustive_bellman","case":"一件攻击沙，仅暴伤计分，其他四件固定25分。"
            "原沙初始三条、初始暴伤5.44%、当前20.20%；2霜、2尘、剩一次定制、进度4/6、下个节点保四。"
            "本期最多一次符合沙漏主属性且带暴伤的自然掉落。所有档位、初始条数与保底结果枚举；期望用双精度累计。",
            "cases":cases,"production_first_move_check":rollout_check(),"independent_binary_example":timing}
