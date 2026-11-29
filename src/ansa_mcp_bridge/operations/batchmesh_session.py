"""Existing Batch Mesh Session parameter reads and controlled updates."""

from __future__ import annotations

import hashlib
import math
import time
from decimal import Decimal, InvalidOperation

from . import _params, entity_catalog as catalog, structured_evidence as evidence
from . import structured_native as native, volume_meshing as volume
from .structured_meshing import _bounded_operation_result


SESSION_TYPE = "BATCH_MESH_SESSION"
PARAMETER_NAMES = (
    "bm_features_handling",
    "existing_mesh_treatment",
    "element_type",
    "target_element_length",
    "macro_perimeters",
    "orientation_definition",
    "recognize_holes_2d",
    "treat_holes_2d",
    "recognize_holes_3d",
    "treat_holes_3d",
    "treat_fillets",
    "treat_chamfers",
    "treat_flanges_2d",
    "treat_stamps",
    "stamps_apply_dm_representation",
    "treat_special_perimeters",
    "rule_hole_2d",
    "treatment_hole_2d",
    "rule_hole_3d",
    "treatment_hole_3d",
    "rule_fillet",
    "treatment_fillet",
    "rule_chamfer",
    "treatment_chamfer",
    "rule_flange_2d",
    "treatment_flange_2d",
    "rule_stamp",
    "treatment_stamp",
    "rule_special_perimeter",
    "treatment_special_perimeter",
)
PARAMETER_NAME_SET = frozenset(PARAMETER_NAMES)
PARAMETER_FAMILIES = ("hole_2d", "hole_3d", "fillet", "chamfer", "flange_2d", "stamp", "special_perimeter")
REPEATED_PARAMETERS = frozenset(
    name for name in PARAMETER_NAMES if name.startswith(("rule_", "treatment_"))
)
MAX_PARAMETER_ITEMS = 128
MAX_HOLE_3D_DIAMETER_RULES = MAX_PARAMETER_ITEMS - 1
HOLE_RULE = "rule_hole_2d"
HOLE_TREATMENT = "treatment_hole_2d"
# Keep the stored name so a Session configured by older clients can be updated.
ROUND_HOLE_TREATMENT_NAME = "mcp_round_hole_nodes"
DIAMETER_TREATMENT_PREFIX = "mcp_round_hole_diameter_"
FLANGE_TREATMENT_PREFIX = "mcp_flange_2d_width_"
SHARP_TREATMENT_NAME = "mcp_sharp_perimeter"
SPECIAL_PERIMETER_REPEATS = frozenset({"zones_number", "separate_angle", "connect_angle"})
ROUND_HOLE_OPTIONS = ("round_hole_nodes", "round_hole_zone_widths", "round_hole_diameter_rules")
CHAMFER_OPTIONS = ("chamfer_off", "chamfer_sharpen", "chamfer_split")
STRUCTURED_OPTIONS = (
    *ROUND_HOLE_OPTIONS, "hole_3d_diameter_rules", "fillet_rows", "flange_2d_rules",
    *CHAMFER_OPTIONS, "stamp_rows", "sharp_perimeter",
)
ROUND_FILTER = {
    "default": "false", "active": "true", "name": "none", "shape": "round",
    "diam_or_size": "none", "size_2": "none", "ratio": "none",
    "eq_diameter": "none", "proximity": "-", "connection": "-",
}
# A custom rule name prevented diameter matches in the ANSA 2026.1 fixture.
STRAIGHT_THROUGH_HOLE_FILTER = {
    "default": "false", "active": "true", "name": "none", "diameter": "none",
    "height": "none", "straight": "true", "blind": "false", "connection": "-",
}


def _hash(value):
    return hashlib.sha256(evidence._encoded(value)).hexdigest()


def _text(value, label):
    if type(value) is not str or not value.strip() or "\n" in value or "\r" in value:
        raise ValueError(f"{label} must be a non-empty single-line string")
    return value


def _parameter_value(name, value):
    if name in REPEATED_PARAMETERS:
        if type(value) is not list:
            raise ValueError(f"{name} must be a list of strings")
        if not value:
            raise ValueError(f"{name} must be a non-empty list of strings")
        if len(value) > MAX_PARAMETER_ITEMS:
            raise ValueError(f"{name} may contain at most {MAX_PARAMETER_ITEMS} items")
        return [_text(item, f"{name}[{index}]") for index, item in enumerate(value)]
    return _text(value, name)


def _parameters(value):
    if type(value) is not dict or not value:
        raise ValueError("parameters must be a non-empty object")
    names = set(value)
    unknown = sorted(names - PARAMETER_NAME_SET)
    if unknown:
        raise ValueError("unsupported Batch Mesh parameter(s): " + ", ".join(unknown))
    unpaired = sorted(
        family
        for family in PARAMETER_FAMILIES
        if (f"rule_{family}" in names) != (f"treatment_{family}" in names)
    )
    if unpaired:
        raise ValueError(
            "rule_*/treatment_* parameters must be submitted as complete pairs: "
            + ", ".join(unpaired)
        )
    clean = {name: _parameter_value(name, value[name]) for name in PARAMETER_NAMES if name in value}
    for family in ("hole_3d", "special_perimeter"):
        if f"rule_{family}" in clean:
            _rule_group(clean, family)
    return clean


