"""Suggest integer segment counts from an existing block-plan result."""

import argparse
from collections import defaultdict
import json
from pathlib import Path


_MAX_SEGMENTS = 10_000  # Same domain as the block-plan validator.
_MAX_SEARCH_EDGES = 128


def _edge_id(value):
    if type(value) not in (str, int) or (type(value) is str and not value.strip()):
        raise ValueError("edge_id must identify an integer or string ID in the block plan")
    return value


def _sort_id(value):
    return (type(value) is str, value)


def _count(value):
    if type(value) is not int or not 1 <= value <= _MAX_SEGMENTS:
        raise ValueError(f"segment counts must be integers in 1..{_MAX_SEGMENTS}")
    return value


def _targets(rows):
    if type(rows) is not list:
        raise ValueError("targets must be a JSON list of edge_id and preferred_segments records")
    parsed = {}
    for row in rows:
        if type(row) is not dict or not {"edge_id", "preferred_segments"} <= row.keys():
            raise ValueError("each target needs edge_id and preferred_segments")
        extra = row.keys() - {"edge_id", "preferred_segments", "min_segments", "max_segments"}
        if extra:
            raise ValueError(f"unsupported target fields: {', '.join(sorted(extra))}")
        edge = _edge_id(row["edge_id"])
        if edge in parsed:
            raise ValueError(f"duplicate segment target for {edge!r}")
        lower = _count(row.get("min_segments", 1))
        upper = _count(row.get("max_segments", _MAX_SEGMENTS))
        if lower > upper:
            raise ValueError(f"segment range is inverted for {edge!r}")
        parsed[edge] = (lower, upper, _count(row["preferred_segments"]))
    return parsed


def _plan_data(report):
    if type(report) is not dict:
        raise ValueError("plan result must be a JSON object")
    if report.get("ok") is True:
        report = report["data"]
    required = {"template", "status", "edge_segments", "sum_constraints", "seed_constraints"}
    if (type(report) is not dict or not required <= report.keys()
            or report["template"] != "straight_sweep" or report["status"] not in {"complete", "incomplete"}):
        raise ValueError("input must be the normalized result of ansa_mesh_block_plan")
    return report


def _read_equations(plan):
    fixed = {}
    for row in plan["edge_segments"]:
        edge, segments = _edge_id(row["edge_id"]), _count(row["segments"])
        if fixed.setdefault(edge, segments) != segments:
            raise ValueError(f"inconsistent fixed counts for edge {edge!r}")
    unknown = set()
    equations = []
    for row in plan["seed_constraints"]:
        if "left_edges" not in row:
            continue
        terms = defaultdict(int)
        rhs = 0
        for side, sign in (("left_edges", 1), ("right_edges", -1)):
            for item in row[side]:
                edge = _edge_id(item["edge_id"])
                segments = fixed.get(edge)
                if item["segments"] is not None and _count(item["segments"]) != segments:
                    raise ValueError(f"inconsistent fixed counts for edge {edge!r}")
                if segments is None:
                    unknown.add(edge)
                    terms[edge] += sign
                else:
                    rhs -= sign * segments
        terms = {edge: coefficient for edge, coefficient in terms.items() if coefficient}
        if terms or rhs:
            equations.append((row["id"], terms, rhs))
    return fixed, unknown, equations


def _values_near(preferred, lower, upper):
    nearest = min(upper, max(lower, preferred))
    yield nearest
    for distance in range(1, max(nearest - lower, upper - nearest) + 1):
        if nearest - distance >= lower:
            yield nearest - distance
        if nearest + distance <= upper:
            yield nearest + distance


