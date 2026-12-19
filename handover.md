# SC_Analyst handover

Technical notes for [SC_Analyst](https://github.com/Cpoo1e/SC_Analyst) `0.2.0-beta.3`, QC engine `qc_rules_v1`, template `qc_v2` and checkpoint format `1`. See the [user guide](docs/guide.md) and [release notes](CHANGELOG.md).

## 1. Purpose and scope

The app performs local count-matrix QC through curated, user-configurable rules. An LLM is optional, read-only advice. No scientific stage requires model installation, inference or generated policy JSON.

Implemented: count import, metrics, explicit/adaptive filtering, interactive cell selections and draft previews, gene inspection, optional Scrublet doublet scoring/removal, detailed diagnostics, review checkpoints, revisions and raw-count export. FASTQ processing, ambient correction, empty-droplet calling, normalization, clustering and annotation are not implemented. Supplied cell-type/condition labels can be summarized.

## 2. Operation and deployment

Windows, macOS and Linux desktop packages bundle Electron, Python and scientific dependencies. The authenticated server uses a random loopback port. Use the desktop launcher to start it. [Desktop setup](desktop/README.md) covers installers, platform-specific runtime pins, user data locations and packaging. The Docker address remains [http://127.0.0.1:8000/](http://127.0.0.1:8000/). The following table describes Docker deployment.

| Component | Role |
| --- | --- |
| gateway | nginx publishes only `127.0.0.1:8000`; proxies to the app |
| app | FastAPI, static browser UI, run coordinator and one scientific subprocess |
| datasets | Public accession lookup/download service; no published port, analysis or run-volume access |
| ollama | Optional `assistant` profile; internal network only, cloud features disabled |
| model-download | Explicit `setup` profile with a separate network for downloads |
| data | Host `./data` mounted read-only at `/data` |
| runs | Named volume mounted at `/runs` |
| datasets volume | Writable `/downloads` in the downloader, read-only `/downloads` in the app; virtual input prefix `public/` |
| models | Named volume shared by Ollama and the downloader |

The app has a read-only container root, a temporary filesystem, dropped capabilities and no-new-privileges. Browser assets are local. The analysis app and optional Ollama stay on the internal network. The separate dataset service joins the internal and download networks and has no host inputs, analyses or model volumes mounted. Initial installation and public-data retrieval need internet; analysis of local/prepared inputs works offline.

Ollama no longer starts as an app dependency. An already running service from the old configuration must be stopped explicitly to release its memory. There is no GPU configuration.

Settings: `SC_DATA_ROOT`, `SC_RUN_ROOT`, `SC_DOWNLOAD_ROOT` (Docker `/downloads`), `SC_DATASET_URL` (internal `http://datasets:8001`), `SC_OLLAMA_URL` (Docker default `http://ollama:11434`) and `SC_LLM_CONTEXT` (8192 by default, minimum 4096). Advice context size does not affect QC.

## 3. Inputs and settings

Public import uses accession routing rather than an LLM or general web browsing. GEO GSE/GSM records use the official SOFT self-record endpoint; GSE and E-GEOD identifiers resolve against both GEO and BioStudies. E-MTAB and S-BSST-style identifiers use BioStudies PageTab JSON plus `/info` for the canonical file root. GEO samples/parent series and linked BioStudies records can be looked up separately. Results distinguish source failures from missing records, retain original descriptions and do not infer raw counts from file names. Additional repositories are not implemented.

`DatasetDownloads` saves immutable lookup catalogs under `/downloads/.catalogs`, and one durable manifest plus original/prepared files per random download ID. Clients submit catalog/file IDs, never arbitrary URLs. One transfer runs at a time; bounded-block downloads record progress, verify available byte lengths and hash downloaded bytes. The HTTPS allowlist applies to redirects too. Archive extraction rejects traversal, links, special files and overwrites; nested TAR/ZIP and gzip are supported. Exact companion prefixes yield canonical 10x folders through same-volume hard links. Preparation keeps samples separate. One transfer permits four nested TAR/ZIP levels, 100,000 extracted entries and 64 GiB of expanded data across archives and standalone gzip streams. Writes check for a 1 GiB free-space reserve. Failed or cancelled jobs attempt to remove their own transfer files. Local matrix imports are independent of these archive limits. Count semantics still require user review and normal import validation. CSV/TSV needs cells in rows; custom text and incompatible metadata are not converted automatically.

Transfer cancellation occurs between network reads/archive blocks; a read may wait up to 45 seconds. Restart marks active jobs interrupted. Completed transfers persist and can be selected again; failed/cancelled/interrupted transfers require a new selection/download and do not resume byte ranges. Partial network files are removed; other downloaded/prepared files remain in the volume. The `public/` path prefix is reserved for this read-only virtual root, including metadata. Public import copies the complete download manifest into sealed `import/inputs.json`, alongside the existing input hashes. This stores source provenance independently of the downloads volume.

Supported inputs are 10x MTX directories, modern 10x HDF5, AnnData and cells-by-genes CSV/TSV. Counts must be finite, non-negative integers. The checkpoint readers preserve identifiers and metadata labels as strings, including leading zeros. CSV/TSV and dense H5AD inputs are converted in blocks. Modern H5AD reads only the chosen layer or X plus obs and var. Older files use AnnData's compatibility reader. Raw, embeddings and other layers are excluded from the QC export. Count-like values cannot establish biological rawness; normalized data are unsuitable.

Metadata requires unique `cell_id` rows and `sample` labels matching every cell. Without it, an AnnData sample column or `sample_1` is used. Context records species, tissue, whole-cell/nucleus preparation, assay and notes; unknown fields can stay blank. Context is recorded for users/advice, not used to infer numerical thresholds.

`RunRequest` accepts either a nonblank `input_path` or `inputs: list[SampleInput]`. Each combined input specifies unique `sample_id`, `input_path`, required `capture_id`, optional `metadata_path`, `counts_layer`, `donor` and `condition`. Global metadata/count-layer fields are prohibited with combined inputs. Metadata matches original cell IDs before combining. A row represents one sample/capture; existing multiple sample/capture assignments are rejected in this mode rather than overwritten. Single-matrix mode retains support for annotated multi-sample objects.

`science.py:prepare_combined_counts()` validates inputs independently, requires identical feature-ID sets, aligns their order and rejects conflicting case-insensitive symbols. It stacks sparse raw counts without feature intersections or zero padding. Cell IDs use `length:sample_id:original_id`; `obs.original_cell_id` preserves original barcodes. Sample/capture identity and optional donor/condition are attached explicitly; missing metadata stays blank. Duplicate original cell IDs are allowed across independent captures and rejected within a shared capture. `uns.sample_inputs` and sealed import provenance retain each source and its settings. Gene prevalence is calculated across all retained cells. Matrix loading is in memory and uses one analysis worker.

The request also records mitochondrial prefix, dataset context, `thresholds`, `disabled`, `adaptive`, `mad_multiplier`, `mad_transform`, `mad_scope`, `sample_overrides`, `doublets` and checkpoints. Sample override values are numeric, null (Off), or `"adaptive"` (within-sample MAD); missing keys inherit shared rules. The old `model` field is retained only to read legacy manifests; it never controls new QC.

| Setting | Meaning |
| --- | --- |
| thresholds | Explicit minimum/maximum genes or counts per cell, maximum mitochondrial percentage, minimum cells per gene |
| null threshold | No fixed bound; remains Off unless explicitly listed in adaptive |
| disabled | Explicit Off markers, including compatibility with old saved requests |
| adaptive | Selected cell-rule names; cannot overlap fixed or disabled rules |
| mad_multiplier | Positive finite multiplier; editable initial value 5 |
| mad_transform | `log1p` initially, or `identity`, for counts/genes only |
| mad_scope | `per_sample` initially; `pooled` calculates statistics directly from all input cells with equal cell weights |
| pause_after_metrics / pause_after_preview | Both enabled initially |

All UI filtering modes start Off. Blank fixed-value inputs are rejected rather than becoming zero. Zero is a valid explicit cell bound. Gene prevalence must be a positive integer when enabled.

## 4. Scientific QC engine

`qc.py:build_policy()` uses saved metric tables and no model. Shared adaptive rules choose per-sample or pooled reference populations. Pooled calculations include every input cell, including samples with overrides; larger samples contribute more. They do not average sample medians, MADs or bounds. A sample adaptive exception always uses that sample's own input cells. Explicit numeric/null exceptions take precedence over shared modes. Each reference follows these steps:

1. Optionally transform counts/genes with log1p. Mitochondrial percentage stays untransformed.
2. Measure median and unscaled MAD.
3. Use median minus the multiplier times MAD for lower bounds, plus for upper bounds.
4. Enforce a nonnegative transformed bound, back-transform where needed, round gene bounds outward and cap percentages at 100.
5. Record exact statistics, units, input-cell population, resulting bound and explanation.

Zero MAD, unavailable mitochondrial measurements and non-finite bounds produce a warning and null bound, not a guessed cutoff. Warnings require a planning-stage review pause. Contradictory resulting bounds fail clearly. MAD rules flag statistical outliers; they do not establish biological quality.

Statistics are cached per metric/reference during policy construction. Recorded evidence identifies pooled versus sample populations, reference cell counts, transformations and measurements; rationales record the applied formula. Per-sample MAD is the default for heterogeneous batches. Pooled MAD is an explicit option for comparable populations; UI/methods explain unequal sample contributions and potential confounding by biology/depth/chemistry. The Samples table shows each resolved bound and its shared/exception origin.

The audit file retains the literal `qc.apply_sample(...)` and `qc.filter_genes(...)` format. The AST validator parses those calls into data, checks sample coverage, ranges and fixed or disabled settings, and rejects other operations. Saved Python is never executed. The workspace and worker use the same cell masks. Per-gene prevalence and total counts use canonical CSR row blocks.

Cell filters operate on input metrics with inclusive bounds. Gene prevalence is measured across retained cells afterward. Final metrics are recalculated after both filters; cell thresholds are not reapplied. Reports flag cells becoming zero-count after gene removal.

Mitochondrial, ribosomal and haemoglobin categories use transparent symbol matching, not complete biotype annotations. Category membership never triggers removal by itself. Doublets and tissue/cell identities are not inferred from these metrics.

## 5. Stages, persistence and revisions

The durable sequence is `import → metrics → [doublets] → plan → preview → export`; the doublet stage is skipped entirely when Off. Plan means building reproducible rules.

`doublets.py` uses pinned `scanpy[scrublet]==1.11.5`, with default expected rate 0.05, seed 0 and exact neighbours, independently per user-named capture/library column (default `sample`). The scoring wrapper uses a temporary threshold of zero to keep its unused detection-rate summary defined; a temporary value of one produced a 0/0 warning despite finite scores. Final calls use the user threshold or `skimage.filters.threshold_minimum` on saved simulated scores. Record both in provenance. PCs are capped at 30 and reduced for cell/feature dimensions; preprocessing/numerical failures leave that group explicitly unassessed. Original counts remain unchanged. Scores are aligned by cell ID; calls use strict `>` and unknown calls remain retained by this rule. Scoring always pauses for review; warnings can also pause planning. Removal acts before gene prevalence. Preview tables and exported `obs.qc_doublet_*`/`qc_predicted_doublet` preserve scores, calls and status. HTML/JSON reports include coverage, thresholds and warnings.

| Stage | Main artifacts |
| --- | --- |
| import | Immutable counts.h5ad, input hashes and dimensions |
| metrics | cells.tsv, genes.tsv, summary.json, report.json |
| doublets (optional) | Per-cell scores in cells.tsv and capture summaries in summary.json |
| plan | generated_qc.py, template.py.txt, decision.json |
| preview | Packed cell and gene masks, compressed changes, summary and reports |
| export | Portable HTML report and provenance.json. Filtered H5AD generated on download |

New manifests record `qc_engine_version`. Decision JSON records engine, null model, context, formula explanations, rule rationales, measured evidence, warnings and no-filter status. New runs have no model-attempt artifacts.

Checkpoints are atomically published with artifact hashes and package versions. New checkpoints also fingerprint the QC source modules. Exported provenance includes the upstream manifests. Source hashes document code differences within a version without changing compatibility rules. Resume verifies the stage, artifact inventory, hashes and compatible versions. Recovered stages honour the same review pauses as newly completed stages. Pause finishes a stage; cancel terminates the worker. One scientific job runs at a time. Interrupted work becomes paused after restart.

`projects.py` groups UUID manifests by `project_id` and derives legacy families from compatible parent links. `version` is the stable project sequence, `parent_id` identifies the predecessor, `dataset_id` identifies the shared count snapshot and `operation` identifies the processing step. A future analysis can refer to its input version and keep separate result artifacts. `.project-<id>.json` holds an optional name and numbering information after removals. Names are independent of scientific settings. UI drafts stay in memory.

Deletion checks the selected ID and confirmation. Project deletion also checks the latest version ID and version count. Active runs and external input dependencies block removal. Under the manager lock, files move into `.detaching-<id>` before an atomic rename to `.deleting-<id>`. Startup restores interrupted staging and retries committed removals. Other versions retain hard links even if their parent is removed.

Compose sets `NUMBA_CACHE_DIR=/tmp/numba-cache` and `MPLCONFIGDIR=/tmp/matplotlib` on the existing writable `/tmp` tmpfs. This lets Scanpy/Numba import and compile as the nonroot user while keeping the application filesystem read-only. Cache state is temporary and is not scientific provenance or a dependency-version change. A failed doublet stage can retry from its saved import/metrics after the containers are recreated with this configuration.

New revisions hard-link verified immutable checkpoints or stop if links are unavailable. A changed mitochondrial prefix reuses counts and invalidates measurements. Changing source paths, sample inputs or the counts layer starts a new project. Use New analysis to reimport changed files at identical paths. Compatible doublet scores are reusable when capture grouping and expected rate match.

`snapshots.py` stores bit-packed selection masks aligned to the immutable cell and gene order plus compressed changes. Table downloads join shared metrics and changes in blocks. H5AD download verifies upstream checkpoints and provenance, re-evaluates the saved rules, checks both masks and generates the matrix in a temporary directory. The response cleans it up after transfer. Legacy exports and tables are still served from disk.

A warning pause allows review of unset adaptive rules. A no-filter policy is explicitly labelled; unchanged counts can be exported. An empty preview forces a pause regardless of checkpoint settings; coordinator and UI require revision before export. The worker also rejects exporting a matrix with no retained cells or no retained genes.

Exports add input `qc_*` and recalculated `qc_final_*` metrics. If any new column would overwrite an existing annotation, the entire new set uses a free prefix such as `sc_analyst_qc_` or `sc_analyst_2_qc_`. Read `qc_columns` in `provenance.json` or the JSON string in `uns["sc_analyst"]` for the exact names. Provenance records the request, engine/template, package versions, rules, code, input hashes and retention.

## 6. UI and legacy compatibility

`static/setup-flow.js` manages the three-step Data/QC options/Review & run form. File/metadata and exception sample selectors share one editor state in `inputs.js`. Forward navigation validates earlier steps; final submission validates the whole form and reveals invalid collapsed fields. Draft exception controls retain their separate form. The review summarizes the exact request; navigation preserves drafts. Starting hides setup in favour of progress; inactive runs can reopen it for revision. Report links, including history destinations, require the completed `plan` checkpoint (Build QC rules). `/qc/{id}` redirects earlier requests to run progress; metrics-only or actively running plan stages do not qualify. A metrics pause remains available, with a labelled continuation to build rules. This is presentation/validation only; QC calculations and defaults are unchanged.

Exception lists in setup QC options/review share the same `inputs.js` state. Edit loads a named sample's rule into its composer; Add commits replacements, and X updates both lists. Embedded sample rules remain editable in the report once metrics identify sample labels. The report drawer's `workspace.js` list includes all saved/draft exceptions, including Off and adaptive rules. Edit selects/focuses the existing sample control; X removes only that override and recalculates the draft. Reset restores the saved request, while Apply persists through the existing revision endpoint.

Setup at `/` starts blank; recent analyses open progress until rules are ready. Inactive runs with rules can open input settings at `/?run=<run-id>`. The QC sidebar contains Overview, Cell QC, Gene QC, Samples and Methods & export. Hashes and original section links remain supported. System fonts, neutral light/dark surfaces, readable spacing and restrained semantic colours are shared across setup and results.

`static/navigation.js` controls the shared shell. Desktop collapse persists as `sc_analyst_sidebar`; mobile navigation uses an overlay, inert background, focus containment and Escape/close controls. Collapsed icons retain accessible names. Theme controls live in the sidebar; the main header holds dataset context, run status and export. Old `sc_analyst_run` auto-restore is no longer read or written; explicit revision URLs preserve navigation intent.

`static/review.js` manages tabs, sample-scoped saved summaries, assessment labels, metadata comparisons and export shortcuts. Overview shows three saved cell counts and the three largest overlapping rule failures, scaled to removed cells; all rules remain available in Cell QC. Completed-run controls move into Methods, while active-run controls remain visible. Edit filters opens a native modal drawer from Cells; Methods contains rationale/warnings. Gene figures and matrix/count totals remain accessible. Exact records and extra saved diagnostics are disclosed on demand.

Overview contains one full-width saved-result histogram at the bottom, after Retention and Filter impact. The metric dropdown switches counts, detected genes and mitochondrial percentage for the selected sample without new API requests or recomputation. Shared saved bins include the full input/retained ranges; the Y domain covers both series. Captions identify final post-gene-filter metrics or pending filtering. Missing measurements are explained. Overview does not read draft settings or scatter selections.

Cell QC has six independent native details panels: Inspect cells, Explore cells, Distributions, Distribution statistics, Doublets and Cell exclusions. Explore cells starts open; others start closed. Inspect cells retains QC summary metrics without the sample/label breakdown. Distribution statistics is a separate sibling panel. Section links expand the target panel and ancestors before scrolling. Rule investigation opens inspection, exploration and exclusions. Exclusion values include counts and percentages: full-scope failures/unique failures divide by scope size, while selected failures divide by selected size; a zero denominator displays a dash. The basis identifies current/draft settings and sample scope. Samples, metadata colouring and portable reports remain available.

The sample/global threshold editors are in `filter-dialog`; validated draft changes can apply from its footer or the main workspace. Inherit global rules and revision details live in that drawer. Selecting a rule or its unique failures highlights full-population matches; rule totals remain scoped to all cells even while a subset is selected. Draft counts are explicitly separate from saved Overview counts. `WorkspaceRequest.rule`/`rule_only` affect selection only; responses include scope/unique failure counts and exact selection summaries. The Viewing and exception-sample selectors stay synchronized across combined and individual scopes. Shared controls and per-rule exception selectors remain separate; Inherit removes an override, Off saves null and within-sample MAD saves the adaptive sentinel.

Samples lists loaded matrix sources and supplied capture/donor/condition identities, offers per-sample QC/exception links, and displays resolved saved thresholds with origins. It also compares saved retention percentages and original input QC medians across supplied metadata. `/qc/samples` aligns preview rows by cell ID and reports up to 200 display groups, without subsampling group calculations. Labels are supplied, never inferred; metrics are identified as before gene filtering.

`workspace.py`/`static/workspace.js` provide **What am I removing?**: original-metric axes, point/density rendering, sample/metadata/gene/doublet colours, click/rectangle/lasso selection, zoom/pan/fullscreen/PNG and sample-specific draft bounds. Points are capped at 12,000 for display; auto density uses every visible cell. Polygon tests, QC medians, rule failures and label summaries use every matching cell in sample scope, independently of zoom/sampling. Density categories show the dominant label and its share; continuous tiles average available values, including expression zeros. Missing doublet scores remain unassessed. Drafts cannot change imported sources, paths, layers or mitochondrial matching. Pending doublet settings are labelled incomplete until a revision scores them. Server previews use the same policy builder and inequalities as saved filtering; gene prevalence runs only in the revision. Browser stale responses/errors are ignored.

One immutable metric snapshot is cached in RAM to avoid repeated TSV parsing during threshold edits; long calculations still depend on local resources. High-cardinality metadata summaries show the top 30 labels plus an exact combined remainder; legends show at most 32 labels and explicitly note repeated colours. These display limits do not subsample calculations. PNG exports include scope, colour legend and sampling information.

Input/context/filter options are grouped in expandable panels; **Edit filters** opens report-page editing. Revisions link to their parent report for comparison in another tab.

`static/plots.js` renders interactive SVG histograms, density tiles and ranked curves. Each plot supports fullscreen (with a dialog fallback), bounded zoom/pan, reset, hover values, histogram-series toggles and current-view SVG download with a legend. Keyboard shortcuts and resize redraws are supported. Zoom and colour controls never change scientific settings. Static HTML report artifacts are unchanged.

Gene inspector searches literal feature IDs/symbols and displays up to 12 suggestions ranked by global input counts. Duplicate symbols are not combined. Up to 12 user-selected genes are pinned in browser localStorage per run; this differs from the adviser’s unsaved chat history. Gene IDs in composition and record tables open the inspector.

`exploration.py` reads one selected feature from the imported count matrix in read-only, bounded row blocks. Cell IDs are aligned explicitly with saved metrics, including reordered preview rows. All cells in the selected sample/population contribute to 32×32 QC tiles and shared-bin expression histograms; those are display aggregates. Colour options are mean raw counts including zeros, detection percentage (fixed 0–100 scale), or cell counts. Axes show input count/gene metrics, not an embedding. Excluded genes retain their original expression in this view and are labelled as excluded from export. Reads may still scan sparse row blocks and load metric tables into RAM.

Retained/removed gene-inspector views require a preview. Gene-colour changes reuse the loaded data and preserve that map's viewport; sample/gene/population changes refresh the profile. Obsolete asynchronous responses and failures are discarded. Exploration uses no external chart asset, model call or checkpoint mutation; Scrublet adds the scientific runtime dependency described above.

Applying filters creates a child version and pauses before export unless the user chooses to apply and export. The project tree compares saved settings and outcomes. Polling preserves pending edits.

Saved legacy reports and completed filtering policies remain readable, with model explanations labelled as legacy. The old planner, action/proposal contracts, evidence-tool executor and planner tests have been removed. The report reader retains only compatibility handling for saved evidence/rationales.

An unfinished legacy run cannot resume into the new engine: both coordinator and worker require an explicit revision before planning. Old unset Auto fields appear Off during revision editing, with a warning to review every rule. New requests carrying a legacy model selection are rejected before creating a run, protecting users with an old cached Auto form. Saved policies are never silently rewritten.

## 7. Optional adviser

Ollama is contacted only when users load models or ask a question. `POST /api/runs/{id}/qc/advice` accepts model, question, selected sample and up to six prior user/assistant messages. Questions are limited to 2000 characters; history messages to 6000.

The server reads the latest metrics/preview checkpoint. It supplies selected-sample summaries, global retention totals, relevant rule values/effects/evidence, user settings/context and method limitations. Histogram arrays and the full count matrix are omitted. The latest snapshot is placed after history in the prompt.

Model discovery and each chat first require `/api/status` to report `cloud.disabled` as Boolean true. The client disables proxies and rejects redirects. Only allowed local runtime endpoints and installed models without advertised cloud inference are accepted. A trusted runtime is still required. Replies are plain text, limited to 768 generated tokens; no code/tool/policy protocol exists. Local advice cannot call the run coordinator or modify settings/artifacts. Runtime failure is an optional-advice error, not a scientific failure.

The page displays replies as text, never executable HTML. Chat history is kept only in page memory and cleared on refresh, model changes and sample selection changes. Replies from an older sample request are discarded. Chat is not saved in scientific provenance. Advice remains unverified interpretation; users apply any suggestion through explicit controls.

## 8. API and local boundaries

| Route | Purpose |
| --- | --- |
| GET /api/files | Browse local inputs and the virtual public-download root |
| GET /api/datasets/lookup?accession=… | Resolve supported accessions and save selectable catalog entries |
| GET /api/datasets/downloads; POST /api/datasets/downloads | List durable downloads or start selected catalog/file IDs |
| GET /api/datasets/downloads/{id} | Transfer status and prepared matrix choices |
| POST /api/datasets/downloads/{id}/cancel | Request transfer cancellation |
| GET /api/models | Installed local advice models or connection error |
| GET /api/projects | List datasets with latest version, status and retention |
| POST /api/projects/{id}/rename | Rename a project |
| POST /api/projects/{id}/remove | Delete all versions with project_id, latest_id, version_count and confirmed |
| GET /api/runs/{id}/history | Return version lineage, filters and retention |
| GET /api/runs, POST /api/runs | List analyses or import a new project |
| GET /api/runs/{id} | Status, completed summaries, rules and artifact names |
| POST /api/runs/{id}/revise | Create an explicit child revision |
| POST /api/runs/{id}/rename | Set a display name with `{name}` |
| POST /api/runs/{id}/remove | Permanently remove an inactive run with `{run_id, confirmed: true}` |
| POST /api/runs/{id}/{pause,resume,cancel} | Run controls |
| GET /api/runs/{id}/qc | Saved or reconstructed detailed report |
| GET /api/runs/{id}/qc/table | Literal searches and paginated cells/genes |
| GET /api/runs/{id}/qc/genes | Literal gene search; query and limit (default 12, maximum 50) |
| GET /api/runs/{id}/qc/gene | Exact gene_id, sample and all/retained/removed state; read-only profile |
| GET /api/runs/{id}/qc/samples | Saved sample/metadata retention and original-metric medians |
| POST /api/runs/{id}/qc/workspace | Read-only draft retention, exact selection summaries and bounded scatter geometry |
| POST /api/runs/{id}/qc/advice | Optional read-only chat |
| GET /api/runs/{id}/artifacts/{stage}/{name} | Download a completed artifact |

Hosts are restricted to localhost, 127.0.0.1 and testserver. Cross-origin mutations are rejected; static assets and browser connections use a same-origin policy. This is a trusted local application, without user accounts or a multi-user permission model. Swagger/ReDoc are disabled.

## 9. Source map and validation

The December 16 review of the pre-beta.2 development snapshot passed 130 Python tests, 86 JavaScript unit tests, three Chrome workflows and the packaged Windows Electron workflow. These results predate beta.2 hardening. One live GEO/BioStudies test was skipped. Browser coverage included the loader fixture, multi-sample QC and revisions, responsive reports, exports and history. Both browser review tests accept a loopback fixture via `SC_BROWSER_API`. The layout test also requires `SC_GUI_BROWSER=1` and a saved single-sample preview.

[Validation and benchmarks](benchmarks/README.md#december-16-refactor) cover count preservation, independently computed metrics, doublet reference results and resource use. Outstanding work includes clean-machine installation and upgrade checks on each platform, publisher signatures and Apple notarisation, reproducible Docker dependency resolution and evaluation on additional independently labelled captures.

Console events are stored in each run's `activity.sqlite3`. The UI requests up to 250 events at a time by cursor while open. It follows new entries, cancels obsolete requests on run changes and preserves historical timestamps. The console is read-only. Setup exceptions are page-local until submission.

| Source | Responsibility |
| --- | --- |
| contracts.py | Settings, optional advice input and restricted saved code |
| qc.py | Deterministic per-sample rules and measured provenance |
| science.py | Import, metrics, immutable counts and filtering |
| reporting.py | Diagnostics, threshold sources and portable HTML |
| exploration.py | Read-only gene lookup, aligned raw expression and binned profiles |
| workspace.py; static/workspace.js | Exact selections, draft previews, cell plots and metadata comparisons |
| doublets.py | Library-wise Scrublet scoring, score alignment and explicit calls/unknown states |
| worker.py, runs.py, storage.py, projects.py, snapshots.py | Stages, coordination, project lineage, compact snapshots and sealed persistence |
| activity.py; static/console.js | Durable event history and read-only bottom console |
| api.py | Local UI, reports, controls and optional advice endpoint |
| datasets.py; dataset_service.py; dataset_client.py | Accession adapters, safe local preparation, isolated downloader and internal relay |
| llm.py | Local runtime client, model discovery and bounded advice only |
| static/api.js | Shared browser JSON requests and API error handling |
| static/controls.js | Shared explicit/adaptive/Off controls |
| static/plots.js | Local SVG charts, viewport controls, hover, fullscreen and export |
| static/app.js; static/qc.js | Setup and dedicated QC/advice UI |
| static/setup-flow.js | Step navigation, validation and launch review |
| static/run-actions.js, static/project-history.js | Project and version actions, tree and comparisons |
| static/version.js | Visible app version |
| desktop/main.cjs, preload.cjs, sc_analyst/desktop.py | Electron lifecycle, restricted native bridge and private loopback server |
| static/inputs.js | Multiple-source sample editor, per-source options and typed request assembly |
| static/datasets.js | Accession search, file selection, cancellable progress and prepared-matrix chooser |
| static/review.js | Accessible QC views, filter drawer, saved overview, metadata comparisons and export shortcuts |
| static/theme.js | Initial system theme, persisted light/dark toggle, CSS palette and redraw notifications |
| static/navigation.js | Persisted sidebar collapse and accessible mobile navigation |
| compose.yaml; Dockerfile; docker/ | Deployment, local gateway and optional model setup |

Python tests use unittest. JavaScript tests use the Node test runner, with separate Chrome and packaged Electron workflows. Keep test profiles, downloaded data and measurement artifacts under ignored `results/`. The opt-in live test requires `SC_DATASET_LIVE=1`. Run tests and builds only with the permissions described in AGENTS.md.

## 10. Backup and continuation

Git stores source, tests and documentation, not matrices, analyses or models. Preserve host inputs and the runs/models volumes separately; pause/stop computation before a consistent backup. Ordinary Compose down retains volumes; down -v deletes them. Keep a compatible image for restoring checkpoints with exact package-version checks.

For release preparation follow [the maintainer checklist](CONTRIBUTING.md#release-checklist). Development agents must also follow [AGENTS.md](AGENTS.md).
