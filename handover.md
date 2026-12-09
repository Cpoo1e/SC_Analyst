# SC_Analyst handover

Snapshot: 2026-12-09. Current milestone: local Windows desktop count-matrix QC, with Docker retained for development. App version: `0.2.0-beta.1`; QC engine: `qc_rules_v1`; template: `qc_v2`. Repository: [Cpoo1e/SC_Analyst](https://github.com/Cpoo1e/SC_Analyst); active branch: `design/dataset-loading`.

## 1. Purpose and scope

The app performs local count-matrix QC through curated, user-configurable rules. An LLM is optional, read-only advice. No scientific stage requires model installation, inference or generated policy JSON.

Implemented: count import, metrics, explicit/adaptive filtering, interactive cell selections and draft previews, gene inspection, optional Scrublet doublet scoring/removal, detailed diagnostics, review checkpoints, revisions and raw-count export. FASTQ processing, ambient correction, empty-droplet calling, normalization, clustering and annotation are not implemented. Supplied cell-type/condition labels can be summarized.

## 2. Operation and deployment

The Windows installer bundles Electron, Python and scientific dependencies. Desktop data, history and caches live in `%APPDATA%\SC_Analyst`, separate from installation files and Docker volumes. Its authenticated server uses a random loopback port; open the desktop shortcut rather than a fixed URL. The design-preview installer is local under `desktop/dist`; the published GitHub beta is older. See [desktop/README.md](desktop/README.md). The Docker address remains [http://127.0.0.1:8000/](http://127.0.0.1:8000/); the following table describes Docker deployment.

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

`DatasetDownloads` saves immutable lookup catalogs under `/downloads/.catalogs`, and one durable manifest plus original/prepared files per random download ID. Clients submit catalog/file IDs, never arbitrary URLs. One transfer runs at a time; bounded-block downloads record progress, verify available byte lengths and hash downloaded bytes. The HTTPS allowlist applies to redirects too. Archive extraction rejects traversal, links, special files and overwrites; nested TAR/ZIP and gzip are supported. Exact companion prefixes yield canonical 10x folders through same-volume hard links. No samples are merged or dataset sizes capped. Count semantics still require user review and normal import validation. CSV/TSV needs cells in rows; custom text and incompatible metadata are not converted automatically.

Transfer cancellation occurs between network reads/archive blocks; a read may wait up to 45 seconds. Restart marks active jobs interrupted. Completed transfers persist and can be selected again; failed/cancelled/interrupted transfers require a new selection/download and do not resume byte ranges. Partial network files are removed; other downloaded/prepared files remain in the volume. The `public/` path prefix is reserved for this read-only virtual root, including metadata. Public import copies the complete download manifest into sealed `import/inputs.json`, alongside the existing input hashes. This stores source provenance independently of the downloads volume.

Supported inputs are 10x MTX directories, modern 10x HDF5, AnnData and cells-by-genes CSV/TSV. Counts must be finite, non-negative integers. Numeric-looking cell IDs remain strings, including leading zeros. Count-like values cannot establish biological rawness; normalized data are unsuitable.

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

The engine renders literal `qc.apply_sample(...)` calls followed by `qc.filter_genes(...)`. The existing AST validator permits only that subset and checks sample coverage, threshold types/ranges and preserved fixed/off settings. This supports safe reading/execution of older saved policies too.

Cell filters operate on input metrics with inclusive bounds. Gene prevalence is measured across retained cells afterward. Final metrics are recalculated after both filters; cell thresholds are not reapplied. Reports flag cells becoming zero-count after gene removal.

Mitochondrial, ribosomal and haemoglobin categories use transparent symbol matching, not complete biotype annotations. Category membership never triggers removal by itself. Doublets and tissue/cell identities are not inferred from these metrics.

## 5. Stages, persistence and revisions

The durable sequence is `import → metrics → [doublets] → plan → preview → export`; the doublet stage is skipped entirely when Off. Plan means building reproducible rules.

`doublets.py` uses pinned `scanpy[scrublet]==1.11.5`, with default expected rate 0.05, seed 0 and exact neighbours, independently per user-named capture/library column (default `sample`). The scoring wrapper uses a temporary threshold of zero to keep its unused detection-rate summary defined; a temporary value of one produced a 0/0 warning despite finite scores. Final calls use the user threshold or `skimage.filters.threshold_minimum` on saved simulated scores. Record both in provenance. PCs are capped at 30 and reduced for cell/feature dimensions; preprocessing/numerical failures leave that group explicitly unassessed. Original counts remain unchanged. Scores are aligned by cell ID; calls use strict `>` and unknown calls remain retained by this rule. Scoring always pauses for review; warnings can also pause planning. Removal acts before gene prevalence. Preview tables and exported `obs.qc_doublet_*`/`qc_predicted_doublet` preserve scores, calls and status. HTML/JSON reports include coverage, thresholds and warnings.

| Stage | Main artifacts |
| --- | --- |
| import | Immutable counts.h5ad, input hashes and dimensions |
| metrics | cells.tsv, genes.tsv, summary.json, report.json |
| plan | generated_qc.py, template.py.txt, decision.json |
| preview | Exclusion/retention tables, final metrics, summary, JSON and HTML reports |
| export | filtered_counts.h5ad, portable HTML report and provenance.json |

New manifests record `qc_engine_version`. Decision JSON records engine, null model, context, formula explanations, rule rationales, measured evidence, warnings and no-filter status. New runs have no model-attempt artifacts.

Checkpoints are atomically published with hashes and exact package versions. Resume verifies them and uses saved settings. Pause finishes a stage; cancel terminates the worker. One scientific job runs at a time. Interrupted work becomes paused after restart.

History is derived from UUID run directories and their atomic `run.json` manifests; there is no duplicate history database. Optional top-level `name` is display metadata, separate from immutable requests and checkpoints. Names are trimmed, printable and limited to 120 characters. Completed stages autosave; unsubmitted UI drafts do not. `static/run-actions.js` provides shared rename/removal dialogs on setup and QC.

Permanent removal requires the exact run ID and `confirmed: true`. The manager lock excludes active jobs and protects other runs referencing the target's files as input/metadata. A validated directory is atomically renamed to `.deleting-<id>` before recursive cleanup; pending removals stay out of history and retry at startup after file-lock failures. Redirected roots/nested symlinks or junctions are not traversed. Original datasets/downloads are outside run removal. Revisions retain their own hard-linked/copied checkpoints; deleting a parent hides its report link while retaining lineage IDs. Names do not rewrite scientific exports.

Compose sets `NUMBA_CACHE_DIR=/tmp/numba-cache` and `MPLCONFIGDIR=/tmp/matplotlib` on the existing writable `/tmp` tmpfs. This lets Scanpy/Numba import and compile as the nonroot user while keeping the application filesystem read-only. Cache state is temporary and is not scientific provenance or a dependency-version change. A failed doublet stage can retry from its saved import/metrics after the containers are recreated with this configuration.

Revisions preserve parents and reuse verified import/metric checkpoints when the complete input list, single input path, metadata path, layer and mitochondrial prefix match. Doublet scores additionally reuse only when grouping and expected rate match; changing threshold or score/remove mode reuses scores. Off omits that stage. Reuse is path/settings-based; replacing input files at the same path requires a fresh run to guarantee reimport. Checkpoint validation requires recorded analysis/Python/app versions to match and verifies artifact hashes. FastAPI is retained as provenance only; its version does not affect reuse. Newly installed packages absent from an old checkpoint do not invalidate it by themselves. Genuine mismatches report recorded/current versions; saved checkpoints are never rewritten to bypass a mismatch.

A warning pause allows review of unset adaptive rules. A no-filter policy is explicitly labelled; unchanged counts can be exported. An empty preview forces a pause regardless of checkpoint settings; coordinator and UI require revision before export. The worker also rejects exporting a matrix with no retained cells or no retained genes.

Exports preserve input `qc_*` metrics and include recalculated `qc_final_*` metrics. Provenance records the request, engine/template, package versions, rules, code, input hashes and retention. These are raw counts, not a downstream analysis object.

## 6. UI and legacy compatibility

`static/setup-flow.js` manages the three-step Data/QC options/Review & run form. File/metadata and exception sample selectors share one editor state in `inputs.js`. Forward navigation validates earlier steps; final submission validates the whole form and reveals invalid collapsed fields. Draft exception controls retain their separate form. The review summarizes the exact request; navigation preserves drafts. Starting hides setup in favour of progress; inactive runs can reopen it for revision. Report links, including history destinations, require the completed `plan` checkpoint (Build QC rules). `/qc/{id}` redirects earlier requests to run progress; metrics-only or actively running plan stages do not qualify. A metrics pause remains available, with a labelled continuation to build rules. This is presentation/validation only; QC calculations and defaults are unchanged.

Exception lists in setup QC options/review share the same `inputs.js` state. Edit loads a named sample's rule into its composer; Add commits replacements, and X updates both lists. Embedded sample rules remain editable in the report once metrics identify sample labels. The report drawer's `workspace.js` list includes all saved/draft exceptions, including Off and adaptive rules. Edit selects/focuses the existing sample control; X removes only that override and recalculates the draft. Reset restores the saved request, while Apply persists through the existing revision endpoint. Regression tests were updated for this addition but not run, as requested.

Setup at `/` starts blank; recent-analysis links open `/qc/<run-id>` directly. `/?run=<run-id>` opens input settings for a revision. The QC sidebar contains Overview, Cell QC, Gene QC, Samples and Methods & export. Hashes and original section links remain supported. System fonts, neutral light/dark surfaces, readable spacing and restrained semantic colours are shared across setup and results.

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

“Preview these filters in a revision” reuses compatible metrics, creates a child analysis and pauses before export. Polling never overwrites pending edits. Metrics and model summaries include all cells; bounded plots/tables limit display only.

Saved legacy reports and completed filtering policies remain readable, with model explanations labelled as legacy. The old planner, action/proposal contracts, evidence-tool executor and planner tests have been removed. The report reader retains only compatibility handling for saved evidence/rationales.

An unfinished legacy run cannot resume into the new engine: both coordinator and worker require an explicit revision before planning. Old unset Auto fields appear Off during revision editing, with a warning to review every rule. New requests carrying a legacy model selection are rejected before creating a run, protecting users with an old cached Auto form. Saved policies are never silently rewritten.

## 7. Optional adviser

Ollama is contacted only when users load models or ask a question. `POST /api/runs/{id}/qc/advice` accepts model, question, selected sample and up to six prior user/assistant messages. Questions are limited to 2000 characters; history messages to 6000.

The server reads the latest metrics/preview checkpoint. It supplies selected-sample summaries, global retention totals, relevant rule values/effects/evidence, user settings/context and method limitations. Histogram arrays and the full count matrix are omitted. The latest snapshot is placed after history in the prompt.

Only permitted local HTTP endpoints and installed models without advertised cloud inference are accepted. Replies are plain text, limited to 768 generated tokens; no code/tool/policy protocol exists. Local advice cannot call the run coordinator or modify settings/artifacts. Runtime failure is an optional-advice error, not a scientific failure.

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
| GET /api/runs; POST /api/runs | List/create analyses |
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

Report availability (2026-12-09): seven backend checks, 85 JavaScript unit checks and three browser/desktop workflows passed. Tests cover metrics-only and actively building runs, early URL redirects, history destinations, continuation through the rules build and the same progress-first flow for revisions. Logs are in ignored `results/report-ready`.

Setup redesign (2026-12-09): 82 JavaScript unit checks, the public-loader Chrome regression, real multi-sample QC/revision regression and packaged Electron QC/export/history workflow passed. Coverage includes step navigation, incomplete inputs, hidden required thresholds, preserved sample edits, review summaries and metrics-gated report links. Light/dark/mobile screenshots and logs are under ignored `results/dataset-tests`, `results/desktop-browser` and `results/setup-redesign`. Scientific/backend code and dependencies were unchanged.

History update (2026-12-09): 124 Python checks passed, with one opt-in live check skipped; 81 JavaScript/Chrome checks and the packaged Electron workflow passed. Coverage includes persisted names, API confirmation validation, original-input/revision preservation, dependent-input protection, interrupted cleanup and Windows junction confinement. The desktop workflow checks QC/history rename controls, restart persistence, literal name rendering, cancellation and confirmed deletion. Logs/screenshots are under ignored `results/history-review` and `results/desktop-browser`.

Validation/performance follow-up (2026-12-09): [benchmarks/README.md](benchmarks/README.md) records four public matrices, a genotype-labelled capture, 16 passing scenarios, scaling to 100,000 resampled cells and 100 source files, plus real-browser timing. Independent cell metrics and retained raw-count/ID checks passed. Demuxlet-reference AUROC was 0.8785; default-rate threshold precision/recall were 0.6291/0.5278. Labels miss same-donor doublets, and adaptive QC exclusions lack independent quality labels. Matrix density determines memory demand; measured stage peaks ranged up to 4.57 GiB. A profiled many-sample planning bottleneck was fixed by batching threshold activity writes, preserving event content and pagination. Regression suite: 117 Python checks passed, one live check skipped. Broader independent labelled captures, dense-CSV scaling and full Electron process-tree memory remain validation gaps; a signed release is still pending.

Current review (2026-12-09): the source tree was clean at `307b0ea`; no intervening implementation changes were present. Reviewed desktop lifecycle/token/IPC boundaries, accession retrieval/extraction, count validation, shared/adaptive QC, doublets, checkpoint/revision persistence, read-only exploration, GUI request state and packaging. This is a functional code review, not a dependency-advisory audit or biological validation study.

| Finding | Action / status |
| --- | --- |
| Sparse duplicates could conceal negative/fractional entries | Validate stored entries before conversion/summing; canonicalise an independent copy |
| Integer precision checked after conversion | Check original values and canonical sums against the safe float64 integer range, at most 2^53−1 |
| Adaptive planning repeatedly scanned all sample labels | Group cells once; existing measured statistics/cache and threshold semantics retained |
| Failed JSON writes left partial temporary files | Clean the temporary file in finally; preserve the original document |
| Handover snapshot still described Docker-only v0.1 | Corrected desktop version, storage, branch and URL guidance |

Current scope is QC only: local/public matrix loading, combined/individual sample views, shared rules/exceptions, review checkpoints, gene inspection, optional doublets, exports and read-only local advice. FASTQ processing, ambient correction, empty-droplet calling, normalisation, clustering and annotation remain outside the implementation. Setup exception console entries are page-local; processing activity persists per run.

Next priorities: validate heterogeneous real datasets and doublet calls against known outcomes; measure peak RAM and latency on large/many-sample inputs before designing disk-backed analysis; then prepare a signed, versioned release with a tested upgrade path. Import/filtering and doublets remain in memory, CSV import is dense, Windows x64 is the only packaged target, and Docker history is not automatically migrated. No dependency upgrades or large-data performance claims are part of this review. Verification: 115 Python checks passed and one live repository check was skipped; 80 JavaScript unit checks, two Chrome regressions and the packaged Electron QC/export/reopen test passed. Logs are under ignored `results/review-december`.

Desktop review (2026-11-25): worker shutdown now waits for process exit and joins the coordinator outside its lock; both service lifespans clean up on failure, with QC stopped before downloads. Internal dataset requests bypass system proxies and close HTTP error responses. `GET /api/runs?summary=true` supplies compact sidebar/quit-check records; the default response remains complete. Setup ignores obsolete run/history responses and retains unchanged sidebar nodes. The console follows newly opened setup history; repository selection focuses shared filters.

`exploration.read_gene_values()` is shared by gene inspection and cell colouring, preserving bounded reads and ID alignment. Workspace draft masks map sample bounds to cells once per metric rather than rescanning all cells for each sample. Existing threshold semantics and immutable checkpoints remain intact. Validation: **110 Python checks passed**, one live repository check skipped; **80 JavaScript unit checks**, **two Chrome regressions** and **one packaged Electron QC/export/reopen workflow** passed. Logs are under ignored `results/code-review`; no dependencies were changed. Matrix import/filtering still require RAM; no large-dataset speed or memory benchmark was performed.

The `design/dataset-loading` branch replaces separate single/multiple import controls with one matrix checklist and one source/settings editor. `inputs.js` retains each source's selection, metadata and overrides in memory; requests include selected sources only. Shared filters open first; sample exception editing is collapsed and requires **Add**. An expandable review box before Start QC lists exceptions for all samples, marks unticked samples inactive and offers accessible X removal buttons. Console entries record additions, replacements and removals with UTC timestamps; these setup entries live only in the current page, separately from persisted run activity. Draft controls belong to a separate form so unfinished exceptions cannot block or submit QC. File/sample/library/metadata fields share one collapsed section below. Existing single-matrix labels and saved overrides keep their request format. `datasets.js` shows one repository record, bundles complete 10x triplets, and collapses the matrix picker after adding. Backend QC/checkpoints are unchanged. The latest follow-up passed **30 targeted JavaScript/browser checks**, covering global review, inactive samples, explicit Add, replacements/removal, annotated-matrix revisions, console isolation and light/dark/mobile layout. Earlier desktop inspection covered a real GEO lookup and illustrative selection/settings layouts without running QC or downloading a large dataset.

The Windows desktop beta adds `desktop/main.cjs` (Electron lifecycle, private requests, native pickers and menus), `preload.cjs` (restricted picker bridge), `build.ps1` (pinned embedded Python and NSIS installer), and `sc_analyst/desktop.py` (authenticated loopback API/downloader lifecycle). Source and runtime versions must agree; the UI reads `/api/app`. Desktop projects live in the operating-system user's application-data directory, separately from Docker volumes and installed binaries. Workers have closed stdin so they cannot inherit Electron's lifecycle pipe. See [desktop/README.md](desktop/README.md) for operation and build instructions.

Desktop validation (2026-11-23): **103 Python tests, 58 JavaScript unit tests, two Chrome workflows and one packaged Electron workflow passed**; one opt-in network test was skipped. The bundled Windows Python environment runs the scientific tests. The packaged EXE completes real QC/export, rejects unauthenticated local requests, restores history and dark mode after reopening, and supports a Unicode profile directory with external Python/Node removed from PATH. A dedicated IPC check prevents premature empty preference replies. Background throttling is disabled so desktop progress polling continues when the window is hidden. This is an unsigned Windows x64 beta; installer execution on a clean OS VM and macOS/Linux packaging remain unverified. Docker was not required for these checks or rebuilt.

The bottom Console is a read-only drawer on setup/QC. `activity.py` records UTC events in per-run `activity.sqlite3` through atomic SQLite transactions, using only the standard library. Coordinator state transitions, stage boundaries and verified checkpoint reuse are recorded alongside worker data-operation messages. Scientific calculations/settings are unchanged; optional callbacks report per-sample imports and per-capture scoring. Existing historical stage timestamps are retained when detailed recording first starts; missing timestamps remain unknown. No raw subprocess stream or command execution is exposed.

`GET /api/runs/{id}/activity?after=<id>` validates the run path and returns up to 250 events with a cursor and continuation flag. `static/console.js` loads successive pages while open, follows new events optionally, cancels stale requests when switching runs, renders text safely and persists only the open preference. Closing suspends polling; Escape closes the focused drawer. Event history stays in the runs volume across restarts. Draft exploration is not a scientific processing event; algorithms report observed boundaries rather than invented internal progress. The console is inside main so existing navigation focus/inert handling applies.

Console regression tests cover concurrent writers, incremental pages, historical timestamps, reused checkpoints, failure severity, unchanged import inputs, text rendering and stale-run responses; the multi-sample browser regression checks real console messages. SQLite failures preserve analysis state and write `activity_error.json`; the console keeps its incomplete-history warning after logging recovers. Legacy events are seeded in the same transaction as the first recorded event.

Code-review validation (2026-11-23): **100 Python tests, 53 JavaScript unit tests and two Chrome regressions passed**; one opt-in network test was skipped. Cleanup shares the browser API client, immutable input-field contract and common-threshold calculation; indexes 10x companion files once; closes paginated CSV readers on early exit; and ignores stale download responses. The pagination-reader warning is resolved. Console tests are now executed. QC calculations/settings, raw counts, checkpoints and dependencies are unchanged. Tests used mounted source in the existing image; no installed-app rebuild/recreation was performed.

Multi-sample validation (2026-11-23): 93 Python checks passed (one opt-in network check skipped), alongside 45 JavaScript unit checks and two Chrome regressions. Nine multi-sample checks cover raw-count/barcode preservation, feature matching, capture grouping, pooled cell weighting, adaptive/fixed/Off overrides, combined distributions, gene views, provenance and revision reuse. The browser test starts an isolated synthetic-data API in the existing image, creates real runs/revisions, verifies per-sample/combined scopes, saved exceptions, reset and source/threshold tables, and checks light/dark/mobile layouts. The public-loader Chrome regression also checks adding several prepared matrices. No dependencies or installed app images were changed. Screenshots are in ignored results/multi-sample-browser and results/dataset-tests. Tests do not establish biological threshold validity.

The scalar-division fix passed seven doublet tests on 2026-11-23, including real scoring, unchanged scores across temporary calling thresholds and preservation of unrelated warnings. Existing checkpoints retain recorded warnings; revisions may reuse those scores. A fresh run after rebuilding uses the corrected call. Saved mitochondrial settings and results were not changed.

| Source | Responsibility |
| --- | --- |
| contracts.py | Settings, optional advice input and restricted saved code |
| qc.py | Deterministic per-sample rules and measured provenance |
| science.py | Import, metrics, immutable counts and filtering |
| reporting.py | Diagnostics, threshold sources and portable HTML |
| exploration.py | Read-only gene lookup, aligned raw expression and binned profiles |
| workspace.py; static/workspace.js | Exact selections, draft previews, cell plots and metadata comparisons |
| doublets.py | Library-wise Scrublet scoring, score alignment and explicit calls/unknown states |
| worker.py; runs.py; storage.py | Stages, coordination, revisions and sealed persistence |
| activity.py; static/console.js | Durable event history and read-only bottom console |
| api.py | Local UI, reports, controls and optional advice endpoint |
| datasets.py; dataset_service.py; dataset_client.py | Accession adapters, safe local preparation, isolated downloader and internal relay |
| llm.py | Local runtime client, model discovery and bounded advice only |
| static/api.js | Shared browser JSON requests and API error handling |
| static/controls.js | Shared explicit/adaptive/Off controls |
| static/plots.js | Local SVG charts, viewport controls, hover, fullscreen and export |
| static/app.js; static/qc.js | Setup and dedicated QC/advice UI |
| static/inputs.js | Multiple-source sample editor, per-source options and typed request assembly |
| static/datasets.js | Accession search, file selection, cancellable progress and prepared-matrix chooser |
| static/review.js | Accessible QC views, filter drawer, saved overview, metadata comparisons and export shortcuts |
| static/theme.js | Initial system theme, persisted light/dark toggle, CSS palette and redraw notifications |
| static/navigation.js | Persisted sidebar collapse and accessible mobile navigation |
| compose.yaml; Dockerfile; docker/ | Deployment, local gateway and optional model setup |

Accession-import validation (2026-11-22): the existing Python suite and 16 new loader tests pass, including real loopback HTTP requests through both services, prepared MTX count/identifier preservation, provenance, malformed transfers, cancellation, restart recovery and archive restrictions. All 41 JavaScript unit tests and the new Chrome loader workflow pass; the latter serves current assets with API fixtures and checks explicit selection, cancellation, no automatic QC start, text escaping and desktop/mobile themes. `tests/test_dataset_live.py` is opt-in (`SC_DATASET_LIVE=1`); it passed against GEO GSE108097 and BioStudies E-MTAB-5061, downloading only the small IDF file. Tests ran with mounted source in the existing image; no dependencies were installed or updated. Loader screenshots are under ignored `results/dataset-tests`. No image rebuild, production recreation or full QC browser rerun was authorised for this feature. Earlier deployment/browser evidence below applies to its named checkpoints.

The original architecture/GUI/doublet implementation added tests without execution, as instructed. A subsequent Bad Gateway report identified a startup `SyntaxError` in the doublet HTML table's list comprehension. The fix separates the rows and HTML composition and adds coverage for labels, counts, missing thresholds, warnings, escaping and Off mode.

With fresh permission for that fix, **60 Python tests and 25 JavaScript tests passed**. Python used the existing app image with corrected repository source mounted in `/app`, networking disabled and runtime files contained in ignored `results/test-runtime`; Node used the installed host runtime. A separately authorised `docker compose up -d --build --force-recreate gateway` then succeeded using cached dependencies. App/gateway remained Up, startup completed, and the home page, saved QC page/report API and workspace script returned HTTP 200; 15 saved runs remained listed. No linter or browser interaction check was performed. Coverage includes exact selections, raw-count preservation, within-sample comparisons, doublet calls/reuse/review pauses, exports and stale UI requests. Those earlier tests mocked Scrublet; the real-algorithm cache regression is described below. Biological validation remains outstanding. The existing pagination-reader `ResourceWarning` remains.

Python tests use unittest; browser-unit tests use Node's built-in test runner and DOM stubs. Run only with explicit future execution permission. Docker startup and HTTP endpoints were verified as above; current Chrome checks are described below. Other browser engines, native fullscreen, advice inference and biological QC benchmarks remain unverified.

A later checkpoint error was traced to FastAPI 0.163.1 versus 0.163.2, with recorded scientific versions unchanged. `verify_checkpoint` now excludes only FastAPI from the version gate, preserves all recorded provenance/hashes and reports detailed remaining mismatches. Six new compatibility tests cover revision reuse, unchanged parent artifacts, scientific-version changes, missing dependencies, corruption and legacy optional packages. They were initially unrun; all six are included in the passing GUI regression suite recorded below.

The subsequent Scanpy `cannot cache function ... no locator available` error was caused by absent writable cache configuration in the read-only container. After setting the paths above, **six doublet tests passed** through `docker compose run` with its actual nonroot/read-only/tmpfs configuration, mounting the repository for tests and redirecting the run root to ignored test results. The new test performs real Scrublet scoring on a seeded 120-cell/600-gene sparse matrix and checks score validity, identifier alignment and input-count preservation. It is a computational regression, not a biological accuracy benchmark. No dependencies were installed or updated. The six checkpoint-compatibility tests subsequently passed in the GUI regression suite.

For the 2026-11-18 GUI redesign, **69 Python tests, 29 JavaScript unit tests and one real Chrome regression passed**. Browser coverage includes five-view navigation, real saved counts, linked threshold/rule previews without persisted edits, gene inspection, keyboard tabs, fullscreen fallback and desktop/mobile overflow. Screenshots are in ignored `results/gui-review`. Run the optional browser test with `SC_GUI_BROWSER=1` and `node --test tests/test_review_browser.js` only when execution is authorised; it uses the installed Chrome, a repository-local profile and an existing saved preview. It does not submit revisions or exports. The image was rebuilt with cached dependencies and the app recreated for verification.

The 2026-11-19 makeover adds a persistent Dark mode toggle to both pages. `theme.js` runs before styles to apply `data-theme`, uses `sc_analyst_theme` in localStorage, follows the OS until an explicit preference exists, handles blocked storage and synchronises tabs. Shared CSS tokens cover surfaces, forms, tables and plot colours. SVG/canvas redraw on `sc-theme-change` without requesting analysis or changing view bounds; PNG/SVG exports use the current background and text palette. Technical downloads, abundant-gene suggestions and detailed summaries are disclosed on demand.

For the 2026-11-21 design branch, fresh permission covered test updates and execution. **69 Python tests, 34 JavaScript unit tests and one real Chrome regression passed**. The browser additionally checks collapse persistence, accessible icon names, mobile focus wrapping/Escape, direct history links, blank setup, revision URLs and theme persistence. Saved request equality and absence of revise/resume/pause/cancel submissions guard exploration. Current screenshots in `results/gui-review` include light/dark Overview, collapsed navigation, cell/gene views, the filter drawer, setup and mobile layouts. The image was rebuilt using cached dependencies and app/gateway remain running at the canonical local URL. Scientific code and dependencies were unchanged.

Known limits: matrices/metric tables fit in RAM; CSV/TSV import is dense; progress is stage-based without a heartbeat or mid-stage pause; pagination can leave an unclosed-reader ResourceWarning; dependency ranges and image tags are not release-pinned. These remain follow-up work.

For the current section cleanup, fresh permission covered test updates and execution. **67 Python tests, 40 JavaScript unit tests and one real Chrome regression passed**. Coverage includes the single Overview distribution below the summary cards, saved-result isolation, full-scope/unique/selected exclusion counts, removed label/combination panels, directly visible distributions/doublets, themes, fullscreen and desktop/mobile navigation. Screenshots in `results/gui-review` were visually inspected, including Overview, exclusions, distributions and doublets. Docker was rebuilt using cached dependencies after confirming no analysis was running; app/gateway remain up at the canonical local URL. The existing pagination-reader ResourceWarning remains; scientific dependencies and filtering behavior were unchanged.

The subsequent accordion/percentage update was authorised for test updates **without execution**. Tests now cover all six headings/order, opening/closing panels, direct section links, full-scope versus selected percentages and empty selections. No tests, builds or browser checks were run for this update; the preceding 108 passing checks and screenshots belong to `7e4b3f2`.

## 10. Backup and continuation

Git stores source, tests and documentation, not matrices, analyses or models. Preserve host inputs and the runs/models volumes separately; pause/stop computation before a consistent backup. Ordinary Compose down retains volumes; down -v deletes them. Keep a compatible image for restoring checkpoints with exact package-version checks.

For subsequent work, validate this QC milestone before adding downstream analysis. Preserve explicit user control, optional advice, immutable counts, measured provenance and reviewable revisions. Read AGENTS.md first; its repository write boundary, test/execution restrictions and checkpoint commit/push requirements remain in force.
