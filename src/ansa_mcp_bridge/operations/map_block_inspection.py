"""Bounded readback of existing native FACE-defined Map Block volumes.

Native state, complete caps, CAD membership and actual surface mesh are separate
observations. None of them alone authorizes a subsequent meshing operation.
"""
from collections import Counter

from ..deck_adapter import mesh_cards
from . import entity_catalog as catalog, geometry_features as features, inspection
from . import structured_boundary, structured_native as native, volume_meshing as guards


def _references(base, deck, values, label, maximum):
    if type(values) not in (list, tuple) or len(values) > maximum:
        raise ValueError(label + " is unavailable or exceeds its entity budget")
    result = [catalog._entity_reference(base, deck, e, "FACE") for e in values]
    if any(r["type"] != "FACE" for r in result) or len({r["id"] for r in result}) != len(result):
        raise ValueError(label + " requires distinct FACE references")
    return sorted(r["id"] for r in result)


def property_preflight(base, deck, property_id):
    """Read one solid property and its material without assuming a deck card."""
    prop_id = native._positive_int(property_id, "property_id")
    cards = mesh_cards(deck)
    property_kind, material_kind, density_field = cards.solid_property, cards.material_type, cards.density_field
    if property_kind == "PSOLID" and material_kind == "MAT1":
        prop, evidence = native._psolid_preflight(base, deck, prop_id)
        density = features._number(
            evidence["mat1"]["fields"].get(density_field), f"target {material_kind} {density_field}"
        )
        return prop, {
            **evidence,
            "property": evidence["psolid"],
            "material": evidence["mat1"],
            "property_kind": property_kind,
            "material_kind": material_kind,
            "density": density,
            "density_field": density_field,
        }

    prop, property_row = native._property_entity(
        base, deck, property_kind, prop_id, ("PID", "MID")
    )
    fields = property_row["fields"]
    if fields.get("PID") != prop_id:
        raise RuntimeError(
            f"{property_kind} {prop_id} card PID does not match its identity"
        )
    if "DEFINED" in fields and str(fields["DEFINED"]).casefold() != "yes":
        raise ValueError(f"{property_kind} {prop_id} must be defined")
    material_id = native._positive_int(fields["MID"], f"{property_kind} {prop_id} MID")
    _material, material_row = native._property_entity(
        base, deck, material_kind, material_id, (cards.material_id_field, density_field)
    )
    material_fields = material_row["fields"]
    if material_fields.get(cards.material_id_field) != material_id:
        raise RuntimeError(
            f"{material_kind} {material_id} card {cards.material_id_field} does not match its identity"
        )
    if (
        density_field == "DENS"
        and "*DENSITY" in material_fields
        and str(material_fields["*DENSITY"]).casefold() != "yes"
    ):
        raise ValueError(f"{material_kind} {material_id} has no explicit density")
    density = features._number(
        material_fields.get(density_field), f"target {material_kind} {density_field}"
    )
    return prop, {
        "property": property_row,
        "material": material_row,
        "material_id": material_id,
        "property_kind": property_kind,
        "material_kind": material_kind,
        "density": density,
        "density_field": density_field,
    }


def _native_membership(base, mesh, deck, face_ids, maximum):
    records = []
    face_entities = {}
    shell_total = 0
    for face_id in face_ids:
        face, _reference = catalog._get_entity(base, deck, "FACE", face_id)
        face_entities[face_id] = face
        macro = base.GetFaceMacro(face)
        if macro is None:
            raise RuntimeError(f"FACE {face_id} has no readable macro")
        macro_reference = catalog._entity_reference(base, deck, macro, "FACE")
        raw_faces = base.GetFacesOfMacros([macro])
        if type(raw_faces) not in (list, tuple):
            raise RuntimeError("GetFacesOfMacros did not return an entity list")
        macro_face_ids = sorted(
            catalog._entity_reference(base, deck, entity, "FACE")["id"]
            for entity in raw_faces
        )
        if face_id not in macro_face_ids or macro_reference["id"] not in macro_face_ids:
            raise RuntimeError("CAD FACE and macro membership identity could not be verified")
        shells = mesh.GetMacroShells([macro])
        if type(shells) is int and shells == 0:
            shells = []
        if type(shells) not in (list, tuple):
            raise RuntimeError("GetMacroShells did not return an entity list")
        shell_kind = native._shell_kind(deck)
        shell_ids = sorted(
            catalog._entity_reference(base, deck, entity, shell_kind)["id"]
            for entity in shells
        )
        shell_total += len(shell_ids)
        if shell_total > maximum:
            raise ValueError(f"CAD membership exceeds {maximum} SHELL occurrences")
        unique_face = macro_face_ids == [face_id]
        shell_rows = (
            native._read_elements(
                base, deck, "SHELL", shell_ids, {"CQUAD4", "CTRIA3"}
            )
            if unique_face else []
        )
        area = native._finite(base.GetFaceArea(face), f"FACE {face_id} CAD area")
        if area <= 0:
            raise RuntimeError(f"FACE {face_id} CAD area is unavailable or nonpositive")
        records.append({
            "face_id": face_id,
            "macro_face_ids": macro_face_ids,
            "macro_id": macro_reference["id"],
            "macro_shell_ids": shell_ids,
            "shells": shell_rows,
            "declared_shell_count": len(shell_ids),
            "shell_count_origin": "complete_GetMacroShells_return",
            "cad_area": area,
            "area_is_continuous_CAD_certificate": False,
            "membership_complete": unique_face and bool(shell_ids),
            "membership_origin": (
                "native_GetMacroShells_single_FACE"
                if unique_face else "ambiguous_multi_FACE_macro"
            ),
        })
    return records, face_entities


