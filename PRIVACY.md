# Data and privacy

SC_Analyst processes count matrices on your computer. The core QC workflow needs no account or internet connection and includes no application analytics. Use an access-controlled computer and storage approved for your dataset. SC_Analyst does not encrypt its project files or separate people sharing the same OS login.

## What is stored

- Desktop runs, downloads, caches and preferences live in the per-user folder shown under **Help → About SC_Analyst**. See [storage locations](desktop/README.md#storage-and-lifecycle). Removing the app can leave these files in place. Docker uses independent `runs`, `datasets` and optional `models` volumes. Browser settings and pins can also remain in browser storage.
- A run can include a complete input count snapshot, original identifiers, sample and donor labels, filenames and local paths, user notes, QC tables, activity history, hashes, settings and exports. Revisions may share unchanged files.
- **Permanently remove** in project options deletes the managed count snapshot and every version after confirmation. In version options it removes only that version. External source files, downloaded studies, saved exports, backups and caches remain. Temporary matrix downloads use local project storage. Locked files may require an app restart for cleanup. This is ordinary file deletion.
- To remove all desktop data, close the app, back up any projects you need and remove only its application-data directory. For Docker, review the [volume deletion warning](docs/guide.md#results-and-persistence). Also check exported files and backups separately.

## When information leaves the application

| Action | Destination and data |
| --- | --- |
| Search or download a public study | NCBI or EMBL-EBI receives the accession or file request, IP address and client information. Local count matrices are not submitted. |
| Open an external link | Your browser contacts the linked website. |
| Load models or ask for advice | The configured Ollama server receives status and model queries. Asking also sends your question, recent chat, sample summaries, settings, context, thresholds and warnings. These can include identifiers. The full expression matrix is omitted. |
| Download software or models | GitHub, software registries or model providers handle the requested downloads under their respective policies. |

The adviser requires Ollama to confirm cloud features are disabled. This check relies on a trustworthy runtime. SC_Analyst keeps conversation text in page memory. The runtime, OS and backups are outside its control. Omit sensitive details or leave advice unused.

Before sharing a report, H5AD, provenance, screenshot or issue, inspect it for identifiers and paths. Do not post private data to the issue tracker. See [security reporting](SECURITY.md).
