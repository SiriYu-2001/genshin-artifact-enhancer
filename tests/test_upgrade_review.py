"""No game input. All worker tests replace the game boundary explicitly."""
from copy import deepcopy
from dataclasses import replace
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import time
import unittest
from unittest.mock import Mock, patch

from enhancer import ui_worker, upgrade_review as review
from enhancer.batch import save
from enhancer.capped import CappedInventory, expected_gain, evaluate_capped
from enhancer.model import Profile, ROLLS, SLOTS
from enhancer.report import load_scan
from enhancer.ui_server import Backend
from test_planner import ROOT, piece
from test_ui import config


class ExpectedGainTests(unittest.TestCase):
    def test_every_terminal_outcome_matches_joint_threshold_and_gain(self):
        for minimum in (0, 26):
            for pairs in (False, True):
                p = Profile.load(ROOT/'profiles/木偶.json')
                p.data.update(artifact_crit_rate_cap=31, artifact_crit_rate_min=26,
                              artifact_energy_recharge_min=minimum)
                keys = [p.data['set_key'], 'GladiatorsFinale']
                if pairs:
                    p.data.update(set_pool=keys, set_requirement='2+2')
                pool = [piece(s,s,hits=2,sets=keys[int(pairs and i>=3)]) for i,s in enumerate(SLOTS)]
                # The incumbent must satisfy both floors without help from the candidate.
                pool[0] = replace(pool[0],stats=tuple(replace(s,value=s.value*2) if s.key=='enerRech_' else s
                                                      for s in pool[0].stats))
                candidate = piece('item',level=12,hits=2)
                prepared = CappedInventory(pool,p)
                scores = []
                hits = [(i,v) for i,s in enumerate(candidate.stats) for v in ROLLS[s.key]]
                for path in product(hits,repeat=2):
                    stats = list(candidate.stats)
                    for i,v in path:
                        stats[i] = replace(stats[i],value=stats[i].value+v)
                    final = replace(candidate,level=20,stats=tuple(stats))
                    after = CappedInventory(pool+[final],p).baseline.lo
                    scores.append(after-prepared.baseline.lo)
                self.assertGreater(max(scores),0)
                self.assertIn(0,scores)
                avg = float(sum(scores)/len(scores))
                self.assertEqual(expected_gain(candidate,p,prepared), [avg,avg])
                self.assertEqual(evaluate_capped(candidate,pool,p,prepared)['probability_lower'],
                                 sum(v>0 for v in scores)/len(scores))


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.b=Backend(self.root)
        self.scan=self.b.runtime/'goodscanner/scans/scan-test'
        self.scan.mkdir(parents=True)
        self.cfg=config()
        p=Profile.load(ROOT/'profiles/木偶.json').data
        p.update(artifact_crit_rate_cap=60,artifact_energy_recharge_min=0,artifact_crit_rate_min=0)
        self.cfg['demands']=[{'id':'first','profile':p}]
        pool=[piece(s,s,hits=1) for s in SLOTS]+[piece('new',level=16,hits=2)]
        self.rows=[dict(index=i+1,name=a.id,setKey=a.set_key,slotKey=a.slot,mainStatKey=a.main,
                        level=a.level,rarity=5,lock=True,special=False,enhancement_kind='ordinary',equip_raw='',
                        substats=[s.observed_fields() for s in a.stats]) for i,a in enumerate(pool)]
        self.inventory()
        self.snap=self.b.catalog()['snapshots'][0]['id']
        self.configure()

    def configure(self):
        self.cid=self.b.save_config({'config':self.cfg})['id']
        self.context=dict(snapshot_id=self.snap,config_id=self.cid)

    def inventory(self):
        save(self.scan/'enhancer-artifacts.json',self.rows)
        save(self.scan/'scan-count.json',{'requested':len(self.rows)})

    def submit(self, **payload):
        with patch('enhancer.ui_server.subprocess.Popen',return_value=Mock(pid=11)),patch('enhancer.ui_server.threading.Thread'):
            self.b.submit(payload)
        self.b.process=None
        return self.b.job['request']

    def compute(self, **changes):
        job = dict(kind=review.KIND,mode='start',**self.context)
        job.update(changes)
        request=self.submit(**job)
        with patch.object(ui_worker,'ROOT',self.root),patch('enhancer.game_lease.GameLease',side_effect=AssertionError('game')):
            with patch.object(ui_worker.sys,'argv',['worker',str(Path(request['output']).parent/'request.json')]):
                ui_worker.main()
        result=review.load(request['output'])
        self.b.job.update(status='completed',finished=time.time(),review_hash=review.digest(result),
                          wear_hash=result.get('wear',{}).get('signature'))
        return result

    def authorize(self, **kwargs):
        payload=dict(kind='start',preview_id=self.b.job['id'],confirm_enhancement='start',fresh=False,**self.context)
        payload.update(kwargs)
        return self.submit(**payload)

    def test_full_roundtrip_and_one_use(self):
        with self.assertRaisesRegex(ValueError,'预览'):
            self.submit(kind='start',fresh=False,**self.context)
        p=self.compute()
        item=p['groups'][0]['items'][0]
        self.assertEqual((item['index'],item['checkpoint']),(6,20))
        self.assertGreater(item['gain'][0],0)
        with self.assertRaises(ValueError):self.authorize(fresh=True)
        with self.assertRaises(ValueError):self.authorize(confirm_enhancement='resume')
        old=self.b.job['id']
        request=self.authorize()
        review.check_worker(self.b.runtime,request)
        self.assertTrue(review.approved(request,'single',{'id':'renamed:6'}))
        self.assertFalse(review.approved(request,'single',{'id':'renamed:5'}))
        self.assertFalse(review.approved(request,'single',{'id':'renamed:6','bootstrap':True}))
        self.b.job['status']='failed'
        with self.assertRaises(ValueError):self.authorize(preview_id=old)
        self.rows[-1]['level']=12
        self.inventory()
        with self.assertRaises(ValueError):review.check_worker(self.b.runtime,request)

    def test_exclusion_is_global_and_reversible(self):
        self.cfg['mode']='multi'
        self.cfg['demands'].append(dict(id='second',profile=deepcopy(self.cfg['demands'][0]['profile'])))
        self.configure()
        initial=self.compute()
        self.assertEqual([g['items'][0]['index'] for g in initial['groups']],[6,6])
        old=self.b.job['id']
        with self.assertRaises(ValueError):self.compute(removed=[3],previous=old)
        result=self.compute(removed=[6],previous=old)
        self.assertFalse(any(g['items'] for g in result['groups']))
        with self.assertRaisesRegex(ValueError,'没有可执行'):self.authorize()
        restored=self.compute(removed=[],previous=self.b.job['id'])
        self.assertEqual(restored['groups'],initial['groups'])
        self.assertEqual(len(load_scan(self.scan)[0]),6)

    def test_unknown_and_bootstrap_never_promise_ordinary_gain(self):
        self.rows[-1]['enhancement_kind']='unknown'
        self.inventory()
        item=self.compute()['groups'][0]['items'][0]
        self.assertTrue(item['inspect'])
        self.assertIsNone(item['gain'])
        self.assertIsNone(item['probability'])
        self.rows[0]['level']=12
        self.inventory()
        group=self.compute()['groups'][0]
        self.assertIsNotNone(group['feasibility'])
        self.assertTrue(group['items'][0]['bootstrap'])
        self.assertIsNone(group['items'][0]['gain'])

    def test_expiry_config_and_receipt_checks(self):
        self.compute()
        self.b.job['finished']-=1900
        with self.assertRaises(ValueError):self.authorize()
        self.compute()
        self.cfg['demands'][0]['profile']['threshold']=.3
        self.b.save_config(dict(id=self.cid,config=self.cfg))
        with self.assertRaises(ValueError):self.authorize()
        self.compute()
        pending=self.b.runtime/'run-pending/pending.json'
        pending.parent.mkdir()
        save(pending,{'open':True})
        with self.assertRaisesRegex(ValueError,'核对'):self.authorize()
        with self.assertRaisesRegex(ValueError,'核对'):self.compute()
        self.assertTrue(pending.exists())

    def test_recovery_recomputes_observed_level_and_does_not_replay(self):
        directory=self.b.runtime/'campaign-test'
        run=directory/'step-0001'
        run.mkdir(parents=True)
        save(run/'target-state.json',self.rows[-1] | {'level':20})
        save(directory/'inventory-updates.json',{})
        cfg=self.b.config_path(self.cid)/'campaign.json'
        state=dict(status='needs-attention',kind='campaign',scan_directory=str(self.scan),directory=str(directory),
                   config=str(cfg),runs=[str(run)],jobs=[dict(status='running',target_id='scan-test:6')])
        manifest=self.b.runtime/'active-batch.json'
        save(manifest,state)
        result=self.compute(mode='resume')
        self.assertFalse(result['groups'][0]['items'])
        self.assertEqual(review.load(manifest),state)
        save(run/'target-state.json',self.rows[-1])
        self.compute(mode='resume')
        request=self.submit(kind='resume',confirm_enhancement='resume',preview_id=self.b.job['id'])
        old=review.check_worker(self.b.runtime,request)
        review.resume(self.b.runtime,old,request['review'])
        self.assertEqual(review.load(manifest)['jobs'][-1]['status'],'replanned')
        self.assertTrue((run/'target-state.json').exists())

    def _simulate_round(self, multi):
        from contextlib import ExitStack
        self.cfg['mode']='multi' if multi else 'single'
        self.configure()
        self.rows.append(dict(self.rows[5],index=7,slotKey='plume',mainStatKey='atk',name='reserve'))
        self.inventory()
        proposal=self.compute()
        self.assertEqual(len(proposal['groups'][0]['items']),2)
        with self.assertRaises(ValueError):self.authorize(omit=[6,7])
        with self.assertRaises(ValueError):self.authorize(omit=[1])
        req=self.authorize(omit=[7])
        visited=[]
        def worker(*args,**kwargs):
            current=review.load(self.b.runtime/'active-run.json')
            index=review.position(current['target_id'])
            visited.append(index)
            self.assertEqual(index,6)
            self.assertEqual(len(visited),1)
            run=Path(current['run_directory'])
            save(run/'target-state.json',dict(self.rows[5],level=20))
            save(run/'decision-final.json',dict(action='complete'))
            return Mock(returncode=0)
        with ExitStack() as stack:
            for mod in ('ui_worker','workflow','batch','campaign_runtime','good_backend'):
                stack.enter_context(patch('enhancer.'+mod+'.ROOT',self.root))
            stack.enter_context(patch('enhancer.good_backend.prepare_game_job'))
            stack.enter_context(patch('enhancer.game_lease.GameLease'))
            stack.enter_context(patch('enhancer.batch.subprocess.run',side_effect=worker))
            stack.enter_context(patch.object(ui_worker.sys,'argv',['worker',str(Path(req['output']).parent/'request.json')]))
            ui_worker.main()
        self.assertEqual(visited,[6])
        result=review.load(req['output'])
        self.assertEqual(result['status'],'finished')
        self.assertTrue(result['wear']['rows'])
        self.assertEqual(review.load(self.b.runtime/'active-batch.json')['review']['removed'],[7])
        self.assertEqual(load_scan(self.scan)[0][-2].level,16)
        self.b.job.update(status='completed',wear_hash=result['wear']['signature'])
        ids=result['wear']['scenes'][0]['ids']
        self.assertIn('result_signature',self.submit(kind='equip',ids=ids,result_job=self.b.job['id'],scene=0))

    def test_single_approved_round_reuses_exact_scope(self):
        self._simulate_round(False)

    def test_campaign_approved_round_reuses_exact_scope(self):
        self._simulate_round(True)

    def test_pending_or_unapproved_target_stops_before_game_input(self):
        from enhancer import batch
        directory=self.b.runtime/'batch-demo'
        directory.mkdir()
        save(directory/'inventory-updates.json',{})
        profile=self.b.config_path(self.cid)/'first.json'
        state=dict(status='prepared',directory=str(directory),profile=str(profile),
                   scan_directory=str(self.scan),ownership='borrow',runs=[],
                   review=dict(allowed=[['single',9,False]],removed=[]))
        save(self.b.runtime/'active-batch.json',state)
        with patch.object(batch,'ROOT',self.root),patch('enhancer.batch.subprocess.run') as call:
            batch.main()
            call.assert_not_called()
        paused=review.load(self.b.runtime/'active-batch.json')
        self.assertTrue(paused['review_needed'])
        self.assertEqual(paused['status'],'stopped')
        proposal=self.compute(mode='resume')
        self.assertEqual(proposal['groups'][0]['items'][0]['index'],6)
        req=self.submit(kind='resume',preview_id=self.b.job['id'],confirm_enhancement='resume')
        pending=self.b.runtime/'run-late/pending.json'
        pending.parent.mkdir()
        save(pending,{'open':True})
        with self.assertRaisesRegex(ValueError,'核对'):
            review.check_worker(self.b.runtime,req)

    def test_previous_omissions_survive_resume_without_affecting_new_round(self):
        directory=self.b.runtime/'batch-resume'
        directory.mkdir()
        save(directory/'inventory-updates.json',{})
        state=dict(status='stopped',directory=str(directory),profile=str(self.b.config_path(self.cid)/'first.json'),
                   scan_directory=str(self.scan),ownership='borrow',runs=[],
                   review=dict(allowed=[['single',9,False]],removed=[6]))
        save(self.b.runtime/'active-batch.json',state)
        proposal=self.compute(mode='resume')
        self.assertEqual(proposal['prior_count'],1)
        self.assertFalse(proposal['groups'][0]['items'])
        save(self.b.runtime/'active-batch.json',dict(state,status='cancelled'))
        self.assertEqual(self.compute()['groups'][0]['items'][0]['index'],6)

    def test_preview_can_dress_without_starting_enhancement(self):
        result=self.compute(kind='preview')
        self.assertEqual(result['wear']['scenes'][0]['ids'],['first'])
        payload=dict(kind='equip',result_job=self.b.job['id'],ids=['first'])
        with self.assertRaises(ValueError):self.submit(**payload,scene=1)
        request=self.submit(**payload,single='first')
        with patch.object(ui_worker,'ROOT',self.root),patch('enhancer.equip.apply',return_value={'status':'verified'}) as wear, \
                patch('enhancer.workflow.start',side_effect=AssertionError('no enhancement')), \
                patch('enhancer.batch.main',side_effect=AssertionError('no resume')):
            ui_worker._main(request)
            self.assertEqual(wear.call_args.args[0].name,'result-library.json')
            self.assertFalse((self.b.runtime/'loadouts/library.json').exists())
        with patch.dict(os.environ,WORKBENCH_JOB_KIND='equip'),patch.object(ui_worker.sys,'argv',['worker',str(Path(request['output']).parent/'request.json')]):
            save(Path(request['output']).parent/'request.json',dict(request,kind='start'))
            with self.assertRaisesRegex(ValueError,'任务类型'):ui_worker.main()

    def test_duplicate_equipment_is_never_substituted(self):
        self.rows.append(dict(self.rows[0],index=7))
        self.inventory()
        self.compute(kind='preview')
        with self.assertRaisesRegex(ValueError,'重复'):
            self.submit(kind='equip',result_job=self.b.job['id'],ids=['first'],scene=0)

    def test_scene_selection_and_stale_results(self):
        self.cfg['mode']='multi'
        self.cfg['demands'].append(dict(id='second',profile=deepcopy(self.cfg['demands'][0]['profile'])))
        self.cfg['scenarios']=[{'name':'一队','demands':['first']},{'name':'二队','demands':['second']}]
        self.configure()
        data=self.compute(kind='preview')
        self.assertEqual([x['ids'] for x in data['wear']['scenes']],[['first'],['second']])
        payload=dict(kind='equip',result_job=self.b.job['id'],ids=['second'])
        with self.assertRaises(ValueError):self.submit(**payload,scene=0)
        self.rows[0]['level']=4
        self.inventory()
        with self.assertRaisesRegex(ValueError,'变化|改变'):self.submit(**payload,scene=1)