def _read_fields(value):
    if type(value) is not list or not value:
        raise ValueError("fields must be a non-empty list of Batch Mesh parameter names")
    if len(value) > len(PARAMETER_NAMES):
        raise ValueError("fields exceeds the Batch Mesh parameter whitelist")
    if any(type(name) is not str for name in value):
        raise ValueError("fields entries must be strings")
    unknown = sorted(set(value) - PARAMETER_NAME_SET)
    if unknown:
        raise ValueError("unsupported Batch Mesh field(s): " + ", ".join(unknown))
    if len(set(value)) != len(value):
        raise ValueError("fields must not contain duplicates")
    return tuple(value)


def _read_native(batchmesh, session, fields):
    read = getattr(batchmesh, "GetSessionParameters", None)
    if not callable(read):
        raise NotImplementedError("ANSA batchmesh.GetSessionParameters is unavailable")
    values = read(session, tuple(fields))
    if type(values) is not dict:
        raise RuntimeError("GetSessionParameters did not return an object")
    missing = [name for name in fields if name not in values]
    if missing:
        raise RuntimeError("GetSessionParameters omitted requested field(s): " + ", ".join(missing))
    result = {}
    for name in fields:
        value = values[name]
        if type(value) is str:
            result[name] = _text(value, "native " + name)
        elif type(value) is list:
            if len(value) > MAX_PARAMETER_ITEMS:
                raise RuntimeError(f"native {name} exceeds {MAX_PARAMETER_ITEMS} items")
            result[name] = [
                _text(item, f"native {name}[{index}]")
                for index, item in enumerate(value)
            ]
        else:
            raise RuntimeError(f"native {name} must be a string or string list")
    return result


def _member_part_ids(base, deck, session, batchmesh):
    get_parts = getattr(batchmesh, "GetPartsFromSession", None)
    if not callable(get_parts):
        raise NotImplementedError("ANSA batchmesh.GetPartsFromSession is unavailable")
    parts = get_parts(session)
    if parts is None:
        raise RuntimeError(
            "GetPartsFromSession returned None; Session member scope is unreadable"
        )
    if type(parts) not in (list, tuple):
        raise RuntimeError("GetPartsFromSession did not return an entity list")
    ids = []
    for part in parts:
        reference = catalog._entity_reference(base, deck, part, "ANSAPART")
        ids.append(reference["id"])
    if len(ids) != len(set(ids)):
        raise RuntimeError("GetPartsFromSession returned duplicate Part IDs")
    return sorted(ids)


def _session_observation(base, deck, batchmesh, session_id):
    session, reference = catalog._get_entity(base, deck, SESSION_TYPE, session_id)
    card = volume._read_full_card(base, deck, session, reference, "Batch Mesh Session")
    members = _member_part_ids(base, deck, session, batchmesh)
    parameters = _read_native(batchmesh, session, PARAMETER_NAMES)
    return {
        "session": session,
        "card": card,
        "member_part_ids": members,
        "parameters": parameters,
    }


def _guard_snapshot(base, deck):
    snapshot = native._capture_scope(base, deck)
    snapshot["entities"] = [
        row for row in snapshot["entities"]
        if row["entity"]["type"] != SESSION_TYPE
    ]
    return snapshot


def _compound_rows(value):
    return [value] if type(value) is str else value


def _compound_fields(parts, *, repeated=frozenset()):
    fields = {}
    for part in parts:
        name, separator, value = part.partition("=")
        name, value = name.strip(), value.strip()
        if not separator or not name or not value:
            raise ValueError("unreadable native Batch Mesh compound field")
        if name in fields and (name not in repeated or fields[name] != value):
            raise ValueError(f"ambiguous native Batch Mesh compound field: {name}")
        fields[name] = value
    return fields


def _rule_group(parameters, family):
    rules = _compound_rows(parameters[f"rule_{family}"])
    treatments = {}
    for row in _compound_rows(parameters[f"treatment_{family}"]):
        reference, *fields = row.split("||")
        reference = reference.strip()
        if not reference.isascii() or not reference.isdecimal() or reference in treatments:
            raise ValueError(f"unreadable native {family} Treatment ID")
        repeated = SPECIAL_PERIMETER_REPEATS if family == "special_perimeter" else frozenset()
        treatments[reference] = (_compound_fields(fields, repeated=repeated), row)
    bound_rules = []
    for row in rules:
        fields = _compound_fields(row.split("||"))
        reference = fields.pop("treatment", None)
        if reference not in treatments:
            raise ValueError(f"unresolved native {family} rule Treatment reference")
        bound_rules.append((reference, fields, row))
    return bound_rules, treatments


def _compound_line(fields):
    return " || ".join(f"{name} = {value}" for name, value in fields.items())


def _new_hole_treatment(name):
    return {
        "name": name, "defeaturing": "false", "defeaturing_option": "fill",
        "nodes_number": "true", "number_value": "auto", "nodes_distribution": "circular segment",
        "zones": "false", "zones_option": "specific", "specific_zones": "none",
        "target_diam_or_size": "false", "target_diam_or_size_value": "none",
    }


def _edit_hole_treatment(fields, node_count, zone_widths):
    if node_count is not None:
        fields.update(nodes_number="true", number_value=str(node_count), nodes_distribution="circular segment")
    if zone_widths is not None:
        fields.update(
            zones="true", zones_option="specific",
            specific_zones=",".join(f"width = {width}" for width in zone_widths),
        )


