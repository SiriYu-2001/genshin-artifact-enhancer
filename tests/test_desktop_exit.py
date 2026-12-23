"""Exit preserves journals. Only processes assigned by this owner may be reaped."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock,patch

from enhancer.batch import save
from enhancer.ui_server import Backend


class ExitTests(unittest.TestCase):
    def test_exit_while_running_stops_once_and_rejects_new_jobs(self):
        with TemporaryDirectory() as tmp:
            b=Backend(Path(tmp))
            b.job=dict(id='c'*32,kind='start',status='running')
            jobdir=b.directory/'jobs'/b.job['id']
            jobdir.mkdir(parents=True)
            journal=b.runtime/'run-test/pending.json'
            journal.parent.mkdir()
            save(journal,{'id':'not-verified'})
            before=journal.read_bytes()
            event=threading.Event()
            b.shutdown_callback=Mock(side_effect=event.set)
            b.request_exit()
            b.request_exit()
            self.assertTrue(event.wait(1))
            b.shutdown_callback.assert_called_once()
            self.assertTrue(b.job['stop_requested'])
            self.assertTrue((jobdir/'stop.signal').is_file())
            self.assertTrue((b.runtime/'stop.signal').is_file())
            with self.assertRaisesRegex(ValueError,'退出'):
                b.submit({'kind':'scan'})
            b.drain()
            self.assertEqual(journal.read_bytes(),before)

    def test_idle_shutdown_does_not_discard_pending_equip(self):
        with TemporaryDirectory() as tmp:
            b=Backend(Path(tmp))
            equip=b.runtime/'equip-good-test'
            equip.mkdir()
            save(equip/'equip-pending.json',{'id':'unverified'})
            save(b.runtime/'active-equip.json',{'status':'needs-attention','directory':str(equip)})
            b.request_exit()
            b.drain()
            self.assertTrue((equip/'equip-pending.json').is_file())
            self.assertFalse((b.runtime/'stop.signal').exists())

    def test_owner_mismatch_and_shutdown_failure_do_not_leak_job(self):
        for owner in ('this','unrelated'):
            with self.subTest(owner=owner),TemporaryDirectory() as tmp:
                b=Backend(Path(tmp))
                b.workers=Mock(identity='this')
                (b.runtime/'goodscanner').mkdir()
                state=dict(state='running',owner=owner)
                save(b.runtime/'goodscanner/server.json',state)
                with patch('enhancer.good_backend.stop_owned_backend',side_effect=RuntimeError('timeout')) as close,\
                     patch('enhancer.ui_server.traceback.print_exc'):
                    b.request_exit()
                    b.drain()
                if owner=='this':close.assert_called_once_with(b.root,expected_state=state)
                else:close.assert_not_called()
                b.workers.close.assert_called_once()

    def test_active_offline_task_stops_without_game_stop_signal(self):
        with TemporaryDirectory() as tmp:
            b=Backend(Path(tmp))
            b.job=dict(id='a'*32,kind='preview',status='running')
            (b.directory/'jobs'/b.job['id']).mkdir(parents=True)
            b.request_exit()
            self.assertTrue(b.job['stop_requested'])
            self.assertFalse((b.runtime/'stop.signal').exists())


@unittest.skipUnless(os.name=='nt','Windows process group')
class WorkerTests(unittest.TestCase):
    def test_capture_stderr_and_wait(self):
        from enhancer.worker_group import WorkerGroup
        group=WorkerGroup()
        self.addCleanup(group.close)
        with TemporaryDirectory() as tmp:
            child=group.spawn([sys.executable,'-c',
                'import sys,os;print(os.environ["WORKBENCH_OWNER"]);print("退出",file=sys.stderr)'],
                cwd=tmp,env=dict(os.environ,PYTHONIOENCODING='utf8'))
            self.assertEqual(child.wait(10),0)
            self.assertEqual(child.poll(),0)
            with child.stdout:self.assertEqual(set(child.stdout.read().splitlines()),{group.identity,'退出'})

    def test_close_reaps_only_this_group(self):
        from enhancer.worker_group import WorkerGroup
        a,b=WorkerGroup(),WorkerGroup()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        cmd=[sys.executable,'-c','import time;time.sleep(30)']
        with TemporaryDirectory() as tmp:
            one=a.spawn(cmd,cwd=tmp,env=os.environ)
            two=b.spawn(cmd,cwd=tmp,env=os.environ)
            with one.stdout,two.stdout:
                with self.assertRaises(subprocess.TimeoutExpired):one.wait(.01)
                a.close()
                self.assertIsNotNone(one.wait(3))
                self.assertIsNone(two.poll())
                two.terminate()
                self.assertIsNotNone(two.wait(3))
                b.close()
                with self.assertRaisesRegex(RuntimeError,'退出'):b.spawn(cmd,cwd=tmp,env=os.environ)

    def test_nested_cancellation_does_not_kill_another_task_in_same_ui(self):
        import win32job
        from enhancer.worker_group import WorkerGroup
        from enhancer.job_control import terminate_job
        g=WorkerGroup();self.addCleanup(g.close)
        from contextlib import ExitStack
        with TemporaryDirectory() as tmp,ExitStack() as handles:
            handles.callback(g.close)
            def sleeper():
                return g.spawn([sys._base_executable,'-u','-c',
                    'import subprocess,sys,time; child=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"]);print(child.pid);time.sleep(30)'],
                    cwd=tmp,env=os.environ)
            one,two=sleeper(),sleeper()
            with one.stdout,two.stdout:
                self.assertTrue(int(one.stdout.readline())>0)
                self.assertTrue(int(two.stdout.readline())>0)
                def active(worker):
                    return win32job.QueryInformationJobObject(worker.task,win32job.JobObjectBasicAccountingInformation)['ActiveProcesses']
                before=active(two)
                self.assertGreaterEqual(before,2)  # a venv may add a launcher
                terminate_job(one,tmp,grace=0)
                self.assertIsNotNone(one.poll())
                self.assertEqual(one.stdout.read(),'')
                self.assertIsNone(two.poll())
                self.assertEqual(active(two),before)
                terminate_job(two,tmp,grace=0)

    def test_failed_assignment_never_falls_back_to_unprotected_worker(self):
        from enhancer.worker_group import WorkerGroup
        group=WorkerGroup()
        self.addCleanup(group.close)
        with TemporaryDirectory() as tmp,patch('enhancer.worker_group._spawn',side_effect=OSError('denied')), \
             patch('enhancer.ui_server.subprocess.Popen') as fallback:
            b=Backend(Path(tmp))
            b.workers=group
            with self.assertRaises(OSError):b.submit(dict(kind='backend-check'))
            fallback.assert_not_called()
            self.assertEqual(group.active(),0)
