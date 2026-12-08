"""Prepare one rectangular MapBlock against protected existing solid mesh."""

import copy
import math

from . import cad_map, cons_seed as seeds, geometry_features as features, inspection
from . import map_block_assembly_prepare as assembly
from . import map_block_batch as batch, map_block_fill, map_block_inspection
from . import map_block_prepare as single, meshing, meshing_context, part_aggregates
from . import structured_native as native, volume_meshing as guards
from .cad_sweep_geometry import capture_many
from .cad_sweep_topology import plan_translation
from .mapped_surface_topology import four_sides


_PART_DERIVED = frozenset(part_aggregates.MASS_FIELDS) | {
    'Area', 'Last Edit', 'PID', 'PIDs Number', 'Thickness', 'Material Name',
    'Materials Info', 'Properties Info',
}


def _check_surface_budget(existing_shells, new_shells):
    if existing_shells + new_shells > assembly._MAX_NEW_SHELLS:
        raise ValueError('existing and planned boundary exceed the 400-SHELL MapBlock budget')


def preflight(state, base, mesh, constants, params):
    state.assert_main()
    clean = single.normalize({key: params[key] for key in single._PARAMS})
    deck = inspection._deck(base, clean)
    native._check_structured_deck(constants, deck)
    node_kind = native._node_kind(deck)
    shell_kind = native._shell_kind(deck)
    solid_kind = native._solid_kind(deck)
    shell_property_kind = native._shell_property_kind(deck)
    solid_property_kind = native._solid_property_kind(deck)
    context = guards._execution_context(state, deck)
    if base.CurrentDeck() != deck:
        raise ValueError('requested deck must be active')
    for name in ('MapBlock', 'DefineCaps', 'GetMapVolumeBoundaries'):
        if not callable(getattr(mesh, name, None)):
            raise NotImplementedError('required native API unavailable: ' + name)
    if seeds._collect(base, deck, None, 'CURVE'):
        raise ValueError('rectangular local preparation excludes auxiliary CURVEs')
    volumes = sorted(entity._id for entity in seeds._collect(base, deck, None, 'VOLUME'))
    if not 1 <= len(volumes) < 20:
        raise ValueError('local preparation requires 1..19 existing native MapBlocks')
    existing = map_block_inspection.capture(state, base, mesh, constants, deck, volumes)
    target_faces = set(clean['face_ids'])
    existing_faces = {face for volume in existing['volumes'] for face in volume['face_ids']}
    shared = existing_faces & target_faces
    all_faces = sorted(entity._id for entity in seeds._collect(base, deck, None, 'FACE'))
    if not shared or sorted(existing_faces | target_faces) != all_faces:
        raise ValueError('existing blocks and selected adjacent block must cover the complete rectangular CAD assembly')
    before = cad_map._snapshot(state, base, deck)
    old = native._scope_map(before)
    if {ident for kind, ident in old if kind == shell_kind} != {
        row['id'] for row in existing['surface_mesh']['elements']
    }:
        raise ValueError('existing SHELLs must belong to the protected MapBlock boundary')
    solid_ids = [ident for volume in volumes for ident in old[('VOLUME', volume)]['solid_ids']]
    if not solid_ids or len(set(solid_ids)) != len(solid_ids) or set(solid_ids) != {
        ident for kind, ident in old if kind == solid_kind
    }:
        raise ValueError('existing SOLIDs require unique native MapBlock ownership')
    existing_mesh = native.capture_mesh(
        base, constants, deck, solid_ids, allow_structured_decks=True
    )
    ownership = existing_mesh.get('ownership')
    if type(ownership) is not dict or ownership.get('complete') is not True:
        raise ValueError('existing SOLID mesh requires complete native VOLUME ownership')
    volume_properties = {
        volume['volume_id']: native._positive_int(
            volume['card']['fields'].get('PID'), 'protected VOLUME PID'
        )
        for volume in existing['volumes']
    }
    for element in existing_mesh['elements']:
        block_id = element.get('block_id')
        if type(block_id) is not str or not block_id.startswith('VOLUME:'):
            raise ValueError('existing SOLID mesh has unreadable VOLUME ownership')
        try:
            owner_id = int(block_id.split(':', 1)[1])
        except ValueError as exc:
            raise ValueError('existing SOLID mesh has malformed VOLUME ownership') from exc
        property_id = element.get('property_id')
        if (owner_id not in volume_properties
                or property_id != volume_properties[owner_id]
                or (solid_property_kind, property_id) not in old):
            raise ValueError('existing SOLID type, ownership or property differs from its MapBlock')
    captured_nodes = {row['id'] for row in existing_mesh['nodes']}
    if not captured_nodes <= {ident for kind, ident in old if kind == node_kind}:
        raise ValueError('existing SOLID mesh references nodes outside the protected snapshot')
    if not any(old[('VOLUME', row['volume_id'])]['solid_ids']
               and shared.intersection(row['face_ids']) for row in existing['volumes']):
        raise ValueError('selected boundary must share a CAD FACE with a filled block')

    parts = seeds._collect(base, deck, None, 'ANSAPART')
    if len(parts) != 1:
        raise ValueError('local rectangular preparation requires one source Part')
    part = parts[0]
    part_id = part._id
    part_row = old[('ANSAPART', part_id)]
    if part_row['fields'].get('Freeze') != 'NO' or part_row['fields'].get('Is Group') != 'NO':
        raise ValueError('source Part must be unfrozen and not a group')
    parent, _ = features._witness(state, base, deck, {'face_ids': all_faces, 'curve_ids': []},
                                  {'scoped_export_calls': 0}, face_limit=100,
                                  all_active_decks=True)
    old_witnesses = {v['volume_id']: batch.local_witness(parent, v['face_ids']) for v in existing['volumes']}
    witness = batch.local_witness(parent, clean['face_ids'])
    layout = batch.assembly_layout(
        {'volumes': [*existing['volumes'], {'volume_id': 0, 'face_ids': clean['face_ids']}]},
        {**old_witnesses, 0: witness},
    )
    target_topology = plan_translation(witness, clean['source_face_id'], clean['target_face_id'],
                                       clean['direction'], clean['distance'], cad_map.TOLERANCE)
    old_topologies = {
        v['volume_id']: map_block_fill._topology(batch._local_block(existing, v, old_witnesses[v['volume_id']]))[0]
        for v in existing['volumes']
    }
    geometry = capture_many(state, base, deck, [(witness, target_topology), *(
        (old_witnesses[ident], topology) for ident, topology in old_topologies.items()
    )])
    if any(item['status'] != 'verified_at_export_precision' for item in geometry):
        raise ValueError('selected and existing blocks require finite rectangular CAD evidence')
    protected_properties = set()
    for volume in existing['volumes']:
        fields = volume['card']['fields']
        if fields.get('Frozen') != 'NO' or not volume['face_mesh_membership_complete']:
            raise ValueError('existing blocks require unfrozen volumes and complete boundary membership')
        property_id = native._positive_int(fields.get('PID'), 'protected VOLUME PID')
        if property_id not in protected_properties:
            _, property_evidence = map_block_inspection.property_preflight(
                base, deck, property_id
            )
            features._number(
                property_evidence['density'],
                'protected ' + property_evidence['property_kind'] + ' density',
                True,
            )
            protected_properties.add(property_id)

    for face_id in all_faces:
        row = old[('FACE', face_id)]
        count = len(set(layout['face_owners'][face_id]) - {0})
        if (row['assignments']['__part__'] != part_id or row['fields'].get('Frozen') != 'NO'
                or native._volume_count(row['fields'].get('Num. Volumes')) != count):
            raise ValueError('FACE ownership, volume membership or frozen state differs from the assembly')
    surface_counts = {row['face_id']: row['macro_shell_ids'] for row in existing['face_membership']}
    if any(not surface_counts[face] for face in shared):
        raise ValueError('shared FACEs require an existing boundary mesh')
    for face_id in sorted(target_faces - shared):
        _, row, shell_ids = meshing._face_snapshot(base, mesh, deck, face_id)
        if row['macro_face_ids'] != [face_id] or shell_ids:
            raise ValueError('new exterior FACEs require individual unmeshed macros')
    source_pids = {old[('FACE', i)]['assignments']['__prop__'] for i in target_faces}
    if len(source_pids) != 1 or (shell_property_kind, next(iter(source_pids))) not in old:
        raise ValueError('selected boundary requires one existing shell property')
    _, target_property = map_block_inspection.property_preflight(
        base, deck, clean['property_id']
    )
    features._number(
        target_property['density'],
        'target ' + target_property['property_kind'] + ' density',
        True,
    )
    protected_cons = {r['id'] for w in old_witnesses.values() for r in w['boundaries']}
    target_length = clean['target_length']
    for cons_id in protected_cons:
        value = features._number(old[('CONS', cons_id)]['fields'].get('Elem.Length'), 'protected CONS element length', True)
        if not math.isclose(value, target_length, rel_tol=1e-9):
            raise ValueError('target_length differs from protected boundary spacing')
    boundary_rows = []
    for edge in witness['boundaries']:
        cons = features._entity(base, deck, 'CONS', edge['id'])
        row = seeds._boundary(base, deck, cons)
        if (row['status'] != 'supported' or row['native_fields']['Frozen'] != 'NO'
                or row['native_fields']['Biasing'] != 'LINEAR'):
            raise ValueError('selected CONS must be unfrozen, linear and first-order')
        length = math.dist(*(p['xyz'] for p in row['hot_points']))
        segments = assembly._segments_for_length(length, target_length, 'selected CONS length')
        if edge['id'] in protected_cons and row['segments'] != segments:
            raise ValueError('predicted division count conflicts with the protected CONS')
        boundary_rows.append({**row, 'segments': segments})
    face_counts = {}
    for face in witness['face_boundaries']:
        sides = four_sides(face['cons_ids'], boundary_rows)
        face_counts[face['face_id']] = sides[0]['segments'] * sides[1]['segments']
    if any(len(surface_counts[face]) != face_counts[face] for face in shared):
        raise ValueError('planned lattice conflicts with the existing shared FACE mesh')
    predicted_shells = sum(face_counts[face] for face in target_faces - shared)
    _check_surface_budget(len(existing['surface_mesh']['elements']), predicted_shells)
    if len(before['entities']) + 6 * (21 * 21 + 20 * 20) + 3 > 10000:
        raise ValueError('local preparation exceeds the entity reservation budget')
    settings = meshing_context.capture(state, base, mesh)
    guards._same_context(state, deck, context)
    body = {'params': clean, 'context': context, 'scope_sha256': features._hash(before),
            'boundary_sha256': existing['source_snapshot_sha256'], 'geometry': geometry,
            'layout': layout, 'existing_mesh_sha256': existing_mesh['snapshot_sha256'],
            'settings_sha256': settings['snapshot_sha256']}
    return {'clean': clean, 'context': context, 'before': before, 'geometry': geometry[0],
            'existing': existing, 'existing_mesh': existing_mesh,
            'shared_face_ids': sorted(shared),
            'new_cons': {r['id'] for r in witness['boundaries']} - protected_cons,
            'part': part, 'part_id': part_id, 'source_pid': next(iter(source_pids)),
            'settings': settings, 'solid_count': len(solid_ids), 'solid_ids': sorted(solid_ids),
            'predicted_shells': predicted_shells,
            'plan_sha256': features._hash(body)}


