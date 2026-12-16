import copy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ansa_mcp_bridge.operations import map_block_prepare as mb
from ansa_mcp_shared.operations import writes_model


def params():
    return {'deck': 1, 'face_ids': [1, 2, 3, 4, 5, 6], 'source_face_id': 1,
            'target_face_id': 2, 'direction': [0., 0., 1.], 'distance': 10.,
            'target_length': 5., 'property_id': 2}


def row(kind, ident, **fields):
    return {'entity': {'type': kind, 'id': ident}, 'fields': fields}


class MapBlockPrepareTests(unittest.TestCase):
    def test_shared_divisions_inherit_or_block_conflicting_fixed_counts(self):
        from ansa_mcp_bridge.operations import block_coordination as bc
        # Two adjacent cubes have separate FACE ids on the common square.
        squares = [(1,2,3,4), (5,6,7,8), (1,2,6,5), (2,3,7,6), (3,4,8,7), (4,1,5,8),
                   (2,9,10,3), (6,11,12,7), (2,9,11,6), (9,10,12,11), (10,3,7,12), (2,3,7,6)]
        ids, faces = {}, []
        for i, square in enumerate(squares, 1):
            edges = [ids.setdefault(tuple(sorted(pair)), len(ids)+1)
                     for pair in zip(square, square[1:] + square[:1])]
            faces.append(dict(face_id=i, cons_ids=edges))
        rows = [dict(id=e, endpoint_topology=dict(hot_point_ids=vertices), native_card_length=10.,
                     face_ids=[r["face_id"] for r in faces if e in r["cons_ids"]]) for vertices, e in ids.items()]
        witness = dict(face_boundaries=faces, boundaries=rows)
        frozen = {}
        def boundary(base, deck, e):
            return dict(segments=frozen.get(e, 3 if e in faces[3]["cons_ids"] else 1),
                        face_ids=rows[e-1]["face_ids"], native_fields=dict(
                            Frozen="YES" if e in frozen else "NO", Collapsed="NO", Biasing="LINEAR"))
        def face(base, mesh, deck, f):
            return None, dict(macro_face_ids=[f], fields={"Frozen":"NO"}, shell_count=int(f==4)), []
        def plan():
            return bc.coordinate(None, None, 1, witness, [dict(face_ids=[4,12], cons_ids=faces[3]["cons_ids"])],
                                 [list(range(1,7)), list(range(7,13))], 5.)
        with patch.object(bc.meshing, "_face_snapshot", face), patch.object(
                bc.features, "_entity", lambda *args: args[-1]), patch.object(bc.cons_seed, "_boundary", boundary):
            result = plan()
            self.assertEqual(result["interfaces"][0]["preserve_face_ids"], [4])
            edge = ids[(9,10)]
            group = next(g for g in result["division_groups"] if edge in g["cons_ids"])
            self.assertEqual(group["segments"], 3)
            self.assertIn(edge, group["changed_cons_ids"])
            self.assertTrue(set(group["changed_cons_ids"]).isdisjoint(group["fixed_cons_ids"]))
            frozen[edge] = 4
            conflict = next(g for g in plan()["division_groups"] if edge in g["cons_ids"])
            self.assertEqual(conflict["status"], "fixed_conflict")
            self.assertIsNone(conflict["seed_read_proposal"])

    def test_periodic_hint_requires_a_seam_joining_both_rims(self):
        from ansa_mcp_bridge.operations import sweep_hints
        points = {1:(1,0,0), 2:(0,1,0), 3:(-1,0,0), 4:(0,-1,0), 5:(1,0,2)}
        ends = {i:frozenset((i,i%4+1)) for i in range(1,5)}
        ends.update({5:frozenset([5]), 6:frozenset([1,5])})
        groups = {1:{1,2,3,4}, 2:{5}, 3:set(range(1,7))}
        lengths = {1:1.57,2:1.57,3:1.57,4:1.57,5:6.28,6:2.}
        counts = {1:3,2:3,3:3,4:3,5:None,6:1}
        def review():
            return sweep_hints.candidates([1,2,3], groups, ends, points, lengths, counts)
        hint, = review()
        self.assertEqual(hint["possible_seam_cons_id"], 6)
        self.assertEqual(hint["rim_total_to_review"], 12)
        self.assertIsNone(hint["even_boundary"][1])
        ends[6] = frozenset([2,5])
        self.assertEqual(review(), [])

    def test_same_boundary_rejects_double_meshing_and_meshed_peer(self):
        from ansa_mcp_bridge.operations import interface_faces
        faces = [{"face_id": 1, "cons_ids": [2, 3, 4, 5]}, {"face_id": 2, "cons_ids": [5, 4, 3, 2]}]
        with self.assertRaisesRegex(ValueError, "one owner"):
            interface_faces.guard(None, None, 1, [1, 2], faces)
        with patch.object(interface_faces.meshing, "_face_snapshot",
                          return_value=(None, {"macro_face_ids": [2]}, [77])):
            with self.assertRaisesRegex(ValueError, "peer FACE 2"):
                interface_faces.guard(None, None, 1, [1], faces)

    def test_classification_and_strict_caps_direction_and_apply_fields(self):
        self.assertFalse(writes_model('mesh_map_block_plan')); self.assertTrue(writes_model('mesh_map_block_apply'))
        for delta in ({'source_face_id': 2}, {'face_ids': [1, 1, 2, 3, 4, 5]},
                      {'target_length': True}, {'direction': [0., 0., 0.]}, {'backup_path': 'x.ansa'}):
            with self.subTest(delta=delta), self.assertRaises((TypeError, ValueError)):
                mb.normalize({**params(), **delta})
        clean = mb.normalize({**params(), 'direction': [1., 3., 7.]})
        self.assertEqual(clean, mb.normalize(clean))

    def test_stale_plan_does_not_backup_set_parameters_or_call_native(self):
        prepared = {'clean': params(), 'before': {'entities': []}, 'plan_sha256': 'a'*64}
        with patch.object(mb.native, '_backup_preflight') as backup, patch.object(mb.cad_map, '_snapshot', return_value={'entities': []}):
            mesh = Mock()
            result = mb.apply_prepared(Mock(), Mock(), mesh, Mock(),
                        {**params(), 'expected_plan_sha256': 'b'*64, 'backup_path': 'new.ansa'}, prepared)
        backup.assert_not_called(); mesh.MapBlock.assert_not_called()
        self.assertFalse(result['possible_effects'])
        with patch.object(mb.native, '_backup_preflight') as backup, patch.object(mb.cad_map, '_snapshot', return_value={'entities': []}):
            result = mb.apply_prepared(Mock(), Mock(), mesh, Mock(),
                        {**params(), 'target_length': 4., 'expected_plan_sha256': 'a'*64, 'backup_path': 'new.ansa'}, prepared)
        backup.assert_not_called(); mesh.MapBlock.assert_not_called()
        self.assertFalse(result['possible_effects'])

    def test_only_new_native_assets_are_removed_after_effective_property_binding(self):
        before = {'entities': [row('MAT1', 1, E=123456.), row('PSOLID', 2, MID=1)]}
        after = {'entities': before['entities']+[row('PSOLID', 3, MID=3), row('MAT1', 3), row('VOLUME', 7, PID=3)]}
        volume = SimpleNamespace(_id=7, ansa_type=lambda deck: 'VOLUME')
        base = Mock(); base.SetEntityCardValues.return_value = 0
        base.GetEntityCardValues.return_value = {'PID': 2}; base.DeleteEntity.return_value = 0; base.GetEntity.return_value = None
        prepared = {'state': Mock(), 'before': before, 'clean': params()}; result = {}
        with patch.object(mb.cad_map, '_snapshot', return_value=after), patch.object(mb.features, '_entity', side_effect=lambda b, d, k, i: (k, i)):
            self.assertEqual(mb._bind_assets(base, 1, prepared, [volume], result), 7)
        self.assertEqual([c.args[0] for c in base.DeleteEntity.call_args_list], [('PSOLID', 3), ('MAT1', 3)])
        for call in base.DeleteEntity.call_args_list: self.assertEqual(call.kwargs, {'force': False, 'compress': False})
        base.GetEntityCardValues.return_value = {'PID': 3}; base.DeleteEntity.reset_mock()
        with patch.object(mb.cad_map, '_snapshot', return_value=after), patch.object(mb.features, '_entity', return_value=volume), self.assertRaises(RuntimeError):
            mb._bind_assets(base, 1, prepared, [volume], {})
        base.DeleteEntity.assert_not_called()

    def test_unexpected_or_missing_original_entities_prevent_asset_cleanup(self):
        before = {'entities': [row('MAT1', 1)]}; base = Mock()
        for after in ({'entities': []}, {'entities': before['entities']+[row('SOLID', 99)]}):
            with patch.object(mb.cad_map, '_snapshot', return_value=after), self.assertRaises(RuntimeError):
                mb._bind_assets(base, 1, {'state': Mock(), 'before': before, 'clean': params()}, [], {})
        base.SetEntityCardValues.assert_not_called(); base.DeleteEntity.assert_not_called()

    def test_part_material_names_are_unique_by_material_id_across_properties(self):
        source = {'MID1': 1, 'MID2': 1, 'MID3': 1, 'MID4': None, 'T': 1., 'Name': 'skin'}
        target = {'PID': 2, 'MID': 1, 'Name': 'solid'}
        prepared = {'source_pid': 1, 'property_evidence': {'property': {'fields': target}}, 'part': Mock()}
        fields = {'PID': '1, 2', 'PIDs Number': 2, 'Thickness': '1, -', 'Material Name': 'alloy', 'Last Edit': 'stamp',
                  'Properties Info': '[{"Id":"1","Name":"skin","Type":"PSHELL"},{"Id":"2","Name":"solid","Type":"PSOLID"}]',
                  'Materials Info': '[{"1":[{"Id":"1","Name":"alloy","Type":"MAT1"}]},{"2":[{"Id":"1","Name":"alloy","Type":"MAT1"}]}]'}
        def card(base, deck, entity):
            return {'fields': source if entity[0] == 'PSHELL' else {'Name': 'alloy'}}
        with patch.object(mb.features, '_entity', side_effect=lambda b, d, k, i: (k, i)), \
             patch.object(mb.seeds, '_card', side_effect=card), patch.object(mb.part_aggregates, 'capture', return_value={}):
            allowed, _ = mb._part_summaries(Mock(), 1, prepared, {'fields': fields})
            self.assertIn('Material Name', allowed)
            fields['Material Name'] = 'alloy, alloy'
            with self.assertRaises(RuntimeError): mb._part_summaries(Mock(), 1, prepared, {'fields': fields})

    def test_face_center_roundoff_requires_both_native_recomputation_and_tight_bound(self):
        before = {'geometry': {'center': [0., 0., -5.], 'area': 600.}}
        after = copy.deepcopy(before); after['geometry']['center'][0] = 2e-16
        values = [1., 2e-16, 0., -5.]+[1.]*18
        result = mb._check_face_center(copy.deepcopy(before), copy.deepcopy(after), values, 37.)
        self.assertEqual(result['after'][0], 2e-16)
        for delta in (1e-5, float('nan')):
            changed = copy.deepcopy(after); changed['geometry']['center'][0] = delta
            with self.subTest(delta=delta), self.assertRaises((ValueError, RuntimeError)):
                mb._check_face_center(copy.deepcopy(before), changed, values, 37.)
        wrong = values.copy(); wrong[1] = 1e-5
        with self.assertRaises(RuntimeError): mb._check_face_center(copy.deepcopy(before), copy.deepcopy(after), wrong, 37.)


if __name__ == '__main__': unittest.main()
