# SC_Analyst

Local scRNA-seq quality control with a browser interface and selectable local LLM policy planning. Initial implementation; not yet scientifically validated.

See [handover.md](handover.md) for the architecture, operating procedures, data contracts and maintenance notes.

## Start locally

Requires Docker Compose. Put count matrices in a `data` folder beside `compose.yaml`; inputs are mounted read-only. Paths entered in the interface are relative to that folder.

1. Build with `docker compose build` (requires internet for dependencies).
2. Optionally download a model: set the `MODEL` environment variable to an Ollama model name, then run `docker compose --profile setup run --rm model-download`. Stop the normal Ollama service before updating its shared model volume.
3. Run `docker compose up -d gateway` and open **[SC_Analyst](http://127.0.0.1:8000/)** on the same computer. <http://localhost:8000/> is an alternative address.

Analysis and Ollama use an internal Docker network, with cloud features disabled and no external browser assets or telemetry. A local nginx gateway publishes the interface at `127.0.0.1:8000` through a separate bridge network; its only configured upstream is the app. The model-download service uses a separate network for explicit downloads. Analysis works offline after images and models are installed. The initial Compose configuration uses CPU inference; GPU configuration is not included.

## QC workflow

Supports 10x MTX folders (including gzipped matrices), modern 10x HDF5, AnnData `.h5ad`, and cells-by-genes CSV/TSV. CSV/TSV needs a header with gene IDs and a first column containing cell IDs. Inputs must contain non-negative integer raw counts. For `.h5ad`, select the counts layer when `X` is normalised. Count-like validation cannot prove that a matrix is biologically raw.

Optional CSV/TSV metadata needs unique `cell_id` rows and a `sample` column matching every input cell exactly. Otherwise the `.h5ad` sample column is used, or all cells belong to `sample_1`. Mitochondrial matching uses `gene_symbols` when present, otherwise feature IDs; the prefix is configurable and case insensitive. Missing mitochondrial matches disable automatic mitochondrial filtering and produce a warning.

The workflow imports immutable counts, calculates per-cell/per-gene metrics, generates QC Python from a curated template, previews exclusions and exports filtered counts. Thresholds have Auto, Value and Off modes. Auto requires an installed local model; Value and Off are preserved during generation. Without a model, set every threshold to Value or Off.

Supply species, tissue, whole-cell/single-nucleus preparation, assay and relevant notes at setup; unknown details can remain blank. The local QC planner can inspect histograms and metric associations, request verified quantiles or unscaled MAD bounds (identity/log1p), inspect gene prevalence, and preview candidate values before submitting a policy. These statistics are descriptive, not proof of poor quality or doublets. The v2 template has no numeric example cutoffs. Automatic decisions may return null/no filter, request investigation or identify missing context.

Structured decisions must match executable values and units, cite known metric evidence, and match any claimed quantile/MAD bound to measured results. Gene-filter decisions use prevalence measured on the exact previewed candidate's retained cells. Narrative interpretations are still model-generated, not mechanically verified scientific conclusions. Prompts, context, local tool actions, evidence IDs, candidate impact and decisions are saved. The planner has a 16-response budget and stops after two validation failures; these are model-loop safeguards, not dataset-size limits. Missing information or investigation triggers a pause after planning even when ordinary automatic pauses are disabled. Add context in a revision, or explicitly continue the saved policy with unresolved filters disabled. No model is trained or fine-tuned by the app.

Evidence actions and final policies use separate JSON schemas. Each action has typed arguments: metric queries use known sample names and available metrics, argument-free actions require `{}`, and previews require values for every decision ID. The app assigns fixed decision IDs and owns their sample, parameter and unit metadata. The model fills every ID with a value, method, evidence, reasoning and questions; extra IDs, missing IDs and duplicate JSON keys are rejected. The app binds these values into the QC template for both preview and execution, so the model does not repeat thresholds in Python. `finish` requests a separate complete policy; null is allowed for thresholds, not the policy object. Malformed responses receive targeted repair instructions naming the action and invalid fields. Failed planning can retry from saved import/metric checkpoints; existing reports remain viewable.

At `finish`, the model proposes a reasoned policy with freely chosen automatic values; exploratory previews do not lock those choices. The app previews changed proposals automatically and asks the model to review the actual exclusions, revise ineffective choices or confirm the previewed values. Numeric decisions require a citation for their sample/metric; gene citations must match that preview's retained-cell population. Quantile/MAD claims must match measured facts. Once the model confirms previewed values, citation repairs use a schema coupling the value, method, percentile and eligible evidence. Unchanged previews reuse their results and fact IDs. The generation API enforces the full schema; policy messages avoid duplicating it.

Investigative or insufficient-evidence decisions must name a specific question or next step; bare parameter names are rejected. An automatic policy selecting no filters also pauses for review and clearly offers **Continue without filtering**. Continuing applies the saved policy and can export unchanged counts; it does not ask the model to reconsider. To supply context or change decisions, create a revision. Older saved policies are preserved and display the same no-filter warning.

The planner requests a 16,384-token model context window for evidence/tool exchanges; larger windows use more memory. Set `SC_LLM_CONTEXT` before starting Compose to change this (minimum 4,096), subject to the selected model and available RAM. The requested inference options are saved with model provenance.

Each run has a dedicated **Open QC report** page at `/qc/<run-id>`, separate from analysis setup. It includes threshold provenance and per-rule model rationales, overlapping/unique cell failures, exact exclusion combinations, per-sample retention, shared-bin before/after distributions, count retention, gene categories, ranked counts, a counts-versus-genes density plot, and searchable/paginated cell and gene records. New previews also save detailed HTML and JSON reports before export. Before/after cell metrics are recalculated on the final filtered matrix; thresholds were evaluated on input metrics, so they are not reapplied to the recalculated values.

After updating source files, rebuild/recreate with `docker compose up -d --build --force-recreate gateway` and refresh the browser. Saved volumes are preserved. Existing `.h5ad` exports retain the original `qc_*` input metrics; new exports additionally include recalculated `qc_final_*` metrics.

Mitochondrial, cytosolic ribosomal and haemoglobin groups use transparent human/mouse symbol patterns, not complete biotype annotations or automatic category-based removal. Existing `cell_type`, `celltype`, `cell_type_annotation` and `annotation` metadata columns provide labelled population-retention summaries; cell types are never inferred from QC thresholds. Model rationales are recorded interpretations, not validated scientific conclusions. Older checkpoints remain viewable with available diagnostics and explicit missing-data labels; create a revision for expanded metrics.

Generated scripts are restricted to literal `qc.apply_sample(...)` and `qc.filter_genes(...)` calls. Imports, arbitrary Python and filesystem/network operations are rejected before execution. This first version adapts template calls and parameters; it does not yet support unrestricted custom analysis code. QC never silently downsamples data.

Pause requests finish the current stage. Automatic pauses follow metrics and filtering previews by default. Resume uses saved settings; parameter changes create a new revision. Compatible revisions reuse verified import/metric checkpoints. Failed stages can retry; cancelled runs require a revision. Only one scientific job runs at a time.

## Results and persistence

The Docker `runs` volume stores manifests, exact package versions, input/checkpoint hashes, generated code, model digest/prompts/responses, metric tables, exclusion reasons, histogram summaries, filtered `.h5ad` counts and an HTML report. Download artifacts through the interface. Preserve the full volume for recovery; `docker compose down -v` deletes project and model volumes. Interrupted stage directories and model attempts are retained for diagnosis. Resume rejects corrupted checkpoints or changed scientific package versions.

There is no artificial cell-count or runtime limit. The initial importer and filtering workers load matrices into RAM; CSV/TSV also requires dense import. Sparse computation does not guarantee arbitrary datasets fit in memory. Disk-backed import/filtering, resource forecasting, worker heartbeats and sample-level progress remain follow-up work. Progress currently reports stages and elapsed time, not percentages within scientific operations.

This milestone does not assess doublets, ambient RNA or empty-droplet cell calling, and does not perform normalisation, clustering or annotation.

## Validation

Start with [10x PBMC3K](https://www.10xgenomics.com/datasets/3-k-pbm-cs-from-a-healthy-donor-1-standard-1-1-0), using the [filtered count-matrix archive](https://cf.10xgenomics.com/samples/cell/pbmc3k/pbmc3k_filtered_gene_bc_matrices.tar.gz). Extract it under `data` and select its `hg19` matrix folder. This is a reference dataset, not definitive cell-type ground truth; its barcodes have already been cell-called. Compare fixed-parameter results with the [Scanpy reference workflow](https://scanpy.readthedocs.io/en/1.12.x/tutorials/basics/clustering-2017.html). Larger-scale validation can use the [10x mouse brain dataset and its 20k-cell subset](https://www.10xgenomics.com/cn/datasets/1-3-million-brain-cells-from-e-18-mice-2-standard-1-3-0).

Tests cover hand-calculated metrics, filtering dependencies, generated-code restrictions, locked parameters, identifiers, checkpoint integrity and recovery/revisions. Verification on 2026-11-17 passed 50 non-model Python regressions, five interface tests with DOM stubs, and a real `qwen2.5-coder:7b` all-Auto test that removed a known damaged synthetic control while retaining five valid cells. The live run recovered from a method-label error through structured repair. Two other opt-in model tests passed on 2026-11-16 and were not rerun for this fix. Local-runtime tests use `SC_TEST_OLLAMA_MODEL` and the configured local Ollama endpoint. A report-pagination `ResourceWarning` remains; fresh Docker builds, full browser interactions, model-driven biological dataset analysis and scientific benchmarks remain unverified. Model narratives still require review. Dependency ranges and the Ollama image must be pinned to validated releases before a reproducible release is published.
