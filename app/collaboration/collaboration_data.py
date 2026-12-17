from __future__ import annotations

import importlib.util
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

import neo4j_shared
from execution_timing import collect_execution_times, measure_execution_time

from .collaboration_utils import (
    filter_rows_by_log,
    format_seconds,
    node_id,
    event_id_from_mapping,
    normalize_value,
    pattern_edge_metric_label,
    pattern_family,
    pattern_short,
)


def fetch_logs(driver: Any, database: Optional[str]) -> List[str]:
    query = """
    MATCH (n)
    WHERE n.Log IS NOT NULL
    RETURN DISTINCT n.Log AS log
    ORDER BY log
    """
    with driver.session(**neo4j_shared.session_kwargs(database)) as session:
        return [str(record["log"]) for record in session.run(query) if record["log"] is not None]


def fetch_mission_ids(driver: Any, database: Optional[str], log_name: Optional[str]) -> List[str]:
    query = """
    MATCH (m:Entity)
    WHERE m.type = 'Mission'
      AND ($log_name IS NULL OR m.Log = $log_name)
    RETURN DISTINCT toString(m.id) AS mission_id
    ORDER BY mission_id
    """
    with driver.session(**neo4j_shared.session_kwargs(database)) as session:
        return [record["mission_id"] for record in session.run(query, log_name=log_name) if record["mission_id"] is not None]


def fetch_robot_ids(
    driver: Any,
    database: Optional[str],
    log_name: Optional[str],
) -> List[str]:
    """Return the complete robot roster, including robots without Task events."""
    query = """
    MATCH (robot:Entity {type: 'Robot'})
    WHERE $log_name IS NULL
       OR robot.Log = $log_name
       OR EXISTS {
         MATCH (event:Event {Log: $log_name})-[:CORR]->(robot)
       }
    RETURN DISTINCT toString(robot.id) AS robot_id
    ORDER BY robot_id
    """
    with driver.session(**neo4j_shared.session_kwargs(database)) as session:
        return [
            str(record["robot_id"])
            for record in session.run(query, log_name=log_name)
            if record["robot_id"] is not None
        ]


def fetch_mission_events(driver: Any, database: Optional[str], mission_id: str, log_name: Optional[str]) -> List[Dict[str, Any]]:
    query = """
    WITH $mission_id AS mission_id, $log_name AS log_name
    CALL (mission_id, log_name) {
      MATCH (m:Entity {type: 'Mission', id: mission_id})<-[:CORR]-(e:Event {Type: 'Task'})
      WHERE log_name IS NULL OR e.Log = log_name OR m.Log = log_name
      OPTIONAL MATCH (e)-[:CORR]->(ro:Entity {type: 'Robot'})
      OPTIONAL MATCH (e)-[:CORR]->(seg:Entity {type: 'Segment'})
      RETURN DISTINCT e, ro, seg, 'Task' AS event_type

      UNION

      MATCH (m:Entity {type: 'Mission', id: mission_id})<-[:CORR]-(task:Event {Type: 'Task'})
      WHERE log_name IS NULL OR task.Log = log_name OR m.Log = log_name
      MATCH (task)-[:CORR]->(ro:Entity {type: 'Robot'})
      MATCH (ce:Event {Type: 'Control'})-[:CORR]->(ro)
      WHERE ce.start IS NOT NULL AND ce.end IS NOT NULL
        AND ce.end <= task.start
        AND (log_name IS NULL OR ce.Log = log_name)
        AND NOT EXISTS {
          MATCH (priorTask:Event {Type: 'Task'})-[:CORR]->(ro)
          WHERE priorTask.end > ce.end AND priorTask.end <= task.start
        }
      RETURN DISTINCT ce AS e, ro, null AS seg, 'Control' AS event_type
    }
    RETURN
      toString(e.event_id) AS event_id,
      coalesce(e.activity, toString(e.event_id)) AS activity,
      event_type,
      toString(e.start) AS start_text,
      toString(e.end) AS end_text,
      e.start.epochMillis AS start_ms,
      e.end.epochMillis AS end_ms,
      coalesce(toString(ro.id), 'unassigned') AS robot_id,
      coalesce(toString(seg.id), '') AS segment_id
    ORDER BY start_ms, end_ms, event_id
    """
    with driver.session(**neo4j_shared.session_kwargs(database)) as session:
        return [normalize_value(record.data()) for record in session.run(query, mission_id=mission_id, log_name=log_name)]