def _round_hole_parameters(parameters, node_count=None, zone_widths=None):
    rules, treatments = _rule_group(parameters, "hole_2d")
    owned = [
        key for key, (fields, _row) in treatments.items()
        if fields.get("name") == ROUND_HOLE_TREATMENT_NAME
    ]
    rule_rows = [row for _key, _fields, row in rules]
    if owned:
        references = [index for index, (key, _fields, _row) in enumerate(rules) if key == owned[0]]
        if len(owned) != 1 or len(references) != 1 or rules[references[0]][1] != ROUND_FILTER:
            raise ValueError("existing MCP round-hole Treatment has ambiguous or changed references")
        reference = owned[0]
        fields = dict(treatments[reference][0])
    else:
        reference = str(max((int(key) for key in treatments), default=0) + 1)
        # Keep existing diameter-specific rules ahead of the unfiltered Round rule.
        first_other = next((i for i, (key, _, _) in enumerate(rules)
                            if not _is_diameter_treatment(treatments[key][0])), len(rules))
        rule_rows.insert(first_other, _compound_line({**ROUND_FILTER, "treatment": reference}))
        fields = _new_hole_treatment(ROUND_HOLE_TREATMENT_NAME)
    _edit_hole_treatment(fields, node_count, zone_widths)
    treatment = f"{reference} || {_compound_line(fields)}"
    treatments[reference] = (fields, treatment)
    return {HOLE_RULE: rule_rows, HOLE_TREATMENT: [row for _fields, row in treatments.values()]}


def _is_diameter_treatment(fields):
    return _has_numbered_name(fields, DIAMETER_TREATMENT_PREFIX)


def _has_numbered_name(fields, prefix):
    name = fields.get("name", "")
    return name.startswith(prefix) and name[len(prefix):].isdecimal()


def _diameter_parameters(parameters, tiers):
    rules, treatments = _rule_group(parameters, "hole_2d")
    managed = {key for key, (fields, _) in treatments.items() if _is_diameter_treatment(fields)}
    for key in managed:
        linked = [fields for reference, fields, _ in rules if reference == key]
        if len(linked) != 1 or linked[0].get("default") != "false" or linked[0].get("shape", "").casefold() != "round":
            raise ValueError("existing MCP diameter Treatment has ambiguous or changed references")
    rule_rows = []
    treatment_rows = []
    next_reference = max((int(key) for key in treatments), default=0) + 1
    for index, tier in enumerate(tiers):
        reference = str(next_reference + index)
        lower = format(Decimal(str(tier["min_diameter"])), "f")
        upper = format(Decimal(str(tier["max_diameter"])), "f")
        rule = {**ROUND_FILTER, "shape": "Round", "diam_or_size": f"{lower}-{upper}", "treatment": reference}
        fields = _new_hole_treatment(f"{DIAMETER_TREATMENT_PREFIX}{index + 1}")
        _edit_hole_treatment(fields, tier["nodes"], tier.get("zone_widths"))
        rule_rows.append(_compound_line(rule))
        treatment_rows.append(f"{reference} || {_compound_line(fields)}")
    rule_rows.extend(row for ref, _, row in rules if ref not in managed)
    treatment_rows.extend(row for ref, (_, row) in treatments.items() if ref not in managed)
    return {HOLE_RULE: rule_rows, HOLE_TREATMENT: treatment_rows}


def _hole_3d_range(value):
    bounds = value.split("-")
    if len(bounds) != 2:
        return None
    try:
        lower, upper = (Decimal(bound.strip()) for bound in bounds)
    except InvalidOperation:
        return None
    if lower.is_finite() and upper.is_finite() and 0 <= lower < upper:
        return lower, upper
    return None


def _hole_3d_straight_through_range(fields):
    if any(fields.get(key) != value for key, value in STRAIGHT_THROUGH_HOLE_FILTER.items() if key != "diameter"):
        return None
    return _hole_3d_range(fields.get("diameter", ""))


def _hole_3d_parameters(parameters, tiers):
    rules, treatments = _rule_group(parameters, "hole_3d")
    if sum(fields.get("default") == "true" for _ref, fields, _row in rules) != 1:
        raise ValueError("Holes 3D requires one readable native Default rule")
    requested_ranges = [
        (Decimal(str(tier["min_diameter"])), Decimal(str(tier["max_diameter"])))
        for tier in tiers
    ]
    requested_range_set = set(requested_ranges)
    if len(requested_range_set) != len(requested_ranges):
        raise ValueError("hole_3d_diameter_rules must not repeat a diameter range")

    retained_rules = []
    replaced = {}
    for reference, fields, row in rules:
        bounds = _hole_3d_straight_through_range(fields)
        if bounds not in requested_range_set:
            retained_rules.append((reference, row))
            continue
        if bounds in replaced:
            raise ValueError("multiple existing Holes 3D rules have the same diameter range")
        replaced[bounds] = reference

    retained_refs = {reference for reference, _row in retained_rules}
    discard = set(replaced.values()) - retained_refs
    retained_treatment_rows = [row for ref, (_, row) in treatments.items() if ref not in discard]
    if len(tiers) + max(len(retained_rules), len(retained_treatment_rows)) > MAX_PARAMETER_ITEMS:
        raise ValueError("Holes 3D diameter tiers exceed the capacity remaining after retained native rules and Treatments")
    next_reference = max(int(reference) for reference in treatments) + 1
    rule_rows, treatment_rows = [], []
    for offset, (tier, (lower, upper)) in enumerate(zip(tiers, requested_ranges)):
        reference = str(next_reference + offset)
        rule_rows.append(_compound_line({
            **STRAIGHT_THROUGH_HOLE_FILTER,
            "diameter": f"{lower:f}-{upper:f}",
            "treatment": reference,
        }))
        fields = {
            "defeaturing": "false", "defeaturing_option": "fill",
            "length_flag": "false", "length_value": "none",
            "nodes_number": "true", "number_value": str(tier["nodes"]),
            "zones": "false", "zones_option": "specific", "specific_zones": "none",
        }
        if tier.get("zone_widths"):
            fields.update(zones="true", specific_zones=",".join(f"width = {w}" for w in tier["zone_widths"]))
        treatment_rows.append(f"{reference} || {_compound_line(fields)}")

    rule_rows.extend(row for _ref, row in retained_rules)
    treatment_rows.extend(retained_treatment_rows)
    return {"rule_hole_3d": rule_rows, "treatment_hole_3d": treatment_rows}


