"""Cross-check the pinned game data and both import formats without game input."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from enhancer import gg_capture, good_backend
from enhancer.good_enhancement import wire
from enhancer.import_inventory import ALIASES, DATA, commit_import, parse_document
from enhancer.model import Profile
from enhancer.report import load_scan, select_build
from enhancer.sets import SET_LABELS
from enhancer.ui_config import validate
from enhancer.ui_server import Backend
from test_import_inventory import document, good_artifact

ROOT = Path(__file__).resolve().parents[1]
SLOTS = ('flower', 'plume', 'sands', 'goblet', 'circlet')
MAINS = ('hp', 'atk', 'atk_', 'atk_', 'critDMG_')
SETS = {
    'EpochalAdvent': ('15049', 'Epochal Advent', '肇史之遗', '恩典之华 承命之翎 含信之晷 坚贞之盏 公义之冕'),
    'EmpyreanSojourn': ('15050', 'Empyrean Sojourn', '遥天奉翠华引', '尘露一捻 清溪拾羽 玉漏眠迟 韶景倾杯 晴云选冠'),
}
OWNERS = {'Anastasya': ('10000149', '安娜丝塔夏'), 'Danica': ('10000147', '达妮卡')}


class GameCatalogTests(unittest.TestCase):
    def test_public_snapshot_and_all_readers_agree(self):
        gg = json.loads((ROOT/'tools/gg-scanner-data.json').read_bytes())
        canonical = json.dumps(gg, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
        self.assertEqual(hashlib.sha256(canonical).hexdigest(), gg_capture.DATA_SHA)
        self.assertEqual(gg['sourceRevision'], DATA['mapping_revision'])
        self.assertEqual(gg['mappings'], json.loads((ROOT/'data/goodscanner-mappings.json').read_bytes()))
        bgi = json.loads((ROOT/'bgi/mappings.json').read_bytes())
        self.assertEqual(bgi['sets'], SET_LABELS)
        self.assertEqual(bgi['names'], DATA['piece_names'])
        self.assertEqual(bgi['characters'], DATA['characters'])
        for key in SET_LABELS:
            self.assertEqual(set(DATA['piece_names'][key]), set(SLOTS))
            self.assertEqual(ALIASES[good_backend.set_key_to_good(key).casefold()], key)
        for row in gg['mappings']['characters']:
            self.assertEqual(DATA['characters'][row['id']], row['n']['zh'])
        for key, (number, english, label, names) in SETS.items():
            self.assertEqual(SET_LABELS[key], label)
            self.assertEqual(gg['capture']['set_map'][number], english)
            self.assertEqual(DATA['piece_names'][key], dict(zip(SLOTS, names.split())))
            for rarity in (4, 5):
                found = {a['slot'].lower() for a in gg['capture']['artifact_map'].values()
                         if a['set'] == english and a['rarity'] == rarity}
                self.assertEqual(found, set(SLOTS))
        for key, (number, label) in OWNERS.items():
            self.assertEqual(gg['capture']['character_map'][number], key)
            self.assertEqual(good_backend.character_key([label]), key)
        with TemporaryDirectory() as tmp:
            catalog = Backend(Path(tmp)).catalog()
            for key, (_, label) in OWNERS.items():
                self.assertIn(label, catalog['characters'])
                self.assertTrue((ROOT/f'web/art/{key}.webp').is_file())
            for key in SETS:
                self.assertEqual(catalog['sets'][key], SET_LABELS[key])

    def test_good_import_all_slots_roundtrip_and_selection(self):
        items = [good_artifact(setKey=key, slotKey=slot, mainStatKey=main, location=owner)
                 for key, owner in zip(SETS, OWNERS) for slot, main in zip(SLOTS, MAINS)]
        rows, summary = parse_document(document([*items, {'rarity': 4}]))
        self.assertTrue(summary['can_import'], summary)
        self.assertEqual(len(rows), 10)
        with TemporaryDirectory() as tmp:
            scan, _ = commit_import(tmp, rows, summary, 'fixture.json')
            pool, names, coverage = load_scan(scan)
            self.assertTrue(coverage['complete'])
            for a, original, row in zip(pool, items, rows):
                self.assertEqual(names[a.id], DATA['piece_names'][a.set_key][a.slot])
                self.assertEqual(row['equip_raw'], OWNERS[original['location']][1] + '已装备')
                self.assertFalse(row['ownership_unknown'])
                for payload in (good_backend.good_artifact(a), wire(a)):
                    self.assertEqual(payload['setKey'], original['setKey'])
                    self.assertEqual(payload['slotKey'], original['slotKey'])
            for key, (_, character) in zip(SETS, OWNERS.values()):
                p = Profile.load(ROOT/'profiles/木偶.json').data
                p.update(character=character, character_aliases=[character], set_key=key,
                         artifact_energy_recharge_min=0, artifact_crit_rate_min=0)
                config = dict(name='7.3', mode='single', equipment='protected', allocation='priority',
                              demands=[dict(id='new', profile=p)])
                profile = validate(config)['demands'][0]['profile']
                self.assertEqual(profile['set_label'], SET_LABELS[key])
                selected = select_build(pool, Profile(profile))
                self.assertEqual([a.set_key for a in selected], [key] * 5)
            p.update(set_requirement='2+2', set_pool=list(SETS))
            config['equipment']='borrow'
            mixed = select_build(pool, Profile(validate(config)['demands'][0]['profile']))
            self.assertTrue(all(sum(a.set_key == k for a in mixed) >= 2 for k in SETS))

    def test_mona_labels_and_unknown_set(self):
        for key, (_, english, label, names) in SETS.items():
            for alias in (key[0].lower()+key[1:], label, english):
                item = dict(setName=alias, position='flower', star=5, level=20, equip='Danica',
                            mainTag=dict(name='lifeStatic', value=4780),
                            normalTags=[dict(name=k, value=v) for k, v in
                                        [('critical', .187), ('recharge', .052),
                                         ('elementalMastery', 19), ('defendStatic', 19)]])
                rows, summary = parse_document(json.dumps({'flower': [item]}))
                self.assertTrue(summary['can_import'], summary)
                self.assertEqual(rows[0]['name'], names.split()[0])
                self.assertEqual(rows[0]['equip_raw'], '达妮卡已装备')
        _, summary = parse_document(document([good_artifact(setKey='肇始之遗')]))
        self.assertFalse(summary['can_import'])
