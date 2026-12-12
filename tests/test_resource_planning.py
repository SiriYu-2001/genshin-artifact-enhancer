from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from enhancer import resource_benchmark as oracle
from enhancer.import_inventory import commit_import, parse_document
from enhancer.resource_model import KEYS
from enhancer.resource_plan import PlanningInventory, prepare, calculate, settings
from enhancer.reshape_observer import Session,session_status
from enhancer.reshape_ocr import normalized, parse, read_frame
from enhancer.ui_config import compile_config
from enhancer.ui_server import Backend
from test_import_inventory import document, good_artifact
from test_ui import config


def inputs(root):
    cfg=config()
    cdir=root/"config"
    compile_config(cfg,cdir)
    pool=[]
    for slot,mains in cfg["demands"][0]["profile"]["main_stats"].items():
        a=good_artifact(slotKey=slot,mainStatKey=mains[0])
        for s,v in zip(a["substats"],[[3.5,3.11,3.11,3.11,3.11,2.72],[5.18],[18.65],[18.52]]):
            s["rolls"]=v
        pool.append(a)
    # A true three-line piece: four upgrades, all into CR.
    a=deepcopy(pool[1]);a["substats"][0]["rolls"].pop()
    a["substats"][0]["value"]=15.9
    a["totalRolls"]=8
    pool.append(a)
    raw=document(pool);rows,s=parse_document(raw)
    assert s["can_import"],s
    path,_=commit_import(root,rows,s,"case.json",original_good=raw)
    return cdir,{"path":path},"odetta"