def _default_rule_parameters(parameters, family, updates):
    rules, treatments = _rule_group(parameters, family)
    defaults = [index for index, (_, fields, _) in enumerate(rules) if fields.get("default") == "true"]
    if len(defaults) != 1:
        raise ValueError(f"{family} requires one readable native Default rule")
    index = defaults[0]
    reference, rule, _ = rules[index]
    fields = dict(treatments[reference][0])
    rule_rows = [row for _, _, row in rules]
    if sum(key == reference for key, _, _ in rules) > 1:
        reference = str(max(int(key) for key in treatments) + 1)
    rule_rows[index] = _compound_line({**rule, "active": "true", "treatment": reference})
    fields.update(updates)
    treatments[reference] = (fields, f"{reference} || {_compound_line(fields)}")
    return {f"rule_{family}": rule_rows, f"treatment_{family}": [row for _, row in treatments.values()]}


def _fixed_rows_parameters(parameters, family, rows):
    return _default_rule_parameters(parameters, family, {
        "defeaturing": "false", "rows": "true", "rows_option": "specific", "rows_number": str(rows),
        "even_rows": "false",
    })


def _flange_parameters(parameters, requests):
    rules, treatments = _rule_group(parameters, "flange_2d")
    managed = {key for key, (fields, _) in treatments.items() if _has_numbered_name(fields, FLANGE_TREATMENT_PREFIX)}
    for key in managed:
        linked = [fields for reference, fields, _ in rules if reference == key]
        if len(linked) != 1 or linked[0].get("default") != "false" or linked[0].get("width") in {None, "none"}:
            raise ValueError("existing MCP flange Treatment has ambiguous or changed references")

    rule_rows = []
    treatment_rows = []
    next_reference = max(int(ref) for ref in treatments) + 1
    for index, request in enumerate(requests):
        reference = str(next_reference + index)
        low = format(Decimal(str(request["min_width"])), "f")
        high = format(Decimal(str(request["max_width"])), "f")
        rule_rows.append(_compound_line({
            "default": "false", "active": "true", "name": "none", "width": f"{low}-{high}",
            "proximity": "none", "connections": "-", "treatment": reference,
        }))
        rows = request.get("rows")
        target = request.get("target_length")
        fields = {
            "name": f"{FLANGE_TREATMENT_PREFIX}{index + 1}",
            "length": "true" if target is not None else "false",
            "length_value": str(target) if target is not None else "none",
            "rows": "true", "rows_option": "number" if rows is not None else "off",
            "rows_number": str(rows) if rows is not None else "none",
        }
        treatment_rows.append(f"{reference} || {_compound_line(fields)}")
    rule_rows.extend(row for ref, _, row in rules if ref not in managed)
    treatment_rows.extend(row for ref, (_, row) in treatments.items() if ref not in managed)
    return {"rule_flange_2d": rule_rows, "treatment_flange_2d": treatment_rows}


def _sharp_perimeter_parameters(parameters, request):
    rules, treatments = _rule_group(parameters, "special_perimeter")
    owned = [key for key, (fields, _) in treatments.items() if fields.get("name") == SHARP_TREATMENT_NAME]
    sharp_filter = {"default": "false", "active": "true", "name": "none", "type": "Sharp",
                    "convexity": "none", "angle": "none", "length": "none"}
    if owned:
        linked = [fields for key, fields, _ in rules if key in owned]
        if len(owned) != 1 or linked != [sharp_filter]:
            raise ValueError("existing MCP sharp-perimeter Treatment has ambiguous or changed references")
        reference = owned[0]
        template = treatments[reference][1]
    else:
        defaults = [key for key, fields, _ in rules if fields.get("default") == "true"]
        if len(defaults) != 1:
            raise ValueError("sharp_perimeter requires one readable native Default rule")
        reference = str(max(int(key) for key in treatments) + 1)
        template = treatments[defaults[0]][1]

    changes = {"name": SHARP_TREATMENT_NAME, "join": "false", "join_option": "off", "cut_faces_on_zones": "false"}
    if "max_length" in request:
        changes.update(distribution="true", spacing_option="max. target length", number_or_length=str(request["max_length"]))
    elif "freeze_spacing" in request:
        changes.update(distribution="true", spacing_option="freeze", number_or_length="none")
    elif not owned:
        changes.update(distribution="true", spacing_option="auto", number_or_length="none")
    if "zones" in request:
        zones = request["zones"]
        changes.update(zones="true", zones_type="anisotropic", first_height_option="Absolute first height",
                       first_height_value=str(zones["first_height"]), growth_factor=str(zones["growth_factor"]),
                       zones_number_flag="true", zones_number=str(zones["layers"]), max_aspect_flag="false",
                       constant_height_zones_flag="false", elements_type="quad")
    elif not owned:
        changes["zones"] = "false"

    treatment = [reference]
    existing_fields = set()
    for token in template.split("||")[1:]:
        field = token.partition("=")[0].strip()
        existing_fields.add(field)
        treatment.append(f"{field} = {changes[field]}" if field in changes else token.strip())
    treatment.extend(f"{field} = {value}" for field, value in changes.items() if field not in existing_fields)
    rule_rows = [_compound_line({**sharp_filter, "treatment": reference})]
    rule_rows.extend(row for key, _, row in rules if key != reference)
    treatment_rows = [" || ".join(treatment)]
    treatment_rows.extend(row for key, (_, row) in treatments.items() if key != reference)
    return {"rule_special_perimeter": rule_rows, "treatment_special_perimeter": treatment_rows}


