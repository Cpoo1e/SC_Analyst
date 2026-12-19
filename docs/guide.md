# SC_Analyst user guide

[Overview and example](../README.md) · [Desktop downloads and setup](../desktop/README.md) · [Data handling](../PRIVACY.md) · [QC methods](../handover.md#4-scientific-qc-engine)

## Docker setup

Run from the repository root with Docker Compose. Put count matrices under the repository's `data` folder; the app mounts inputs read-only.

```powershell
docker compose up -d --build --force-recreate gateway
```

Open **[SC_Analyst](http://127.0.0.1:8000/)** on the same computer. [localhost:8000](http://localhost:8000/) is an alternative. Initial image builds require internet; installed images work offline. CPU analysis is the default.

Ollama is optional, under the `assistant` Compose profile. If upgrading from the earlier app, stop an already running model service to free its memory: `docker compose --profile assistant stop ollama`. This preserves downloaded models.

## QC workflow

New analysis has three steps: **Data → QC options → Review & run**. Add/select matrices and optional metadata in Data; configure shared filters, sample exceptions, doublets and review pauses in QC options; check the summary before starting. Back/Continue preserves edits. Filters start Off so you can inspect metrics first. Run progress replaces setup after starting, and **Open QC report** appears only after **Build QC rules** finishes. Earlier report URLs return to run progress. **Edit settings** on an inactive run returns to setup and creates a separate revision when submitted.

**Added exceptions** is available in QC options, final review and the report's **Edit filters** drawer. Lists show rules across all samples: **Edit** opens the sample/rule and **X** restores its shared rule. In setup, click **Add** to commit a replacement; embedded sample exceptions are edited in the report after metrics. Report changes stay in the draft until **Apply filters** creates a revision; **Discard changes** restores the saved exceptions.

**Public datasets:** choose **Public repository** on New analysis. Enter a GEO `GSE`/`GSM`, ArrayExpress `E-MTAB`/`E-GEOD`, or BioStudies `S-BSST` accession. Review one repository record at a time and select downloads; complete 10x triplets appear as one choice. Study descriptions, linked sample records and repository checks stay expandable. GEO series also check their `E-GEOD` counterpart. No LLM is involved.

Downloads run locally with progress and cancellation. Allow space for the original files and their extracted copies. Automatic preparation permits four nested TAR/ZIP levels, 100,000 entries and 64 GiB of combined expanded output per selection. Downloads and extraction must leave 1 GiB free. For larger trusted datasets, prepare the files separately and load them locally. TAR/ZIP archives (including nested archives) and gzip files are prepared automatically. Use the single **Select samples** checklist to tick one or many matrices, then **Add to analysis**. The picker collapses after adding; **Choose more samples** reopens it. Text-table candidates remain unticked during bulk selection and need review. CSV/TSV must use cells as rows; custom tables, normalized-only data, sequencing reads and repository-specific metadata may need manual preparation. AnnData still requires the correct raw-count layer.

The `datasets` Docker service has public-repository network access; the analysis app remains on the internal network. Public files persist in the named `datasets` volume and appear as `public/…` in the local browser. Saved downloads can be reused after refresh/restart; cancelled/failed/interrupted transfers require selecting the files again. There is no byte-range resume. Source records, selected file URLs and downloaded SHA-256 hashes are saved and copied into the import provenance. Local-file QC works without internet; public lookup/download needs internet.

Supports 10x MTX folders (including gzipped files), modern 10x HDF5, AnnData `.h5ad`, and cells-by-genes CSV/TSV. CSV/TSV requires gene headers and a first column of cell IDs. Inputs must contain non-negative integer raw counts; choose the counts layer for an AnnData object whose `X` is normalized.

Optional metadata needs unique `cell_id` rows and a `sample` column matching the input cells. Otherwise an AnnData sample column is used, or cells belong to `sample_1`. Mitochondrial matching uses gene symbols where available and a configurable, case-insensitive prefix.

**Sample settings:** tick the matrices to include, then use **Configure sample** to edit one sample at a time. In **QC options**, expand **Shared QC filters** or **Sample QC exceptions**: choose a sample, metric, mode and optional value, then click **Add**. The expandable **Added exceptions** box immediately before **Start QC** lists rules for every sample; an **X** restores the shared rule, and adding a metric again replaces its previous exception. Exceptions for unticked samples are marked inactive. Additions, replacements and removals produce timestamped console messages kept for the current setup page only. Unadded drafts do not change or block analysis. **File, sample & metadata** stays collapsed in the **Data** step, containing file paths, sample/library IDs, metadata, counts layer and donor/condition. Switching samples preserves edits; deselecting excludes its settings without discarding them. A single annotated matrix can keep embedded sample/capture labels; edit those samples' exceptions after QC metrics. Separate matrices require sample and capture IDs. Matching feature IDs are aligned; differing feature sets or conflicting symbols are rejected without dropping genes or adding zeros. Original barcodes are preserved, with unique sample-qualified IDs for combined inputs. Capture IDs can be shared explicitly; overlapping barcodes within a shared capture are rejected. Combined loading defaults doublet grouping to `capture`.

The QC **Viewing** selector switches between a sample and **All samples (combined)**. Combined distributions use every cell, not averages of sample summaries. **Edit filters → Shared rules & doublets** sets defaults. Choose a **View / exception sample** to select **Inherit**, **Off**, **Value** or **Adaptive MAD within this sample** for each cell rule. Exceptions take precedence; **Inherit global rules** clears them. Applying creates a revision. Samples lists source matrices, supplied metadata, retention and resolved thresholds, with links to inspect/edit each sample. Gene prevalence remains shared across all retained cells.

If a change of matrix, metadata or sample labels would clear exceptions tied to embedded labels, setup asks first. Cancel to keep the original selection and exceptions.

1. Start with metrics only, or select filtering rules. All rules initially start **Off**.
2. At the default metrics pause, choose **Build QC rules** (or continue through optional doublet scoring first), then open the **QC report** when the build finishes.
3. Edit filters and review the live draft. **Apply filters** saves a new version and keeps its parent unchanged.
4. Review exclusions, per-sample retention and before/after diagnostics.
5. Continue to export retained raw counts, reports and provenance.

| Mode | Behaviour |
| --- | --- |
| Off | No filter on that metric |
| Value | Apply the explicit user-entered bound |
| Adaptive | Calculate a per-sample or pooled MAD bound for a cell rule |

Adaptive bounds use median ± multiplier × **unscaled MAD**. **Within each sample** (default) calculates separate medians/MADs. **All input cells pooled** calculates shared medians/MADs directly from all cells, with equal weight per cell; larger samples contribute more. It does not average sample cutoffs. Use pooling only for comparable distributions; differing biology, depth or chemistry can distort a shared cutoff. Sample adaptive exceptions always use that sample's cells. Statistics include all input cells before filtering, including samples with exceptions. [OSCA QC guidance](https://bioconductor.org/books/3.12/OSCA/quality-control.html) discusses batch-specific thresholds and their limitations.

Counts and detected genes optionally use `log1p` and back-transformation; mitochondrial percentage stays untransformed. The editable multiplier starts at 5 and the counts/genes transform at `log1p`; these settings apply only to Adaptive rules. Gene-count bounds round outward, lower bounds stay nonnegative and percentages are capped at 100. Zero MAD, unavailable mitochondrial metrics or non-finite bounds leave that rule unset and pause for review. Contradictory bounds fail rather than being silently changed.

Cell rules act on input metrics; gene prevalence is calculated across retained cells afterward. A minimum cells/gene value of 1 removes unexpressed genes among those retained cells. Bounds are inclusive. Statistical outliers do not prove poor quality or doublets; review measured effects and biological context.

The report includes rule sources, formulas and measurements, overlapping/unique failures, cell/gene/count retention, distributions, gene groups, supplied cell-type labels, searchable records and artifact downloads. Final cell metrics are recalculated after gene filtering; cell rules are not reapplied to those recalculated values.

Pause takes effect at a stage boundary. Continue uses saved settings; changes create revisions. Only one scientific job runs at a time. A no-filter policy is clearly labelled and can export unchanged counts. An empty preview always pauses and requires a revision before export, even when ordinary automatic pauses are disabled.

**Legacy runs:** reports and completed policies remain readable. An unfinished run from the compulsory LLM planner requires a revision. Review all rules: old unset Auto choices appear as Off and are never silently resumed as a new QC policy.

## Interactive plots and genes

The sidebar links to five QC views. Collapse it with the header button. **New analysis** starts a blank setup. Select **SC Analyst** to return to saved projects. A project opens its latest QC report once rules are built, or its progress page before then. Use **Edit input settings** to revise settings.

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

In **Explore cells**, choose a threshold and use the slider, enter a value or drag an amber line in Pan mode. Selecting a metric brings it onto the plot. These edits set a fixed value, including when replacing an adaptive rule. Combined edits change the shared rule and preserve exceptions. Single-sample edits create exceptions. **Off** disables the chosen rule in that scope. **Expand** fills the app window and Escape returns to the report.

Retention, exclusions and open distributions preview the draft across the full sample scope using input metrics before gene filtering. A zoom, selection or sampled display does not change that population. Large plots use density or up to 12,000 sampled points. **Discard changes** restores the saved rules. **Apply filters** creates a revision and pauses before export.

With unapplied changes, **Export** offers **Apply changes and export**, **Export saved version** or **Cancel**. Applying creates a revision and continues to export unless QC pauses for review. The saved option uses the existing revision and leaves the draft in place. Download the completed matrix from **Methods & export**.

The selection panel reports QC medians and overlapping failures. Gene QC provides exact gene search, expression inspection and colouring the cell plot by a chosen gene.

**Optional doublets:** open **Cell QC → Edit filters → Shared rules & doublets**, then choose **Off** (default), **Score only**, or **Remove predicted doublets**. [Scanpy Scrublet](https://scanpy.readthedocs.io/en/1.11.x/api/generated/scanpy.pp.scrublet.html) runs on original counts separately per capture/library metadata group. Use `sample` only if it identifies independent capture libraries. The expected rate starts at an editable 0.05; a blank threshold uses the simulated-score minimum when identifiable. Scoring adds time and always pauses for review. Inspect observed/simulated distributions, thresholds, coverage and warnings. Failed/unscored cells have an explicit unresolved status and are not removed by the doublet rule. Doublet removal precedes retained-cell gene prevalence. Changing only removal mode/threshold reuses compatible scores; changing grouping/rate reruns scoring.

Browser QC plots have **Expand**, zoom, reset and **SVG download** controls. Zoom with the buttons, or focus a plot and scroll; Ctrl/⌘ + scroll also zooms. After zooming, drag to pan. Keyboard controls are +/−, arrow keys and 0 to reset; Escape closes an expanded chart. Click histogram legends to hide/show series. These interactions change the view, not filtering settings. SVG exports include the visible view and legend; downloaded HTML reports remain static.

In **Gene inspector**, search an ID or symbol, choose an abundant-gene suggestion, or click a gene ID in the tables. Pin up to 12 genes for quick switching; pins are stored in this browser for the current run. Symbols matching multiple feature IDs stay separate. After preview, compare all, retained or removed cells and colour tiles by mean raw counts, detection percentage or cell density.

Gene plots use original raw expression and input QC coordinates, including zero expression. Every selected cell contributes to a tile or histogram; this is not a UMAP or cell-type annotation. A gene excluded from export can still be inspected, with its status shown explicitly. Existing saved metrics and counts support these views; no analysis rerun is needed solely for the new GUI.

## Optional local advice

For desktop advice, install a trusted local Ollama runtime and a local model separately. [Disable Ollama cloud features](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features) using `OLLAMA_NO_CLOUD=1` or the server setting `disable_ollama_cloud`, then restart Ollama. Discovery and each question require `GET /api/status` to report `cloud.disabled: true`. If the server cannot confirm this, advice stays unavailable. Core QC continues independently.

Docker sets the local-only flag on the assistant. With an installed model, start it explicitly.

```powershell
docker compose --profile assistant up -d ollama
```

To download a model, stop Ollama first, set `$env:MODEL = 'qwen2.5-coder:7b'`, run `docker compose --profile setup run --rm model-download`, then start the assistant profile again. Downloads use a separate network; normal analysis remains on an internal Docker network.

Open **Optional local adviser** on the QC page, load installed models and ask about the selected sample. The model receives saved QC summaries, settings, measured rule effects, context and method limitations. It does not receive the full expression matrix. Replies are limited to 768 generated tokens; CPU inference can still be slow. `SC_LLM_CONTEXT` defaults to 8192 tokens.

Advice cannot change settings, execute code or control a run. Apply any suggestion through the QC controls and review its preview. Chat failures do not fail QC. Conversations remain in page memory, are cleared on refresh/model/sample changes, and are not saved in scientific artifacts. Model interpretations can be wrong.

## Results and persistence

On desktop, close the app before backing up the complete [user data folder](../desktop/README.md#storage-and-lifecycle). Desktop and Docker runs have independent storage.

Toggle **Console** at the bottom of setup or QC to read timestamped analysis activity. It shows imports, raw-count validation, metric calculations, threshold decisions, filtering/export, warnings, run controls and checkpoint reuse. Timestamps use UTC. Turn off **Follow latest** to read earlier entries; Escape closes the drawer when it has focus. Open/closed preference is remembered locally. The console is read-only and accepts no commands. Long algorithms report observable boundaries; older runs may have only stage-level history. Draft plot/filter exploration does not change saved data or add scientific processing events.

Console activity is stored in each run's `activity.sqlite3`, independently of immutable scientific checkpoints. If SQLite cannot record an event, analysis continues and the console flags incomplete history; `activity_error.json` preserves that warning after logging recovers.

Starting QC creates a project. Importing the same files again creates an independent project. On the home page use **…** to rename a dataset or permanently remove all its versions. The confirmation shows how many versions will be deleted.

Open **Project history** in progress or QC to inspect the current version, ancestors and branches. **Compare versions** shows settings and the change in retained cells and genes relative to another version. Open any version and apply new filters to branch from it. Live previews create no version. **Version options** renames or removes just the open version. Removal requires confirmation. Active jobs and inputs used by other projects are protected. Locked files may be cleaned up on restart.

Stages save automatically. Interrupted stages rerun on resume. New versions share immutable imported counts and compatible measurements using hard links. Keep the original source files for reimport, including any layers outside the selected count matrix. Compact cell and gene masks, changed columns, settings and reports persist locally. The filtered H5AD is recreated on download and needs temporary disk space. Older projects keep their existing files. Back up the entire project storage directory (Docker volume `runs`) with a tool that preserves hard links.

Checkpoint reuse checks artifact hashes, the storage format, the QC engine and rule template, Python and recorded scientific package versions. Compatible app-only updates preserve reuse. Beta.1 checkpoints need matching run metadata to transfer to beta.2 or beta.3. For incompatible environments, keep the original version or start a new run from the source matrices.

Compose directs [Numba's compiled cache](https://numba.readthedocs.io/en/stable/reference/envvars.html#numba-cache-dir) and Matplotlib configuration to the writable `/tmp` mount. The application filesystem remains read-only. Caches are temporary; the first doublet run after container recreation may compile functions again.

`docker compose stop` stops the default services; use `docker compose --profile assistant stop` to include optional Ollama. Ordinary `down` retains volumes; **`down -v` deletes saved analyses, public downloads and models**. Back up host inputs and named volumes separately.

CSV/TSV and modern dense AnnData inputs are converted to sparse counts in blocks. For modern AnnData, only the selected matrix, cell metadata and feature metadata are loaded. Other layers, embeddings and `raw` are omitted from QC exports. The sparse matrix, sample stacking, metric tables and optional doublet analysis still require RAM. Gene colouring reads bounded row blocks. This milestone does not implement FASTQ processing, ambient correction, empty-droplet calling or downstream analysis.