def membership(base, mesh, constants, deck, face_ids):
    if native._node_kind(deck) == "GRID":
        return structured_boundary.capture_membership(
            base, mesh, constants, deck, face_ids
        )
    return _native_membership(base, mesh, deck, face_ids, 5000)


def _fill_diagnosis(volumes):
    """Classify already captured MapBlock evidence without native writes."""
    selected_count = len(volumes)
    geometry_candidates = []
    native_states = []
    support_rows = []

    for volume in volumes:
        caps = volume.get("caps") or {}
        master = list(caps.get("master") or ())
        slave = list(caps.get("slave") or ())
        rounds = list(caps.get("round") or ())
        flattened = master + slave + rounds
        complete = (
            volume.get("caps_match_complete_boundary") is True
            and bool(master)
            and bool(slave)
            and bool(rounds)
            and len(flattened) == len(set(flattened))
            and sorted(flattened) == sorted(volume.get("face_ids") or ())
        )
        if not complete:
            shape = "unsupported_shape"
        elif len(master) == 1 and len(slave) == 1 and len(rounds) == 4:
            shape = "single_face_sweep_candidate"
        elif len(master) > 1 or len(slave) > 1:
            shape = "composite_caps_candidate"
        else:
            shape = "unsupported_shape"

        fields = (volume.get("card") or {}).get("fields") or {}
        native_reasons = []
        if volume.get("native_mapping_status") == "native_non_mappable":
            native_reasons.append("NATIVE_CAPS_NON_MAPPABLE")
        elif (
            volume.get("native_mapping_status") != "native_ready"
            or not complete
        ):
            native_reasons.append("NATIVE_CAPS_INCOMPLETE")
        if fields.get("State") != "Ready to Mesh":
            native_reasons.append("VOLUME_NOT_READY")
        if fields.get("Status") != "Unmeshed" or (volume.get("solid_ids") or []):
            native_reasons.append("VOLUME_ALREADY_MESHED")
        if fields.get("Frozen") != "NO":
            native_reasons.append("VOLUME_FROZEN")
        if volume.get("face_mesh_membership_complete") is not True:
            native_reasons.append("BOUNDARY_FACE_MEMBERSHIP_INCOMPLETE")

        geometry_candidates.append({
            "volume_id": volume.get("volume_id"),
            "kind": shape,
            "origin": "native_cap_group_cardinality_only",
            "cap_face_counts": {
                "master": len(master),
                "slave": len(slave),
                "round": len(rounds),
                "boundary": len(volume.get("face_ids") or ()),
            },
            "engineering_applicability_proven": False,
            "continuous_CAD_coverage_proven": False,
        })
        native_states.append({
            "volume_id": volume.get("volume_id"),
            "caps": {
                "master": master,
                "slave": slave,
                "round": rounds,
            },
            "caps_match_complete_boundary": bool(complete),
            "native_mapping_status": volume.get("native_mapping_status"),
            "state": fields.get("State"),
            "status": fields.get("Status"),
            "frozen": fields.get("Frozen"),
            "face_mesh_membership_complete": bool(
                volume.get("face_mesh_membership_complete")
            ),
            "solid_count": len(volume.get("solid_ids") or ()),
        })

        if native_reasons:
            status = "native_state_rejected"
            routes = []
            route_reasons = []
        elif shape == "single_face_sweep_candidate":
            status = "candidate"
            routes = [
                "ansa_mesh_map_block_fill:volume_id"
                if selected_count == 1
                else "ansa_mesh_map_block_fill:volume_ids"
            ]
            route_reasons = []
        elif (shape == "composite_caps_candidate" and selected_count == 1
              and len(master) == len(slave) and 10 <= len(flattened) <= 16):
            status = "candidate"
            routes = ["ansa_mesh_map_block_fill:volume_id"]
            route_reasons = ["COMPOSITE_TRANSLATION_AND_LATTICE_PREFLIGHT_REQUIRED"]
        elif shape == "composite_caps_candidate" and selected_count == 4:
            status = "specialized_route_candidate"
            routes = [
                "ansa_mesh_map_block_fill:volume_ids+annular_options"
            ]
            route_reasons = ["ANNULAR_OPTIONS_AND_SCOPE_PREFLIGHT_REQUIRED"]
        elif shape == "composite_caps_candidate":
            status = "specialized_route_out_of_scope"
            routes = []
            route_reasons = ["OUTSIDE_SINGLE_TILED_OR_FOUR_VOLUME_ANNULAR_SCOPE"]
        else:
            status = "unsupported_shape"
            routes = []
            route_reasons = []

        support_rows.append({
            "volume_id": volume.get("volume_id"),
            "shape": shape,
            "status": status,
            "native_state_reason_codes": native_reasons,
            "shape_reason_codes": (
                ["UNSUPPORTED_CAP_SHAPE"]
                if shape == "unsupported_shape"
                else []
            ),
            "route_reason_codes": route_reasons,
            "route_candidates": routes,
            "route_requirements": (
                [
                    "select every current model VOLUME",
                    "confirm annular geometry and a compatible shell boundary",
                    "provide explicit annular_options",
                    "run the existing plan/apply preflight",
                ]
                if status == "specialized_route_candidate"
                else []
            ),
            "writes_model": False,
            "preflight_required": True,
            "preflight_evaluated": False,
        })

    route_candidates = sorted({
        route
        for row in support_rows
        for route in row["route_candidates"]
    })
    summary = {
        "selected_volume_count": selected_count,
        "single_face_sweep_candidate_count": sum(
            row["kind"] == "single_face_sweep_candidate"
            for row in geometry_candidates
        ),
        "composite_caps_candidate_count": sum(
            row["kind"] == "composite_caps_candidate"
            for row in geometry_candidates
        ),
        "unsupported_shape_count": sum(
            row["kind"] == "unsupported_shape"
            for row in geometry_candidates
        ),
        "native_state_rejected_count": sum(
            bool(row["native_state_reason_codes"])
            for row in support_rows
        ),
        "route_candidates": route_candidates,
        "writes_model": False,
        "preflight_evaluated": False,
    }
    return {
        "schema_version": 1,
        "read_only": True,
        "source": "already_captured_mapblock_fields",
        "geometry_candidates": geometry_candidates,
        "native_caps_state": native_states,
        "fill_support": support_rows,
        "summary": summary,
        "limitations": [
            "Geometry candidates use native cap group cardinality only.",
            "Candidate routes do not authorize a write and still require the existing plan/apply preflight.",
            "Composite caps are not blanket-rejected; the four-VOLUME annular route remains a specialized candidate.",
        ],
    }


