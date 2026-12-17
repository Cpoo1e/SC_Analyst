# QC validation and performance measurements

These December 2026 measurements are historical. They describe the listed source revisions and datasets. They do not certify the beta.2 installer or its security changes. See the [release notes](../CHANGELOG.md).

## December 16 refactor

Paired local runs used the same Windows environment and 7 GiB job limit described below. The baseline was `9e5762a`. The new measurements used the sparse and filtering changes in `116cf55`. Timings sum scientific stages, excluding fixture creation, UI and independent verification. Peak process working set includes fixture creation through export.

| Replicated workload | Seconds before → after | Peak MiB before → after | Cells retained in both |
| --- | ---: | ---: | ---: |
| PBMC, 100,000 cells, one sample | 19.76 → 9.47 | 3,209 → 2,236 | 95,370 |
| PBMC, 30,000 cells, 100 samples | 7.40 → 4.00 | 1,401 → 819 | 28,398 |
| Brain, 30,000 cells, one sample | 12.67 → 9.99 | 4,673 → 2,462 | 24,850 |

These are single comparisons with variable filesystem caching. They do not measure whole-app memory or guarantee a speedup. The three workloads plus PBMC Off, adaptive and gene-prevalence cases, mouse brain, nuclei and Demuxlet passed independent input and cell-metric checks and exact retained-matrix comparisons. Saved cell and gene tables and rule files matched prior results byte for byte. The gene-prevalence case exposed a tie-order difference in ranked genes. Restoring the original sort reproduced the original report exactly. The December 9 JSON remains the historical 16-case record.

This opt-in suite exercises production QC stages on public count matrices and measures bounded scaling workloads. [results.json](results.json) contains the numeric results, input download hashes, package versions and measured source fingerprints. Matrices, per-cell labels, checkpoints, profiles and screenshots remain under ignored `results/validation`.

## Real datasets and integrity

