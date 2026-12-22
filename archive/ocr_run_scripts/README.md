# The scripts of the original OCR runs (superseded)

Kept as the record of how the corpus was read in August and September 2026. They hold the paths
of the machine they ran on and will not run elsewhere as they are.
**Use `scripts/setup_ocr.sh` and `scripts/run_ocr.sh`** ([docs/2-ocr.md](../../docs/2-ocr.md)).

- `run_all.sh`, `run_full_set.sh`, `run_full_68.sh`, `run_new_books.sh`: the OCR runs
- `run_reenrich_*.sh`, `resume_wordmap.sh`, `finalize_*.sh`, `run_v3_supervisor.sh`: later passes over word boxes and paragraphs
- `gdown_*.sh`, `parallel_download.*`, `retry_download.sh`: how the scans were first downloaded
- `quality_report.json`: the final quality report
