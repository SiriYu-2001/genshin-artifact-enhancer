from contextlib import nullcontext
from pathlib import Path
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from PIL import Image

from enhancer import reshape_guide as g
from enhancer.batch import save
from enhancer.reshape_observer import read_session
from enhancer.ui_server import Backend
from enhancer.dust_report import settings
from enhancer.loadouts import fingerprint
from enhancer.report import load_scan
from enhancer.ui_config import compile_config
from test_resource_planning import inputs


class GuidedHandTests(TestCase):
    def hand(self,root):
        config,snap,demand=inputs(root)
        cfg=json.loads((config/'config.json').read_text(encoding='utf8'))
        cfg['dust'].update(budget=2,points=5,phase=2,four_line_only=True)
        compile_config(cfg,config)
        pool,names,_=load_scan(snap['path'])
        a=next(a for a in pool if a.slot=='flower')
        stats={s.key:float(s.value) for s in a.stats}
        pair=['critRate_','enerRech_']
        ready=dict(stage='ready',name=names[a.id],slot='flower',main='hp',main_value=4780.,stats=stats,
                   pair=pair,marked=pair,defined=False,cost=1,balance=21,points=5,phase=2,guarantee=4,hits=None)
        req=dict(source_report='a'*32,choice=dict(id=a.id,selected=pair,cost=1,fingerprint=fingerprint(a)),
                 snapshot=dict(snap,id='example',ownership_stale=False),config=str(config),
                 demand_id=demand,output=str(root/'output.json'))
        return req,ready

    def test_four_line_filter_and_bound_rows(self):
        self.assertTrue(settings()['four_line_only'])
        self.assertFalse(settings({'four_line_only':False})['four_line_only'])
        frame=dict(stats={'atk_':8, 'critRate_':7, 'critDMG_':20, 'eleMas':22},defined=False)
        pair=['atk_', 'critDMG_']
        self.assertEqual(g.next_row(frame|{'marked':['critRate_']},pair),1)
        self.assertEqual(g.next_row(frame|{'marked':['atk_']},pair),2)
        self.assertIsNone(g.next_row(frame|{'marked':pair},pair))
        with self.assertRaises(ValueError):g.next_row(frame|{'marked':None},pair)
        with self.assertRaises(ValueError):g.next_row(frame|{'marked':[],'defined':True},pair)

    def test_one_click_observes_one_hand_and_refreshes_from_actual_choice(self):
        for keep in ('old','new'):
            with self.subTest(keep=keep),TemporaryDirectory() as tmp:
                root=Path(tmp)
                req,ready=self.hand(root)
                stats=ready['stats']
                new=dict(stats,critRate_=10.5,enerRech_=17.5,**{'def':35.})
                cmp=ready|dict(stage='compare',new_stats=new)
                end=ready|dict(stats=new if keep=='new' else stats,points=0,phase=0,balance=20,guarantee=2)
                events=[];image=Image.new('RGB',(1920,1080))
                with patch.object(g,'focus_for_preparation',return_value=None),patch.object(g,'open_piece') as locate,patch.object(g,'read_ready',return_value=ready),patch.object(g,'live_frames',return_value=nullcontext(iter([image,image]))),patch.object(g,'read_frame',side_effect=[cmp,end]),patch.object(g,'click_row') as click:
                    result=g.run(root,req,events.append)
                locate.assert_called_once();click.assert_not_called()
                self.assertEqual((result['guide']['kept'],result['guide']['remaining'],result['options']['points']),(keep,1,0))
                self.assertTrue(result['options']['four_line_only'])
                self.assertEqual([e['stage'] for e in events],['locating','ready','compare','settled','recalculating'])
                self.assertFalse((root/'runtime/dust-hand-pending.json').exists())
                self.assertFalse(Backend(root).snapshot(result['guide']['snapshot_id'])['ownership_stale'])

    def test_committed_adoption_survives_failure_before_report_without_reopening(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            req,ready=self.hand(root)
            new=dict(ready['stats'],critRate_=10.5,enerRech_=17.5,**{'def':35.})
            compare=ready|dict(stage='compare',new_stats=new)
            end=ready|dict(stats=new,points=0,phase=0,balance=20,guarantee=2)
            marker=root/'runtime/dust-hand-pending.json'
            with patch.object(g,'focus_for_preparation',return_value=None),patch.object(g,'open_piece'), \
                    patch.object(g,'read_ready',return_value=ready),patch.object(g,'live_frames',return_value=nullcontext(iter([1,2]))), \
                    patch.object(g,'read_frame',side_effect=[compare,end]),patch.object(g,'calculate',side_effect=OSError('interrupted')):
                with self.assertRaises(OSError):
                    g.run(root,req,lambda e:None)
            self.assertTrue(marker.exists())
            journal=root/'runtime/dust-hands'/req['source_report']/'hand.sqlite3'
            before=read_session(journal)
            self.assertEqual((len(before['history']),before['spent']),(1,1))
            with patch.object(g,'focus_for_preparation') as focus, patch.object(g,'live_frames') as frames:
                result=g.run(root,req,lambda e:None)
                focus.assert_not_called()
                frames.assert_not_called()
            self.assertEqual(result['guide']['kept'],'new')
            self.assertEqual(result['options']['budget'],1)
            self.assertEqual(read_session(journal),before)
            self.assertFalse(marker.exists())

    def test_stopped_before_spend_restores_cancel_only_after_fresh_verification(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            req,ready=self.hand(root)
            events=[]
            def pause(event):
                if event['stage']=='ready':raise InterruptedError
            with patch.object(g,'focus_for_preparation',return_value=None),patch.object(g,'open_piece'),patch.object(g,'read_ready',return_value=ready):
                with self.assertRaises(InterruptedError):g.run(root,req,pause)
            def observe(event):
                events.append(event['stage'])
                if event['stage']=='ready':(root/'cancel-unspent').touch()
            with patch.object(g,'focus_for_preparation') as focus,patch.object(g,'click_row') as click, \
                    patch.object(g,'live_frames',return_value=nullcontext(iter([1,2,3]))), \
                    patch.object(g,'read_frame',side_effect=[dict(ready,balance=20),ready,ready]):
                result=g.run(root,req,observe)
                focus.assert_not_called()
                click.assert_not_called()
            self.assertEqual(events,['needs_reconciliation','ready','cancelled'])
            self.assertEqual(result['spent'],0)
            self.assertFalse((root/'runtime/dust-hand-pending.json').exists())

    def test_choosing_below_floor_commits_receipt_even_without_next_legal_build(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            req,ready=self.hand(root)
            config=Path(req['config'])
            cfg=json.loads((config/'config.json').read_text(encoding='utf8'))
            profile=cfg['demands'][0]['profile']
            profile['artifact_crit_rate_min']=90
            compile_config(cfg,config)
            new=dict(ready['stats'],critRate_=10.5,enerRech_=17.5,**{'def':35.})
            compare=ready|dict(stage='compare',new_stats=new)
            end=ready|dict(stats=new,points=0,phase=0,balance=20,guarantee=2)
            with patch.object(g,'focus_for_preparation',return_value=None),patch.object(g,'open_piece'), \
                    patch.object(g,'read_ready',return_value=ready),patch.object(g,'live_frames',return_value=nullcontext(iter([1,2]))), \
                    patch.object(g,'read_frame',side_effect=[compare,end]):
                result=g.run(root,req,lambda e:None)
            self.assertEqual(result['guide']['kept'],'new')
            self.assertEqual(result['options']['budget'],1)
            self.assertIn('缺少',result['message'])
            self.assertFalse((root/'runtime/dust-hand-pending.json').exists())

    def test_pending_original_card_remains_available_after_another_calculation(self):
        with TemporaryDirectory() as tmp:
            b=Backend(Path(tmp))
            scope=('c'*32,'role','snapshot','测试角色','HeartOfTheFurnace')
            from enhancer.sets import SET_LABELS
            req=dict(config_id=scope[0],demand_id=scope[1],snapshot={'id':scope[2]})
            for name in ['a','b']:
                jobdir=b.directory/'jobs'/(name*32)
                jobdir.mkdir(parents=True)
                save(jobdir/'job.json',dict(id=name*32,kind='dust',status='completed',request=req))
                save(jobdir/'result.json',dict(kind='dust',character=scope[3],set_label=SET_LABELS[scope[4]]))
            guide=b.directory/'jobs'/('d'*32)
            guide.mkdir()
            save(guide/'request.json',dict(req,kind='reshape-guide',source_report='a'*32,objective='efficiency',
                                          choice={'id':'s:1','selected':['a','b']}))
            for extra in ({},{'job':guide.name}):
                save(b.runtime/'dust-hand-pending.json',dict(report='a'*32,id='s:1',pair=['a','b'],**extra))
                self.assertEqual(b.state()['pending_reshape']['source_report'],'a'*32)
                self.assertEqual(b.latest_elixir('dust',scope=scope)['job_id'],'a'*32)
                self.assertIsNone(b.latest_elixir('dust',scope=('f'*32,*scope[1:])))
