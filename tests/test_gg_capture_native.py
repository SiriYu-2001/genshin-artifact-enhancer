"""Exercise the native Windows job lifetime with a local read-only GOOD publisher."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import os
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from enhancer import gg_capture as gg
from enhancer.ui_server import Backend
from enhancer.import_inventory import imported_metadata
from test_gg_capture import received


@unittest.skipUnless(os.name=="nt","Windows job object")
class NativeGGImportTests(unittest.TestCase):
    def test_owned_listener_roundtrip(self):
        import psutil
        import win32process
        raw=Path(os.environ["GG_TEST_GOOD"]).read_bytes() if os.environ.get("GG_TEST_GOOD") else received().strip().encode()
        with TemporaryDirectory() as tmp:
            root=Path(tmp);backend=Backend(root);directory=root/"scanner";(directory/"data").mkdir(parents=True)
            source=root/"source.json";source.write_bytes(raw)
            fixture=root/"publisher.py"
            fixture.write_text("""
from http.server import HTTPServer,BaseHTTPRequestHandler
from pathlib import Path
import json,sys,time,uuid
config=json.loads(Path('data/good_config.json').read_text(encoding='utf-8'))
data=Path(sys.argv[1]).read_bytes()
prefix=json.dumps({'sessionId':str(uuid.uuid4()),'revision':1,'updatedAt':int(time.time()*1000)})[:-1].encode()
class H(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        if self.path!='/continuous':self.send_error(404);return
        b=prefix+b', "data":'+data+b'}'
        self.send_response(200);self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
HTTPServer(('127.0.0.1',config['server_port']),H).serve_forever()
""",encoding="utf-8")
            real=win32process.CreateProcess;owners=[]
            def create(exe,command,*rest):
                python=sys._base_executable
                result=real(python,subprocess.list2cmdline([python,str(fixture),str(source)]),*rest)
                owners.append(result[2]);return result
            started=int(time.time()*1000)
            with patch.object(win32process,"CreateProcess",create):
                with gg.owned_scanner(directory) as (port,owns):
                    text=gg.wait_good(directory,port,owns,lambda e:None,lambda:False,started_ms=started)
            self.assertFalse(any(psutil.pid_exists(pid) for pid in owners))
            self.assertEqual(text.encode(),raw)
            (directory/gg.STAGED).write_bytes(raw)
            result=gg.publish(backend.runtime,gg.prepare_import(directory),time.time())
            snap=backend.snapshot(result["snapshot_id"])
            self.assertEqual(snap["engine"],"GGScanner")
            self.assertEqual((Path(snap["path"])/"good.json").read_bytes(),raw)
            self.assertEqual(len(imported_metadata(snap["path"])),result["full_roll_history"])
            self.assertEqual(snap["original_good_sha256"],hashlib.sha256(raw).hexdigest())