def _rule_group_binding(parameters, family):
    # ANSA may renumber Treatment IDs on assignment. The rule order and the
    # Treatment contents reached by each reference carry the setting semantics.
    rules, treatments = _rule_group(parameters, family)
    references = {}

    def fields_for(reference):
        fields = treatments[reference][0]
        # ANSA can repeat these values in its export and getter. First occurrence
        # order and identical repeated values are required for special perimeters.
        return tuple(fields.items()) if family == "special_perimeter" else fields

    ordered_rules = [
        (fields, references.setdefault(reference, len(references)), fields_for(reference))
        for reference, fields, _row in rules
    ]
    unused_treatments = sorted(
        tuple(sorted(fields.items()))
        for reference, (fields, _row) in treatments.items() if reference not in references
    )
    return ordered_rules, unused_treatments


def _prepare(state, base, batchmesh, clean):
    deck = catalog._deck(base, clean)
    context = volume._execution_context(state, deck)
    observed = _session_observation(base, deck, batchmesh, clean["session_id"])
    requested = dict(clean["parameters"])
    if "round_hole_diameter_rules" in clean:
        requested.update(_diameter_parameters(observed["parameters"], clean["round_hole_diameter_rules"]), treat_holes_2d="true")
    if "round_hole_nodes" in clean or "round_hole_zone_widths" in clean:
        requested.update(_round_hole_parameters(
            observed["parameters"], clean.get("round_hole_nodes"), clean.get("round_hole_zone_widths"),
        ), treat_holes_2d="true")
    if "hole_3d_diameter_rules" in clean:
        requested.update(_hole_3d_parameters(observed["parameters"], clean["hole_3d_diameter_rules"]),
                         recognize_holes_3d="false", treat_holes_3d="true")
    if "fillet_rows" in clean:
        requested.update(_fixed_rows_parameters(observed["parameters"], "fillet", clean["fillet_rows"]), treat_fillets="true")
    if "flange_2d_rules" in clean:
        requested.update(_flange_parameters(observed["parameters"], clean["flange_2d_rules"]), treat_flanges_2d="true")
    chamfer_option = next((key for key in CHAMFER_OPTIONS if key in clean), None)
    if chamfer_option is not None:
        requested.update(_default_rule_parameters(observed["parameters"], "chamfer", {
            "defeaturing": "true", "defeaturing_option": chamfer_option.removeprefix("chamfer_"),
        }), treat_chamfers="true")
    if "stamp_rows" in clean:
        requested.update(_fixed_rows_parameters(observed["parameters"], "stamp", clean["stamp_rows"]),
                         treat_stamps="true", stamps_apply_dm_representation="off")
    if "sharp_perimeter" in clean:
        requested.update(_sharp_perimeter_parameters(observed["parameters"], clean["sharp_perimeter"]),
                         treat_special_perimeters="true")
    requested = _parameters(requested)
    guard = _guard_snapshot(base, deck)
    request = {"session_id": clean["session_id"], "parameters": requested}
    binding = {
        "request": request,
        "context": context,
        "session_card": observed["card"],
        "member_part_ids": observed["member_part_ids"],
        "original_parameters": observed["parameters"],
        "model_scope_sha256": _hash(guard),
    }
    return {
        **observed,
        "guard": guard,
        "context": context,
        "requested_parameters": requested,
        "plan_sha256": _hash(binding),
    }


def _semantic(value, expected):
    if type(expected) is list:
        if type(value) is str:
            return [value]
        if type(value) is list:
            return value
    elif type(expected) is str:
        if type(value) is str:
            return value
        if type(value) is list and len(value) == 1:
            return value[0]
    return value


def _full_values_equal(left, right):
    return _semantic(right, left) == left


def _node_count(value):
    if value != "auto" and (type(value) is not int or value < 3):
        raise ValueError("round-hole nodes must be 'auto' or an integer of at least 3")
    return value


def _zone_widths(widths):
    if (type(widths) is not list or not 1 <= len(widths) <= MAX_PARAMETER_ITEMS or any(
        type(width) not in (int, float) or not math.isfinite(width) or width <= 0 for width in widths
    )):
        raise ValueError("round-hole zone widths must contain 1–128 finite positive widths")
    return [float(width) for width in widths]


