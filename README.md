# ParentMail Scan

Deterministic, read-only IRIS ParentMail monitor for Home Assistant/Hermes cron.

## Safety contract

- Never sends, deletes, archives, or marks ParentMail records read/unread.
- Credentials are read only from `PARENTMAIL_EMAIL` and `PARENTMAIL_PASSWORD`.
- Credentials, OAuth tokens, cookies, browser profiles, SQLite state, attachments, and debug output must remain outside Git.
- An item is eligible for notification only after its message/attachment record is successfully committed to SQLite.
- Authentication/API/persistence failures fail closed; they must not be reported as `SILENT` success.

## Runtime dependencies

- Python 3.11+
- Playwright Python package and a Chromium executable
- `pypdf` for PDF text layers
- Poppler (`pdftoppm`) for rendering scanned PDF pages
- Pillow and Tesseract with English language data for scanned PDF pages, images in DOCX/PPTX, and JPEG/PNG attachments

Example:

```bash
python -m pip install playwright pypdf pillow
playwright install chromium
# Install native tools separately: Arch `sudo pacman -S poppler tesseract tesseract-data-eng`
# or macOS `brew install poppler tesseract`.
```

The production Hermes environment already provides Playwright and Chromium through its runtime.
It currently also has Pillow and `tesseract`/English data. Check after a runtime upgrade:
`python -c 'from PIL import Image; print(Image.__version__)'` and `tesseract --list-langs`.
Also verify `pdftoppm -v` for scanned PDFs.

PDF extraction keeps native text and OCRs pages with content but no text layer,
including image-only pages in mixed documents. Rendering is local: no private
attachment is uploaded to an OCR service. Grayscale plus two skew probes (±20°)
help recover colored menus and tilted date/time stamps. OCR is limited to four
pages, with a 45-second soft document start budget, a 30-second per-page budget,
15-second subprocess limits, 2200-pixel render dimensions and 10,000 output
characters per OCR page. The in-flight page may finish after the document start
budget. Missing tools, failed OCR and skipped/truncated pages produce explicit
`pypdf+ocr-incomplete` markers; existing native text is retained. OCR is not a
guarantee of accuracy, and pages with any native text currently use that text
without OCRing additional pictures on the same page.

DOCX extraction preserves paragraph/table-cell text and OCRs embedded screenshot
tables in document order. Transparent images are composited onto white before OCR.
If an embedded image is unreadable, too large, or the OCR dependencies are missing,
the text includes an explicit incomplete-OCR marker instead of claiming no dates exist.
Images are limited in count/size and OCR has a per-image timeout.

PowerPoint (`.pptx`) extraction reads native slide text in presentation order and
OCRs referenced static PNG/JPEG images locally, even on slides with native text.
It never opens linked images or executes embedded objects. Unreadable images,
unsupported previews (such as EMF), and extraction limits are flagged while
keeping any recovered text. Limits include 64 slides, four raster OCR attempts,
eight seconds per Tesseract invocation, and a 20-second soft OCR budget. This
does not render slides in PowerPoint or support legacy `.ppt` files.

Standalone JPEG and static PNG attachments use the same local OCR pipeline,
including white compositing for transparent PNGs. The collector selects them by
MIME type or extension and only decodes JPEG/PNG contents. On this route, animated
PNGs (APNG) are saved unchanged and marked `image-ocr-incomplete` without OCR.
OCR is limited to 8 MB of input, 12 million pixels, 15 seconds for Tesseract and
10,000 recognized characters per image. Originals are still saved if OCR fails.
`image-ocr-incomplete` also identifies unreadable or truncated results; partial
text is kept and flagged in the output.

