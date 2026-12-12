from dataclasses import replace
from fractions import Fraction as F
from itertools import product
from collections import Counter
import random
import tempfile
import unittest
from pathlib import Path

from enhancer.bootstrap import plan
from enhancer.capped import CappedInventory, build_score, energy_bounds
from enhancer.model import Profile, ROLLS, SLOTS, Stat, evaluate
from enhancer.report import select_build
from enhancer.ui_config import compile_config, validate
from enhancer.set_rules import matches
from test_planner import ROOT, piece

A, B, C, X = 'GladiatorsFinale', 'NoblesseOblige', 'BlizzardStrayer', 'ViridescentVenerer'


class PairTests(unittest.TestCase):
    def setUp(self):
        self.p=Profile.load(ROOT/'profiles/木偶.json')
        self.p.data.update(set_requirement='2+2',set_pool=[A,B,C],artifact_energy_recharge_min=0,
                           artifact_crit_rate_min=0,artifact_crit_rate_cap=24)
        self.cfg=dict(name='pair',mode='single',equipment='borrow',allocation='priority',
                      demands=[dict(id='demo',profile=self.p.data)])

    def test_round_trip_and_rejected_pools(self):
        with tempfile.TemporaryDirectory() as tmp:
            compile_config(self.cfg,tmp)
            self.assertEqual(Profile.load(Path(tmp)/'demo.json').data['set_pool'],[A,B,C])
        for bad in [None,[],[A],[A,A],[A,'not-a-set'],[A,B,{}]]:
            self.p.data['set_pool']=bad
            with self.assertRaises(ValueError):validate(self.cfg)

    def test_two_modes_only(self):
        for sets,ok in [([A,A,B,B,X],True),([A,A,B,B,B],True),([A,B,B,C,C],True),([A,A,A,A,B],False),
                        ([A,A,A,X,X],False),([A,A,B,C,X],False)]:
            pool=[piece(s,s,sets=k) for s,k in zip(SLOTS,sets)]
            self.assertEqual(bool(select_build(pool,self.p)),ok)
            self.assertEqual(matches(self.p.data,pool),ok)
        self.p.data.update(set_requirement=4,set_key=A)
        for other in [A,X]:
            pool=[piece(s,s,sets=k) for s,k in zip(SLOTS,[A]*4+[other])]
            self.assertTrue(select_build(pool,self.p))
        self.p.data['set_requirement']='2+3'
        with self.assertRaises(ValueError):validate(self.cfg)

    def test_bootstrap_and_commitment(self):
        pool=[piece(s,s,sets=k,level=16 if i==1 else 20) for i,(s,k) in enumerate(zip(SLOTS,[B,B,C,C,X]))]
        proposal=plan(pool,self.p,samples=64)
        self.assertEqual(proposal['pending_items'],['plume'])
        self.assertTrue(plan(pool,self.p,committed=proposal)['committed'])
        self.p.data['set_pool']=[A,B]
        self.assertIsNone(plan(pool,self.p,samples=32,committed=proposal))

    def test_bruteforce_floor_cap_and_candidate_cache(self):
        rnd=random.Random(518)
        p=self.p
        p.data.update(artifact_crit_rate_min=23,artifact_energy_recharge_min=37,artifact_crit_rate_cap=34)
        p.data['weights']['enerRech_']=0
        def make(slot,key,level=20):
            a=piece(slot+key+str(level),slot,level,key,hits=rnd.randint(1,4))
            cr,er,em,d=a.stats
            return replace(a,stats=(cr,replace(er,value=er.value*rnd.randint(1,3)),
                                    replace(em,value=em.value*rnd.randint(1,4)),d))
        pool=[make(s,k) for s in SLOTS for k in [A,B,C,X]]
        prepared=CappedInventory(pool,p)
        def oracle(forced=None):
            best=None
            slots=[[a for a in pool if a.slot==s] if not forced or s!=forced.slot else [forced] for s in SLOTS]
            for row in product(*slots):
                count=Counter(a.set_key for a in row)
                if sum(count[k]>=2 for k in [A,B,C])<2:continue
                if sum(a.stats[0].value for a in row)<23 or sum(energy_bounds(a).lo for a in row)<37:continue
                score=build_score(row,p).lo
                if best is None or score>best:best=score
            return best
        expected=oracle()
        self.assertIsNotNone(expected)
        self.assertEqual(prepared.baseline.lo,expected)
        self.assertEqual([a.slot for a in select_build(pool,p)],list(SLOTS))
        for key in [A,B,C,X]:
            candidate=make('flower',key,16)
            result=evaluate(candidate,pool,p,prepared)
            wins=0
            for i,stat in enumerate(candidate.stats):
                for v in ROLLS[stat.key]:
                    stats=list(candidate.stats)
                    stats[i]=replace(stat,value=stat.value+v)
                    after=oracle(replace(candidate,level=20,stats=tuple(stats)))
                    wins+=after is not None and after>expected
            self.assertEqual(F(result['probability_fraction_lower']),F(wins,16))