def run_query(driver: Any, database: Optional[str], query: str, parameters: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    with driver.session(**neo4j_shared.session_kwargs(database)) as session:
        result = session.run(query, **(parameters or {}))
        return [normalize_value(record.data()) for record in result]


@measure_execution_time
def run_pattern_query(
    driver: Any,
    database: Optional[str],
    query: str,
    log_name: Optional[str],
    row_limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    rows = run_query(driver, database, query)
    filtered = filter_rows_by_log(rows, log_name)
    if row_limit is not None and row_limit > 0:
        return filtered[:row_limit]
    return filtered


def occurrence_count_from_rows(driver: Any, database: Optional[str], query: str, log_name: Optional[str]) -> int:
    return len(run_pattern_query(driver, database, query, log_name))


@measure_execution_time
def _count_benchmark_rows(driver: Any, database: Optional[str], query: str) -> int:
    """Measure the full result stream, retaining only its row count."""
    with driver.session(**neo4j_shared.session_kwargs(database)) as session:
        count = 0
        for record in session.run(query):
            normalize_value(record.data())
            count += 1
        return count


def measure_collaboration_queries(
    driver: Any, database: Optional[str], catalog: Dict[str, Dict[str, str]], *,
    on_query: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Run each catalog query once and report client-side execution times."""
    queries = []
    failed_phases = set()
    totals = {"revealing": 0.0, "diagnosis": 0.0}
    for group, phase in (("Occurrences", "revealing"), ("Diagnostics", "diagnosis")):
        for name, query in catalog[group].items():
            if on_query is not None:
                on_query(name)
            try:
                with collect_execution_times() as timings:
                    row_count = _count_benchmark_rows(driver, database, query)
            except Exception as error:
                if getattr(error, "code", None) != "Neo.TransientError.General.MemoryPoolOutOfMemoryError":
                    raise
                failed_phases.add(phase)
                queries.append({
                    "query": name,
                    "phase": phase,
                    "seconds": timings[0],
                    "row_count": None,
                    "error": str(error),
                })
                continue
            seconds = timings[0]
            totals[phase] += seconds
            queries.append({
                "query": name,
                "phase": phase,
                "seconds": seconds,
                "row_count": row_count,
            })
    overall = totals["revealing"] + totals["diagnosis"]
    return {
        "complete": not failed_phases,
        "queries": queries,
        "totals_seconds": {
            **{phase: None if phase in failed_phases else seconds for phase, seconds in totals.items()},
            "overall": None if failed_phases else overall,
        },
    }


def load_collaboration_patterns_module() -> Any:
    module_path = Path(__file__).resolve().parent.parent.parent / "query-lib" / "collab_patterns.py"
    if not module_path.exists():
        raise ImportError(f"Could not find collab_patterns.py at {module_path}")

    spec = importlib.util.spec_from_file_location("collab_patterns", module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load module spec for {module_path}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _maybe_call(obj: Any, name: str, *args: Any) -> Optional[str]:
    fn = getattr(obj, name, None)
    if callable(fn):
        try:
            return fn(*args)
        except Exception:
            return None
    return None


def build_pattern_catalog(factory: Any, *, include_evidence: bool = True) -> Dict[str, Dict[str, str]]:
    occurrences: Dict[str, str] = {}
    diagnostics: Dict[str, str] = {}

    for objective in ("Mission", "Segment"):
        occurrence_specs = [
            (f"handover_{objective.lower()}", "robot_handover"),
            (f"objective_switch_{objective.lower()}", "objective_switch"),
            (f"capability_driven_return_{objective.lower()}", "capability_driven_return"),
        ]
        for key, method in occurrence_specs:
            query = (_maybe_call(factory, method, objective) if include_evidence
                     else getattr(factory, method)(objective, include_evidence=False))
            if query:
                occurrences[key] = query

    for key, method in (
        ("parallel_collaboration_mission", "parallel_collaboration_mission"),
        ("parallel_collaboration_segment", "parallel_collaboration_segment"),
    ):
        query = (_maybe_call(factory, method) if include_evidence
                 else getattr(factory, method)(include_evidence=False))
        if query:
            occurrences[key] = query

    for objective in ("Mission", "Segment"):
        diagnostic_specs = [
            (f"handover_diagnostics_by_{objective.lower()}", "handover_diagnostics_by_objective"),
            (f"switch_diagnostics_by_robot_{objective.lower()}", "switch_diagnostics_by_robot"),
            (f"cap_return_diagnostics_by_capability_{objective.lower()}", "cap_return_diagnostics_by_capability"),
            (f"allocation_continuity_{objective.lower()}", "allocation_continuity"),
            (f"resource_participation_{objective.lower()}", "resource_participation"),
            (f"capability_demand_availability_{objective.lower()}", "capability_demand_availability"),
            (f"objective_performance_{objective.lower()}", "objective_performance"),
            (f"robot_handover_network_{objective.lower()}", "robot_handover_network"),
        ]
        for key, method in diagnostic_specs:
            query = _maybe_call(factory, method, objective)
            if query:
                diagnostics[key] = query

    sync_query = _maybe_call(factory, "synchronization_diagnostics_parallel_segments")
    if sync_query:
        diagnostics["sync_diagnostics_parallel_segments"] = sync_query

    return {"Occurrences": occurrences, "Diagnostics": diagnostics}


def segment_extents(mission_events: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    extents: Dict[str, Dict[str, Any]] = {}
    for event in mission_events:
        segment = str(event.get("segment_id") or "")
        if not segment:
            continue
        start_ms = event.get("start_ms")
        end_ms = event.get("end_ms")
        if not isinstance(start_ms, (int, float)) or not isinstance(end_ms, (int, float)):
            continue
        if segment not in extents:
            extents[segment] = {"start_ms": float(start_ms), "end_ms": float(end_ms), "events": []}
        extents[segment]["start_ms"] = min(float(start_ms), extents[segment]["start_ms"])
        extents[segment]["end_ms"] = max(float(end_ms), extents[segment]["end_ms"])
        extents[segment]["events"].append(event)
    return extents


def mission_span(mission_events: List[Dict[str, Any]]) -> Tuple[float, float]:
    min_ms = min(float(event["start_ms"]) for event in mission_events)
    max_ms = max(float(event["end_ms"]) for event in mission_events)
    return min_ms, max_ms


def relative_seconds(value_ms: float, base_ms: float) -> float:
    return (float(value_ms) - float(base_ms)) / 1000.0


def prepare_events_for_timeline(mission_events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    valid = [
        event.copy()
        for event in mission_events
        if isinstance(event.get("start_ms"), (int, float)) and isinstance(event.get("end_ms"), (int, float))
    ]
    if not valid:
        return []
    min_ms, _ = mission_span(valid)
    for idx, event in enumerate(valid, start=1):
        event["seq"] = idx
        event["event_type"] = str(event.get("event_type") or "Task")
        event["robot_id"] = str(event.get("robot_id") or "unassigned")
        event["segment_id"] = str(event.get("segment_id") or "")
        event["start_s"] = relative_seconds(float(event["start_ms"]), min_ms)
        event["end_s"] = relative_seconds(float(event["end_ms"]), min_ms)
        event["duration_s"] = max(0.05, event["end_s"] - event["start_s"])
        event["activity_short"] = str(event.get("activity") or "")[:28]
    return valid


def extract_pattern_transitions(rows: List[Dict[str, Any]], mission_events: List[Dict[str, Any]], pattern_name: str) -> List[Dict[str, Any]]:
    mission_event_ids = {str(event["event_id"]) for event in mission_events}
    transitions: List[Dict[str, Any]] = []
    event_pairs = [("e_i", "e_j"), ("e_j", "e_k"), ("e1", "e2"), ("e2", "e3")]

    for index, row in enumerate(rows, start=1):
        if pattern_short(pattern_name) == "CR":
            event_keys = (
                ("e_i", "e_j", "e_k")
                if row.get("e_i") is not None
                else ("e1", "e2", "e3")
            )
            event_ids = [event_id_from_mapping(row.get(key)) for key in event_keys]
            if all(event_ids) and all(str(event_id) in mission_event_ids for event_id in event_ids):
                transitions.append(
                    {
                        "from_event_id": str(event_ids[0]),
                        "intermediate_event_id": str(event_ids[1]),
                        "to_event_id": str(event_ids[2]),
                        "event_ids": [str(event_id) for event_id in event_ids],
                        "returning_robot_id": node_id(row.get("returningRobot")),
                        "intermediate_robot_id": node_id(row.get("intermediateRobot")),
                        "label": f"capability return {index}",
                        "pair": "e_i->e_j->e_k",
                        "occurrence_index": index,
                        "pattern_name": pattern_name,
                        "row": row,
                    }
                )
            continue

        for left_key, right_key in event_pairs:
            pair = f"{left_key}->{right_key}"
            left_id = event_id_from_mapping(row.get(left_key))
            right_id = event_id_from_mapping(row.get(right_key))
            if left_id and right_id and left_id in mission_event_ids and right_id in mission_event_ids:
                label = pattern_edge_metric_label(row, pair)
                transitions.append({
                    "from_event_id": left_id,
                    "to_event_id": right_id,
                    "label": label if label != "occurrence" else f"occurrence {index}",
                    "pair": pair,
                    "pattern_name": pattern_name,
                    "row": row,
                })
    return transitions


def extract_multi_pattern_transitions(
    pattern_rows_by_name: Dict[str, List[Dict[str, Any]]],
    mission_events: List[Dict[str, Any]],
    selected_patterns: List[str],
) -> List[Dict[str, Any]]:
    transitions: List[Dict[str, Any]] = []
    for pattern_name in selected_patterns:
        transitions.extend(extract_pattern_transitions(pattern_rows_by_name.get(pattern_name, []), mission_events, pattern_name))
    return transitions


def extract_cross_mission_switches(
    rows: List[Dict[str, Any]],
    mission_events_by_id: Mapping[str, List[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """Anchor Mission-switch occurrences across selected mission timelines."""
    events_by_mission = {
        str(mission_id): {
            str(event.get("event_id")): event
            for event in events
            if event.get("event_id") is not None
        }
        for mission_id, events in mission_events_by_id.items()
    }
    switches: List[Dict[str, Any]] = []
    for row in rows:
        from_mission = node_id(row.get("fromObjective"))
        to_mission = node_id(row.get("toObjective"))
        from_event_id = event_id_from_mapping(row.get("e_i"))
        to_event_id = event_id_from_mapping(row.get("e_j"))
        if (
            not from_mission
            or not to_mission
            or from_mission == to_mission
            or not from_event_id
            or not to_event_id
        ):
            continue
        from_event = events_by_mission.get(from_mission, {}).get(from_event_id)
        to_event = events_by_mission.get(to_mission, {}).get(to_event_id)
        if not from_event or not to_event:
            continue
        robot_id = node_id(row.get("robot")) or str(from_event.get("robot_id") or "unassigned")
        switches.append(
            {
                "from_mission_id": from_mission,
                "to_mission_id": to_mission,
                "from_event_id": from_event_id,
                "to_event_id": to_event_id,
                "robot_id": robot_id,
                "from_event": from_event,
                "to_event": to_event,
                "row": row,
            }
        )
    return switches


def extract_structural_highlights(
    pattern_rows_by_name: Dict[str, List[Dict[str, Any]]],
    mission_id: str,
    mission_events: List[Dict[str, Any]],
    selected_patterns: List[str],
) -> List[Dict[str, Any]]:
    highlights: List[Dict[str, Any]] = []
    seg_ext = segment_extents(mission_events)
    mission_event_ids = {str(event.get("event_id")) for event in mission_events}

    for pattern_name in selected_patterns:
        for row in pattern_rows_by_name.get(pattern_name, []):
            if pattern_name.startswith("parallel_collaboration_segment"):
                segment1 = node_id(row.get("segment1"))
                segment2 = node_id(row.get("segment2"))
                if segment1 in seg_ext and segment2 in seg_ext:
                    highlights.append({"kind": "parallel_segments", "segment1": segment1, "segment2": segment2, "pattern_name": pattern_name, "label": f"{segment1} || {segment2}", "row": row})
            elif pattern_name.startswith("parallel_collaboration_mission"):
                mission1 = node_id(row.get("mission1"))
                mission2 = node_id(row.get("mission2"))
                if mission_id in {mission1, mission2}:
                    other = mission2 if mission1 == mission_id else mission1
                    highlights.append({"kind": "parallel_mission", "pattern_name": pattern_name, "label": f"parallel with {other}", "row": row})
            elif pattern_name.startswith("sync_diagnostics"):
                sync_mission = node_id(row.get("mission"))
                segment1 = node_id(row.get("segment1"))
                segment2 = node_id(row.get("segment2"))
                downstream_event = (
                    node_id(row.get("downstreamEventId"))
                    or event_id_from_mapping(row.get("downstreamEvent"))
                    or event_id_from_mapping(row.get("e_d"))
                )
                if (
                    sync_mission == mission_id
                    and downstream_event in mission_event_ids
                ):
                    highlights.append({
                        "kind": "sync",
                        "mission_id": sync_mission,
                        "segment1": segment1,
                        "segment2": segment2,
                        "downstream_event_id": downstream_event,
                        "pattern_name": pattern_name,
                        "label": f"sync={format_seconds(row.get('syncDelay'))}",
                        "row": row,
                    })
    return highlights


def build_timeline_summary(events: List[Dict[str, Any]], transitions: List[Dict[str, Any]], structural_highlights: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    robots = {str(event.get("robot_id") or "unassigned") for event in events}
    segments = {str(event.get("segment_id")) for event in events if event.get("segment_id")}
    families = Counter(pattern_family(item["pattern_name"]) for item in transitions + structural_highlights)
    return [
        {"label": "Mission events", "value": str(len(events)), "caption": "Concrete task executions", "accent": "#2563EB"},
        {"label": "Robots", "value": str(len(robots)), "caption": "Y-axis swimlanes", "accent": "#059669"},
        {"label": "Segments", "value": str(len(segments)), "caption": "Color-coded objective units", "accent": "#D97706"},
        {"label": "Pattern overlays", "value": str(sum(families.values())), "caption": "Links, bands, and markers", "accent": "#DC2626"},
    ]


def diagnostic_count(rows: List[Dict[str, Any]], count_key_candidates: List[str]) -> Optional[float]:
    if not rows:
        return 0
    for key in count_key_candidates:
        if key in rows[0]:
            total = 0.0
            found = False
            for row in rows:
                value = row.get(key)
                if isinstance(value, (int, float)):
                    total += float(value)
                    found = True
            if found:
                return total
    return None