def capture(state, base, mesh, constants, deck, volume_ids):
    state.assert_main()
    native._check_structured_deck(constants, deck)
    ids = sorted(native._id_list(volume_ids, "volume_ids", 20))
    if base.CurrentDeck() != deck:
        raise ValueError("requested deck must be active")
    volumes, all_faces = [], set()
    for ident in ids:
        volume, ref = catalog._get_entity(base, deck, "VOLUME", ident)
        card = guards._read_full_card(base, deck, volume, ref, "Map Block VOLUME", omit_derived=False)
        fields = card["fields"]
        if fields.get("Type") != "Map Block":
            raise ValueError("inspect accepts existing native Map Block VOLUMEs only")
        if any(name not in fields for name in ("State", "Status", "PID")):
            raise ValueError("Map Block state/status/property fields are unavailable")
        boundary = _references(base, deck, mesh.GetVolumeBoundary(volume), "native volume boundary", 100)
        faces = _references(base, deck, base.CollectEntities(deck, volume, "FACE"), "native volume FACEs", 100)
        if not faces or faces != boundary:
            raise ValueError("native Map Block FACE and boundary membership differ or are empty")
        caps_raw = mesh.GetMapVolumeBoundaries(volume)
        if type(caps_raw) is not dict or set(caps_raw) != {"master", "slave", "round"}:
            raise ValueError("native Map Block cap readback is unavailable")
        caps = {k: _references(base, deck, caps_raw[k], "native Map Block " + k, 100) for k in ("master", "slave", "round")}
        flattened = [i for values in caps.values() for i in values]
        complete = (all(caps.values()) and len(flattened) == len(set(flattened)) and sorted(flattened) == faces)
        native_state = fields["State"]
        status = ("native_non_mappable" if native_state == "Non Mappable" else
                  "native_ready" if native_state == "Ready to Mesh" and complete else "incomplete")
        part = base.GetEntityPart(volume)
        if part is None:
            raise ValueError("Map Block VOLUME requires Part ownership")
        all_faces.update(faces)
        if len(all_faces) > 100:
            raise ValueError("combined Map Block boundary exceeds 100 FACE")
        volumes.append({"volume_id": ident, "card": card, "part_id": part._id,
                        "face_ids": faces, "caps": caps, "caps_match_complete_boundary": bool(complete),
                        "native_mapping_status": status, "usable_for_mutation": False})
    face_ids = sorted(all_faces)
    membership_rows, _ = membership(base, mesh, constants, deck, face_ids)
    # Include every macro member in the fingerprint even when per-FACE attribution
    # is ambiguous. Never assign a multi-FACE macro's SHELLs to each FACE.
    shell_ids = sorted({i for row in membership_rows for i in row["macro_shell_ids"]})
    if len(shell_ids) > 5000:
        raise ValueError("Map Block inspection exceeds 5000 boundary SHELLs")
    elements = native._read_elements(base, deck, "SHELL", shell_ids, {"CQUAD4", "CTRIA3"})
    node_ids = sorted({i for row in elements for i in row["nodes"]})
    if len(node_ids) > 10000:
        raise ValueError("Map Block inspection exceeds 10000 boundary nodes")
    nodes = native._read_grids(base, deck, node_ids)
    by_face = {row["face_id"]: row for row in membership_rows}
    for row in volumes:
        row["face_mesh_membership_complete"] = all(by_face[i]["membership_complete"] for i in row["face_ids"])
        row["surface_shell_ids"] = sorted({i for f in row["face_ids"] for i in by_face[f]["macro_shell_ids"]})
    witness, _ = features._witness(state, base, deck, {"face_ids": face_ids, "curve_ids": []},
                                  {"scoped_export_calls": 0}, face_limit=100, all_active_decks=True)
    body = {"deck": deck, "volume_ids": ids, "feature_context": features._context(state, base, deck),
            "volumes": volumes, "face_membership": membership_rows,
            "surface_mesh": {"nodes": nodes, "elements": elements}, "cad_witness": witness}
    if len(guards._encoded(body)) > 8*1024*1024:
        raise ValueError("Map Block inspection exceeds 8 MiB evidence budget")
    diagnosis = _fill_diagnosis(volumes)
    summary = {"volume_count": len(volumes), "native_ready_count": sum(v["native_mapping_status"] == "native_ready" for v in volumes),
               "native_non_mappable_count": sum(v["native_mapping_status"] == "native_non_mappable" for v in volumes),
               "incomplete_count": sum(v["native_mapping_status"] == "incomplete" for v in volumes),
               "face_count": len(face_ids), "surface_shell_count": len(shell_ids), "surface_node_count": len(nodes),
               "surface_element_types": dict(sorted(Counter(e["type"] for e in elements).items())),
               "fill_support": diagnosis["summary"]}
    return {"status": "inspected", **body, "source_snapshot_sha256": features._hash(body),
            "summary": summary, "fill_diagnosis": diagnosis,
            "usable_for_mutation": False, "continuous_CAD_coverage_proven": False,
            "limitations": ["native Ready to Mesh is an ANSA state, not independent CAD/FE coverage or mesh-quality acceptance",
                            "no SOLID generation, CAD splitting, node projection or quality repair is performed",
                            "full mesh connectivity, coordinates and CAD source are rebound on every evidence page",
                            "the linear single-block contract requires saved FACE-defined Map Block volumes in NASTRAN, LS-DYNA, ABAQUS, ANSYS or OPTISTRUCT"]}


def validate_report(state, base, mesh, constants, deck, kind, result):
    if kind != "mesh_map_block_inspect":
        raise ValueError("Map Block evidence kind mismatch")
    current = capture(state, base, mesh, constants, deck, result["volume_ids"])
    if current["source_snapshot_sha256"] != result.get("source_snapshot_sha256"):
        raise ValueError("Map Block inspection evidence is stale")
