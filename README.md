# SC_Analyst

Local scRNA-seq quality control with a browser interface, reproducible filtering rules and optional local AI advice. The QC workflow runs without an LLM.

See [handover.md](handover.md) for architecture, contracts, persistence and maintenance details.

## Download the desktop app (Windows)

On `design/dataset-loading`, use the locally built `SC_Analyst-0.2.0-beta.1-dataset-design-preview-windows-x64-setup.exe` in `desktop/dist` to review the updated setup and history interface.

Open [Releases](https://github.com/Cpoo1e/SC_Analyst/releases), select **v0.2.0-beta.1**, and download **SC_Analyst-0.2.0-beta.1-windows-x64-setup.exe** from Assets. Run the installer, then open **SC_Analyst** from the Start menu or desktop shortcut. No separate Docker, Python, Node or scientific-package installation is required. The repository is currently private, so downloads require GitHub access to it.

Use **Browse** to choose a count-matrix file or 10x folder anywhere on your computer. Analysis and history stay local; internet is needed only for repository searches/downloads or obtaining updates. The version appears in the sidebar, window title and **Help → About SC_Analyst**. Closing during analysis asks for confirmation; completed checkpoints are preserved and unfinished stages run again when resumed.

This first desktop beta targets Windows 10/11 x64 and is unsigned, so Windows may show a publisher warning. Projects live under `%APPDATA%\SC_Analyst`, separately from the installation, and survive upgrades/uninstallation. Docker history remains in its existing volume and is not automatically migrated. Optional AI advice still requires an existing local Ollama installation and model; core QC does not. See [desktop/README.md](desktop/README.md) for build and release details.

## Start locally

Requires Docker Compose. Put count matrices under the repository's `data` folder; the app mounts inputs read-only.

```powershell
cd D:\Coding_Projects\sc_ana
docker compose up -d --build --force-recreate gateway
```

Open **[SC_Analyst](http://127.0.0.1:8000/)** on the same computer. [localhost:8000](http://localhost:8000/) is an alternative. Initial image builds require internet; installed images work offline. CPU analysis is the default.

Ollama is optional, under the `assistant` Compose profile. If upgrading from the earlier app, stop an already running model service to free its memory: `docker compose --profile assistant stop ollama`. This preserves downloaded models.

## QC workflow

New analysis has three steps: **Data → QC options → Review & run**. Add/select matrices and optional metadata in Data; configure shared filters, sample exceptions, doublets and review pauses in QC options; check the summary before starting. Back/Continue preserves edits. Filters start Off so you can inspect metrics first. Run progress replaces setup after starting, and **Open QC report** appears only after **Build QC rules** finishes. Earlier report URLs return to run progress. **Edit settings** on an inactive run returns to setup and creates a separate revision when submitted.

**Added exceptions** is available in QC options, final review and the report's **Edit filters** drawer. Lists show rules across all samples: **Edit** opens the sample/rule and **X** restores its shared rule. In setup, click **Add** to commit a replacement; embedded sample exceptions are edited in the report after metrics. Report changes stay in the draft until **Apply filters** creates a revision; **Reset draft** restores the saved exceptions.

**Public datasets:** choose **Public repository** on New analysis. Enter a GEO `GSE`/`GSM`, ArrayExpress `E-MTAB`/`E-GEOD`, or BioStudies `S-BSST` accession. Review one repository record at a time and select downloads; complete 10x triplets appear as one choice. Study descriptions, linked sample records and repository checks stay expandable. GEO series also check their `E-GEOD` counterpart. No LLM is involved.

Downloads run locally with progress and cancellation. TAR/ZIP archives (including nested archives) and gzip files are prepared automatically. Use the single **Select samples** checklist to tick one or many matrices, then **Add to analysis**. The picker collapses after adding; **Choose more samples** reopens it. Text-table candidates remain unticked during bulk selection and need review. CSV/TSV must use cells as rows; custom tables, normalized-only data, sequencing reads and repository-specific metadata may need manual preparation. AnnData still requires the correct raw-count layer.

The `datasets` Docker service alone has download-network access; the analysis app remains on the internal network. Public files persist in the named `datasets` volume and appear as `public/…` in the local browser. Saved downloads can be reused after refresh/restart; cancelled/failed/interrupted transfers require selecting the files again. There is no byte-range resume. Source records, selected file URLs and downloaded SHA-256 hashes are saved and copied into the import provenance. Local-file QC works without internet; public lookup/download needs internet.

Supports 10x MTX folders (including gzipped files), modern 10x HDF5, AnnData `.h5ad`, and cells-by-genes CSV/TSV. CSV/TSV requires gene headers and a first column of cell IDs. Inputs must contain non-negative integer raw counts; choose the counts layer for an AnnData object whose `X` is normalized.

Optional metadata needs unique `cell_id` rows and a `sample` column matching the input cells. Otherwise an AnnData sample column is used, or cells belong to `sample_1`. Mitochondrial matching uses gene symbols where available and a configurable, case-insensitive prefix.

**Sample settings:** tick the matrices to include, then use **Configure sample** to edit one sample at a time. In **QC options**, expand **Shared QC filters** or **Sample QC exceptions**: choose a sample, metric, mode and optional value, then click **Add**. The expandable **Added exceptions** box immediately before **Start QC** lists rules for every sample; an **X** restores the shared rule, and adding a metric again replaces its previous exception. Exceptions for unticked samples are marked inactive. Additions, replacements and removals produce timestamped console messages kept for the current setup page only. Unadded drafts do not change or block analysis. **File, sample & metadata** stays collapsed in the **Data** step, containing file paths, sample/library IDs, metadata, counts layer and donor/condition. Switching samples preserves edits; deselecting excludes its settings without discarding them. A single annotated matrix can keep embedded sample/capture labels; edit those samples' exceptions after QC metrics. Separate matrices require sample and capture IDs. Matching feature IDs are aligned; differing feature sets or conflicting symbols are rejected without dropping genes or adding zeros. Original barcodes are preserved, with unique sample-qualified IDs for combined inputs. Capture IDs can be shared explicitly; overlapping barcodes within a shared capture are rejected. Combined loading defaults doublet grouping to `capture`.

The QC **Viewing** selector switches between a sample and **All samples (combined)**. Combined distributions use every cell, not averages of sample summaries. **Edit filters → Shared rules & doublets** sets defaults. Choose a **View / exception sample** to select **Inherit**, **Off**, **Value** or **Adaptive MAD within this sample** for each cell rule. Exceptions take precedence; **Inherit global rules** clears them. Applying creates a revision. Samples lists source matrices, supplied metadata, retention and resolved thresholds, with links to inspect/edit each sample. Gene prevalence remains shared across all retained cells.

1. Start with metrics only, or select filtering rules. All rules initially start **Off**.
2. At the default metrics pause, choose **Build QC rules** (or continue through optional doublet scoring first), then open the **QC report** when the build finishes.
3. Set rules directly on that page and choose **Preview these filters in a revision**. The parent remains unchanged; compatible counts and metrics are reused.
4. Review exclusions, per-sample retention and before/after diagnostics.
5. Continue to export retained raw counts, reports and provenance.

| Mode | Behaviour |
| --- | --- |
| Off | No filter on that metric |
| Value | Apply the explicit user-entered bound |
| Adaptive | Calculate a separate statistical bound per sample; available for cell rules |

Adaptive bounds use median ± multiplier × **unscaled MAD**. **Within each sample** (default) calculates separate medians/MADs. **All input cells pooled** calculates shared medians/MADs directly from all cells, with equal weight per cell; larger samples contribute more. It does not average sample cutoffs. Use pooling only for comparable distributions; differing biology, depth or chemistry can distort a shared cutoff. Sample adaptive exceptions always use that sample's cells. Statistics include all input cells before filtering, including samples with exceptions. [OSCA QC guidance](https://bioconductor.org/books/3.12/OSCA/quality-control.html) discusses batch-specific thresholds and their limitations.

Counts and detected genes optionally use `log1p` and back-transformation; mitochondrial percentage stays untransformed. The editable multiplier starts at 5 and the counts/genes transform at `log1p`; these settings apply only to Adaptive rules. Gene-count bounds round outward, lower bounds stay nonnegative and percentages are capped at 100. Zero MAD, unavailable mitochondrial metrics or non-finite bounds leave that rule unset and pause for review. Contradictory bounds fail rather than being silently changed.

Cell rules act on input metrics; gene prevalence is calculated across retained cells afterward. A minimum cells/gene value of 1 removes unexpressed genes among those retained cells. Bounds are inclusive. Statistical outliers do not prove poor quality or doublets; review measured effects and biological context.

The report includes rule sources, formulas and measurements, overlapping/unique failures, exact exclusion combinations, cell/gene/count retention, distributions, gene groups, supplied cell-type labels, searchable records and artifact downloads. Final cell metrics are recalculated after gene filtering; cell rules are not reapplied to those recalculated values.

Pause takes effect at a stage boundary. Continue uses saved settings; changes create revisions. Only one scientific job runs at a time. A no-filter policy is clearly labelled and can export unchanged counts. An empty preview always pauses and requires a revision before export, even when ordinary automatic pauses are disabled.

**Legacy runs:** reports and completed policies remain readable. An unfinished run from the compulsory LLM planner requires a revision. Review all rules: old unset Auto choices appear as Off and are never silently resumed as a new QC policy.

## Interactive plots and genes

The sidebar links to five QC views. Collapse it with the header button; on narrow screens, the same button opens navigation. **New analysis** starts a blank setup, and recent analyses open their QC results directly. Input revisions use **Edit input settings** in the report.

| View | Contents |
| --- | --- |
| Overview | Saved retention, one selectable QC distribution, leading failures and assessment scope |
| Cell QC | Explore cells scatter/density plot, filter drafts, selections and doublet results |
| Gene QC | Gene search, expression, prevalence, abundant genes and gene-filter effects |
| Samples | Saved sample retention, input QC medians and supplied donor/condition comparisons |
| Methods & export | Rationale, warnings, exact parameters, records and downloads |

**Overview** places one full-width distribution below Retention and Filter impact. Its **Metric** dropdown switches between total counts, detected genes and mitochondrial percentage for the selected sample. Input/retained series use shared saved bins, full data ranges and a count axis fitted to both series; no tails are clipped. The caption identifies whether retained metrics include gene filtering. Unavailable mitochondrial measurements show an explanation. Switching metrics does not run new analysis.

**Cell QC** has six expandable sections in order: **Inspect cells**, **Explore cells**, **Distributions**, **Distribution statistics**, **Doublets** and **Cell exclusions**. Explore cells starts open; sections expand independently. Plot settings controls the scatter axes, scales, colour and display. **Edit filters** opens threshold editing; **Apply filters** creates a revision. Draft edits/selections stay in Cell QC while Overview shows saved results. Exclusion cells include counts and percentages of the full sample scope; the selected-failure column uses selected cells as its denominator. Empty selections show no defined percentage. Expand stays visible; zoom/reset/download are under Tools.

The sidebar's **Dark mode** toggle initially follows the operating system, then remembers an explicit light/dark choice in this browser. Sidebar collapse is also remembered. Charts redraw without resetting their view; SVG/PNG downloads follow the selected theme.


The **Cell QC** workspace connects cell scatter/density plots, retained/excluded colours, sample/metadata/gene/doublet colours and exact click/rectangle/lasso selections. Choose a sample to drag its threshold lines or edit exceptions; **Apply filters** saves the draft and pauses before export. Choose **Off** to disable a sample bound, or **Inherit global rules** to restore inheritance. Combined plots draw a line only where every sample uses the same bound; varying limits are listed on Samples. Zoom, pan, fullscreen and PNG download affect the view. Large views automatically aggregate; point mode displays at most 12,000 sampled points. Selection summaries always use every matching cell, including cells outside the zoomed view.

The selection panel reports QC medians, overlapping failures, samples and supplied labels. Gene QC provides exact gene search, expression inspection and colouring the cell plot by a chosen gene.

**Optional doublets:** open **Cell QC → Edit filters → Shared rules & doublets**, then choose **Off** (default), **Score only**, or **Remove predicted doublets**. [Scanpy Scrublet](https://scanpy.readthedocs.io/en/1.11.x/api/generated/scanpy.pp.scrublet.html) runs on original counts separately per capture/library metadata group. Use `sample` only if it identifies independent capture libraries. The expected rate starts at an editable 0.05; a blank threshold uses the simulated-score minimum when identifiable. Scoring adds time and always pauses for review. Inspect observed/simulated distributions, thresholds, coverage and warnings. Failed/unscored cells have an explicit unresolved status and are not removed by the doublet rule. Doublet removal precedes retained-cell gene prevalence. Changing only removal mode/threshold reuses compatible scores; changing grouping/rate reruns scoring.

Browser QC plots have **Expand**, zoom, reset and **SVG download** controls. Zoom with the buttons, or focus a plot and scroll; Ctrl/⌘ + scroll also zooms. After zooming, drag to pan. Keyboard controls are +/−, arrow keys and 0 to reset; Escape closes an expanded chart. Click histogram legends to hide/show series. These interactions change the view, not filtering settings. SVG exports include the visible view and legend; downloaded HTML reports remain static.

In **Gene inspector**, search an ID or symbol, choose an abundant-gene suggestion, or click a gene ID in the tables. Pin up to 12 genes for quick switching; pins are stored in this browser for the current run. Symbols matching multiple feature IDs stay separate. After preview, compare all, retained or removed cells and colour tiles by mean raw counts, detection percentage or cell density.

Gene plots use original raw expression and input QC coordinates, including zero expression. Every selected cell contributes to a tile or histogram; this is not a UMAP or cell-type annotation. A gene excluded from export can still be inspected, with its status shown explicitly. Existing saved metrics and counts support these views; no analysis rerun is needed solely for the new GUI.

## Optional local advice

With an installed model, start Ollama explicitly:

```powershell
docker compose --profile assistant up -d ollama
```

To download a model, stop Ollama first, set `$env:MODEL = 'qwen2.5-coder:7b'`, run `docker compose --profile setup run --rm model-download`, then start the assistant profile again. Downloads use a separate network; normal analysis remains on an internal Docker network.

Open **Optional local adviser** on the QC page, load installed models and ask about the selected sample. The model receives saved QC summaries, settings, measured rule effects, context and method limitations. It does not receive the full expression matrix. Replies are limited to 768 generated tokens; CPU inference can still be slow. `SC_LLM_CONTEXT` defaults to 8192 tokens.

Advice cannot change settings, execute code or control a run. Apply any suggestion through the QC controls and review its preview. Chat failures do not fail QC. Conversations remain in page memory, are cleared on refresh/model/sample changes, and are not saved in scientific artifacts. Model interpretations can be wrong.

## Results and persistence

Toggle **Console** at the bottom of setup or QC to read timestamped analysis activity. It shows imports, raw-count validation, metric calculations, threshold decisions, filtering/export, warnings, run controls and checkpoint reuse. Timestamps use UTC. Turn off **Follow latest** to read earlier entries; Escape closes the drawer when it has focus. Open/closed preference is remembered locally. The console is read-only and accepts no commands. Long algorithms report observable boundaries; older runs may have only stage-level history. Draft plot/filter exploration does not change saved data or add scientific processing events.

Console activity is stored in each run's `activity.sqlite3`, independently of immutable scientific checkpoints. If SQLite cannot record an event, analysis continues and the console flags incomplete history; `activity_error.json` preserves that warning after logging recovers.

Runs save automatically after each completed stage; interrupted stages rerun when resumed. Unsubmitted setup/filter edits are not saved. Use the **…** button beside a history entry or the QC page's run name to rename it or remove it. Removal requires a separate **Permanently remove** confirmation and deletes that run's results, checkpoints and activity. Original dataset files and other revisions are kept. Active runs and runs whose files are used as another run's inputs cannot be removed. If Windows locks a result file, the app reports pending cleanup and retries on restart.

The Docker `runs` volume stores immutable checkpoints, input hashes, package versions, selected rules, measured adaptive facts, executed code, exclusion tables, filtered `.h5ad` counts and HTML/JSON reports. Input files are preserved. Git backs up source and documentation, not datasets, analyses or model weights.

Checkpoint reuse verifies artifact hashes and recorded analysis/Python/app versions. FastAPI is recorded for provenance but does not block reuse when only the web framework changes. A genuine analysis-version mismatch names the changed packages and still requires the original environment or a new run.

Compose directs [Numba's compiled cache](https://numba.readthedocs.io/en/stable/reference/envvars.html#numba-cache-dir) and Matplotlib configuration to the writable `/tmp` mount. The application filesystem remains read-only. Caches are temporary; the first doublet run after container recreation may compile functions again.

`docker compose stop` stops the default services; use `docker compose --profile assistant stop` to include optional Ollama. Ordinary `down` retains volumes; **`down -v` deletes saved analyses, public downloads and models**. Back up host inputs and named volumes separately.

There is no artificial cell-count cap or runtime limit. Import/filtering and optional doublet scoring currently load matrices into RAM; CSV/TSV import is dense. Workspace metrics are held in RAM; gene colouring reads sparse row blocks. This milestone does not implement FASTQ processing, ambient correction, empty-droplet calling or downstream analysis.

## Validation

Public-data validation and bounded scaling measurements (2026-12-09) are in [benchmarks/README.md](benchmarks/README.md), with reproducible scripts and numeric results. Sixteen cases passed raw-count/identifier and independently recomputed cell-metric checks. The genotype-reference doublet results are useful but incomplete; these measurements do not establish universal thresholds or dataset-size guarantees. Plan-stage console writes are now batched without removing individual messages.

Review (2026-12-09): 115 Python checks passed (one live check skipped), 80 JavaScript unit checks, two Chrome regressions and the packaged desktop workflow passed. Sparse import validation and atomic-save cleanup were tightened; adaptive planning now groups cells once. See [handover.md](handover.md#9-source-map-and-validation) for current project status and remaining work.

Desktop review (2026-11-25): **110 Python checks passed** (one live repository check skipped), **80 JavaScript unit checks**, **two Chrome regressions** and **one packaged Electron workflow** passed. The review tightened shutdown and local-service requests, reduced history polling/rendering, removed duplicate gene readers and streamlined sample-aware preview masks. QC defaults and raw-count behaviour are unchanged.

Use the [10x PBMC3K filtered matrix](https://cf.10xgenomics.com/samples/cell/pbmc3k/pbmc3k_filtered_gene_bc_matrices.tar.gz) from the [10x dataset page](https://www.10xgenomics.com/datasets/3-k-pbm-cs-from-a-healthy-donor-1-standard-1-1-0). Extract it under `data` and select its `hg19` folder. It contains already cell-called barcodes.

The desktop checkpoint passes **103 Python tests**, **58 JavaScript unit tests**, **two Chrome regressions** and **one packaged Electron workflow**; one opt-in live repository check was skipped. The Windows tests use the bundled scientific environment. Coverage includes raw-count/ID preservation, optional doublets, pooled/per-sample MAD, revisions, private desktop access, native picker boundaries, exports, shutdown, restored history/theme and Unicode profile paths. The Electron regression removes external Python/Node from its search path. Multi-sample Chrome checks used a loopback fixture with the bundled Python; the public-loader browser test uses API fixtures. Screenshots are in ignored `results/desktop-browser`, `results/multi-sample-browser` and `results/dataset-tests`. The installed Docker services were not rebuilt/recreated.

An earlier opt-in live check passed against GEO/BioStudies metadata and a small study-design file; it is skipped in the ordinary suite. Biological accuracy, other browser engines and in-memory scaling remain follow-up work. The pagination-reader warning was resolved during the code review.