def public_plan(prepared):
    return {'status': 'ready_for_controlled_apply', 'params': prepared['clean'],
            'plan_sha256': prepared['plan_sha256'], 'geometry': prepared['geometry'],
            'shared_face_ids': prepared['shared_face_ids'],
            'protected_solid_count': prepared['solid_count'],
            'predicted_new_shell_count': prepared['predicted_shells'], 'usable_for_mutation': False}


def validate_report(state, base, mesh, constants, deck, result):
    if result['params'].get('deck') != deck or preflight(
            state, base, mesh, constants, result['params'])['plan_sha256'] != result.get('plan_sha256'):
        raise ValueError('local MapBlock preparation plan is stale')


def _readback(state, base, mesh, constants, prepared, volume_id):
    clean = prepared['clean']
    deck = clean['deck']
    node_kind = native._node_kind(deck)
    shell_kind = native._shell_kind(deck)
    shell_property_kind = native._shell_property_kind(deck)
    check = batch.preflight(state, base, mesh, constants, {'deck': deck, 'volume_ids': [volume_id]})
    after = check['before']
    before = prepared['before']
    old, new = native._scope_map(before), native._scope_map(after)
    if old.keys() - new.keys() or before['cad_sha256'] != after['cad_sha256']:
        raise RuntimeError('local MapBlock removed a protected entity or changed CAD')
    protected_mesh = native.capture_mesh(
        base, constants, deck, prepared['solid_ids'], allow_structured_decks=True
    )
    if protected_mesh != prepared['existing_mesh']:
        raise RuntimeError('local MapBlock changed the protected existing SOLID mesh')
    additions = new.keys() - old.keys()
    if {k for k in additions if k[0] not in (shell_kind, node_kind)} != {
        ('VOLUME', volume_id)
    }:
        raise RuntimeError('unexpected native local MapBlock additions')
    inspected = check['block']
    row = next(v for v in inspected['volumes'] if v['volume_id'] == volume_id)
    if row['face_ids'] != clean['face_ids'] or row['card']['fields']['PID'] != clean['property_id']:
        raise RuntimeError('new MapBlock has incorrect boundary or property ownership')
    if row['caps'] != {'master': [clean['source_face_id']], 'slave': [clean['target_face_id']],
                        'round': sorted(set(clean['face_ids']) - {clean['source_face_id'], clean['target_face_id']})}:
        raise RuntimeError('new MapBlock does not use the requested caps')

    share_mesh = {r['face_id']: r['macro_shell_ids'] for r in prepared['existing']['face_membership']}
    after_mesh = {r['face_id']: r['macro_shell_ids'] for r in inspected['face_membership']}
    new_faces = set(clean['face_ids']) - set(share_mesh)
    if any(after_mesh.get(face_id) != ids for face_id, ids in share_mesh.items()):
        raise RuntimeError('protected existing FACE/SHELL membership changed')
    new_shells = sorted(i for kind, i in additions if kind == shell_kind)
    new_nodes = sorted(i for kind, i in additions if kind == node_kind)
    if set(new_shells) != {i for f in new_faces for i in after_mesh[f]}:
        raise RuntimeError('new SHELLs do not belong exactly to the new exterior FACEs')
    if len(new_shells) != prepared['predicted_shells']:
        raise RuntimeError('new SHELL count differs from the preflight lattice')
    new_shell_mesh = native.capture_source(
        base, constants, deck, new_shells, allow_structured_decks=True
    )
    if not set(new_nodes) <= {n['id'] for n in new_shell_mesh['nodes']}:
        raise RuntimeError(f'native MapBlock created a {node_kind} outside the added SHELLs')
    if any(s['property_id'] != prepared['source_pid'] for s in new_shell_mesh['elements']):
        raise RuntimeError('new SHELL property differs from the source shell property')
    from .mapped_surface import _check_new_grids
    _check_new_grids(base, deck, new_nodes)

    part_key = ('ANSAPART', prepared['part_id'])
    part_result = part_aggregates.capture(base, deck, prepared['part'], new[part_key])
    derived = {}
    face_roundoff = []
    face_mesh_display = []
    for key in old:
        a, b = copy.deepcopy(old[key]), copy.deepcopy(new[key])
        if key == part_key:
            allowed = _PART_DERIVED
            derived = {k: {'before': a['fields'].get(k), 'after': b['fields'].get(k)}
                       for k in sorted(allowed) if a['fields'].get(k) != b['fields'].get(k)}
        elif key[0] == 'FACE' and key[1] in clean['face_ids']:
            allowed = {'Num. Volumes'}
            if native._volume_count(b['fields'].get('Num. Volumes')) != 1 + native._volume_count(a['fields'].get('Num. Volumes')):
                raise RuntimeError('selected FACE volume membership did not increase by one')
            if key[1] in new_faces and node_kind == 'NODE':
                face_mesh_display.append(single._check_new_face_mesh_fields(
                    a, b, key[1], len(after_mesh[key[1]]), clean['target_length']
                ))
            if a.get('geometry') != b.get('geometry'):
                face = features._entity(base, deck, 'FACE', key[1])
                mass = base.CalcElementMass(face, no_nsm=False, deck=deck)
                center = single._check_face_center(a, b, mass, new[part_key]['fields']['Diagonal'])
                geometry = single._check_face_geometry_roundoff(a, b, inspected['cad_witness'])
                face_roundoff.append({'face_id': key[1], 'center': center, 'geometry': geometry})
        elif key == (shell_property_kind, prepared['source_pid']):
            allowed = {'Num.Elem'}
            if native._volume_count(b['fields'].get('Num.Elem')) != len(new_shells) + native._volume_count(a['fields'].get('Num.Elem')):
                raise RuntimeError(f'{shell_property_kind} count does not reflect the exact SHELL additions')
        elif key[0] == 'CONS' and key[1] in prepared['new_cons']:
            allowed = {'Num. of Nodes', 'Elem.Length'}
        else:
            allowed = ()
        for field in allowed:
            a['fields'].pop(field, None)
            b['fields'].pop(field, None)
        if a != b:
            changed = sorted(name for name in a.keys() | b.keys() if a.get(name) != b.get(name))
            fields = sorted(name for name in a['fields'].keys() | b['fields'].keys()
                            if a['fields'].get(name) != b['fields'].get(name))
            raise RuntimeError(f'local MapBlock changed protected entity {key!r}, sections={changed}, fields={fields}')
    after_nodes = {row['id']: row for row in after['grids']}
    if any(node != after_nodes.get(node['id']) for node in before['grids']):
        raise RuntimeError(f'local MapBlock changed protected {node_kind} coordinates or cards')
    guards._same_context(state, deck, prepared['context'])
    return {'new_volume_ids': [volume_id], 'created_shell_ids': new_shells,
            'node_type': node_kind, 'new_node_ids': new_nodes,
            'new_grid_ids': new_nodes if node_kind == 'GRID' else [],
            'shared_face_ids': prepared['shared_face_ids'], 'protected_solid_count': prepared['solid_count'],
            'protected_mesh_sha256': protected_mesh['snapshot_sha256'],
            'caps': row['caps'], 'after_scope_sha256': features._hash(after), 'solid_mesh_generated': False,
            'native_part_aggregate': part_result, 'derived_part_changes': derived, 'face_roundoff': face_roundoff,
            **({'face_mesh_display': face_mesh_display} if face_mesh_display else {})}


