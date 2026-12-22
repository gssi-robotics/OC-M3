# Object-Centric Collaboration Mining for Adaptive Multi-Robot Missions

This repository contains **OC-M3**, the supporting analysis implementation and replication package for the submitted paper _Object-Centric Collaboration Mining for Adaptive Multi-Robot Missions_.

OC-M3 imports multi-robot execution logs into a Neo4j event knowledge graph (EKG), instantiates collaboration structures, and provides object-centric analyses and exportable evaluation tables through a Streamlit interface.

The evaluation is intended to determine whether the proposed collaboration structures and indicators can **characterize and explain execution behavior induced by different multi-robot task-allocation strategies**. It does not claim to benchmark or rank the task-allocation algorithms themselves.

## Related MULTI-3 implementation

The multi-robot mission implementation framework is maintained in the separate [gssi-robotics/multi-3-ocpm](https://github.com/gssi-robotics/multi-3-ocpm) repository. Use that repository to inspect or run the **MULTI-3 framework** that drives the multi-robot executions.


## Main features

- Configurable import of event, robot, mission, segment, and task-capability tables.
- Neo4j EKG construction with Task and Control events.
- Personalized EKG aggregation by entity type or identifier.
- Detection and analysis of four paper-aligned collaboration structures:
  - **Robot handover**: work passes between robots within the same objective.
  - **Objective switch**: a robot moves between mission or segment objectives.
  - **Capability-driven return**: a robot returns to an objective after an intermediate task whose capability requirements explain the allocation change.
  - **Parallel collaboration**: objective instances overlap in time and involve robots concurrently.
- Mission, segment, robot, capability, duration, transition, process-map, timeline, and pairwise analyses.
- Single-objective and aggregated Resource Perspectives for robot contribution, capability demand, capability utilization, and collaboration relationships.
- Robot timelines that can include or hide Control events while preserving their explanatory context.
- Downloadable, analysis-ready CSV evaluation package.
- Paper replication logs and reusable EKG loader configurations.

## Event knowledge graph

The importer creates an EKG centered on the following concepts:

- `Event` nodes store the event identifier, activity, start/end timestamps, source log, and `Type` (`Task` or `Control`).
- `Entity` nodes represent objects such as `Robot`, `Mission`, and `Segment`.
- `Capability` nodes capture robot capabilities and task requirements.
- `CORR` relates events to participating entities.
- `PART_OF` represents entity containment, such as segments belonging to missions.
- `HAS` and `REQ` capture available and required capabilities.
- `DF` represents directly-follows relations among Task events for each process perspective.
- `DF_Control` represents the complete Task/Control event sequence of each robot.

The personalized aggregation module creates `Class` nodes, `OBS` relations, and aggregated `DF_C` relations. Classes may be defined by entity type-level attributes or individual identifiers.

## Repository structure

```text
OC-M3/
├── app/                         Streamlit application and analysis views
├── query-lib/                   EKG construction, Cypher queries, and evaluation utilities
└── replication-data/            Paper replication inputs and results
    ├── agriculture/
    ├── cleaning/
    ├── order_management/
    └── scalability_analysis/
        ├── event_data/          Logs for scalability analysis
        ├── results/             Recorded measurements, derived tables, and figures
        └── scalability_analysis.ipynb  Analysis of the recorded measurements
```


## Requirements

### Running the application

- Python 3.10 or newer (development currently uses Python 3.12)
- Neo4j 5.x
- Graphviz, including the system `dot` executable
- Python packages: `streamlit`, `pandas`, `neo4j`, `plotly`, `graphviz`, and `openpyxl`

Create a virtual environment and install the Python dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install streamlit pandas neo4j plotly graphviz openpyxl
```

Install the Graphviz system package if it is not already available:

```bash
# macOS with Homebrew
brew install graphviz

# Debian/Ubuntu
sudo apt-get install graphviz
```

Neo4j must be running before EKG creation or analysis. The application defaults to `neo4j://localhost:7687`. Each imported log is isolated in a dedicated database named `ekg-<log-name>`; this requires Neo4j multi-database support and `CREATE DATABASE` privileges for first-time creation.

### Analyzing scalability experiments

To [rerun the EQ4 analysis](#rerun-the-scalability-analysis-eq4), you only need Python and the notebook dependencies. You can skip Neo4j, Graphviz, and the Streamlit application. From the repository root, create a separate environment and install the packages with the following commands.

```bash
python3 -m venv .venv-analysis
source .venv-analysis/bin/activate
python -m pip install jupyterlab ipykernel numpy pandas matplotlib scipy scikit-learn
```

## Run the application

From the repository root:

```bash
source .venv/bin/activate
streamlit run app/main.py
```

The interface contains three modules:

1. **Load EKG** maps CSV/XLSX columns, validates the input schema, creates a loader configuration, and executes the EKG construction queries.
2. **Aggregate EKG** builds and visualizes a personalized class-level aggregation, including class durations and aggregate duration summaries.
3. **Collaboration Analysis** instantiates the collaboration queries and provides evaluation panels, timelines, process maps, tables, and downloadable data.

Enter the Neo4j connection settings once in the shared sidebar. Use **Refresh EKG databases** to discover loader-created databases and select the active one. The selected database is passed to aggregation and collaboration-analysis sessions, and changing it invalidates results cached from the previous graph.

## Run scalability experiments

With the project's virtual environment active and `NEO4J_PASSWORD` set in your environment, run from the repository root:

```bash
python app/scalability_test.py replication-data/agriculture/baseline.json \
  replication-data/cleaning/baseline.json --repetitions 3 \
  --output scalability.jsonl --delete-db
```

Each repetition creates a fresh Neo4j database, so the connection needs multi-database support and database creation privileges. `--delete-db` drops each run's database after its result is written and requires drop privileges. Omit it to keep the run databases. Use `--uri` and `--user` (or `NEO4J_URI` and `NEO4J_USER`) to override the local connection defaults. Neo4j must be able to read the configured CSV files through its existing `LOAD CSV` setup.

The main output (`scalability.jsonl` in the example) contains EKG counts, loading time, and query timings, with one record per repetition. Revealing and diagnosis totals sum the respective query times. Overall is their sum. Query timings include result consumption and normalization. Loading timing covers construction queries after database creation.

The runner defaults to compact occurrence queries. They use the same
matches and return one row per match with its temporal metrics, without
sorting or attaching UI evidence. Use `--full-occurrences` to benchmark those
queries with evidence and ordering. The export records `occurrence_query_mode`.
Compare timings within the same mode.

If Neo4j rejects a timed query because of its transaction memory limit, the
runner records the failure and continues with the remaining queries. Affected
phase totals and the overall total are `null`. The runner exits nonzero after
exporting the incomplete results.

Add `--include-performance-context` to compute the duration and activity-transition tables after the timed analysis and write them to `scalability.performance-context.jsonl`. Both files share the run identifiers. By default the runner skips these extra queries and writes only the main file.

For a batch of logs that share the same schema, place the event CSVs in
`replication-data/scalability_analysis/event_data/` and run:

```bash
python app/scalability_test.py --event-dir --repetitions 3 --delete-db
```

By default, the script writes `scalability-batch.jsonl` to
`replication-data/scalability_analysis/results/`. Pass `--output`
to choose a different filename or directory.

Batch mode uses the directory's `config.json`, resolves shared table paths
relative to that config, and skips those tables when scanning for event CSVs.
The scalability config expects event filenames of the form
`<scenario>_rX_mY_sizeZ.csv` and uses `robot_table_X.csv` next to `config.json`
for the robot attributes. Numbered robot tables are excluded from the event scan.
It processes the event files by increasing byte size, uses each filename stem
as `log_name`, and records the actual CSV path as `event_path`. For filenames
that follow this pattern, each record includes `scenario` (the scenario
prefix), `robot_count` (X), `mission_count` (Y), and `mission_size` (Z). For other
filenames, `scenario` comes from the JSON config filename.
Pass a path to `--event-dir` to scan a different directory.

## Run with Docker Compose

Start Docker and run the commands below from the repository root. The examples
use [`.env.test`](.env.test), which contains a shared password for local testing
and sets Neo4j Enterprise to evaluation mode. Use it if you accept the Neo4j
Enterprise evaluation terms.

The startup commands below include `--build`, which builds the Python image
before starting the selected services. To build the shared image separately
without starting any containers, run:

```bash
docker compose --env-file .env.test build app
```

The web application and scalability benchmark use this image. Compose pulls
the Neo4j image when needed.

### Start the web application

```bash
docker compose --env-file .env.test up --build -d
```

This starts Streamlit and Neo4j. Open [http://localhost:8501](http://localhost:8501)
and leave the upload directory at its default so Neo4j can read uploaded files.
To check startup, run `docker compose --env-file .env.test logs -f app neo4j`.

### Run only the scalability batch

Put the event logs and numbered robot tables in
[`replication-data/scalability_analysis/event_data/`](replication-data/scalability_analysis/event_data/).
If Streamlit is already running and you want to stop it, run
`docker compose --env-file .env.test stop app`.

```bash
docker compose --env-file .env.test run --build --rm scalability
```

This starts Neo4j if needed and runs three repetitions per event log. It saves
`scalability-batch.jsonl`
in `replication-data/scalability_analysis/results/` on the host,
mounted as `/results` in the container. The benchmark requires fresh output
filenames. To specify a the number of repetitions and a custom name:

```bash
docker compose --env-file .env.test run --rm scalability \
  --event-dir --repetitions 3 --output /results/scalability_data.jsonl --delete-db
```

### Stop the stack

```bash
docker compose --env-file .env.test down
```

This keeps the Neo4j data and uploaded CSVs in named volumes and leaves the
benchmark results in `replication-data/scalability_analysis/results/`.
After the benchmark exits, Neo4j
stays running until you stop the stack.

### Use your own password and license settings

For a personal configuration, copy `.env.example` to `.env` and fill in
`NEO4J_PASSWORD` and `NEO4J_ACCEPT_LICENSE_AGREEMENT`. Set the agreement to
`eval` if you accept the evaluation terms or `yes` if you accept the applicable
Enterprise license. Compose reads `.env` automatically, so omit
`--env-file .env.test` from the commands above. Git ignores `.env`. If you
reuse an existing Neo4j volume, use the password set when it was initialized.

To compare baseline and indexed runs on the same logs, use separate output files:

```bash
python app/scalability_test.py --event-dir --repetitions 3 --delete-db --output baseline.jsonl
python app/scalability_test.py --event-dir --repetitions 3 --delete-db --output indexed.jsonl --indexes
```

`--indexes` requires index creation privileges. It creates non-unique range
indexes on `Event(event_id)`, `Entity(type, id)`, and `Event(Type, end)` and waits
for them before import. The timestamp index supports Control event and previous
Task lookups. The export records `indexes_enabled`, `index_names`, and `index_setup_seconds`
(`null` for baseline). EKG loading time includes maintaining the indexes during
import. Compare EKG counts and each query's `row_count` for the same event log
alongside the timing measurements.

## Use the replication data

[`replication-data`](replication-data) contains the [scalability measurements](#rerun-the-scalability-analysis) and the fixed EKG inputs for the other analyses. The fixed inputs cover three scenarios and three task-allocation strategies, for a total of nine execution logs:

| Scenario | Event logs | Loader configurations | Shared tables |
| --- | --- | --- | --- |
| Agriculture | `agriculture_{baseline,capability-preserving,closest}.csv` | `{baseline,capability-preserving,closest}.json` | `robot_table.csv`, `task_table.csv` |
| Cleaning | `cleaning_{baseline,capability-preserving,closest}.csv` | `{baseline,capability-preserving,closest}.json` | `robot_table.csv`, `task_table.csv` |
| Order management | `order_management_{baseline,capability-preserving,closest}.csv` | `{baseline,capability-preserving,closest}.json` | `robot_table.csv`, `task_table.csv` |

Each scenario directory contains:

- one event log per allocation strategy;
- `robot_table.csv`, which declares each robot's semicolon-separated capabilities;
- `task_table.csv`, which declares each task's semicolon-separated required capabilities;
- one JSON loader configuration per strategy, containing the complete column mapping and recommended `log_name`.

The CSV logs are the direct replication inputs for OC-M3. The JSON files are **OC-M3 loader configurations**, not MULTI-3 execution configurations. To regenerate executions rather than analyze the provided logs, use the [MULTI-3 implementation repository](https://github.com/gssi-robotics/multi-3-ocpm) and follow its documentation, then import the generated event tables into OC-M3.

### Import a replication log

The most portable procedure is to configure the importer from the supplied CSV files:

1. Start Neo4j, launch the Streamlit application, and open **Load EKG**.
2. Choose a unique **Log name**. The committed JSON for the selected execution provides the paper-facing value, such as `agri_baseline`, `clean_capability_preserving`, or `om_closest`.
3. Upload the selected scenario/strategy event log and map `event_id`, `activity`, `event_type`, `start_time`, and `end_time` to their corresponding fields.
4. Map the entity columns as `robot_id` to **Robot**, `mission_id` to **Mission**, and `segment_id` to **Segment**.
5. Upload the scenario's `robot_table.csv` as the optional Robot attribute table. Use `robot_id` as its unique identifier and include `capabilities`. Mission and Segment entities can be created directly from the event log.
6. Upload the scenario's `task_table.csv` as the task-capability table. Map `task_name` to the task/activity field and `required_capability` to the capability field.
7. Generate the backend configuration, review the target `ekg-<log-name>` database, and select **Create EKG**.
8. Repeat these steps for the other executions that must be analyzed. Each log is intentionally stored in its own Neo4j database.

Alternatively, select **Optional loader config JSON** and upload the strategy's JSON file. These committed configurations contain absolute file paths from the machine on which they were prepared. Before using one on another machine, replace every `path` value with the absolute path to the corresponding CSV in the local checkout. The UI validates the resolved paths before EKG creation.

### Analyze a replication log

1. In the shared sidebar, select **Refresh EKG databases**.
2. Select the `ekg-<log-name>` database for the execution to analyze.
3. Open **Aggregate EKG** or **Collaboration Analysis**. All subsequent queries, metrics, tables, and visualizations use the active database.
4. When switching to another execution, change the active database in the same selector. The analysis state is refreshed so results from different executions are not mixed.


### Extract the evaluation package

1. Refresh the EKG database list and select the database containing the desired replication log.
2. Open **Collaboration Analysis** and connect to the selected database.
3. Generate the evaluation dataset.
4. Inspect any export table directly in the interface or select **Download evaluation package (.zip)**.

The ZIP contains the following principal CSV files:

| File | Purpose |
| --- | --- |
| `strategy_summary.csv` | Paper-facing comparison by strategy and objective perspective. |
| `occurrence_counts.csv` | Collaboration-structure counts by strategy and perspective. |
| `occurrences.csv` | Concrete event-level occurrences, temporal values, capabilities, and Control-event context. |
| `indicators_long.csv` | Tidy, long-format analytical indicators for statistical analysis. |
| `collaboration_variants.csv` | Mission-level collaboration signatures, continuity, and performance measures. |
| `robot_handover_network.csv` | Directed robot-to-robot handover edges and temporal context. |
| `entity_duration_summary.csv` | Mission, robot, and segment elapsed-duration distributions. |
| `activity_duration_summary.csv` | Task and Control activity execution-duration distributions. |
| `activity_transition_summary.csv` | Task `DF` and all-event robot `DF_Control` transition-time distributions. |

Durations and transition times in the evaluation CSVs are expressed in seconds. The `strategy` column corresponds to the EKG `Log` property selected in the UI. To compare strategies or scenarios, export each dedicated database and combine equivalent CSV tables using this column while retaining the scenario and loader configuration as provenance.


### Analyze scalability data

The [scalability analysis notebook](replication-data/scalability_analysis/scalability_analysis.ipynb) uses 144 recorded runs covering 48 combinations of robot count, mission count, and mission size, with three repetitions each. You can analyze these measurements without importing logs or [running new experiments](#run-scalability-experiments).

Activate the [notebook environment](#scalability-analysis-from-recorded-measurements) and launch JupyterLab from the repository root with these commands.

```bash
source .venv-analysis/bin/activate
cd replication-data/scalability_analysis
jupyter lab scalability_analysis.ipynb
```

Choose **Run → Run All Cells**. The notebook reads `results/scalability_data.jsonl`, falling back to `results/scalability_data.csv` if the JSONL file is absent. It checks the repetitions, averages query times by configuration, and compares revealing and diagnosis times with graph size and collaboration occurrence counts.

Running all cells overwrites the derived tables and figures in [results](replication-data/scalability_analysis/results). It refreshes `scalability_data.csv` when reading JSONL, writes `diagnosis_occurrence_regression.csv` and `query_correlation_comparison.csv`, and saves PDF plots in `results/figures/`.

## Input expectations

The importer is configurable, but a valid event table must provide columns that can be mapped to:

- a unique event identifier;
- an activity name;
- an event type whose values are `Task` or `Control`;
- start and end timestamps;
- the relevant entity identifiers, such as robot, mission, and segment.

Timestamps should be ISO-8601 compatible, for example `2026-01-01T08:00:00`. A task-capability table maps task/activity names to required capabilities, while the robot table identifies robots and their available capabilities.

## Reproducibility notes

- Import each execution log into its dedicated `ekg-<log-name>` database. This prevents identifier collisions and keeps analytical queries independent of log filters.
- Use distinct `log_name` values; they determine the database name, the EKG `Log` property, and the strategy identifier in exports.
- Select each database in turn when extracting results. Combine evaluation files externally only when that merge is intentional and documented.
- Control events are included in robot `DF_Control` sequences for explainability but excluded from Task-only `DF` inference.
- Parallel collaboration counts overlapping objective instances. It is not a synchronization relation between missions.
- Generated results depend on the selected scenario, allocation policy, robot fleet, seed, and generator version. Record all of these with reported results.

## Citation

If you use this software or the replication data, please refer to the submitted paper _Object-Centric Collaboration Mining for Adaptive Multi-Robot Missions_. Full bibliographic metadata will be added after publication.

## License

TBD.
