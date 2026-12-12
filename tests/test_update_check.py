from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from enhancer.update_check import UpdateCheck, LATEST, LIMIT, fetch_release, compare_versions


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root/'runtime/ui').mkdir(parents=True)
        self.version('v1.0.0')
        self.service = UpdateCheck(self.root)

    def version(self, tag):
        (self.root/'build-manifest.json').write_text(json.dumps({'release':tag}),encoding='utf8')

    def test_numeric_and_prerelease_versions(self):
        for installed,latest,status in [
            ('v1.9.9','v1.10.0','available'),('v1.0.0','1.0.0','current'),
            ('v1.1.0-ui-preview.6','v1.0.0','ahead'),('v1.1.0-ui-preview.6','v1.1.0','available'),
            ('1.0.0+build.17','v1.0.0','current'),('开发版','v1.0.0','unknown')]:
            self.assertEqual(compare_versions(installed,latest),status)
        with self.assertRaises(ValueError):compare_versions('1.0.0','v2.0.0-rc.1')

    @patch('enhancer.update_check.build_opener')
    def test_only_fixed_public_endpoint_is_queried(self,opener):
        reply={'tag_name':'v1.4.0','draft':False,'prerelease':False,'name':'untrusted','html_url':'https://example.net'}
        opener.return_value.open.return_value=BytesIO(json.dumps(reply).encode())
        result=self.service.handle({'action':'check'})
        self.assertEqual((result['latest'],result['status']),('v1.4.0','available'))
        self.assertNotIn('html_url',result)
        request=opener.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url,LATEST)
        self.assertIsNone(request.data)
        self.assertIsNone(request.get_header('Authorization'))
        self.assertNotIn('1.0.0',str(request.headers))
        self.assertFalse(result['enabled'])

    @patch('enhancer.update_check.build_opener')
    def test_rejects_untrusted_metadata(self,opener):
        normal=dict(tag_name='v1.3.0',draft=False,prerelease=False)
        for data in (normal|{'draft':True},normal|{'prerelease':True},normal|{'tag_name':'v3.0.0-rc'},
                     normal|{'tag_name':'../../untrusted'},{},[]):
            opener.return_value.open.return_value=BytesIO(json.dumps(data).encode())
            with self.assertRaises(ValueError):fetch_release()
        opener.return_value.open.return_value=BytesIO(b'x'*(LIMIT+1))
        with self.assertRaises(ValueError):fetch_release()
        with self.assertRaises(ValueError):self.service.handle({'action':'check','url':'http://example.org'})
        with self.assertRaises(ValueError):self.service.handle({'action':'settings','enabled':'yes'})

    @patch('enhancer.update_check.fetch_release',return_value='v1.1.0')
    def test_opt_in_and_cooldown_survive_restart(self,fetch):
        self.service.state()
        self.service.handle({'action':'startup'})
        self.service.handle({'action':'settings','enabled':True})
        fetch.assert_not_called()
        self.service.handle({'action':'startup'})
        self.version('v1.1.0')
        second=UpdateCheck(self.root)
        state=second.handle({'action':'startup'})
        self.assertTrue(state['enabled'])
        self.assertEqual(state['status'],'current')
        self.assertEqual(fetch.call_count,1)
        with patch('enhancer.update_check.time.time',return_value=state['last_attempt']+86400):
            second.handle({'action':'startup'})
        self.assertEqual(fetch.call_count,2)
        second.handle({'action':'settings','enabled':False})
        UpdateCheck(self.root).handle({'action':'startup'})
        self.assertEqual(fetch.call_count,2)

    @patch('enhancer.update_check.fetch_release')
    def test_network_failure_and_manual_retry(self,fetch):
        self.service.handle({'action':'settings','enabled':True})
        fetch.side_effect=[TimeoutError(),HTTPError(LATEST,403,'blocked',{},BytesIO()),'v1.2.0']
        self.assertIn('error',self.service.handle({'action':'startup'}))
        self.service.handle({'action':'startup'})
        self.assertEqual(fetch.call_count,1)
        self.assertIn('限制',self.service.handle({'action':'check'})['error'])
        self.assertEqual(self.service.handle({'action':'check'})['status'],'available')

    def test_slow_check_does_not_block_status_or_duplicate_network_calls(self):
        entered=threading.Event()
        finish=threading.Event()
        def wait():
            entered.set()
            finish.wait(3)
            return 'v2.0.0'
        with patch('enhancer.update_check.fetch_release',side_effect=wait) as fetch:
            task=threading.Thread(target=self.service.handle,args=({'action':'check'},))
            task.start()
            try:
                self.assertTrue(entered.wait(2))
                self.assertTrue(self.service.state()['checking'])
                self.assertTrue(self.service.handle({'action':'check'})['checking'])
                fetch.assert_called_once()
            finally:
                finish.set()
                task.join(4)
            self.assertEqual(self.service.state()['latest'],'v2.0.0')