def _diameter_rules(value, label="round_hole_diameter_rules", *, max_items=MAX_PARAMETER_ITEMS):
    if type(value) is not list or not 1 <= len(value) <= max_items:
        raise ValueError(f"{label} must contain 1–{max_items} ordered rules")
    result = []
    for rule in value:
        _params(rule, ("min_diameter", "max_diameter", "nodes"), ("zone_widths",))
        lower, upper = rule["min_diameter"], rule["max_diameter"]
        if (any(type(size) not in (int, float) or not math.isfinite(size) for size in (lower, upper))
                or not 0 <= lower < upper):
            raise ValueError("diameter range requires finite model lengths with 0 <= min_diameter < max_diameter")
        clean = {"min_diameter": float(lower), "max_diameter": float(upper), "nodes": _node_count(rule["nodes"])}
        if "zone_widths" in rule:
            clean["zone_widths"] = _zone_widths(rule["zone_widths"])
        result.append(clean)
    return result


def _flange_rules(value):
    if type(value) is not list or not 1 <= len(value) <= MAX_PARAMETER_ITEMS:
        raise ValueError("flange_2d_rules must contain 1–128 ordered rules")
    result = []
    for rule in value:
        _params(rule, ("min_width", "max_width"), ("rows", "target_length"))
        low, high = rule["min_width"], rule["max_width"]
        if any(type(n) not in (int, float) or not math.isfinite(n) for n in (low, high)) or not 0 <= low < high:
            raise ValueError("flange width requires finite model lengths with 0 <= min_width < max_width")
        clean = {"min_width": float(low), "max_width": float(high)}
        controls = rule.keys() & {"rows", "target_length"}
        if len(controls) != 1:
            raise ValueError("each flange rule requires exactly one of rows or target_length")
        if "rows" in controls:
            clean["rows"] = catalog._positive_int(rule["rows"], "rows")
        else:
            length = rule["target_length"]
            if type(length) not in (int, float) or not math.isfinite(length) or length <= 0:
                raise ValueError("flange target_length must be finite and positive")
            clean["target_length"] = float(length)
        result.append(clean)
    return result


def _sharp_perimeter_request(value):
    _params(value, (), ("max_length", "freeze_spacing", "zones"))
    if not value:
        raise ValueError("sharp_perimeter requires max_length, freeze_spacing or zones")
    clean = {}
    if "freeze_spacing" in value:
        if value["freeze_spacing"] is not True or "max_length" in value:
            raise ValueError("freeze_spacing must be true and cannot be combined with max_length")
        clean["freeze_spacing"] = True
    if "max_length" in value:
        length = value["max_length"]
        if type(length) not in (int, float) or not math.isfinite(length) or length <= 0:
            raise ValueError("sharp-perimeter max_length must be finite and positive")
        clean["max_length"] = float(length)
    if "zones" in value:
        zones = value["zones"]
        _params(zones, ("first_height", "growth_factor", "layers"))
        first, growth = zones["first_height"], zones["growth_factor"]
        if (any(type(n) not in (int, float) or not math.isfinite(n) for n in (first, growth))
                or first <= 0 or growth < 1):
            raise ValueError("sharp-perimeter zones require a positive first height and growth factor of at least 1")
        clean["zones"] = {"first_height": float(first), "growth_factor": float(growth),
                          "layers": catalog._positive_int(zones["layers"], "layers")}
    return clean


def _audit(prepared, after, requested, *, structured_rules=False):
    errors = []
    requested_readback = {}
    families = PARAMETER_FAMILIES if structured_rules else tuple(
        family for family in ("hole_3d", "special_perimeter") if f"rule_{family}" in requested
    )
    compound_names = {f"{kind}_{family}" for family in families for kind in ("rule", "treatment")}
    for name, expected in requested.items():
        actual = after["parameters"].get(name)
        requested_readback[name] = actual
        if name not in compound_names and _semantic(actual, expected) != expected:
            errors.append(f"{name} readback differs from the requested value")

    for family in families:
        names = (f"rule_{family}", f"treatment_{family}")
        source = requested if names[0] in requested else prepared["parameters"]
        if all(_full_values_equal(source[name], after["parameters"][name]) for name in names):
            continue
        if _rule_group_binding(after["parameters"], family) != _rule_group_binding(source, family):
            if names[0] in requested:
                errors.append(f"{family} rule/Treatment readback differs from the requested value")
            else:
                errors.append(f"unrequested rule/Treatment changed: {family}")

    for name, original in prepared["parameters"].items():
        if name in requested or name in compound_names:
            continue
        if not _full_values_equal(original, after["parameters"].get(name)):
            errors.append(f"unrequested parameter changed: {name}")

    before_fields = prepared["card"]["fields"]
    after_fields = after["card"]["fields"]
    if prepared["card"]["card_fields"] != after["card"]["card_fields"]:
        errors.append("Batch Mesh Session card field set changed")
    else:
        for name in prepared["card"]["card_fields"]:
            if before_fields.get(name) != after_fields.get(name) and name not in requested:
                errors.append(f"Batch Mesh Session card field changed: {name}")

    if prepared["member_part_ids"] != after["member_part_ids"]:
        errors.append("Batch Mesh Session member Part IDs changed")
    outside_unchanged = prepared["guard"] == after["guard"]
    if not outside_unchanged:
        errors.append("CAD/FE or other non-session model entities changed")
    return {
        "errors": errors,
        "requested_readback": requested_readback,
        "member_part_ids_after": after["member_part_ids"],
        "session_card_after": after["card"],
        "outside_session_unchanged": outside_unchanged,
    }


