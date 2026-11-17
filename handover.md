# SC_Analyst handover

Snapshot: 2026-11-17. Application version: `0.1.0`; QC template: `qc_v2`. Repository: [Cpoo1e/SC_Analyst](https://github.com/Cpoo1e/SC_Analyst). Current development workspace: `D:\Coding_Projects\sc_ana`.

This document describes the implemented QC milestone. The source files remain authoritative when behavior changes. The implementation checkpoint is `9e845c7`; subsequent fixes preserve cell identifiers (`4810b55`) and constrain model tool arguments (`4141bfc`).

## 1. Purpose and current scope

The long-term goal is local, LLM-assisted scRNA-seq analysis with a clean interface, visible progress, review checkpoints and revisable decisions. The delivered milestone covers count-matrix import, QC metrics, evidence-guided filter planning, exclusion previews and filtered-count export.

Everything used during analysis runs on the user's computer. The current LLM chooses QC actions, thresholds or abstentions, methods and explanations. The application binds validated decisions into restricted Python template calls. It does not currently let the model write or execute unrestricted analysis programs. Extending template-based code generation to later analysis stages remains future work.

| Implemented | Important boundary |
| --- | --- |
| Local Docker deployment, browser GUI and Ollama model selection | Current Compose configuration uses CPU inference; GPU support is not configured |
| Multiple count-matrix formats and explicit sample metadata | FASTQ processing and alignment are not implemented |
| Automatic, user-fixed and disabled QC thresholds | Auto can decline a threshold; no scientific cutoff is mandatory |
| Evidence tools, structured policy validation and audit history | Correct structure and citations do not establish biological correctness |
| Stage progress, pause/resume, retries and revisions | Pause takes effect at a stage boundary, not inside an ongoing computation |
| Detailed QC page, searchable records, HTML reports and exports | No normalization, dimensionality reduction, clustering, differential expression or annotation pipeline |
| All cells contribute to computations | Matrices still need to fit in memory; there is no disk-backed large-data engine |

Doublet detection, ambient RNA correction and empty-droplet calling are not implemented. High counts or detected-gene numbers alone are not classified as doublets. Existing cell-type labels can be summarized, but the app does not infer cell types.

## 2. Access and operation

### Browser address

Open **[http://127.0.0.1:8000/](http://127.0.0.1:8000/)** on the computer running Docker. [http://localhost:8000/](http://localhost:8000/) is an alternative. The README uses the explicit IPv4 address because Compose publishes `127.0.0.1:8000:8000`.

On 2026-11-16, both addresses returned HTTP 200 and the title `SC_Analyst · Analysis workspace` through the running gateway. These were read-only URL checks, not a complete browser interaction test. Port 8000 is HTTP, not HTTPS. The binding is local-only; this configuration does not publish the app to other computers.

### Start, update and stop

Run commands from the repository root. The following are operating instructions; documentation changes do not require executing them.

```powershell
cd D:\Coding_Projects\sc_ana
docker compose up -d --build --force-recreate gateway
```

This builds the app and starts/recreates the gateway with its app and Ollama dependencies. Refresh the browser after source updates. The app source is copied into the image, so refreshing without rebuilding will not load changed Python or frontend files. A rebuild can require internet access for base images and dependencies.

If images are already built and no source changed, start with `docker compose up -d gateway`. Inspect service status with `docker compose ps` and service logs with `docker compose logs --tail 100 gateway app ollama`.

`docker compose stop` stops the services while retaining containers and volumes. `docker compose down` removes the project containers and networks while retaining named volumes. Do not use `docker compose down -v` unless deliberately deleting the saved analyses and downloaded models.

Closing the browser does not stop analysis. A requested pause completes the active stage. Stopping the application can terminate the worker; completed checkpoints remain available, and interrupted work is recomputed when resumed.

### Install a local model

The model-download service is a separate setup profile with internet access. Stop the normal Ollama service before using the downloader because they share the model volume:

```powershell
docker compose stop ollama
$env:MODEL = 'qwen2.5-coder:7b'
docker compose --profile setup run --rm model-download
docker compose up -d gateway
```

The script starts a temporary Ollama server, waits for readiness, pulls the selected model and stops that server on exit. Refresh models in the GUI afterward. `qwen2.5-coder:7b` was the installed model used for tool-schema validation; that test is not a scientific endorsement of its QC choices. Model names are not hardcoded as the application's required model.

## 3. Deployment and configuration

```mermaid
flowchart LR
    B[Local browser] -->|127.0.0.1:8000| G[nginx gateway]
    G --> A[FastAPI app]
    A --> W[One scientific worker subprocess]
    W --> O[Local Ollama]
    D[Host data directory] -->|Read-only mount| W
    A --> R[Runs volume]
    W --> R
    O --> M[Models volume]
```

| Component | Configuration and responsibility |
| --- | --- |
| `gateway` | `nginx:stable-alpine`; joins `browser` and `local` networks; publishes only IPv4 loopback port 8000; proxies to `http://app:8000` |
| `app` | Built from `python:3.12-slim`; runs Uvicorn on container port 8000 as user `analyst`, UID 10001; hosts API, static files, coordinator and worker subprocesses |
| `ollama` | `ollama/ollama:latest`; listens on container port 11434; has no host port published; `OLLAMA_NO_CLOUD=1` |
| `model-download` | Optional `setup` profile; uses a separate `download` network and shares Ollama's models volume |
| `local` network | Docker internal network connecting gateway, app and Ollama; analysis services are not attached to the download network |
| `./data:/data:ro` | Host inputs; the browser selects relative paths rather than uploading count matrices |
| `runs:/runs` | Saved analyses and checkpoints; normally the Compose volume `sc-analyst_runs` |
| `models:/root/.ollama` | Downloaded Ollama models; normally `sc-analyst_models` |

The app has a read-only container root, a `/tmp` tmpfs, dropped Linux capabilities and `no-new-privileges`. nginx forwards the original Host header and has a 3600-second proxy read timeout. Access logs are disabled. The app's active analysis can continue independently of an individual browser request.

FastAPI accepts Host values `localhost`, `127.0.0.1` and `testserver`. Mutating requests reject mismatched Origin headers and cross-site browser requests. Responses use a same-origin content security policy, block framing, set `X-Content-Type-Options: nosniff` and disable response caching. These local boundaries do not provide authentication or a multi-user permission model.

| Setting | Default | Meaning |
| --- | --- | --- |
| `SC_DATA_ROOT` | `/data` in Docker; `data` outside it | Boundary for accessible inputs |
| `SC_RUN_ROOT` | `/runs` in Docker; `results` outside it | Run manifests and stage artifacts |
| `SC_OLLAMA_URL` | `http://ollama:11434` in Docker; `http://127.0.0.1:11434` otherwise | Local inference endpoint |
| `SC_LLM_CONTEXT` | `16384` | Requested model context; minimum accepted value is 4096 |
| `MODEL` | No default in downloader | Model to explicitly download |
| `SC_TEST_OLLAMA_MODEL` | Unset | Opt-in real-runtime test; not an analysis setting |
| `OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS` | `1` in the image | Limit numerical-library threads |

Compose exposes `SC_LLM_CONTEXT` as a host environment substitution. Other image settings require an explicit Compose override if they need changing. A larger context can increase inference memory use; the requested options do not guarantee a model supports that window.

Dependencies are bounded ranges for AnnData, FastAPI, h5py, NumPy, pandas, Pydantic, SciPy and Uvicorn. There is no lockfile or pinned Ollama/nginx image digest. Capture the actual image and package environment when preserving a reproducible analysis.

## 4. Inputs and setup

| Input | Interpretation |
| --- | --- |
| 10x MTX directory | `matrix.mtx` or `.mtx.gz`, `barcodes.tsv` or `.tsv.gz`, and `features.tsv` or legacy `genes.tsv`, optionally gzipped; converted from genes × cells to cells × genes |
| Modern 10x `.h5` / `.hdf5` | Reads the `matrix` group; legacy 10x HDF5 layouts are not supported |
| AnnData `.h5ad` | Uses `X` unless an explicit counts layer is selected |
| CSV / TSV | Cells in rows; first column contains cell IDs; remaining header columns are unique gene IDs; no automatic transpose |

Where supplied, 10x feature types are restricted to `Gene Expression`. A counts-layer option applies only to `.h5ad`. CSV/TSV identifiers preserve leading zeros, including files whose first header cell is blank. Numeric matrix values are converted separately from identifiers.

Input validation rejects empty matrices, missing counts, duplicate or blank cell/feature identifiers, non-finite or negative counts, fractional counts and values exceeding exact float64 integer representation (`2**53`). Imported matrices are converted to CSR with float64 values, duplicate sparse entries are summed and explicit zeros are removed. Integer-like values do not prove a matrix is biologically raw; users must choose the correct source/layer.

Optional metadata is CSV or TSV with `cell_id` and `sample` columns. IDs must be unique and match the matrix exactly. Metadata rows are aligned to matrix order; additional columns are attached to observations. Otherwise an existing AnnData `sample` column is used, or every cell receives `sample_1`. Missing/blank sample assignments are rejected. Duplicate gene symbols are allowed when feature IDs themselves are unique.

Dataset context consists of species, tissue, preparation (`unknown`, `whole_cell`, `single_nucleus`, `mixed`), assay and notes. Unknown details can remain blank. These values inform reasoning rather than select fixed threshold presets. The context fields are not independently verified.

The file browser is restricted to `SC_DATA_ROOT`, hides dot-prefixed entries and rejects paths or directory links escaping that root. For the example host layout `data/pbmc3k/filtered_gene_bc_matrices/hg19`, enter `pbmc3k/filtered_gene_bc_matrices/hg19`, not an absolute Windows path.

## 5. QC measurements and filtering

### Metrics

`calculate_metrics()` in `science.py` calculates:

| Unit | Measurements |
| --- | --- |
| Cell | Total counts, detected genes, mitochondrial count percentage, cytosolic ribosomal percentage, haemoglobin percentage, sample assignment and selected supplied annotations |
| Gene | Gene symbol, number of cells with nonzero expression, total counts, mitochondrial flag and descriptive gene group |
| Sample | Cell count; metric histograms with 48 bins; min, p01, p05, median, p95, p99 and max |

Mitochondrial matching uses `var['gene_symbols']` if present, otherwise feature IDs. The configured prefix defaults to `MT-` and is case insensitive. An empty prefix disables matching. No matching genes makes automatic mitochondrial filtering unavailable; stored zero percentages are not positive evidence that the biology lacks mitochondrial expression.

For zero-count cells, percentage metrics are stored as zero to avoid division by zero, and the summary reports those cells for review. No automatic zero-cell removal occurs unless the selected policy removes them.

Ribosomal and haemoglobin groups use the explicit human/mouse symbol patterns in `reporting.py`, with group precedence mitochondrial → ribosomal → haemoglobin → other. These are not complete biotype annotations. Category membership alone does not remove genes or cells.

### Thresholds

| Parameter | Metric and unit | Filtering rule |
| --- | --- | --- |
| `min_genes` | Detected genes, genes/cell | Remove cells below the bound |
| `max_genes` | Detected genes, genes/cell | Remove cells above the bound |
| `min_counts` | Total counts, counts/cell | Remove cells below the bound |
| `max_counts` | Total counts, counts/cell | Remove cells above the bound |
| `max_pct_mt` | Mitochondrial fraction, percent | Remove cells above the bound |
| `min_cells_per_gene` | Nonzero detections, cells/gene | Remove genes detected in fewer retained cells than the bound |

Bounds are inclusive: equality passes. Gene-count bounds must be whole numbers; gene prevalence is a positive integer or null. Percentages are bounded to 0–100. Inverted lower/upper bounds are invalid. The five cell thresholds can differ per sample; gene prevalence is a single shared rule across retained cells.

The GUI has three modes. **Auto** leaves the request value null so the model may choose a value or abstain. **Value** sets a fixed value the model cannot change. **Off** adds the parameter to `disabled`, preventing it from being enabled. Fixed and disabled simultaneously is invalid. Manual analysis needs no LLM when every available threshold is fixed or disabled.

Cell rules act on original imported metrics first. Gene prevalence is then calculated across retained cells and the gene rule is applied. The app recalculates final metrics after both filters, but does not reapply cell thresholds to those recalculated values. A retained cell can therefore have fewer final genes/counts than its original filtering metric; the report explains this and flags retained cells becoming zero-count after gene filtering.

## 6. Local LLM protocol

### Responsibilities and evidence

`llm.py:SYSTEM_PROMPT` is the authoritative prompt. It asks for dataset-specific reasoning, optional thresholds, descriptive use of percentiles, investigation rather than doublet claims for high counts, verified numeric evidence and abstention/questions when information is insufficient. Context and tool results are explicitly treated as data rather than instructions.

The model receives biological context, sample labels, aggregate QC statistics, input-cell gene prevalence, unit definitions, application-owned decision slots, fixed/disabled settings, tool descriptions, JSON schemas and action examples. It can request further distributions and candidate impacts. The full expression matrix is not inserted into the prompt; Python calculates the requested evidence locally. The prompt asks it to use supplied context, distinguish deliberate no-filter choices from unfinished investigation and consider evidence-supported heuristics with uncertainty.

Ollama calls use `/api/tags` and `/api/chat`, non-streaming responses, temperature 0, seed 0 and the requested context window. The client disables HTTP proxies and accepts only HTTP endpoints at `ollama`, `localhost`, `127.0.0.1` or `host.docker.internal`, without URL credentials. Inference timeout is 1800 seconds; tag lookup timeout is 5 seconds; responses over 2,000,000 bytes are rejected. Installed model entries advertising remote inference, or containing `cloud` in their name, are excluded.

### Fixed decision slots

The application assigns `decision_001`, `decision_002`, etc. from available automatic parameters and sorted sample IDs. The map is deterministic for an unchanged request/sample set, but IDs are local to that run configuration, not global identifiers across revisions. Fixed, disabled and unavailable thresholds do not receive slots. The shared gene decision has sample `*`.

For a configuration with only automatic `min_genes`, the supplied map could be:

```json
{
  "decision_001": {
    "sample": "sample_1",
    "parameter": "min_genes",
    "unit": "genes/cell"
  }
}
```

The LLM cannot supply or override this metadata. Its final policy has a `decisions` object with exactly those required keys and no additional keys. Repeated JSON keys are rejected rather than silently overwritten.

### Evidence actions

Each action has its own strict argument object. `tool_response_schema()` builds an `anyOf` schema pairing each action with its corresponding arguments. The same Pydantic argument models validate calls before execution. Unknown fields are rejected; null optional query fields and explicit default transforms are normalized.

| Action | Arguments | Result |
| --- | --- | --- |
| `inspect_metric` | Exact sample and one of `n_genes`, `total_counts`, `pct_mt`, `pct_ribo`, `pct_hb`; optional percentile; optional positive MAD multiplier with explicit min/max direction and identity/log1p transform | Median, unscaled MAD, 48-bin histogram, available Spearman associations, optional verified quantile or measured MAD bound |
| `inspect_gene_prevalence` | `{}` | Input-cell gene detection quantiles and zero-detection gene count |
| `preview_filters` | `{"values": {"decision_001": null}}`, including every actual slot ID | Validated template execution, per-sample retention, failed-rule counts, gene retention, empty-result flag, resolved thresholds and gene prevalence on retained cells |
| `finish` | `{}` | Readiness signal requesting a separate reasoned proposal; no prior preview is required |

Known sample labels, available cell metrics, exact preview IDs and threshold types/ranges are placed in the generation schema. Runtime validation still checks bounds and relationships. MAD bounds use median ± multiplier × unscaled MAD; log1p bounds are back-transformed, nonnegative bounds are enforced, percentages are capped at 100, and detected-gene bounds round outward. A zero MAD produces no candidate bound. These measurements do not prove that a distribution tail is poor quality.

Each measured fact receives an identifier such as `fact_00001`, with sample, metric, statistic, numeric value, unit and population context. Quantile facts record their requested percentile. Post-filter gene evidence includes a population identifier derived from the exact canonical candidate code's SHA-256 hash.

Repeated previews of identical canonical code reuse the measured result and fact IDs. They still update which candidate is latest. Feedback asks the model to finish when ready to propose, or inspect further evidence, rather than repeat an unchanged preview. Exploratory values are not treated as final decisions.

### Final policy and validation

`finish` first requests a complete reasoned proposal. Its schema fixes slot IDs and threshold types/ranges, while leaving automatic values free to differ from exploratory previews. Numeric methods require numeric values and citations; abstaining methods require null. The proposal exchange receives a compact context with dataset context, fixed/off settings, eligible evidence, measured evidence-action results and any exploratory preview. The app renders and previews the proposed values automatically if they differ from the latest candidate, or no preview exists.

After a changed proposal, the model reviews measured retention/failures against its reasoning and can revise again. Guidance explains inclusive bounds and prohibits claiming exclusions contradicted by the preview. A response confirming the latest preview's values proceeds to evidence validation. Its gene citations must use that candidate's population. A proposal already matching an exploratory preview can also validate directly. Full earlier history remains in the audit; `policy_mode` distinguishes proposal, measured-impact review and final repair. Policy generation receives the full schema through Ollama's `format` field without also copying it into message text. Repairs replace the compact request and include the rejected response rather than repeatedly appending large schemas.

Primary final citation choices are constrained to the slot's sample/metric, with gene facts restricted to the exact candidate population. Numeric decisions require at least one citation; null values only permit abstaining methods. An abstaining single-slot example is:

```json
{
  "explanation": "No lower detected-gene bound is justified yet.",
  "methodology": "Retain cells while requesting biological context.",
  "decisions": {
    "decision_001": {
      "value": null,
      "method": "insufficient_evidence",
      "rationale": "The supplied distribution alone does not establish poor quality among low-gene cells.",
      "evidence": [],
      "missing_information": ["Which populations are expected to have low detected-gene counts?"],
      "percentile": null
    }
  },
  "information_requests": []
}
```

Allowed methods are `direct`, `quantile`, `mad`, `no_filter`, `investigate` and `insufficient_evidence`. The first three require a numeric value; the latter three require null. Investigation and insufficient evidence require a specific question or next step. Known context labels (`species`, `tissue`, `preparation`, `assay`) are expanded into application-owned questions in both request lists and deduplicated. Other bare QC parameter names, blanks and vague placeholders remain invalid. Full questions/steps are preserved. Normalization supplies no answers, thresholds or evidence, leaves questions unresolved and preserves raw responses in the audit. Schema descriptions request full questions or `[]`; semantic usefulness still needs review. Only a quantile decision may contain a percentile.

Runtime validation checks admissible method/percentile/citation combinations: a quantile claim must use a measured matching value at its stated percentile, and a MAD claim must use a matching bound in the correct direction. A confirmed policy needing citation/format repair receives `policy_request()` with fixed `candidate_values`, `decision_methods` and schema branches coupling those fields. Direct bounds still need their own sample/metric evidence; this does not independently validate the biological cutoff.

The application renders Python from these values and fixed user settings. The only accepted calls are literal `qc.apply_sample(...)` operations for every known sample followed by `qc.filter_genes(min_cells=...)`. AST validation rejects imports, assignments, loops, arbitrary calls, expanded arguments, changed fixed settings, enabled disabled filters and invalid bounds. Saved code is validated again before execution. This remains a deliberately restricted executor, not a sandbox for arbitrary Python.

Generated code has a 100,000-character budget. Together with response/context limits, this is an implementation constraint rather than a cell-count or dataset-size cap.

Before accepting a policy, the app verifies exact slot coverage, that its canonical code matches the latest preview, that cited evidence IDs exist and that numeric thresholds cite their own sample/metric. Claimed quantiles and MAD bounds must match measured facts. Gene-filter evidence must match the final candidate's retained-cell population. Integer and floating JSON representations are normalized so equivalent values produce identical code. The latest preview is tracked explicitly, including when a previously cached candidate is revisited.

Direct-bound citations establish a connection to the correct measured metric; they do not independently prove that the bound is scientifically justified. Free-text reasoning, biological assumptions and every numeric statement in narrative text are not mechanically verified.

The planner allows at most 16 responses and stops after two validation failures. These limits protect the inference loop, not dataset size. Proposal-format repairs retain freedom to choose values; final-policy repairs preserve the confirmed preview and current evidence catalog. Errors needing new measurements return to the action phase. Citation errors identify the decision, expected sample/metric and eligible IDs. Repairs never silently attach facts on the model's behalf. There is no standard-threshold fallback.

Questions, investigative/insufficient-evidence decisions, an empty candidate result, or an automatic policy selecting no filters force a review pause after planning. The decision audit records `no_filters_selected`. Users can revise context/settings or explicitly continue the saved policy with unresolved bounds unset. Continue does not replan. An export with no retained cells or no retained genes is rejected.

## 7. Execution, checkpoints and revisions

`RunManager` owns one active scientific job at a time. Each run has a 32-character lowercase hexadecimal ID and a durable `run.json` manifest containing its request, parent ID, environment, template version, status, completed stages, events and errors.

```text
import → metrics → plan → preview → export
```

| Stage | Behavior and main artifacts |
| --- | --- |
| `import` | Hash source files before/after import; save immutable `counts.h5ad` and `inputs.json` |
| `metrics` | Save `cells.tsv`, `genes.tsv`, `summary.json`, `report.json` |
| `plan` | Inspect evidence and accept a policy; save `generated_qc.py`, `template.py.txt`, `decision.json`, `attempts.json` |
| `preview` | Apply filters and calculate final diagnostics; save `cells.tsv`, `genes.tsv`, `summary.json`, `report.json`, `report.html` |
| `export` | Reapply the saved policy to imported counts; save `filtered_counts.h5ad`, `report.html`, `provenance.json` |

Every published stage also has `checkpoint.json`, containing file hashes and the recorded environment. Workers first write a `.stage-<uuid>` directory, seal it, then rename it to the completed stage name. Interrupted staging directories are retained; they are not accepted as completed checkpoints. Root-level `planner_progress.json` reports model-loop progress; `failure.json` records worker failure details. A failed plan's full attempts can remain in its hidden staging directory rather than appear in normal artifact downloads.

JSON manifests are replaced atomically after flushing and fsync. Checkpoint verification requires recorded file hashes and an exact environment match. The environment records app/Python versions and actual AnnData, NumPy, pandas, SciPy, h5py and FastAPI versions; it is not a full dependency lockfile and does not record every installed package.

Run states include `running`, `pause_requested`, `paused`, `cancelling`, `cancelled`, `failed` and `completed`. Pauses after metrics and preview are enabled by default. Manual pause requests wait for a safe stage boundary; cancellation terminates the active subprocess. Failed runs can retry using saved settings and verified completed stages. Cancelled or completed runs require a revision rather than direct resume.

At application restart, in-progress states become paused, and analysis does not automatically resume. Environment mismatch requires the original compatible image or a new run. Existing checkpoints are preserved during ordinary app rebuilds, but changed dependency versions can prevent their reuse.

Edits create a child run and preserve the parent. Compatible revisions reuse verified import and metrics checkpoints through hard links, with copy fallback. Compatibility currently compares input path, metadata path, counts layer and mitochondrial prefix. Threshold, model and context changes can reuse those upstream stages. A changed mitochondrial prefix invalidates reuse. Compatibility is path/settings based; it does not rehash current source files during revision reuse. To ingest replacement files at the same path, start a fresh run rather than assuming a revision will reload them.

Worker stdout/stderr are discarded by the coordinator; concise failure artifacts are the primary diagnostics. Missing failure details after abrupt termination can indicate memory exhaustion or another process-level failure. There is no worker heartbeat or resource forecast yet.

## 8. GUI and interpretation

The setup page is `/`. It contains input browsing, optional metadata/layer settings, biological context, local model refresh/selection, threshold modes, automatic-pause controls and saved analyses. Selecting a saved analysis populates its settings; submitting changes creates a revision. Resume always uses the saved request, not unsaved form edits.

When every resolved bound is null, both pages explain that all cells and genes will be retained. Controls say **Continue without filtering**, or **Export unchanged counts** after preview; completed reports explicitly say no filters were applied. This is derived from saved bounds, so older policies receive the warning too. Legacy investigative decisions without a recorded next step are identified. Rebuild the app and create a QC revision to replan an existing all-null policy; continuing or retrying an already published plan preserves it.

The separate QC page is `/qc/<run-id>`. Setup links use `/?run=<run-id>` to return to the selected analysis. Browser local storage remembers the selected run ID, while analysis data and settings remain in server-side run manifests.

Both pages poll about every 2.5 seconds while visible. They display stages, elapsed time, status and planner step details. The QC report refreshes after completed-stage changes. There is no accurate within-stage completion percentage or streamed model-token display.

The QC page includes:

- Overall and per-sample cell/gene/count retention, zero-count warnings and the basis of before/after comparisons.
- Threshold values and source, method, metric/unit, rationale, evidence, missing information, overlapping failures and failures unique to one rule.
- Shared-bin input/final histograms and distribution summaries for detected genes, counts, mitochondrial, ribosomal and haemoglobin percentages.
- A log-transformed counts-versus-genes density plot and descriptive ranked cell counts.
- Exact combinations of failed rules, gene-group retention/count contributions, gene prevalence and ranked genes.
- Retention summaries for supplied `cell_type`, `celltype`, `cell_type_annotation` or `annotation` metadata; no inferred identities.
- Paginated cell/gene exploration, executed code, model provenance, evidence trace, manifest and artifact downloads.

Input and after-filter histogram bins are shared and include the range of both distributions. All cells contribute to metric calculations and density aggregation. Ranked-count display uses up to 256 positions, ranked gene tables show top 25 entries, and density plots use bins; these are display summaries rather than analysis downsampling.

The explorer displays 50 records per page. Its API permits limits 1–200 and reads TSV chunks of 10,000 rows. It supports cells/genes, retention, sample, failed criterion and literal case-insensitive identifier searches. Retention filters are only available after preview; sample filtering is a cell-level UI control. Full tables remain downloadable.

Reports describe failed criteria, not confirmed dead/damaged cells or biological cell identities. Exact failure combinations count each removed cell once; totals for individual rules overlap. Legacy reports are reconstructed where possible and explicitly mark unavailable final metrics. Saved checkpoints are not silently upgraded.

## 9. Export and backup

Exported `filtered_counts.h5ad` contains the retained raw count matrix. Observation columns `qc_total_counts`, `qc_n_genes` and `qc_pct_mt` preserve original input metrics. Recalculated final metrics use `qc_final_total_counts`, `qc_final_n_genes`, `qc_final_pct_mt`, `qc_final_pct_ribo` and `qc_final_pct_hb`. `uns['sc_analyst']` stores JSON with run ID, template, request and recorded environment. This export is not normalized or clustered.

`decision.json` includes the context, model metadata/digest, requested inference options, prompt, attempts, measured facts, accepted preview, explanation, methodology, questions and application-normalized `rationales`. The raw model uses fixed-ID `decisions`; normalization adds trusted metadata to the saved rationale rows consumed by reports. This is intentional compatibility handling, not a second model protocol.

`provenance.json` combines the run manifest, input hashes, accepted decision, generated code, retention and environment. Portable HTML reports are saved at preview and export; the browser QC page provides additional interactive exploration.

Git backs up source, tests and documentation. It does **not** back up datasets, model files or saved analyses. `.gitignore` excludes the standard data/results/model paths, common matrix/model formats, credentials and Python environments. Keep ad hoc debug/backup copies under ignored `results/` rather than committing them.

For a consistent analysis backup, pause or stop computation, preserve the host `data` directory and copy/archive the `runs` volume. Preserve `models` and the compatible Docker image if exact local recovery matters. Named volumes survive ordinary `down`; `down -v` deletes both named volumes. Check package compatibility before restoring runs into a newly built image.

A simple file-copy backup can be taken from stopped existing containers, using a new destination inside the repository:

```powershell
cd D:\Coding_Projects\sc_ana
$snapshotId = Get-Date -Format 'yyyyMMdd-HHmmss'
$backupDir = Join-Path '.\results\backups' $snapshotId
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
docker compose stop
docker cp sc-analyst-app-1:/runs (Join-Path $backupDir 'runs')
docker cp sc-analyst-ollama-1:/root/.ollama (Join-Path $backupDir 'models')
docker compose start
```

This example assumes the default Compose project/container names and retained containers; it does not back up host inputs or Docker images. Model copies can be large. Restore into the corresponding mounts with services stopped, retaining access for the app's non-root user. Do not edit sealed artifacts in place; their hashes will no longer verify.

## 10. API reference

The frontend uses same-origin JSON endpoints. Swagger and ReDoc UI are disabled. Successful mutation bodies use `RunRequest`, except run controls whose request body is unused. Invalid values normally return JSON `detail` with HTTP 400; Pydantic request validation can return HTTP 422.

| Method and route | Purpose / contract |
| --- | --- |
| `GET /` | Setup HTML |
| `GET /qc/{run_id}` | QC HTML; run ID is validated |
| `GET /static/...` | Local JS/CSS assets |
| `GET /api/files?path=` | Browse a directory relative to the mounted input root |
| `GET /api/models` | Installed local models and an `error` field when unavailable |
| `GET /api/runs` | Saved manifests, newest first |
| `POST /api/runs` | Start a new run from a validated request; HTTP 201 |
| `GET /api/runs/{id}` | Manifest, progress, available summaries, saved policy/code, resolved thresholds and artifact names |
| `POST /api/runs/{id}/revise` | Start a child run from a complete replacement request; HTTP 201 |
| `POST /api/runs/{id}/pause` | Request a stage-boundary pause |
| `POST /api/runs/{id}/resume` | Retry/resume saved settings on a paused or failed run |
| `POST /api/runs/{id}/cancel` | Terminate the active worker |
| `GET /api/runs/{id}/qc` | Saved/reconstructed report and current run snapshot |
| `GET /api/runs/{id}/qc/table` | Parameters: `kind`, `state`, `sample`, `reason`, `query`, `offset`, `limit`; returns columns, rows, offset, `has_more` and source stage |
| `GET /api/runs/{id}/artifacts/{stage}/{name}` | Download a non-hidden, non-symlink artifact from a completed stage |

`RunRequest` fields are `input_path`, optional `metadata_path`, optional `counts_layer`, `mt_prefix` (default `MT-`), optional `model`, `dataset_context`, `thresholds`, `disabled`, `pause_after_metrics` and `pause_after_preview`. Unknown fields are forbidden. The complete field types and limits are in `contracts.py`; callers should use that model rather than copy a separate schema into another implementation.

## 11. Source map

| File | Responsibility |
| --- | --- |
| `sc_analyst/contracts.py` | User requests, threshold constraints, decision models, typed action arguments, dynamic tool schema, decision IDs, code rendering and AST validation |
| `sc_analyst/llm.py` | Local Ollama HTTP client/model listing, evidence/proposal/final-validation loop, automatic candidate preview, response repairs, evidence cross-checking and audit creation |
| `sc_analyst/evidence.py` | Saved-metric queries, measured facts, distributions/associations, lazy count loading and candidate previews |
| `sc_analyst/science.py` | Matrix readers, input preparation, hashing, QC calculations, filter context and restricted execution |
| `sc_analyst/runs.py` | Single-job coordination, subprocess lifecycle, pause/cancel/retry, restart recovery and revision reuse |
| `sc_analyst/worker.py` | One-stage worker entry point, artifact generation, final metrics, exports, checkpoint publication and failure capture |
| `sc_analyst/storage.py` | Stage order, UTC timestamps, atomic JSON writes, environment capture and checkpoint integrity |
| `sc_analyst/reporting.py` | Measured diagnostic aggregates, gene-symbol categories, threshold/report metadata and portable HTML |
| `sc_analyst/api.py` | FastAPI lifespan, security headers, local file browsing, run/control/report endpoints and artifact access |
| `sc_analyst/__init__.py` | App version |
| `sc_analyst/templates/qc_v2.py.txt` | Saved template description with no numeric threshold anchors |
| `sc_analyst/static/index.html`, `app.js` | Setup, saved-run selection, local browsing, revisions and progress polling |
| `sc_analyst/static/qc.html`, `qc.js` | Dedicated QC report, SVG diagnostics, decisions, record exploration and downloads |
| `sc_analyst/static/style.css`, `qc.css` | Shared workspace and QC styles; no frontend bundler/build step |
| `Dockerfile`, `compose.yaml` | Image, runtime topology, mounts and network boundaries |
| `docker/nginx.conf`, `download-model.sh` | Local gateway and explicit model-download setup |
| `.dockerignore`, `.gitattributes`, `.gitignore` | Image-context exclusions, LF shell scripts and local data/environment exclusions |
| `requirements.txt` | Runtime dependency ranges |
| `tests/` | Regression and optional local-runtime integration coverage |
| `AGENTS.md` | Repository write boundary, code/documentation rules, execution restrictions and checkpoint commit policy |

## 12. Validation and known issues

On 2026-11-16, verification covered **51 tests across suite and focused runs** using the existing `sc-analyst-app:latest` image with the repository mounted at `/workspace`: 48 non-model regressions passed, and three local-runtime integration tests passed. Explicit one-off user authorizations allowed these test runs; they do not lift the repository's execution restriction for future tasks.

On 2026-11-17, the proposal/review fix passed 50 non-model Python tests (53 discovered, three opt-in tests skipped) and five Node interface tests. Focused reruns also passed the strengthened planner assertions. Initial live attempts exposed numeric methods paired with null values, then boundary thresholds claiming to exclude a defective control while retaining it. The proposal schema now prevents the first combination; measured-impact review allows the model to correct the second. No dependencies were installed and no application image was rebuilt.

The final full all-Auto live test passed with `qwen2.5-coder:7b`, supplied biological/technical context and no preset cutoffs: the accepted policy removed the deliberately damaged synthetic control and retained the five valid controls. One incorrect MAD label was rejected and repaired using the candidate-bound method/citation schema. The other two opt-in tests were not rerun for this fix. Narrative quality remains a limitation: this model also produced inaccurate distribution descriptions and repeated reasoning as information requests. Structural validation and a successful positive control do not establish reliable scientific interpretation. Real PBMC QC still needs review and benchmarking.

The subsequent context-label fix passed 52 non-model tests (55 discovered, three opt-in tests skipped). A separate read-only replay validated both exact rejected PBMC responses against the saved metrics, tool results and evidence: only known context labels became questions; values, methods and citations were preserved. No new model inference or image build was run. The prompt also explicitly warns against ruling out unassessed doublets/ambient RNA/empty droplets or inferring tissue from absent haemoglobin. Narrative claims are still not mechanically verified.

The first run exposed an existing blank-header CSV cell-ID failure. The approved fix reads identifiers before index construction and adds CSV/TSV/count-preservation assertions. Real local generation also exposed explicit versus omitted default-transform handling; argument normalization now handles both consistently.

Local-runtime coverage used installed `qwen2.5-coder:7b`: four tool-call round trips, complete planning with all six thresholds set to Auto, and a focused numeric-policy test after two different previews. The stale-gene regression reproduces an earlier candidate's citations being reused after filters changed. A further live-test failure prompted coupling method, percentile and citation choices so a current-population fact cannot be given an unsupported percentile label. Cached previews do not create new fact IDs; completion guidance asks the model to finish or investigate a different candidate. These checks use tiny synthetic count matrices; they do not validate complete model-driven QC decisions on real biological datasets.

| Test file | Coverage |
| --- | --- |
| `test_agent.py` | Fixed policies, typed tool arguments, repairs, actionable abstention, free proposals after exploratory previews, automatic candidate preview, coupled method/citation checks, preview populations and optional live tests |
| `test_contracts.py` | Restricted executable subset, locked/disabled parameters, sample coverage and threshold validity |
| `test_science.py` | Hand-calculated metrics, cell/gene filtering dependency, input identifiers and invalid matrices, checkpoint corruption |
| `test_runs.py` | Restart recovery, revision compatibility and forced unresolved/no-filter review pauses |
| `test_reporting.py` | Overlap counts, gene categories, supplied annotations, shared distributions and honest legacy/missing-metric handling |
| `test_qc_api.py` | Pagination, literal searches and retention availability |
| `test_workflow.py` | Complete manual stage/artifact workflow and retained raw counts |
| `test_ui_review.js` | Saved-policy render behavior for no-filter review, unchanged exports and legacy investigations, plus frontend syntax checks |

The Python suite command is `python -B -m unittest discover -s tests -v` in an environment containing the app dependencies. Test temporary directories are created under `tests/`. The three opt-in live tests require `SC_TEST_OLLAMA_MODEL` and the configured reachable local `SC_OLLAMA_URL`; otherwise they skip. Interface regressions use Node's built-in runner: `node --test tests/test_ui_review.js`. They exercise render functions with DOM stubs, not a complete browser session. Tests are excluded from the production image, so mount the repository when testing in that image. Obtain execution authorization before running tests; do not install dependencies or rebuild automatically under the default repository instructions.

The final authorized run used Docker's internal `sc-analyst_local` network for Ollama. Mocked tests do not contact a model; the live test uses synthetic fixture data. No full real-dataset/model analysis, fresh-image reproducibility validation, exhaustive browser interaction test or scientific benchmark was completed in that run.

Known issues and operational limits:

- `api.py:qc_table()` can emit an unclosed-reader `ResourceWarning` after an early pagination break. Tests pass, but the reader should be explicitly closed in a future scoped fix; suppressing the warning would not fix it.
- Matrices and metric tables are in-memory; CSV/TSV import is dense. Memory exhaustion can stop a stage. There is no automatic chunked/backed analysis or cell-count cap claiming otherwise.
- Revisions reuse checkpoint data based on request compatibility, not a fresh scan of replacement files at identical paths.
- Dependency ranges and floating image tags allow rebuilds to differ; strict checkpoint environment checks can then reject old runs.
- Progress is stage/model-step based; no cell-wise progress estimate, watchdog heartbeat or interactive mid-stage pause exists.
- The app assumes a trusted local workstation. It has no user accounts, project permissions or multi-user service design.

## 13. Troubleshooting and continuation

| Symptom | Check / recovery |
| --- | --- |
| Site cannot be reached | Confirm Docker is running, use `http://127.0.0.1:8000/`, check `docker compose ps` and gateway port publication; inspect gateway/app logs; do not substitute the container-only app hostname |
| Gateway returns 502 | Check app startup and service DNS; start app/Ollama dependencies; recreate gateway after rebuilding the app if needed |
| Model list empty/unavailable | Confirm Ollama is running, a local model is installed in the shared volume and the app uses the allowed local endpoint; use GUI refresh |
| Old JSON/list/placeholder response errors | Rebuild the app and refresh; the current protocol uses action-specific schemas and fixed-ID final decisions, not model-supplied metadata or Python |
| Tool arguments rejected | Inspect the action and field details; previews need `arguments.values` with every actual ID; gene prevalence/finish take `{}`; use exact sample labels |
| Numeric decision cites the wrong evidence | Inspect its eligible IDs and the latest preview; gene-prevalence facts from an older candidate are invalid even if the sample/metric labels match. Rebuild to use the current candidate-bound schema and retry from checkpoint |
| Planner policy fails validation | Inspect saved attempts/evidence; correct dataset context, revise choices or select another installed model; retry the failed stage; do not bypass validation or invent default filters |
| Context supplied but saved policy requests investigation or applies no filters | Check the saved context and per-rule next steps. Rebuild for the proposal-before-lock flow, then create a QC revision with the context. Continue applies the saved policy; an all-null policy retains every cell and gene |
| Checkpoint environment/hash mismatch | Preserve artifacts; use the matching original image or start a fresh run; do not edit checkpoint hashes to force acceptance |
| Mitochondrial metrics unavailable | Check species, symbols and prefix; an Ensembl-only matrix may need gene symbols; do not interpret placeholder zeros as valid mitochondrial evidence |
| Every cell/gene removed | Review preview failures and thresholds; create a revision; empty output is deliberately blocked at export |
| IDs changed or metadata does not match | Use current CSV/TSV importer and exact string IDs; start a fresh run to reimport affected files rather than reusing an older import checkpoint |
| Long apparent inactivity | Check stage and planner progress; inference can take time; pause waits for a boundary; inspect memory/disk if the worker fails |

Failed hidden staging directories, `failure.json` and `planner_progress.json` are available in the runs volume, even when the UI only lists completed-stage artifacts. Copy a run folder into ignored `results/` for inspection if necessary. Audits can contain user notes and sample identifiers and should remain local unless the user explicitly authorizes sharing.

For a future maintainer, start with `AGENTS.md`, then the contracts, planner and worker. Keep prompt generation, schema validation, trusted metadata and execution aligned when adding a QC method. Any new transformation must define the population and evidence it uses, how it previews impact, what is exported and which checkpoints become incompatible.

Suggested follow-up work, not implemented commitments: fix the pagination reader lifecycle; benchmark biological QC against the reference datasets linked in the README; exercise complete real-model runs and UI workflows; pin validated images/dependencies; add resource forecasting, backed/chunked data handling and better progress; evaluate GPU configuration; then design explicit templates/evidence/checkpoints for downstream analysis. Fine-tuning should follow measured local-model failures and a suitable curated validation/training strategy; no training or fine-tuning workflow currently exists.

Preserve the local-only design, optional thresholds, user locks, immutable checkpoints and reviewable provenance. Commit and push completed work at important checkpoints with clear messages. Keep datasets, generated runs, credentials and model weights out of source commits. The normal prohibition on execution remains in force after the one-off test permissions used for these fixes.