def _possible_range(edge, values, targets, equations):
    lower, upper, _ = targets[edge]
    for _, terms, rhs in equations:
        min_sum = max_sum = 0
        for other, coefficient in terms.items():
            if other == edge:
                continue
            if other in values:
                endpoints = (values[other], values[other])
            else:
                endpoints = targets[other][:2]
            min_sum += min(coefficient * endpoints[0], coefficient * endpoints[1])
            max_sum += max(coefficient * endpoints[0], coefficient * endpoints[1])
        coefficient = terms[edge]
        lo, hi = rhs - max_sum, rhs - min_sum
        if coefficient < 0:
            coefficient, lo, hi = -coefficient, -hi, -lo
        lower = max(lower, -(-lo // coefficient))
        upper = min(upper, hi // coefficient)
        if lower > upper:
            break
    return lower, upper


def _search(unknown, targets, equations, max_states):
    by_edge = defaultdict(list)
    for equation in equations:
        for edge in equation[1]:
            by_edge[edge].append(equation)
    edges = sorted(unknown, key=lambda edge: (
        targets[edge][1] - targets[edge][0], -len(by_edge[edge]), _sort_id(edge)
    ))
    values = {}
    best = None
    best_cost = float("inf")
    visited = 0
    limited = False

    def visit(index, cost):
        nonlocal best, best_cost, visited, limited
        if cost >= best_cost:
            return
        if visited >= max_states:
            limited = True
            return
        visited += 1
        if index == len(edges):
            best, best_cost = dict(values), cost
            return
        edge = edges[index]
        lower, upper = _possible_range(edge, values, targets, by_edge[edge])
        if lower > upper:
            return
        preferred = targets[edge][2]
        for segments in _values_near(preferred, lower, upper):
            next_cost = cost + abs(segments - preferred)
            if limited or next_cost >= best_cost:
                break
            values[edge] = segments
            visit(index + 1, next_cost)
        values.pop(edge, None)

    visit(0, 0)
    return best, visited, limited


def suggest_segments(report, targets, *, max_states=20_000):
    """Return optional fixed-count rows to append to the original plan and revalidate."""
    if type(max_states) is not int or max_states < 1:
        raise ValueError("max_states must be a positive integer")
    plan = _plan_data(report)
    parsed = _targets(targets)
    fixed, unknown, equations = _read_equations(plan)
    response = {"source_plan_sha256": plan.get("plan_sha256"), "proposed_seed_constraints": []}
    extra = parsed.keys() - (fixed.keys() | unknown)
    if extra:
        raise ValueError(f"target edges are absent from the block plan: {sorted(extra, key=_sort_id)!r}")
    fixed_conflicts = [
        {"edge_id": edge, "fixed_segments": fixed[edge]}
        for edge, (lower, upper, _) in sorted(parsed.items(), key=lambda item: _sort_id(item[0]))
        if edge in fixed and not lower <= fixed[edge] <= upper
    ]
    if fixed_conflicts:
        return {**response, "status": "infeasible_within_bounds", "fixed_conflicts": fixed_conflicts}
    inconsistent = [key for key, terms, rhs in equations if not terms and rhs]
    if inconsistent:
        return {**response, "status": "infeasible_within_bounds", "constraint_ids": inconsistent}
    if not unknown:
        return {**response, "status": "not_needed"}
    missing = sorted(unknown - parsed.keys(), key=_sort_id)
    if missing:
        return {**response, "status": "missing_targets", "missing_edge_ids": missing}
    if len(unknown) > _MAX_SEARCH_EDGES:
        return {**response, "status": "search_limit", "unresolved_edge_count": len(unknown)}

    best, visited, limited = _search(unknown, parsed, equations, max_states)
    response.update(visited_states=visited, search_limit_reached=limited,
                    constraint_ids=[key for key, _, _ in equations])
    if best is None:
        return {**response, "status": "search_limit" if limited else "infeasible_within_bounds"}

    used = {row["id"] for row in plan["seed_constraints"]}
    suffix = 1
    for edge, segments in sorted(best.items(), key=lambda item: _sort_id(item[0])):
        while f"suggested-seed-{suffix}" in used:
            suffix += 1
        response["proposed_seed_constraints"].append({
            "id": f"suggested-seed-{suffix}", "edge_id": edge, "segments": segments,
        })
        suffix += 1
    return {**response, "status": "suggested", "optimal_within_bounds": not limited}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan_result", type=Path, help="JSON result from ansa_mesh_block_plan")
    parser.add_argument("targets", type=Path, help="JSON list of preferred segment counts and optional bounds")
    parser.add_argument("--max-states", type=int, default=20_000)
    args = parser.parse_args()
    try:
        report = json.loads(args.plan_result.read_text(encoding="utf-8-sig"))
        targets = json.loads(args.targets.read_text(encoding="utf-8-sig"))
        result = suggest_segments(report, targets, max_states=args.max_states)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
