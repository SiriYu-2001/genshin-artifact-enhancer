import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock,patch
import unittest
import uuid
import requests

from enhancer import good_backend as good
from test_import_inventory import good_artifact


WINDOW={'window':{'found':True,'width':1920,'height':1080}}

class GoodBackendTests(unittest.TestCase):
    def test_repeated_target_lookups_read_the_bundled_mapping_once_and_reject_ambiguity(self):
        with TemporaryDirectory() as tmp,patch.object(good,'ROOT',Path(tmp)):
            from enhancer.sets import SET_LABELS
            name=SET_LABELS['HeartOfTheFurnace']
            row={'id':'fixture','n':{'zh':name}}
            with patch.object(good,'read',return_value={'artifactSets':[row]}) as read:
                for _ in range(20):
                    self.assertEqual(good.set_key_to_good('HeartOfTheFurnace'),'fixture')
                read.assert_called_once()
            good._mapping_index.cache_clear()
            with patch.object(good,'read',return_value={'artifactSets':[row,row]}):
                with self.assertRaises(ValueError):good.set_key_to_good('HeartOfTheFurnace')

    def test_scoped_end_cannot_override_unconfirmed_positions(self):
        audit={'jobId':'synthetic','complete':True,'termination':'UnchangedPage','expected':12,'visited':12,
               'five_star':10,'accepted':10,'skipped_lower_rarity':2,'unknown_rarity':0,'missed':0,'skipped_positions':0,
               'scope':'observed_filter_results','account_complete':False,'inventory_header_count':2400}
        good.validate_scan_audit(audit,'synthetic',10,'current')
        with self.assertRaises(RuntimeError):
            good.validate_scan_audit(dict(audit,missed=1),'synthetic',10,'current')

    def test_off_piece_progress_explains_target_without_mutating_game_request(self):
        payload={'action':'open','artifact':{'setKey':'CelestialGift'}}
        notice=good.progress_notice('/enhance',payload,'open',0,0,{'target_name':'测试圣遗物','target_set':'天之美赐','off_piece':True,'phase':'override'})
        self.assertTrue(notice['off_piece']);self.assertEqual(notice['target_set'],'天之美赐')
        self.assertEqual(notice['phase'],'good_enhancement');self.assertNotIn('off_piece',payload)

    def test_scoped_progress_never_presents_header_as_filtered_total(self):
        current=good.progress_notice('/scan',{'preserveFilters':True},'scan',76,2143)
        self.assertEqual(current['completed'],76);self.assertIsNone(current['total'])
        self.assertEqual(current['scope'],'current');self.assertFalse(current['total_known'])
        full=good.progress_notice('/scan',{'preserveFilters':False},'scan',76,2143)
        self.assertEqual(full['total'],2143);self.assertEqual(full['scope'],'all')
        self.assertEqual(good.progress_notice('/enhance',{},'step',1,2)['total'],2)

    def test_stage_settings_failure_distinguishes_toggle_confirmation_and_unsafe_materials(self):
        self.assertIn('未重复切换开关',good.explain_failure('Stage setting enable unverified; toggle will not be repeated'))
        self.assertIn('已停止',good.explain_failure('Five-star setting switch unreadable'))
        self.assertIn('未继续操作',good.explain_failure('Stage setting switch unreadable'))
        self.assertIn('放入设置弹窗',good.explain_failure('Material settings dialog not recognized'))
    def test_stage_preconditions_explain_each_failed_requirement(self):
        for code,expected in (('level_not_upgradable','当前目标已满20级'),
                              ('material_tray_not_empty','先移除已放入的材料'),
                              ('stage_add_unverified','未确认“阶段放入”模式'),
                              ('low_rarity_filter_unverified','未确认“4星及以下素材”筛选')):
            message=good.explain_failure('Stage preconditions not met: '+code+'; observed={}')
            self.assertIn(expected,message)
            self.assertIn('未点击阶段放入或强化',message)
        message=good.explain_failure('Stage preconditions not met: stage_add_unverified,low_rarity_filter_unverified')
        self.assertIn('未确认“阶段放入”模式',message)
        self.assertIn('未确认“4星及以下素材”筛选',message)
        message=good.explain_failure('Stage preconditions not met: low_rarity_filter_unverified')
        self.assertNotIn('未确认“阶段放入”模式',message)

    def test_legacy_stage_preconditions_ask_for_checks_without_claiming_a_known_cause(self):
        for error in ('Stage preconditions not met','Stage preconditions changed'):
            message=good.explain_failure(error)
            for expected in ('请检查','素材栏为空','4星及以下素材','关闭五星素材','frame.png'):
                self.assertIn(expected,message)

    def test_stage_error_reports_failed_field_for_old_and_new_backend(self):
        for reason in ('Unreadable material count fraction',
                       'Material count OCR: wide=[]; isolated=[]; labels=[]: Unreadable isolated material count fraction'):
            message=good.explain_failure('Stage observation unreadable: '+reason+'; no confirmation sent')
            self.assertIn('材料栏数量',message)
            self.assertIn('未点击强化',message)
            self.assertIn('stage-observations.json',message)
        self.assertIn('当前等级',good.explain_failure('Stage observation unreadable: Current level OCR: []'))
        self.assertIn('无法完整识别',good.explain_failure('Stage observation unreadable: unknown field'))

    def scan_receipt(self,client,root):
        client.state={'directory':str(root)}
        receipt={'jobId':'synthetic','complete':True,'termination':'Exhausted','expected':2,'visited':2,
                 'five_star':1,'accepted':1,'skipped_lower_rarity':1,'unknown_rarity':0,'missed':0,'skipped_positions':0}
        (Path(root)/'receipts').mkdir()
        (Path(root)/'receipts/scan-synthetic.json').write_text(json.dumps(receipt))
        return receipt

    def client(self,root):
        return good.GoodClient({'endpoint':'http://127.0.0.1:19265','token':'synthetic','instance':'test','directory':str(root)},root)

    def test_native_focus_loss_is_reported_without_replaying_input(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);job=str(uuid.uuid4());(root/'failures').mkdir()
            (root/'failures'/f'input-{job}.json').write_text(json.dumps({'jobId':job,'reason':'game_focus_lost','inputBlocked':True}))
            c=self.client(root);c.request=Mock(side_effect=[WINDOW,{'jobId':job}])
            with self.assertRaisesRegex(RuntimeError,'原神已失去前台焦点'):
                c.run('/equip',{'equip':[{}]},root/'job','equip')
            self.assertEqual(c.request.call_count,2)
            self.assertEqual(sum(v.args[0]=='POST' for v in c.request.call_args_list),1)
            self.assertEqual(json.loads((root/'job/request.json').read_text())['state'],'submitted')

    def test_only_owned_loopback_and_allowlisted_operations(self):
        for url in ('https://example.com','http://192.168.1.2:123','http://user@127.0.0.1:1','http://127.0.0.1:1/extra'):
            with self.assertRaises(ValueError):good.GoodClient({'endpoint':url,'token':'synthetic'})
        with TemporaryDirectory() as tmp:
            c=self.client(tmp);c.http.request=Mock()
            with self.assertRaises(ValueError):c.request('POST','/manage',{'unlock':[]})
            c.http.request.assert_not_called()

    def test_post_timeout_is_not_replayed(self):
        with TemporaryDirectory() as tmp:
            c=self.client(tmp);c.request=Mock(side_effect=[WINDOW,requests.ReadTimeout('synthetic timeout')])
            with self.assertRaises(requests.ReadTimeout):c.run('/equip',{'equip':[]},Path(tmp)/'job','equip')
            self.assertEqual(c.request.call_count,2)
            self.assertEqual(sum(c.args[0]=='POST' for c in c.request.call_args_list),1)
            state=json.loads((Path(tmp)/'job/request.json').read_text(encoding='utf-8'))
            self.assertEqual(state['state'],'submitting')

    def test_other_job_or_missing_result_never_counts_as_success(self):
        job=str(uuid.uuid4())
        with TemporaryDirectory() as tmp:
            c=self.client(tmp);c.request=Mock(side_effect=[WINDOW,{'jobId':job},{'jobId':str(uuid.uuid4()),'state':'completed'}])
            with self.assertRaisesRegex(RuntimeError,'编号'):c.run('/scan',{},Path(tmp)/'first','scan')
            c.request=Mock(side_effect=[WINDOW,{'jobId':job},{'jobId':job,'state':'completed'},{'results':[]}])
            with self.assertRaisesRegex(RuntimeError,'缺项'):c.run('/scan',{},Path(tmp)/'second','scan')

    def test_verify_cannot_accept_a_successful_mutating_result(self):
        job=str(uuid.uuid4())
        with TemporaryDirectory() as tmp:
            c=self.client(tmp);c.request=Mock(side_effect=[WINDOW,{'jobId':job},{'jobId':job,'state':'completed'},
                {'results':[{'id':'equip:0','status':'success'}]}])
            with self.assertRaisesRegex(RuntimeError,'未完成'):c.run('/equip',{'equip':[{}],'verifyOnly':True},Path(tmp)/'job','verify')

    def test_stop_blocks_new_input_and_explicit_next_job_can_clear_finished_stop(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'runtime').mkdir();(root/'runtime/stop.signal').touch()
            c=self.client(root);c.http.request=Mock()
            with self.assertRaisesRegex(RuntimeError,'中断'):c.request('POST','/scan',{})
            c.http.request.assert_not_called();good.prepare_game_job(root)
            self.assertFalse((root/'runtime/stop.signal').exists())

    def test_scan_uses_native_job_snapshot_and_keeps_metadata(self):
        with TemporaryDirectory() as tmp,patch.object(good,'ROOT',Path(tmp)):
            c=Mock();c.run.return_value=('synthetic',{'results':[{'id':'artifacts','status':'success'}]})
            self.scan_receipt(c,tmp)
            a=good_artifact();a['substats'][1]['initialValue']=5.2;c.request.return_value=[a]
            with patch.object(good,'ensure_backend',return_value=c):directory=good.scan_inventory()
            c.request.assert_called_with('GET','/artifacts?jobId=synthetic')
            rows=json.loads((directory/'enhancer-artifacts.json').read_text(encoding='utf-8'))
            self.assertEqual(rows[0]['enhancement_kind'],'ordinary')
            self.assertEqual(rows[0]['computed_roll_hints']['initial_values']['enerRech_'],5.18)
            self.assertEqual(rows[0]['roll_history_metadata'],{})
            self.assertEqual(json.loads((directory/'scan-count.json').read_text())['scope'],'five_star')
            self.assertFalse((Path(tmp)/'runtime/session.json').exists())

    def test_missing_craft_metadata_does_not_publish_a_native_scan(self):
        with TemporaryDirectory() as tmp,patch.object(good,'ROOT',Path(tmp)):
            c=Mock();c.run.return_value=('synthetic',{});a=good_artifact();del a['elixirCrafted'];c.request.return_value=[a]
            self.scan_receipt(c,tmp)
            with patch.object(good,'ensure_backend',return_value=c),self.assertRaisesRegex(RuntimeError,'定制标记'):
                good.scan_inventory()
            self.assertFalse(list(Path(tmp).glob('runtime/goodscanner/scans/*/enhancer-artifacts.json')))

    def test_truncated_inventory_and_missing_five_star_never_pass_coverage(self):
        with TemporaryDirectory() as tmp:
            audit=self.scan_receipt(Mock(),tmp)
            good.validate_scan_audit(audit,'synthetic',1)
            for changes in ({'visited':1},{'five_star':2},{'accepted':0},{'unknown_rarity':1},
                            {'missed':1},{'skipped_positions':1},{'termination':'CallbackStop'},
                            {'jobId':'old'},{'complete':False},{'visited':True},
                            {'account_complete':False},{'inventory_header_count':3},{'inventory_header_count':2.0}):
                with self.subTest(changes=changes),self.assertRaises(RuntimeError):
                    good.validate_scan_audit(dict(audit,**changes),'synthetic',1)
            with self.assertRaises(RuntimeError):good.validate_scan_audit({},'synthetic',1)

    def test_duplicate_or_wrong_identity_receipts_are_rejected(self):
        a=good_artifact();b=good_artifact(slotKey='plume',mainStatKey='atk')
        payload={'equip':[{'artifact':a},{'artifact':b}]}
        def receipt(item):return {'jobId':'job','sameFrame':True,'ownerKey':'Odetta','expected':item,'ownerRaw':'奥黛塔已装备','matchDetails':'complete-frame fields'}
        self.assertEqual(len(good.validate_receipts([receipt(a),receipt(b)],payload,'job','Odetta')),2)
        with self.assertRaises(RuntimeError):good.validate_receipts([receipt(a),receipt(a)],payload,'job','Odetta')
        with self.assertRaises(RuntimeError):good.validate_receipts([receipt(a),receipt(b)],payload,'old-job','Odetta')

    def test_default_scan_and_equip_dispatch_to_goodscanner(self):
        from enhancer.workflow import fresh_scan
        from enhancer.equip import apply
        with patch.object(good,'scan_inventory',return_value='native-snapshot') as scanner:
            self.assertEqual(fresh_scan(),'native-snapshot');scanner.assert_called_once()
        with patch.object(good,'apply_loadouts',return_value={'status':'verified'}) as equip:
            self.assertEqual(apply('library',['a'],'scan')['status'],'verified')
            equip.assert_called_once_with('library',['a'],'scan',None,'strict',full_audit=False)


if __name__=='__main__':unittest.main()