def _apply_prepared(
    state,
    base,
    deck,
    batchmesh,
    constants,
    prepared,
    requested,
    clean,
    params,
    *,
    structured_rules=False,
    prepared_verified=False,
    backup_receipt=None,
    timings=None,
):
    """Apply one Session parameter plan with optional shared backup evidence."""
    started = time.monotonic()
    result = {
        "ok": False,
        "mode": "apply",
        "read_only": False,
        "api_called": False,
        "possible_effects": False,
        "recovery_required": False,
        "parameters_verified": False,
        "scope_verified": False,
        "context_verified": False,
        "plan_sha256": prepared["plan_sha256"],
        "session_id": clean["session_id"],
        "requested_parameters": requested,
        "original_parameters": prepared["parameters"],
        "member_part_ids_before": prepared["member_part_ids"],
        "native_return": None,
        "errors": [],
        "mesh_generated": False,
        "engineering_validation": "not_evaluated",
    }
    if timings is not None:
        result["timings_ms"] = timings
    backup_path = params.get("backup_path")
    try:
        volume._same_context(state, deck, prepared["context"])
        if prepared_verified:
            if backup_receipt is None:
                raise ValueError("shared verified backup evidence is incomplete")
            result["backup"] = backup_receipt
        else:
            backup_started = time.monotonic()
            try:
                backup_path, current_path, fingerprint = native._backup_preflight(base, params)
                result["backup"] = native._verify_backup(
                    base, constants, backup_path, current_path, fingerprint
                )
            finally:
                if timings is not None:
                    timings["backup"] = round((time.monotonic() - backup_started) * 1000.0, 3)
            result["possible_effects"] = True
            after_backup = _prepare(state, base, batchmesh, clean)
            if after_backup["plan_sha256"] != prepared["plan_sha256"]:
                raise RuntimeError("Batch Mesh Session preconditions changed after backup")
            prepared = after_backup
            volume._same_context(state, deck, prepared["context"])
        result["api_called"] = True
        result["possible_effects"] = True
        result["native_return"] = batchmesh.SetSessionParameters(
            prepared["session"], requested
        )
        if type(result["native_return"]) is not int:
            raise RuntimeError("SetSessionParameters returned a non-integer status")
        if result["native_return"] != 0:
            raise RuntimeError(
                f"SetSessionParameters returned {result['native_return']!r}"
            )
    except Exception as exc:
        result["errors"].append(native._error_text(exc))
        if "backup" not in result:
            result["backup"] = native._unconfirmed_backup(backup_path)
            result["possible_effects"] = True

    try:
        after = _session_observation(
            base, deck, batchmesh, clean["session_id"]
        )
        after["guard"] = _guard_snapshot(base, deck)
        audit = _audit(prepared, after, requested, structured_rules=structured_rules)
        result.update({
            "parameters_after": after["parameters"],
            "parameters_verified": not any(
                message.endswith("requested value") for message in audit["errors"]
            ),
            "scope_verified": audit["outside_session_unchanged"],
            **{key: value for key, value in audit.items() if key != "errors"},
        })
        result["errors"].extend(audit["errors"])
    except Exception as exc:
        result["errors"].append("post-update readback: " + native._error_text(exc))

    try:
        volume._same_context(state, deck, prepared["context"])
        result["context_verified"] = True
    except Exception as exc:
        result["errors"].append("post-update context: " + native._error_text(exc))

    result["ok"] = (
        result["native_return"] == 0
        and not result["errors"]
        and result["parameters_verified"]
        and result["scope_verified"]
        and result["context_verified"]
    )
    result["possible_effects"] = not result["ok"]
    result["recovery_required"] = result["possible_effects"]
    result["error"] = "; ".join(result["errors"])[:4096] or None
    if timings is not None:
        timings["session_config"] = round((time.monotonic() - started) * 1000.0, 3)
        timings["readback"] = round((time.monotonic() - started) * 1000.0, 3)
    return _bounded_operation_result(state, deck, result)


