# OCR Tesseract

A Docker image that adds an OCR text layer to PDF files using PDFix SDK and Tesseract OCR. For PDF output, a **PDFix SDK** license is required.

## Table of Contents

- [OCR Tesseract](#ocr-tesseract)
  - [Getting started](#getting-started)
  - [Usage](#usage)
  - [Commands](#commands)
  - [Arguments](#arguments)
  - [Params JSON](#params-json)
  - [How it works](#how-it-works)
  - [Exit codes](#exit-codes)
  - [Examples](#examples)
  - [Help \& support](#help--support)
  - [Licenses](#licenses)

## Getting started

You need Docker installed. The first run downloads the image and may take longer than later runs.

## Usage

Mount a folder into the container and run a subcommand:

```bash
docker run --rm -v "$(pwd)":/data -w /data pdfix/ocr-tesseract:latest <command> [options]
```

## Commands

- `ocr`: OCR a PDF page-by-page and place an invisible text Form XObject per page (PDF → PDF). `--params` selects the page content, language and zoom.

## Arguments

### Common

| Option | Required | Type / expected value | Description |
|---|:---:|---|---|
| `--input`, `-i` | yes | Path to an existing `.pdf` file | Input PDF |
| `--output`, `-o` | yes | Path for the output `.pdf` file | Output PDF |
| `--password` | no | String (default: empty) | Password to open a password-protected PDF |
| `--name` | no | String (PDFix account license name) | PDFix license name |
| `--key` | no | String (PDFix account license key) | PDFix license key |

### `ocr`

Uses the [Common](#common) arguments, plus:

| Option | Required | Type / expected value | Description |
|---|:---:|---|---|
| `--params` | yes | Path to a `.json` file | Objects, language and zoom (see [Params JSON](#params-json)) |

## Params JSON

`--params` is a JSON array of parameter objects, as PDFix Desktop writes it. Each object has at least `name` and `value`; all params are required.

| Name | Value (PDFix Desktop default) | Description |
|---|---|---|
| `object_types` | ECMAScript regex of page object types (`pds_text`, `pds_path`, `pds_image`, `pds_shading`, `pds_form`; e.g. `"^pds_image$"`), or a template `object_update` object (`.*`) | Page objects to OCR |
| `language` | Tesseract language code (e.g. `eng`), several joined by `+` (e.g. `slk+eng`); empty uses the document language, or English when the PDF has none (`eng`) | OCR language |
| `zoom` | Number or text, range **1.0–4.0** (`2.0`) | Zoom level used to render pages for OCR |

Example (`examples/params.json` without the Desktop-only fields) — all page content except existing text, English:

```json
[
    {"name": "object_types", "value": ".*"},
    {"name": "language", "value": "eng"},
    {"name": "zoom", "value": "2.0"}
]
```

Only the selected objects are rendered for OCR. When the filter selects every page object type (e.g. `".*"`, or a template with a single `$if` rule listing all types in `param` and no other condition), the whole page is OCR-ed except text that is already in the document, so text is not duplicated. A page with text only is skipped. To OCR existing text too, select it explicitly (e.g. `"pds_text"`).

PDFix Desktop offers these presets:

| Preset | `object_types` | Use |
|---|---|---|
| All page objects except existing text (default) | `.*` | Scans and born-digital PDFs |
| Images only | `pds_image` | Text in photos, scanned inserts and logos |
| Vector graphics only | `pds_path\|pds_shading` | Text converted to outlines, charts drawn as vectors |

A PDF whose text is broken (copied text is garbled because the font has no or wrong Unicode) can be
OCR-ed with `"pds_text"`: only the existing text is rendered and recognized, and the recognized text is
added as invisible text next to the broken one (the broken text stays in the document).

See `examples/params.json`, `examples/params_content_images_all.json`, `examples/params_content_template.json` and `examples/first_page_image_content_template.json` (first-page images; load into Desktop params).

## How it works

- Every page (or only the selected objects) is rendered at `zoom` into `ocr_page_<n>.jpg` in the working
  folder, recognized by Tesseract and the image is deleted. The recognized text is added to the page as
  invisible text, so the page looks the same and its text can be searched, selected and read.
- The recognized text is **not tagged**. Run OCR before tagging (autotagging) the document; in an already
  tagged PDF the new text is untagged content.
- Running OCR again on the same scan adds the text again.
- Pages rotated by `/Rotate` are supported. A scan that is displayed upside down or sideways is recognized
  as displayed, which gives wrong text.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | Unexpected error (`Failed to run the program:` + traceback) |
| 10 | Failed to parse arguments. Please check the usage and try again |
| 11 | Invalid regex or template. Please check the usage and try again |
| 12 | Missing or invalid parameters |
| 13 | Output folder does not exist |
| 14 | Input file must be an existing PDF document |
| 15 | Output file must be PDF document |
| 16 | Zoom level must be between 1.0 and 4.0 |
| 17 | Language is not supported by Tesseract OCR |
| 20 | Failed to initialize PDFix SDK |
| 21 | Failed to activate PDFix SDK account |
| 22 | Failed to authorize PDFix SDK account |
| 23 | Failed to render PDF page into image |
| 24 | Failed to open PDF document |
| 25 | Failed to save PDF document |
| 26 | Failed to OCR document |
| 27 | Failed to load template file |
| 30 | PDF document is password-protected. Remove the password with another action first |

## Examples

OCR a scanned PDF:

```bash
docker run --rm -v "$(pwd)":/data -w /data pdfix/ocr-tesseract:latest \
  ocr --name "${LICENSE_NAME}" --key "${LICENSE_KEY}" \
  -i /data/scanned.pdf -o /data/ocr.pdf --params /data/params.json
```

OCR filtered page content:

```bash
docker run --rm -v "$(pwd)":/data -w /data pdfix/ocr-tesseract:latest \
  ocr --name "${LICENSE_NAME}" --key "${LICENSE_KEY}" \
  -i /data/input.pdf -o /data/output.pdf --params /data/params_content.json
```

## Help & support

For PDFix SDK licensing or issues, contact `support@pdfix.net`.

## Licenses

- [PDFix Terms](https://pdfix.net/terms)
- [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) — [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0)

Trial versions of the PDFix SDK may apply watermarks and redact random content in the output PDF.