Public Microsoft Sway links in ParentMail message bodies are rendered in a separate,
ephemeral Playwright context with service workers disabled. The fetch is restricted
to the original root-level Sway document and Microsoft Sway static hosts; popups,
images, media, fonts, arbitrary links, and redirects to other documents are blocked.
Extracted text is capped by a bounded DOM text-node walk and cached in a separate
message-linked table, then included in
the summarization payload only for newly reported messages. Treat it as untrusted
source content. The deployed hourly ParentMail cron prompt is configured to summarize
`LINKED SWAY PAGE` sections and preserve that untrusted-data boundary. If extraction
fails, the payload says so instead of treating the page as empty.

Install local dependencies with:

```bash
make install
```

## Local virtual environment

Standard local workflow is a project-scoped virtual environment in `.venv`.

```bash
make env
make install
```

To open a shell with the environment activated:

```bash
make shell
```

## Environment

```bash
export PARENTMAIL_EMAIL='your-parentmail-email'
export PARENTMAIL_PASSWORD='your-parentmail-password'
export AGENT_BROWSER_EXECUTABLE_PATH='/path/to/chromium'
export PARENTMAIL_DATA_DIR='/opt/data/parentmail'  # production/Hermes default
```

Never commit an `.env` file containing values.

For local runs with `make`, state is stored in the repo checkout at `./.local/parentmail` (already ignored by Git), so user accounts do not need access to `/opt/data`.

Browser visibility defaults:

- The Python script defaults to headless mode unless `PARENTMAIL_HEADLESS` is set.
- The provided `make` targets set `PARENTMAIL_HEADLESS=false` on macOS so you can watch the flow, and `true` on other OSes.

Manual overrides:

```bash
PARENTMAIL_HEADLESS=true make run-dry-run
PARENTMAIL_HEADLESS=false make run
```

## Run

The script uses the new portal login flow and keeps its browser state under `/opt/data/parentmail/browser-profile-v2` in the Hermes runtime. It stores messages and attachments under `/opt/data/parentmail/`.

```bash
python parentmail_watch.py
```

For a no-write verification:

```bash
python parentmail_watch.py --dry-run
```

## Run via 1Password CLI (`op`)

If your ParentMail credentials are stored in 1Password, use the included `Makefile` target to fetch them at runtime and run the script without exporting secrets in your shell profile.

Default item ID is already set to your ParentMail item:

```bash
make run
```

If you want to use production-style paths locally, override the state directory:

```bash
PARENTMAIL_DATA_DIR='/opt/data/parentmail' make run
```

Other run modes:

```bash
make run-dry-run
make run-refresh-attachments
```

You can override the item ID or field labels if needed:

```bash
PARENTMAIL_OP_ITEM_ID='your-item-id' make run
PARENTMAIL_OP_USERNAME_FIELD='username' PARENTMAIL_OP_PASSWORD_FIELD='password' make run
```

To backfill/verify attachment extraction in a controlled run:

```bash
python parentmail_watch.py --dry-run --refresh-attachments
```

To force a refresh of cached Sway pages for already-persisted messages (this only
updates local linked-content rows; it does not re-notify those messages):

```bash
python parentmail_watch.py --refresh-links
```

Successful no-change output is exactly `SILENT`. A non-zero exit means the run must be treated as failed.

## Cron

The deployed hourly job uses this deterministic script as a **pre-run collector**;
its LLM only summarizes committed new items and cannot browse ParentMail:

- script: `/opt/data/scripts/parentmail_watch_cron.sh` (executes this checkout's `parentmail_watch.py`)
- no_agent: `false` (summarization only)
- schedule: hourly
- delivery: the intended private channel

Run extraction regression tests with `PYTHONPATH=. python -m unittest discover -s tests -v`.
To also probe a private, locally stored Forest School DOCX without committing it,
set `PARENTMAIL_TEST_DOCX=/path/to/letter.docx` before that command.
Re-extracting an existing attachment should update its saved text without making
the already-persisted attachment eligible for another notification.

## State

The production state path is not part of this repository:

```text
/opt/data/parentmail/messages.sqlite3
/opt/data/parentmail/attachments/
/opt/data/parentmail/browser-profile-v2/
```

Keep these paths out of commits and back them up separately with appropriate permissions.