class PlanningTests(unittest.TestCase):
    def test_single_step_reuse_does_not_cross_guarantee_price_or_feasibility_boundaries(self):
        from dataclasses import replace
        with TemporaryDirectory() as tmp:
            p,_,_=prepare(*inputs(Path(tmp)),{'dust':12,'frost':4,'draws':16})
            for objective in ('score','probability'):
                p.opt['objective']=objective
                p.clear_cache()
                for points,phase,dust,frost,crafts in [(0,0,12,4,1),(2,1,4,4,2),(4,2,2,1,0),
                                                        (5,0,2,2,1),(5,2,1,0,0),(5,2,0,1,1)]:
                    funds=replace(p.funds,points=points,phase=phase,dust=dust,frost=frost,crafts=crafts)
                    actual=p.choose(p.initial,funds,False)
                    expected=p.greedy(p.estimates(p.initial,funds))
                    self.assertEqual(actual and actual.move,expected and expected.move)
                    self.assertEqual(actual and actual.objective_gain,expected and expected.objective_gain)
                self.assertGreater(p._decision.cache_info().hits,0)

    def test_single_hand_timing_respects_budget_and_no_farming(self):
        from enhancer import dust_timing
        with TemporaryDirectory() as tmp:
            args = inputs(Path(tmp))
            for budget in (0, 2):
                report = dust_timing.calculate(*args, {"dust":budget,"draws":16,"trials":2}, [0,0])
                self.assertEqual(len(report["horizons"]), 1)
                h = report["horizons"][0]
                self.assertAlmostEqual(h["wait_minus_now"]["mean"], 0.)
                self.assertLessEqual(h["delayed_dust"]["mean"], budget)
                if budget == 0:
                    self.assertEqual(report["today"]["action"], "stop")
            with self.assertRaises(ValueError):
                dust_timing.checked_days([366])

    def test_bound_snapshot_refresh_reuses_other_items_and_recomputes_priority(self):
        with TemporaryDirectory() as t:
            root=Path(t)
            cfg=config();first=cfg['demands'][0]
            first['profile'].update(artifact_crit_rate_cap=200,weights={'critRate_':1})
            second=deepcopy(first);second['id']='second';second['profile'].update(character='测试角色',character_aliases=[])
            cfg['mode']='multi';cfg['demands'].append(second)
            compile_config(cfg,root/'config')
            pool=[]
            for slot,mains in first['profile']['main_stats'].items():
                strong=good_artifact(slotKey=slot,mainStatKey=mains[0])
                weak=deepcopy(strong)
                weak['substats'][0]['value']=3.5;weak['substats'][-1]['value']=111
                pool.extend([strong,weak])
            raw=document(pool);rows,summary=parse_document(raw)
            path,_=commit_import(root,rows,summary,'priority.json',original_good=raw)
            args=(root/'config',{'path':path},'second')
            ctx=PlanningInventory(*args)
            old,items,_=ctx.prepare()
            weak_id=next(k for k,(a,_) in items.items() if a.slot=='flower')
            self.assertEqual(float(items[weak_id][0].stats[0].value),3.5)
            with patch.object(old.model,'current_piece',wraps=old.model.current_piece) as project:
                ctx.prepare({'dust':3});project.assert_not_called()
            new=deepcopy(pool[1]['substats']);new[0]['value']=22.2;new[-1]['value']=19.
            change={weak_id:{'level':20,'substats':new}}
            updated,items,notes=ctx.prepare(overlay=change)
            oracle,other,other_notes=prepare(*args,overlay=change)
            self.assertNotIn(weak_id,items)
            self.assertEqual((updated.initial,items,notes,updated.identity_counts),
                             (oracle.initial,other,other_notes,oracle.identity_counts))
            reverted,_,_=ctx.prepare()
            self.assertEqual(reverted.initial,old.initial)

    def test_batched_envelopes_match_scalar_with_caps_and_floors(self):
        from enhancer.longterm import Inventory
        from enhancer.resource_model import ArtifactModel
        from enhancer.model import Profile,SLOTS
        rng=np.random.default_rng(12)
        p=Profile({'artifact_crit_rate_cap':25,'artifact_crit_rate_min':18,
                   'artifact_energy_recharge_min':17,'weights':{'critRate_':1}})
        m=ArtifactModel(p)
        bins={(s,t):rng.integers(0,9,size=(4,4)).astype(float) for s in SLOTS for t in (False,True)}
        inv=Inventory(bins,m.empty,m.cap,m.cr_weight,m.er_floor,m.cr_floor)
        batches=[(slot,target,rng.integers(0,12,size=(width,4)).astype(float))
                 for width in (1,5,128,5,128) for target in (False,True) for slot in SLOTS]
        for args,actual in zip(batches,m.score_batches(inv,batches)):
            np.testing.assert_array_equal(actual,m.forced_scores(inv,*args))

    def test_raw_good_roundtrip_dedup_and_explicit_deletion(self):
        with TemporaryDirectory() as t:
            b=Backend(Path(t))
            def submit(raw):
                preview=b.import_inventory({"action":"preview","content":raw})
                return b.import_inventory({"action":"commit","preview":preview["preview"]})
            raw="\ufeff"+document()+"\r\n"
            r=submit(raw); snap=b.snapshot(r["snapshot_id"]);file=Path(snap["path"])/"good.json"
            self.assertEqual(file.read_bytes(),raw.encode())
            self.assertEqual(snap["original_good_sha256"],sha256(raw.encode()).hexdigest())
            self.assertTrue(submit(raw)["duplicate"])
            alt=raw.replace('"achievements": [1]','"achievements": [2]')
            self.assertNotEqual(submit(alt)["snapshot_id"],r["snapshot_id"])
            with self.assertRaises(ValueError):
                b.import_inventory({"action":"delete_original","snapshot_id":r["snapshot_id"],"sha256":"wrong"})
            b.import_inventory({"action":"delete_original","snapshot_id":r["snapshot_id"],"sha256":snap["original_good_sha256"]})
            self.assertFalse(file.exists());self.assertTrue((file.parent/"enhancer-artifacts.json").exists())
            self.assertTrue(submit(raw)["duplicate"]);self.assertEqual(file.read_bytes(),raw.encode())

    def test_full_game_probabilities_against_exact_dust_oracle(self):
        with TemporaryDirectory() as t:
            args=inputs(Path(t))
            p,_,_=prepare(*args,{"four_line_only":True,"frost":0,"dust":2,"draws":32})
            choices=p.estimates(p.initial,p.funds)
            self.assertTrue(choices)
            self.assertTrue(all(p.initial[a.idx].certain_four for a in choices))
            self.assertEqual(len(p.initial),6)
            b=p.initial[0].base;pair=(KEYS.index("critRate_"),KEYS.index("enerRech_"))
            sample=p.model._draws("dust","hp",pair,b,4,20000,419)
            freq=(sample.rows[:,0]*100>1400).mean()
            exact=sum(q for value,q in oracle.single_stat("critRate_",5,4) if value+350>1400)
            self.assertLess(abs(freq-exact),.015)

    def test_stop_farm_and_joint_recoursing_on_new_base(self):
        with TemporaryDirectory() as t:
            args=inputs(Path(t));opts={"dust":0,"frost":0,"trials":2,"draws":8,"days":1}
            r=calculate(*args,opts)
            self.assertEqual(r["next"]["action"],"stop")
            self.assertTrue(all(x["frost_used"]==x["dust_used"]==0 for x in r["policies"].values()))
            opts.update(frost=1,crafts=1,dust=1,four_line_only=True)
            p,_,_=prepare(*args,opts)
            self.assertEqual(p.next_action()["action"],"farm_first")
            m=next(m for m in p.estimates(p.initial,p.funds) if m.move.kind=="frost")
            for n in (4,5):
                i=next(i for i,v in enumerate(m.samples.upgrades) if v==n)
                pieces=p.apply(p.initial,m,m.samples,i,m.new_scores[i],"new")
                rem,_=p.funds.after(m.move)
                options=p.estimates(pieces,rem)
                matches=[a for a in options if a.move.item=="new"]
                if n==4:self.assertFalse(matches)
                else:self.assertTrue(all(a.move.pair==m.move.pair for a in matches))
                self.assertEqual(pieces[-1].base.fixed,m.move.pair)
                self.assertEqual(rem.crafts,0)
            self.assertTrue(all(v<=1 for v in (rem.dust,rem.frost)))

    def test_single_slot_exact_optimum_and_stop(self):
        x=oracle.exact_comparison(farm_chance=0)
        self.assertEqual(x["optimal"]["first_action"],"frost")
        self.assertGreater(x["vs_greedy"]["score_change"],.07)
        self.assertLessEqual(x["optimal"]["dust_used"],2+1e-10)
        z=oracle.exact_comparison(dust=0,frost=0,farm_chance=0)
        self.assertEqual(z["optimal"]["first_action"],"stop")
        self.assertEqual(z["vs_greedy"]["score_change"],0)
        check=oracle.rollout_check()
        self.assertEqual(check["sampled_first"],check["oracle_first"])
        self.assertEqual(check["first_action_regret_with_optimal_continuation"],0)
        for bad in ({"crafts":3},{"days":-1},{"dust":True},{"four_line_only":1}):
            with self.assertRaises(ValueError):settings(bad)