def apply_prepared(state, base, mesh, constants, params, prepared):
    clean = single.normalize(params, applying=True)
    result = {'ok': False, 'scope_verified': False, 'api_called': False,
              'plan_sha256': prepared['plan_sha256'], 'possible_effects': False,
              'recovery_required': False, 'new_volume_ids': [], 'created_shell_ids': [],
              'node_type': native._node_kind(clean['deck']), 'new_node_ids': [],
              'new_grid_ids': []}
    try:
        if clean['expected_plan_sha256'] != prepared['plan_sha256']:
            raise ValueError('local MapBlock plan hash is stale')
        result['possible_effects'] = True
        result['backup'] = native._verify_backup(base, constants, *native._backup_preflight(base, clean))
        refreshed = preflight(state, base, mesh, constants, prepared['clean'])
        if refreshed['plan_sha256'] != prepared['plan_sha256']:
            raise RuntimeError('model or settings changed during backup; MapBlock was not called')
        prepared = {**refreshed, 'state': state}

        def callback():
            deck = clean['deck']
            guards._same_context(state, deck, prepared['context'])
            selected = [features._entity(base, deck, 'FACE', ident) for ident in clean['face_ids']]
            result['api_called'] = True
            returned = mesh.MapBlock(selected)
            volume_id = single._bind_assets(base, deck, prepared, returned, result)
            volume = features._entity(base, deck, 'VOLUME', volume_id)
            caps = mesh.GetMapVolumeBoundaries(volume)
            master, slave = clean['source_face_id'], clean['target_face_id']
            if [f._id for f in caps['master']] != [master] or [f._id for f in caps['slave']] != [slave]:
                mesh.DefineCaps(volume, [features._entity(base, deck, 'FACE', master)],
                                [features._entity(base, deck, 'FACE', slave)])
            return volume_id

        volume_id = meshing_context.run_with_context(
            state, base, mesh, clean['target_length'], callback, result,
            expected_snapshot_sha256=prepared['settings']['snapshot_sha256'],
        )
        result.update(_readback(state, base, mesh, constants, prepared, volume_id))
        result.update(ok=True, scope_verified=True, possible_effects=False, recovery_required=False)
    except Exception as exc:
        result.update(error=type(exc).__name__ + ': ' + str(exc), recovery_required=result['possible_effects'])
        try:
            guards._same_context(state, clean['deck'], prepared['context'])
            observed = cad_map._snapshot(state, base, clean['deck'])
            old, new = native._scope_map(prepared['before']), native._scope_map(observed)
            added = new.keys() - old.keys()
            node_kind = native._node_kind(clean['deck'])
            result.update(
                new_volume_ids=sorted(i for kind, i in added if kind == 'VOLUME'),
                created_shell_ids=sorted(
                    i for kind, i in added if kind == native._shell_kind(clean['deck'])
                ),
                new_node_ids=sorted(i for kind, i in added if kind == node_kind),
            )
            result['new_grid_ids'] = (
                result['new_node_ids'] if node_kind == 'GRID' else []
            )
        except Exception as observation_error:
            result['observation_error'] = str(observation_error)
    return result
