"""Export independent EKG measurements and performance context to separate JSONL files."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Iterator
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from neo4j import GraphDatabase

import neo4j_shared
from collaboration.collaboration_data import (
    build_pattern_catalog,
    load_collaboration_patterns_module,
    measure_collaboration_queries,
)
from collaboration.evaluation_views import fetch_execution_performance_context
from execution_timing import collect_execution_times, measure_execution_time
from log_import import APP_DIR, build_ekg_steps, execute_ekg_load_plan


DEFAULT_EVENT_DIR = APP_DIR.parent / "replication-data" / "scalability_analysis" / "event_data"
BENCHMARK_INDEXES = {
    "ekg_event_id": "FOR (e:Event) ON (e.event_id)",
    "ekg_entity_type_id": "FOR (o:Entity) ON (o.type, o.id)",
    "ekg_event_type_end": "FOR (e:Event) ON (e.Type, e.end)",
}


@measure_execution_time
def create_benchmark_indexes(driver, database: str) -> None:
    with driver.session(database=database) as session:
        for name, schema in BENCHMARK_INDEXES.items():
            session.run(f"CREATE RANGE INDEX {name} IF NOT EXISTS {schema}").consume()
        for name in BENCHMARK_INDEXES:
            session.run("CALL db.awaitIndex($name, 60)", name=name).consume()


def shared_tables(config: dict) -> list[dict]:
    tables = [table for table in config.get("entities", {}).values()
              if not table.get("from_event_table")]
    if config.get("task_capabilities"):
        tables.append(config["task_capabilities"])
    return tables


def load_config(path: Path, *, batch: bool = False) -> dict:
    config = json.loads(path.read_text(encoding="utf-8"))
    inputs = shared_tables(config)
    if not batch:
        inputs.append(config["events"])
    for table in inputs:
        if not table.get("path"):
            continue
        configured = Path(table["path"]).expanduser()
        candidates = (path.parent / configured, APP_DIR / configured, path.parent / configured.name)
        for candidate in candidates:
            if candidate.is_file():
                table["path"] = str(candidate.resolve())
                break
        else:
            raise FileNotFoundError(f"{path}: cannot find configured input {configured}")
    return config


def batch_configs(path: Path, event_dir: Path) -> Iterator[dict]:
    template = load_config(path, batch=True)
    excluded = {Path(table["path"]) for table in shared_tables(template) if table.get("path")}
    events = [
        file for file in event_dir.iterdir()
        if file.is_file() and file.suffix.lower() == ".csv" and file.resolve() not in excluded
    ]
    if not events:
        raise ValueError(f"No event CSV files found in {event_dir}")
    for event in sorted(events, key=lambda file: (file.stat().st_size, file.name)):
        config = deepcopy(template)
        config["log_name"] = event.stem
        config["events"]["path"] = str(event.resolve())
        for table in config.get("entities", {}).values():
            if table.get("from_event_table"):
                table["path"] = config["events"]["path"]
        yield config


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("configs", type=Path, nargs="*", help="EKG loader JSON files")
    parser.add_argument("--event-dir", type=Path, nargs="?", const=DEFAULT_EVENT_DIR,
                        help="Batch event CSVs using one config (defaults to config.json in this directory)")
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--output", type=Path, required=True, help="New JSON Lines file")
    parser.add_argument("--indexes", action="store_true", help="Create EKG lookup indexes before import")
    parser.add_argument("--full-occurrences", action="store_true",
                        help="Benchmark occurrence queries with their full evidence and ordering")
    parser.add_argument("--include-performance-context", action="store_true",
                        help="Compute duration and transition tables and export them separately")
    parser.add_argument("--delete-db", action="store_true", help="Drop each run database after export")
    parser.add_argument("--uri", default=os.environ.get("NEO4J_URI", neo4j_shared.DEFAULT_URI))
    parser.add_argument("--user", default=os.environ.get("NEO4J_USER", neo4j_shared.DEFAULT_USER))
    args = parser.parse_args()
    if args.repetitions < 1:
        parser.error("--repetitions must be at least 1")
    if args.event_dir is not None and len(args.configs) > 1:
        parser.error("--event-dir accepts at most one shared config")
    if args.event_dir is None and not args.configs:
        parser.error("Provide at least one config or use --event-dir")
    password = os.environ.get("NEO4J_PASSWORD")
    if not password:
        parser.error("Set NEO4J_PASSWORD in the environment")

    plans = []
    config_paths = args.configs or [args.event_dir / "config.json"]
    try:
        for config_path in config_paths:
            path = config_path.resolve()
            configs = (batch_configs(path, args.event_dir) if args.event_dir is not None
                       else [load_config(path)])
            for config in configs:
                plans.append((path, config["log_name"], config["events"]["path"],
                              build_ekg_steps(config, include_cleanup=False)))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    factory = load_collaboration_patterns_module().CollaborationPatternCypher()
    catalog = build_pattern_catalog(factory, include_evidence=args.full_occurrences)
    context_path = args.output.with_name(f"{args.output.stem}.performance-context.jsonl")
    output_paths = [args.output, context_path] if args.include_performance_context else [args.output]
    for path in output_paths:
        if path.exists():
            parser.error(f"Output already exists: {path}")

    incomplete_runs = False
    with GraphDatabase.driver(args.uri, auth=(args.user, password)) as driver:
        driver.verify_connectivity()
        with (
            args.output.open("x", encoding="utf-8") as output,
            (context_path.open("x", encoding="utf-8")
             if args.include_performance_context else nullcontext()) as context_output,
        ):
            for path, log_name, event_path, steps in plans:
                for repetition in range(1, args.repetitions + 1):
                    database = f"ekg-scale-{uuid4().hex}"
                    print(f"{log_name} · run {repetition} · {database}", flush=True)
                    with driver.session(database="system") as session:
                        session.run(f"CREATE DATABASE `{database}` WAIT 30 SECONDS").consume()
                    index_setup_seconds = None
                    if args.indexes:
                        with collect_execution_times() as index_times:
                            create_benchmark_indexes(driver, database)
                        index_setup_seconds = index_times[0]
                    with collect_execution_times() as load_times:
                        execute_ekg_load_plan(driver, database, steps,
                                              on_step=lambda name: print(f"  Import: {name}", flush=True))
                    print("  EKG summary", flush=True)
                    summary = neo4j_shared.fetch_ekg_summary(driver, database)
                    query_times = measure_collaboration_queries(
                        driver, database, catalog,
                        on_query=lambda name: print(f"  Query: {name}", flush=True),
                    )
                    run_info = {
                        "config": str(path),
                        "event_path": event_path,
                        "log_name": log_name,
                        "repetition": repetition,
                        "database": database,
                        "indexes_enabled": args.indexes,
                        "index_names": list(BENCHMARK_INDEXES) if args.indexes else [],
                        "occurrence_query_mode": "full" if args.full_occurrences else "compact",
                    }
                    output.write(json.dumps({
                        **run_info,
                        "index_setup_seconds": index_setup_seconds,
                        "ekg_loading_seconds": load_times[0],
                        "ekg_summary": summary,
                        "query_execution_time": query_times,
                    }, allow_nan=False) + "\n")
                    output.flush()
                    if not query_times["complete"]:
                        incomplete_runs = True
                        failed = ", ".join(item["query"] for item in query_times["queries"] if "error" in item)
                        print(f"  Neo4j memory limit exceeded: {failed}", flush=True)
                    if context_output is not None:
                        context = fetch_execution_performance_context(driver, database, [log_name])
                        context_output.write(json.dumps({
                            **run_info,
                            "execution_performance_context": context,
                        }, allow_nan=False) + "\n")
                        context_output.flush()
                    if args.delete_db:
                        with driver.session(database="system") as session:
                            session.run(f"DROP DATABASE `{database}` WAIT 30 SECONDS").consume()

    if incomplete_runs:
        raise SystemExit("Some query timings are incomplete. See the JSONL export for details.")


if __name__ == "__main__":
    main()