class ObservationTests(unittest.TestCase):
    def test_reshape_title_edge_noise_does_not_change_identity_or_numbers(self):
        from enhancer.reshape_ocr import normalize_fields
        raw={'title':'生之花／止于荣礼的缎彩、','comparison_name':'·止于荣礼的缎彩。',
             'value0':'20.2%、“','cost':'1、','progress':'1/6、'}
        fields=normalize_fields(raw)
        self.assertEqual(fields['title'],'生之花/止于荣礼的缎彩')
        self.assertEqual(fields['comparison_name'],'止于荣礼的缎彩')
        for key in ('value0','cost','progress'):
            self.assertEqual(fields[key],raw[key])
        self.assertEqual(normalize_fields({'title':'生之花/甲·乙0'})['title'],'生之花/甲·乙0')

    def test_ocr_page_hint_never_supplies_evidence(self):
        fields={'action':'重塑','title':'时之沙/样本','main':'攻击力','main_value':'46.6%',
                'balance':'6','cost':'2','progress':'1/6','hint_lower':'至少2次'}
        for i,(key,val) in enumerate(zip(('暴击率','暴击伤害','防御力','元素精通'),('7.0%','12.4%','39','44'))):
            fields['stat'+str(i)]=key;fields['value'+str(i)]=val
        image=Image.new('RGB',(1920,1080))
        reads=[]
        def recognize(cmd,**kwargs):
            pixels=Path(cmd[2]).read_bytes()
            regions=json.loads(Path(cmd[4]).read_text(encoding='utf8'))['regions']
            names={r['name'] for r in regions}
            reads.append((sha256(pixels).digest(),names))
            out={'text':{k:fields.get(k,'') for k in names}}
            (Path(kwargs['cwd'])/'observation.json').write_text(json.dumps(out),encoding='utf8')
        with TemporaryDirectory() as d,patch('enhancer.reshape_ocr.comparison_cards',return_value=True),\
                patch('enhancer.reshape_ocr.subprocess.run',side_effect=recognize),patch('enhancer.reshape_ocr.runtime_environment',return_value={}):
            for modal in (False,True):
                if modal:fields.update(dialog_ok='确认',dialog_cancel='取消',dialog_body1='是否消耗启圣之尘')
                reads.clear()
                result=read_frame(image,d)
                self.assertEqual(result,parse(fields,np.asarray(image)))
                self.assertEqual(result['stage'],'confirm_spend' if modal else 'ready')
                self.assertEqual(len(reads),2);self.assertEqual(reads[0][0],reads[1][0])
                self.assertFalse(reads[0][1]&reads[1][1])

    def test_frame_geometry_and_unrelated_page(self):
        with self.assertRaises(ValueError):normalized(Image.new("RGB",(1283,751)))
        self.assertEqual(normalized(Image.new("RGB",(1280,720))).size,(1920,1080))
        self.assertEqual(parse({},np.zeros((1080,1920,3),dtype=np.uint8)),{"stage":"unknown"})

    def test_adopt_keep_or_missed_receipt_resume_without_double_spend(self):
        for keep in ("new","old"):
            with self.subTest(keep=keep),TemporaryDirectory() as t:
                root=Path(t);args=inputs(root)
                # Actual game balance exceeds this session's separate budget.
                opts={"dust":1,"frost":0,"crafts":0,"points":5,"phase":2,"draws":16}
                db=root/"observations.sqlite3"
                def open_session():return Session(*args,opts,db)
                s=open_session()
                a,name=next((a,n) for a,n in s.items.values() if a.slot=="flower")
                stats={v.key:float(v.value) for v in a.stats}
                ready=dict(stage="ready",name=name,slot="flower",main="hp",main_value=4780.,
                           stats=stats,pair=["critRate_","enerRech_"],defined=False,cost=1,
                           balance=21,points=5,phase=2,guarantee=4,hits={"critRate_":5,"enerRech_":0,"eleMas":0,"def":0})
                after=dict(stats,critRate_=10.5,enerRech_=17.5,**{"def":35.})
                compare=dict(ready,stage="compare",new_stats=after)
                post=dict(ready,balance=20,points=0,phase=0,guarantee=2,stats=after if keep=="new" else stats,hits=None)
                self.assertEqual(s.feed(compare)["stage"],"needs_reconciliation")
                self.assertEqual(s.feed(ready)["stage"],"ready")
                revision=s.load()["revision"]
                self.assertFalse(s.feed(ready)["new_evidence"])
                self.assertEqual(s.load()["revision"],revision)
                self.assertEqual(s.feed(post)["stage"],"needs_reconciliation")
                self.assertEqual(s.feed(dict(compare,new_stats=dict(after,eleMas=234)))["stage"],"unverified")
                self.assertEqual(s.feed(compare)["stage"],"compare")
                self.assertEqual(s.feed(compare)["stage"],"compare")
                self.assertEqual(s.load()["spent"],0);s.close()
                s=open_session()
                self.assertEqual(s.feed(dict(post,balance=19))["stage"],"needs_reconciliation")
                event=s.feed(post)
                self.assertEqual((event["stage"],event["kept"],event["spent"]),("settled",keep,1))
                self.assertEqual(event["next"]["action"],"stop")
                self.assertEqual(session_status(db)["remaining"],0)
                replanned=calculate(*args,dict(opts),session=db)
                self.assertEqual(replanned["next"]["action"],"stop")
                self.assertEqual(replanned["options"]["dust"],0)
                for f in (post,ready,compare,post):s.feed(f)
                self.assertEqual((len(s.load()["history"]),s.load()["spent"]),(1,1))
                self.assertEqual(s.load()["overlay"][a.id]["reshape_metadata"]["upgrade_rolls"],5)
                substats=s.load()["overlay"][a.id]["substats"]
                self.assertEqual(all('verified_rolls' in v for v in substats),keep=='old')
                s.close()
                with self.assertRaisesRegex(ValueError,"绑定"):
                    Session(*args,dict(opts,dust=3),db)


if __name__=="__main__":
    unittest.main()
