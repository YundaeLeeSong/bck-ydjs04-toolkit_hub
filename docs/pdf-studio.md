# Module 4 -- PDF Studio (`toolkit_hub.pdf_studio`)

The **PDF Studio** module integrates all document utilities from the legacy
desktop PDF manager applications directly into the Flask hub, providing
browser-based PDF staging into the OS user app-data workspace
(`<data_dir>/pdfs/`), inline viewing, dual-mode splitting, ordered merging, and
rotated circular stamp endorsement backed by `pypdf`, `Pillow`, and
`ReportLab`. Non-staged split, merged, endorsed, and ZIP artifacts are written
to the OS cache directory (`<cache_dir>/pdf_exports/`).

## Package Structure

| File (`src/toolkit_hub/`) | Responsibility |
| --- | --- |
| `pdf_studio/storage.py` | `PdfStorage` path-containment guard and `.pdf` sanitization |
| `pdf_studio/repository.py` | `PdfRepository` SQLite persistence (`pdf_documents`, `pdf_`) |
| `pdf_studio/split_strategies.py` | `CutPointSplitStrategy` and `PageRangeSplitStrategy` + factory |
| `pdf_studio/stamp_builder.py` | `CircularStampBuilder` fluent in-memory PNG stamp generator |
| `pdf_studio/pdf_engine.py` | `PyPdfEngineAdapter` wrapping `pypdf` + `ReportLab` + ZIP |
| `pdf_studio/service.py` | `PdfStudioService` facade coordinating all PDF workflows |
| `pdf_studio/routes.py` | `pdf_bp` Flask Blueprint for `/pdf` and `/api/pdf/*` |

## Design Patterns and Capabilities

### Dual-Mode PDF Splitting (`split_strategies.py`)

- **`CutPointSplitStrategy` (`mode="cut_points"`)** -- Accepts 1-based
  starting page numbers with optional custom suffixes. When the first cut point
  exceeds page 1, automatically emits `{base}_first.pdf` for leading pages,
  followed by `{base}{suffix}.pdf` for each subsequent partition.
- **`PageRangeSplitStrategy` (`mode="page_ranges"`)** -- Extracts explicit
  1-based inclusive `(start, end)` page ranges with optional custom suffixes
  and an optional `include_remaining` tail export.
- **ZIP archive bundling** -- Multi-part split operations automatically build a
  downloadable `.zip` bundle alongside individual PDF download URLs.

### Ordered PDF Merging and In-Memory Stamp Endorsement

- **Lossless merging (`PyPdfEngineAdapter.merge`)** -- Uses modern
  `pypdf.PdfWriter.append()` (replacing deprecated `PyPDF2.PdfMerger`) from
  in-memory `BytesIO` buffers to prevent Windows file-lock contention and writes
  atomically via temporary files.
- **Circular stamp builder (`CircularStampBuilder`)** -- Renders transparent
  double-ring rotated stamps strictly in memory via Pillow, dynamically scaling
  typography to fit long labels inside the inner ring, and serves a live PNG
  preview at `GET /api/pdf/stamp-preview`.
- **Single and batch endorsement (`stamp_overlay`)** -- Clones source documents
  into `pypdf.PdfWriter` (`pypdf >= 7` compatible), caches ReportLab overlay
  pages per page dimension, supports `all`, `first`, `last`, and `custom` page
  scopes, and bundles multi-file batches into a `.zip` download.

## REST API Contract

| Method | Endpoint | Behavior |
| --- | --- | --- |
| `GET` | `/pdf`, `/pdf/studio` | Renders unified PDF Studio dashboard (`pdf_studio.html`) |
| `GET` | `/api/pdf/files` | Syncs PDF workspace with SQLite and lists staged documents |
| `POST` | `/api/pdf/stage` | Stages multipart `.pdf` uploads or a local disk path (`201`) |
| `GET` | `/api/pdf/files/<name>/view` | Serves staged PDF inline (`application/pdf`) |
| `GET` | `/api/pdf/files/<name>/download` | Downloads staged or exported `.pdf` / `.zip` attachment |
| `DELETE` | `/api/pdf/files/<id>` | Deletes PDF file from disk and SQLite |
| `POST` | `/api/pdf/split` | Splits PDF via `cut_points` or `page_ranges` (+ ZIP) |
| `POST` | `/api/pdf/merge` | Merges two or more staged PDFs in requested order |
| `GET` | `/api/pdf/stamp-preview` | Returns live transparent circular stamp (`image/png`) |
| `POST` | `/api/pdf/endorse` | Endorses one or more staged PDFs (+ ZIP for batches) |

## Automated Verification

Covered in [tests/unit/test_pdf_studio_module.py](../tests/unit/test_pdf_studio_module.py)
via `uv run pytest tests/unit/test_pdf_studio_module.py -v`, exercising real
ReportLab-generated multi-page PDFs across all strategies and endpoints.

---

[Return to README.md](../README.md)