def execute(state, tool, params):
    state.assert_main()
    if tool not in {
        "batchmesh_session_read",
        "batchmesh_session_plan",
        "batchmesh_session_apply",
    }:
        raise ValueError("unsupported Batch Mesh Session operation")
    from ansa import base, batchmesh, constants

    applying = tool == "batchmesh_session_apply"
    planning = tool == "batchmesh_session_plan"
    if tool == "batchmesh_session_read":
        _params(params, ("deck", "session_id", "fields"))
        deck = catalog._deck(base, params)
        session_id = catalog._positive_int(params["session_id"], "session_id")
        fields = _read_fields(params["fields"])
        session, _ = catalog._get_entity(base, deck, SESSION_TYPE, session_id)
        return {
            "ok": True,
            "mode": "read",
            "read_only": True,
            "session_id": session_id,
            "fields": list(fields),
            "parameters": _read_native(batchmesh, session, fields),
            "native_values_preserved": True,
            "mesh_generated": False,
            "engineering_validation": "not_evaluated",
        }

    required = ("deck", "session_id")
    optional = ("parameters", *STRUCTURED_OPTIONS)
    if applying:
        optional += ("expected_plan_sha256", "backup_path")
    _params(params, required, optional)
    round_hole_rule = any(name in params for name in ROUND_HOLE_OPTIONS)
    structured_rules = any(name in params for name in STRUCTURED_OPTIONS)
    if "parameters" not in params and not structured_rules:
        raise ValueError("parameters or a structured Treatment setting is required")
    clean = {
        "deck": params["deck"],
        "session_id": catalog._positive_int(params["session_id"], "session_id"),
        "parameters": _parameters(params["parameters"]) if "parameters" in params else {},
    }
    if "round_hole_nodes" in params:
        clean["round_hole_nodes"] = _node_count(params["round_hole_nodes"])
    if "round_hole_zone_widths" in params:
        clean["round_hole_zone_widths"] = _zone_widths(params["round_hole_zone_widths"])
    if "round_hole_diameter_rules" in params:
        if {"round_hole_nodes", "round_hole_zone_widths"} & clean.keys():
            raise ValueError("set diameter rules and the unrestricted Round rule in separate requests")
        clean["round_hole_diameter_rules"] = _diameter_rules(params["round_hole_diameter_rules"])
    supplied = clean["parameters"]
    if "hole_3d_diameter_rules" in params:
        if (
            {"rule_hole_3d", "treatment_hole_3d"} & supplied.keys()
            or supplied.get("treat_holes_3d", "true").casefold() != "true"
            or supplied.get("recognize_holes_3d", "false").casefold() != "false"
        ):
            raise ValueError("hole_3d_diameter_rules require recognized holes and conflict with explicit Holes 3D rules or disabled treatment")
        clean["hole_3d_diameter_rules"] = _diameter_rules(
            params["hole_3d_diameter_rules"], "hole_3d_diameter_rules", max_items=MAX_HOLE_3D_DIAMETER_RULES,
        )
    if round_hole_rule:
        if {HOLE_RULE, HOLE_TREATMENT} & supplied.keys() or supplied.get("treat_holes_2d", "true").casefold() != "true":
            raise ValueError("structured round-hole options conflict with explicit Holes 2D rules or disabled treatment")
    if "fillet_rows" in params:
        if {"rule_fillet", "treatment_fillet"} & supplied.keys() or supplied.get("treat_fillets", "true").casefold() != "true":
            raise ValueError("fillet_rows conflicts with explicit Fillet rules or disabled treatment")
        clean["fillet_rows"] = catalog._positive_int(params["fillet_rows"], "fillet_rows")
    for option, family, flag in (
        ("flange_2d_rules", "flange_2d", "treat_flanges_2d"),
        ("chamfer_off", "chamfer", "treat_chamfers"),
        ("chamfer_sharpen", "chamfer", "treat_chamfers"),
        ("chamfer_split", "chamfer", "treat_chamfers"),
        ("stamp_rows", "stamp", "treat_stamps"),
        ("sharp_perimeter", "special_perimeter", "treat_special_perimeters"),
    ):
        if option in params and (
            {f"rule_{family}", f"treatment_{family}"} & supplied.keys()
            or supplied.get(flag, "true").casefold() != "true"
        ):
            raise ValueError(f"{option} conflicts with explicit {family} rules or disabled treatment")
    if "flange_2d_rules" in params:
        clean["flange_2d_rules"] = _flange_rules(params["flange_2d_rules"])
    chamfer_options = [option for option in CHAMFER_OPTIONS if option in params]
    if len(chamfer_options) > 1:
        raise ValueError(f"{', '.join(chamfer_options)} are mutually exclusive")
    for option in chamfer_options:
        if params[option] is not True:
            raise ValueError(f"{option} must be true; omit it to leave the setting alone")
        clean[option] = True
    if "stamp_rows" in params:
        if supplied.get("stamps_apply_dm_representation", "off").casefold() != "off":
            raise ValueError("stamp_rows conflicts with applying a DM representation")
        clean["stamp_rows"] = catalog._positive_int(params["stamp_rows"], "stamp_rows")
    if "sharp_perimeter" in params:
        clean["sharp_perimeter"] = _sharp_perimeter_request(params["sharp_perimeter"])
    if applying:
        native._validate_digest(params["expected_plan_sha256"], "expected_plan_sha256")
        if type(params["backup_path"]) is not str or not params["backup_path"]:
            raise ValueError("backup_path is required")

    prepared = _prepare(state, base, batchmesh, clean)
    requested = prepared["requested_parameters"]
    if planning:
        return {
            "ok": True,
            "mode": "plan",
            "read_only": True,
            "usable_for_mutation": False,
            "plan_sha256": prepared["plan_sha256"],
            "context": prepared["context"],
            "session_id": clean["session_id"],
            "session_card": prepared["card"],
            "member_part_ids": prepared["member_part_ids"],
            "requested_parameters": requested,
            "original_parameters": prepared["parameters"],
            "native_effect": "session_parameters_only",
            "mesh_generated": False,
            "engineering_validation": "not_evaluated",
        }

    if prepared["plan_sha256"] != params["expected_plan_sha256"]:
        raise ValueError("Batch Mesh Session plan is stale or request/model/session changed")

    return _apply_prepared(
        state,
        base,
        clean["deck"],
        batchmesh,
        constants,
        prepared,
        requested,
        clean,
        params,
        structured_rules=structured_rules,
    )


__all__ = [
    "PARAMETER_NAMES",
    "REPEATED_PARAMETERS",
    "SESSION_TYPE",
    "execute",
]