| Dataset | Input cells | Retained with illustrative adaptive rules | Purpose |
| --- | ---: | ---: | --- |
| [10x PBMC3K](https://www.10xgenomics.com/datasets/3-k-pbm-cs-from-a-healthy-donor-1-standard-1-1-0) | 2,700 | 2,575 | Human whole-cell MTX import; Off-mode identity control |
| [10x E18 mouse brain, v3](https://www.10xgenomics.com/datasets/1-k-brain-cells-from-an-e-18-mouse-v-3-chemistry-3-standard-3-0-0) | 1,301 | 1,078 | Mouse whole-cell HDF5 import |
| [10x E18 mouse brain nuclei, v2](https://www.10xgenomics.com/datasets/1-k-brain-nuclei-from-an-e-18-mouse-2-standard-2-0-1) | 954 | 849 | Single-nucleus MTX import |
| [Scrublet author-supplied Demuxlet example](https://github.com/swolock/scrublet/blob/master/examples/demuxlet_example.ipynb) | 14,619 | 13,214 including optional doublet removal | Genotype-reference doublet evaluation |

All 16 final cases passed independent provider-file-to-import count comparisons, followed by exact raw-count/identifier comparisons between imported and exported retained subsets. Off mode retained all PBMC cells and genes unchanged. Independent row-block calculations matched saved total counts, detected genes and mitochondrial percentages. Gene-prevalence filtering at three retained cells reduced PBMC genes from 32,738 to 13,657 without changing retained count values. Loading 10 or 100 separate source files produced the same sample retention as the equivalent annotated matrices.

These are already cell-called count matrices. The suite does not validate empty-droplet calling, ambient correction or accession search. Thresholds were illustrative: lower counts/genes and upper mitochondrial percentage use within-sample, log1p/untransformed, five-unscaled-MAD rules. For example, mitochondrial bounds were 4.73% for PBMC, 18.35% for brain cells and 10.11% for nuclei. These measured exclusions do **not** establish which cells are biologically poor quality; no independent low-quality-cell labels were supplied. No application defaults were tuned to these results.

New downloads totalled 35.3 MB; PBMC3K was already present locally. The author NPZ was converted to AnnData with exact barcode/label alignment; all eight donors remained one scoring capture. Public matrices are not redistributed in Git.

## Doublet reference results

The fixed seed was zero; all 14,619 cells received scores. Evaluation excludes 24 ambiguous genotype labels, leaving 14,595 cells with 1,565 labelled doublets (10.72% prevalence).

| Expected-rate assumption | Automatic score threshold | AUROC | Average precision | Precision at threshold | Recall at threshold |
| --- | ---: | ---: | ---: | ---: | ---: |
| Application default: 0.05 | 0.14644 | 0.8785 | 0.5514 | 0.6291 | 0.5278 |
| Author-derived sensitivity case: 0.122 | 0.27917 | 0.8785 | 0.5514 | 0.5852 | 0.5815 |

The default comparison has TP=826, FP=487, FN=739, TN=12,543. These are disagreements against the supplied reference, not confirmed biological identities. Genotype labelling misses same-donor doublets; expression scoring can also struggle with similar cell states. Final QC retention additionally includes cell-metric filters, so it is not a count of doublet predictions alone. The second rate is an exploratory sensitivity check using the author's assumption, not a threshold fitted to improve the observed labels. One labelled capture cannot establish general accuracy across tissues, chemistries or nuclei.

## Scaling measurements

Windows x64; Ryzen 7 7800X3D (8 cores/16 logical processors), 31.1 GiB host RAM. BLAS/OpenMP threads were set to one. Each scientific case ran serially in its own Python process, with a requested 7 GiB Windows job commit limit to leave headroom inside the approved 8 GB budget. OS peak working set is reported below; it is distinct from committed memory.

| Workload | Cells | Non-zero entries | Sum of scientific stage times (s) | Peak RSS through export (GiB) |
| --- | ---: | ---: | ---: | ---: |
| Replicated PBMC, one sample | 10,000 | 8.47 million | 2.51 | 0.51 |
| Replicated PBMC, one sample | 30,000 | 25.41 million | 5.84 | 1.10 |
| Replicated PBMC, one sample | 100,000 | 84.70 million | 18.39 | 3.14 |
| Replicated brain, one sample | 30,000 | 97.30 million | 21.03 | 4.57 |
| PBMC, 100 annotated samples, per-sample MAD | 30,000 | 25.41 million | 9.15 | 1.37 |
| PBMC, 100 annotated samples, pooled MAD | 30,000 | 25.41 million | 9.70 | 1.37 |
| PBMC, 10 separate source files | 30,000 | 25.41 million | 9.65 | 1.39 |
| PBMC, 100 separate source files | 30,000 | 25.41 million | 24.44 | 1.44 |

Scaling cases deterministically repeat existing expression profiles; they are software workloads, not independent biological samples. Doublet detection was Off in every resampled scaling case; its measured cost comes from the 14,619-cell real capture, not from a 100,000-cell doublet run. Scientific times include stage output and checkpoint sealing but exclude fixture generation, imports of Python modules, independent verification and UI work. The single-process stage harness also excludes the desktop coordinator's per-stage subprocess startup overhead. Peak RSS is cumulative through export and includes fixture generation for resampled cases; it is not a measurement of the entire Electron process tree. Whole-case wall times and commit peaks are retained in JSON.

An initial verifier loaded several complete matrices and exhausted its guard after QC/export had succeeded. Final verification uses backed 2,048-row comparisons; all final cases completed. A cell-count-only capacity estimate would be misleading: the denser 30,000-cell brain workload used more memory than 100,000 PBMC profiles. Dense CSV import, larger datasets, multiple simultaneous users and other machines were not benchmarked.

## Interactive view and measured optimisation

An authenticated loopback API plus real headless Chrome rendered the 100,000-cell QC view without page errors. Initial view readiness took 1.22 s. Colour/density changes took about 0.41–0.42 s including the existing debounce and two animation frames. Sampled point mode took 1.61 s and transferred 2.47 MB versus 16.5 KB for density. The API process peaked at 240 MiB; browser/Electron memory is not included. Measurements are single runs with warm filesystem caches, not latency percentiles or guarantees.

Profiling the 30,000-cell/100-sample planning stage attributed 3.78 of 4.12 seconds to 502 activity writes. Threshold explanations now use one ordered SQLite batch, preserving individual entries, timestamps and incremental console pagination. A paired profile fell to 0.37 s, with identical decision JSON, generated filtering code and all 502 console messages (timestamps naturally differ). This is a stage-specific paired measurement, not an elevenfold end-to-end speed claim. Batch rollback and pagination have regression coverage.

## Reproduction

Requires the existing bundled Windows Python environment; no additional dependencies were installed. Download the three URLs recorded in `results.json` into `results/validation/downloads` as `demuxlet.tar.gz`, `mouse_brain.h5` and `mouse_nuclei.tar.gz`; verify their recorded SHA256 values. Keep the existing PBMC3K `data/filtered_gene_bc_matrices/hg19` input. Downloads require internet; subsequent runs are local.

```powershell
desktop/build/python/python.exe -B benchmarks/validate.py prepare
desktop/build/python/python.exe -B benchmarks/validate.py all --repeat
desktop/build/python/python.exe -B benchmarks/validate.py verify
node benchmarks/browser.cjs
desktop/build/python/python.exe -B benchmarks/report.py
```

`--repeat` creates new run directories and replaces summary JSON; ordinary `all` resumes unfinished cases. Each case has a 30-minute timeout. Detailed results and source byte hashes are retained for inspection. The paired profiler traces are in ignored `results/validation/plan-profile*.txt`; the baseline used source commit `29af137` before activity batching. App matrix loading remains in memory, and the benchmark guard is not a new application limit.
