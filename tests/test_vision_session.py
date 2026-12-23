"""UAC boundaries and fixed operations. No game input."""
from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from enhancer import vision_session as vision
from enhancer.ui_server import Backend
from enhancer.batch import save


class VisionBoundaries(unittest.TestCase):
    def test_allowlist_rejects_paths_arbitrary_clicks_and_expired_messages(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            template=dict(version=vision.PROTOCOL,op='engine',row=None,size=None,deadline=time.monotonic()+3)
            with patch('enhancer.good_backend.ensure_backend') as engine,patch('enhancer.reshape_guide.click_row') as click:
                for extra in [dict(op='run'),dict(exe='other'),dict(row=1),dict(deadline=0),dict(op='select-row',row=4,size=[1920,1080]),
                              dict(op='select-row',row=True,size=[1920,1080]),dict(op='select-row',row=1,size=[0,0])]:
                    with self.assertRaises(ValueError):vision.dispatch(root,template|extra)
                engine.assert_not_called()
                click.assert_not_called()
                vision.dispatch(root,template)
                engine.assert_called_once_with(root)
                vision.dispatch(root,template|dict(op='select-row',row=1,size=[1920,1080]))
                click.assert_called_once_with(1,(1920,1080))
                (root/'runtime').mkdir()
                (root/'runtime/stop.signal').touch()
                with self.assertRaises(ValueError):vision.dispatch(root,template)
                engine.assert_called_once()

    def test_restore_before_submit_once_only_at_zero_geometry(self):
        from enhancer.good_backend import GoodClient
        hidden={'window':{'found':True,'width':0,'height':0}}
        shown={'window':{'found':True,'width':3840,'height':2160,'supported':True}}
        with TemporaryDirectory() as tmp,patch.object(vision,'restore_game') as restore,patch('time.sleep'):
            root=Path(tmp)
            c=GoodClient({'endpoint':'http://127.0.0.1:1','token':'fixture'},root)
            with patch.object(c,'request',side_effect=[hidden,hidden,shown]) as get,patch.object(c,'run_submitted') as submit:
                c.run('/scan',{},root/'check','scan')
                restore.assert_called_once_with(root)
                submit.assert_called_once()
                self.assertEqual(get.call_count,3)
                self.assertTrue(all(call.args==('GET','/workbench') for call in get.call_args_list))
            with patch.object(c,'request',return_value={'window':dict(shown['window'],width=1200)}),patch.object(c,'run_submitted') as submit:
                with self.assertRaisesRegex(RuntimeError,'16:9'):c.run('/scan',{},root,'scan')
                submit.assert_not_called()
                restore.assert_called_once()

    def test_restore_timeout_or_stop_never_causes_post(self):
        from enhancer.good_backend import GoodClient,InputNotSent
        with TemporaryDirectory() as tmp,patch.object(vision,'restore_game'),patch('time.sleep'):
            root=Path(tmp)
            c=GoodClient({'endpoint':'http://127.0.0.1:1','token':'fixture'},root)
            hidden={'window':{'found':True,'width':0,'height':0}}
            with patch.object(c,'request',return_value=hidden),patch.object(c,'run_submitted') as submit:
                with patch('time.monotonic',side_effect=[1,17]):
                    with self.assertRaisesRegex(InputNotSent,'最小化'):c.run('/equip',{},root,'equip')
                (root/'runtime').mkdir()
                (root/'runtime/stop.signal').touch()
                with self.assertRaisesRegex(InputNotSent,'已中断'):c.run('/enhance',{},root,'open')
                submit.assert_not_called()

    def test_backend_tuning_cannot_enable_exports_or_change_ports(self):
        from enhancer.good_backend import visual_settings
        good={'ocr_pool_v5_override':2,'inv_scroll_delay':120,'capture_method':'print_window','hdr_mode':True}
        untrusted=dict(port=10,server_port=8888,dump_images=True,output='elsewhere',save_on_cancel=True,
                       dump_job_data=True,ocr_pool_v4_override=-1,artifact_panel_timeout=100000,scan_achievements=True)
        self.assertEqual(visual_settings(good|untrusted),good)
        self.assertEqual(visual_settings(None),{})
        self.assertEqual(visual_settings({'capture_method':'unknown'}),{})

    def test_host_only_reaps_the_original_child_after_shutdown_grace(self):
        from unittest.mock import Mock
        from enhancer import good_backend as good
        child=Mock();child.poll.return_value=None
        with TemporaryDirectory() as tmp:
            marker=Path(tmp)/'shutdown.signal'
            with patch.object(good,'_native_child',(child,marker,None)),patch('time.monotonic',side_effect=[4,5,5.3]):
                good.service_native_stop()
                child.kill.assert_not_called()
                marker.touch()
                good.service_native_stop()
                good.service_native_stop()
                child.kill.assert_not_called()
                good.service_native_stop()
                child.kill.assert_called_once()
                self.assertIsNone(good._native_child)
                good.service_native_stop()
                child.kill.assert_called_once()

    def test_old_native_marker_cannot_stop_replacement(self):
        from unittest.mock import Mock
        from enhancer import good_backend as good
        child=Mock();child.poll.return_value=None
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            old=root/'runtime/goodscanner/instances/old'
            old.mkdir(parents=True)
            with patch.object(good,'_native_child',(child,old.parent/'new/shutdown.signal',None)):
                good.stop_owned_backend(root,expected_state={'directory':str(old)})
                self.assertTrue((old/'shutdown.signal').exists())
                good.service_native_stop()
                child.kill.assert_not_called()

    def test_local_native_client_does_not_follow_redirects(self):
        from unittest.mock import Mock
        from enhancer.good_backend import GoodClient
        c=GoodClient(dict(endpoint='http://127.0.0.1:19090',token='fixture'))
        self.addCleanup(c.http.close)
        c.http.request=Mock(return_value=Mock(is_redirect=True))
        with self.assertRaisesRegex(RuntimeError,'重定向'):
            c.request('GET','/workbench')
        self.assertFalse(c.http.request.call_args.kwargs['allow_redirects'])
        self.assertEqual(c.http.request.call_count,1)

    def test_retired_jobs_do_not_start_any_process(self):
        with TemporaryDirectory() as tmp,patch('subprocess.Popen') as spawn:
            b=Backend(Path(tmp))
            for kind in ('gg'+'-import','continuous','capture','launch'):
                with self.assertRaisesRegex(ValueError,'未知操作'):
                    b.submit({'kind':kind})
            self.assertFalse(b.busy())
            spawn.assert_not_called()

    @unittest.skipUnless(os.name=='nt','Windows')
    def test_cancel_prompt_does_not_submit(self):
        import pywintypes
        from win32com.shell import shell
        with patch.object(sys,'frozen',True,create=True),patch.object(shell,'ShellExecuteEx',side_effect=pywintypes.error(1223,'ShellExecuteEx','cancelled')):
            with self.assertRaisesRegex(RuntimeError,'取消'):vision._authorize(1,'a'*32)

    @unittest.skipUnless(os.name=='nt','Windows')
    def test_worker_exchange_without_game_or_privilege(self):
        # Exercise the real IPC and job membership with a non-elevated fake engine.
        # Never request elevation, run an executable supplied in a message or send input.
        from enhancer.worker_group import WorkerGroup
        group=WorkerGroup()
        self.addCleanup(group.close)
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            ui=root/'runtime/ui'
            ui.mkdir(parents=True)
            env=dict(os.environ,WORKBENCH_UI_PID=str(os.getpid()),PYTHONIOENCODING='utf-8',
                     PYTHONPATH=str(Path(__file__).resolve().parents[1]))
            save(ui/'server.json',dict(worker_group=group.identity,pid=os.getpid()))
            script="""import os,sys
from pathlib import Path
from unittest.mock import patch
from enhancer import vision_session as v
import win32api,win32event
root=Path.cwd()
with patch.object(sys,'frozen',True,create=True),patch.object(v,'elevated',return_value=True),patch.object(v,'dispatch',side_effect=lambda root,op: print('accepted',op['op'],flush=True)):
    v.run_host(root,int(os.environ['WORKBENCH_UI_PID']),os.environ['WORKBENCH_OWNER'])
"""
            # In a venv the launcher forwards to the base Python. Use that same
            # actual executable on both ends of the test.
            host=subprocess.Popen([sys._base_executable,'-u','-c',script],cwd=tmp,env=dict(env,WORKBENCH_OWNER=group.identity),
                                  stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf8')
            try:
                deadline=time.monotonic()+10
                while not vision.active(group.identity) and host.poll() is None and time.monotonic()<deadline:time.sleep(.05)
                if host.poll() is not None:self.fail(host.stdout.read())
                self.assertTrue(vision.active(group.identity))
                for i in range(2):
                    child=group.spawn([sys._base_executable,'-u','-c',
                        'from enhancer.vision_session import request;from pathlib import Path;request(Path.cwd());print("ok")'],cwd=tmp,env=env)
                    with child.stdout:
                        self.assertEqual(child.wait(10),0,child.stdout.read())
                group.close()
                host.wait(5)
                self.assertEqual(host.stdout.read().count('accepted engine'),2)
                self.assertFalse(vision.active(group.identity))
            finally:
                if host.poll() is None: host.kill();host.wait(3)
                host.stdout.close()
