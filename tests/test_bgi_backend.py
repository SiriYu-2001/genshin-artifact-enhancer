from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

from enhancer.execution_backend import selected,require_supported
from enhancer.bgi_backend import BgiClient,write


class BgiBackendTests(unittest.TestCase):
    def test_bgi_cannot_silently_fall_back_to_consuming_executor(self):
        with TemporaryDirectory() as directory:
            root=Path(directory);write(root/'runtime/execution-backend.json',{'backend':'bgi'})
            self.assertEqual(selected(root),'bgi')
            for operation in ('start','resume','enhance','reconcile'):
                with self.subTest(operation=operation),self.assertRaisesRegex(RuntimeError,'未调用旧执行器'):
                    require_supported(root,operation)
            require_supported(root,'scan');require_supported(root,'equip')

    def test_unknown_executor_is_an_error_not_a_default(self):
        with TemporaryDirectory() as directory:
            write(Path(directory)/'runtime/execution-backend.json',{'backend':'unknown'})
            with self.assertRaises(ValueError):selected(directory)

    def test_connection_truncated_write_does_not_mean_connected(self):
        with TemporaryDirectory() as directory:
            client=BgiClient(Path(directory)/'BGI',directory);client.runtime.mkdir(parents=True)
            (client.runtime/'connection.json').write_text('{',encoding='utf-8')
            self.assertEqual(client.connection()['state'],'disconnected')
            write(client.runtime/'connection.json',{'state':'ready','at':1})
            self.assertEqual(client.connection()['state'],'disconnected')

    def test_stop_is_scoped_to_the_original_job(self):
        with TemporaryDirectory() as directory:
            client=BgiClient(Path(directory)/'BGI',directory);identifier='a'*32
            write(client.evidence/'active.json',{'id':identifier,'status':'running'})
            result=client.stop();self.assertTrue(result['requested'])
            self.assertTrue((client.runtime/'leases'/identifier/'stop.json').exists())
            self.assertFalse((client.runtime/'leases'/('b'*32)/'stop.json').exists())

    def test_stop_rejects_invalid_job_paths(self):
        with TemporaryDirectory() as directory:
            client=BgiClient(Path(directory)/'BGI',directory)
            write(client.evidence/'active.json',{'id':'../outside','status':'running'})
            with self.assertRaises(ValueError):client.stop()

    def test_replay_paths_require_original_png(self):
        with TemporaryDirectory() as directory:
            client=BgiClient(Path(directory)/'BGI',directory)
            with self.assertRaisesRegex(ValueError,'original PNG'):
                client.replay([{'image':'synthetic.jpg'}],{})

    def test_enhancement_request_is_rejected_before_bgi_start(self):
        with TemporaryDirectory() as directory:
            client=BgiClient(Path(directory)/'BGI',directory)
            with patch.object(client,'start_group') as start:
                with self.assertRaisesRegex(ValueError,'禁止'):
                    client._run('enhance',{},timeout=1)
                start.assert_not_called()


if __name__=='__main__':unittest.main()
