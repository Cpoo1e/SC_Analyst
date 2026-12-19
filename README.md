# SC_Analyst

**Explore single-cell RNA-seq quality control on your own computer.** Review cell and gene exclusions across samples, adjust thresholds and export retained counts with a record of every filtering decision.

[Desktop downloads](https://github.com/Cpoo1e/SC_Analyst/releases/tag/v0.2.0-beta.3) · [User guide](docs/guide.md) · [QC methods](handover.md#4-scientific-qc-engine) · [Validation](benchmarks/README.md) · [Changes](CHANGELOG.md)

## Get started

**Download SC_Analyst 0.2.0-beta.3** for your computer. Python and the scientific packages are included. Local QC works offline without Docker, an account or an AI model.

| Platform | Download | Install |
| --- | --- | --- |
| Windows 10/11 x64 | [Windows installer](https://github.com/Cpoo1e/SC_Analyst/releases/download/v0.2.0-beta.3/SC_Analyst-0.2.0-beta.3-windows-x64-setup.exe) | Run the EXE and open SC_Analyst from Start. |
| Mac with Apple silicon (M series) | [Mac DMG · arm64](https://github.com/Cpoo1e/SC_Analyst/releases/download/v0.2.0-beta.3/SC_Analyst-0.2.0-beta.3-macOS-arm64.dmg) | Open the DMG and drag SC_Analyst to Applications. |
| Mac with Intel processor | [Mac DMG · x64](https://github.com/Cpoo1e/SC_Analyst/releases/download/v0.2.0-beta.3/SC_Analyst-0.2.0-beta.3-macOS-x64.dmg) | Check **Apple menu → About This Mac** for your processor. Install as above. |
| Ubuntu / Debian x64 | [Debian package](https://github.com/Cpoo1e/SC_Analyst/releases/download/v0.2.0-beta.3/SC_Analyst-0.2.0-beta.3-linux-x64.deb) | Open with your software installer and choose **Install**. |
| Other Linux x64 desktops | [AppImage](https://github.com/Cpoo1e/SC_Analyst/releases/download/v0.2.0-beta.3/SC_Analyst-0.2.0-beta.3-linux-x64.AppImage) | Allow execution in the file's properties, then open it. Requires FUSE support. |

These research builds have no verified publisher signature. Windows may warn and macOS may block the app because it is not notarised. See [installation, checksums and troubleshooting](desktop/README.md#download-and-open). Back up your projects before upgrading.

**Docker** — From the repository root, put inputs in `data/`, run `docker compose up -d --build gateway` and open [127.0.0.1:8000](http://127.0.0.1:8000/). See [Docker and storage](docs/guide.md#docker-setup) for persistence and shutdown.

## Try one analysis

1. Download the [10x PBMC3K filtered matrix](https://cf.10xgenomics.com/samples/cell/pbmc3k/pbmc3k_filtered_gene_bc_matrices.tar.gz). Extract it and select the `hg19` folder under **New analysis → Data**. For Docker, extract it under `data/`.
2. Leave the filters **Off** to inspect the input first. Choose **Review & run → Start QC**. At the metrics pause, select **Build QC rules**. Open the report when that step finishes.
3. Examine the distributions in **Overview**. In **Cell QC → Edit filters**, try a threshold and inspect the affected cells. **Apply filters** creates a separate revision.
4. Review retention by sample, check the exclusion reasons and continue to export. **Methods & export** provides `filtered_counts.h5ad`, a standalone report and `provenance.json`.

**Current source build** — The home page lists saved projects. Open **Project history** to compare versions or branch from any earlier one. QC versions share the original count checkpoint and save compact filter selections. The filtered H5AD is generated when downloaded. These changes are newer than the beta.3 installers.

## What you can analyse

| Input | Requirements |
| --- | --- |
| 10x | MTX folder with matching features and barcodes, or modern 10x HDF5 |
| AnnData | Original counts in `X` or a named layer. Existing embeddings and other layers are omitted from QC exports. |
| CSV or TSV | One cell per row, cell IDs in the first column and unique gene headers |
| Public repositories | Search GEO, ArrayExpress or BioStudies by accession, then choose one or more compatible matrices. Downloads require internet. |

Use **cell-called, unnormalised integer counts**. SC_Analyst does not process FASTQ files, identify empty droplets, remove ambient RNA or perform downstream normalisation and clustering. Filtering preserves the retained count values. Memory use depends on matrix density, metadata and optional doublet scoring.

Shared rules support explicit values or adaptive median absolute deviation (MAD) boundaries per sample or across pooled cells. Sample-specific exceptions override shared choices. Optional Scrublet predictions should be reviewed by physical capture library. [Explore the full workflow](docs/guide.md#qc-workflow).

## Research beta

Statistical outliers and predicted doublets require scientific review. This software has not been validated for clinical use. See the [recorded validation and its limits](benchmarks/README.md) before interpreting results. Back up your run directory before upgrading.

Local QC works offline. Optional advice requires a local Ollama runtime with cloud features disabled. Reports and exports may contain identifiers and paths. Read [Privacy](PRIVACY.md) before sharing data or requesting advice.

## Project

- [Installation and packaging](desktop/README.md) · [Technical handover](handover.md) · [Contributing](CONTRIBUTING.md)
- [Report a bug](https://github.com/Cpoo1e/SC_Analyst/issues/new/choose) · [Report a security issue privately](SECURITY.md)
- [Citation](CITATION.cff) · [Apache License 2.0](LICENSE) · [Third-party notices](THIRD_PARTY.md)

SC_Analyst uses the [AnnData](https://anndata.readthedocs.io/) format, [Scanpy’s Scrublet implementation](https://scanpy.readthedocs.io/en/1.11.x/api/generated/scanpy.pp.scrublet.html) and the NumPy, SciPy, Pandas and h5py scientific stack. Cite the methods you use as well as the application version.
