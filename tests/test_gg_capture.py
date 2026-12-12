import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from enhancer import gg_capture as gg
from enhancer.ui_server import Backend
from test_import_inventory import document,good_artifact

SESSION='00000000-0000-4000-8000-000000000001'


def received():
    a=good_artifact()
    for stat,rolls in zip(a['substats'],[[3.5,3.11,3.11,3.11,3.11,2.72],[5.18],[18.65],[18.52]]):
        stat['rolls']=rolls
    return document([a,{'rarity':4}])+'\n'


def envelope(raw, **changes):
    wrapper={'sessionId':SESSION,'revision':1,'updatedAt':2000}
    wrapper.update(changes)
    return (json.dumps(wrapper)[:-1]+',"data":'+raw+'}').encode()


class GGImportTests(TestCase):
    def test_response_identity_freshness_and_original(self):
        raw=received().strip()
        self.assertEqual(gg.read_good(envelope(raw),2000),raw)
        for change in ({'revision':0},{'revision':True},{'updatedAt':500},{'sessionId':'invalid'}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                gg.read_good(envelope(raw,**change),2000)
        with self.assertRaises(ValueError):gg.read_good(envelope(document([])),2000)

    def test_ready_then_receipt_or_cancel(self):
        raw=received().strip();events=[]
        with patch.object(gg,'request_inventory',side_effect=[None,envelope(raw)]) as read,patch.object(gg,'diagnostics',return_value=(True,False,0,0)):
            result=gg.wait_good(None,1234,lambda:True,events.append,lambda:False,
                                started_ms=2000,sleep=lambda _:None)
            self.assertEqual(result,raw);self.assertEqual(read.call_count,2)
            self.assertEqual([e['phase'] for e in events],['gg_listening','gg_validate'])
        with patch.object(gg,'request_inventory') as read,self.assertRaises(InterruptedError):
            gg.wait_good(None,1234,lambda:True,events.append,lambda:True,started_ms=2000)
        read.assert_not_called()

    def test_verified_login_with_repeated_decode_failure_exits_early(self):
        times=iter([0,0,20,40])
        with patch.object(gg,'request_inventory',return_value=None),patch.object(gg,'diagnostics',
                side_effect=[(True,True,0,2),(True,True,0,5),(True,True,0,11)]),self.assertRaisesRegex(ValueError,'持续无法解析'):
            gg.wait_good(None,1,lambda:True,lambda _:None,lambda:False,started_ms=2000,
                         clock=lambda:next(times),sleep=lambda _:None)
        with self.assertRaisesRegex(ValueError,'监听未能就绪'):
            gg.wait_good(None,1,lambda:False,lambda _:None,lambda:False,started_ms=2000,
                         clock=iter([0,61]).__next__,sleep=lambda _:None)

    def test_publish_from_worker_only_on_uncancelled_valid_result(self):
        for state in ('success','cancel','invalid','no_rolls'):
            with self.subTest(state=state),TemporaryDirectory() as tmp:
                root=Path(tmp);backend=Backend(root);directory=backend.directory/'jobs'/('a'*32)
                directory.mkdir(parents=True)
                old=backend.import_inventory({'action':'preview','content':document()})
                old_id=backend.import_inventory({'action':'commit','preview':old['preview']})['snapshot_id']
                raw=received() if state in ('success','cancel') else document() if state=='no_rolls' else '{'
                (directory/gg.STAGED).write_bytes(raw.encode())
                (directory/'result.json').write_text('{"kind":"gg-import","status":"received","observed_at":12345}')
                job={'kind':'gg-import','id':directory.name,'status':'running','started':0,'logs':[],
                     'output':str(directory/'result.json'),'stop_requested':state=='cancel'}
                backend.job=job;backend.process=Mock(stdout=[]);backend.process.wait.return_value=0
                backend.monitor(backend.process,job,directory)
                r=json.loads((directory/'result.json').read_text(encoding='utf8'))
                self.assertFalse((directory/gg.STAGED).exists())
                self.assertIsNotNone(backend.snapshot(old_id))
                if state=='success':
                    self.assertEqual(r['full_roll_history'],1);self.assertEqual(r['skipped_lower_rarity'],1)
                    self.assertEqual((Path(backend.snapshot(r['snapshot_id'])['path'])/'good.json').read_bytes(),raw.encode())
                    self.assertEqual(backend.state()['job']['result']['five_star'],1)
                else:
                    self.assertEqual(job['status'],'stopped' if state=='cancel' else 'failed')
                    self.assertNotIn('snapshot_id',r)
                    self.assertEqual(len(backend.catalog()['snapshots']),1)
