import argparse
import json
import logging
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pytesseract

from constants import CONFIG_FILE
from exceptions import (
    EC_ARG_GENERAL,
    MESSAGE_ARG_GENERAL,
    ArgumentInputNotPdfException,
    ArgumentLanguageException,
    ArgumentOutputFolderNotExistsException,
    ArgumentOutputNotPdfException,
    ArgumentParamsException,
    ArgumentZoomException,
    ExpectedException,
    InvalidRegexOrTemplateException,
)
from image_update import DockerImageContainerUpdateChecker
from logger import get_logger
from object_filter import selects_all_page_objects
from ocr_content import OcrContent
from ocr_document import OcrDocument
from params_parser import ParamsParser

logger: logging.Logger = get_logger("app_logger")


def set_arguments(
    parser: argparse.ArgumentParser, names: list, required_output: bool = True, output_help: str = ""
) -> None:
    """
    Set arguments for the parser based on the provided names and options.

    Args:
        parser (argparse.ArgumentParser): The argument parser to set arguments for.
        names (list): List of argument names to set.
        required_output (bool): Whether the output argument is required. Defaults to True.
        output_help (str): Help message for the output argument. Defaults to an empty string.
    """
    for name in names:
        match name:
            case "input":
                parser.add_argument("--input", "-i", type=str, required=True, help="The input PDF file")
            case "key":
                parser.add_argument("--key", type=str, default="", nargs="?", help="PDFix license key")
            case "name":
                parser.add_argument("--name", type=str, default="", nargs="?", help="PDFix license name")
            case "output":
                parser.add_argument("--output", "-o", type=str, required=required_output, help=output_help)
            case "password":
                parser.add_argument(
                    "--password", type=str, default="", help="Password to open a password-protected PDF document."
                )
            case "params":
                parser.add_argument(
                    "--params",
                    type=str,
                    required=True,
                    help="Path to JSON file with parameters object_types, language and zoom.",
                )


def run_config_subcommand(args) -> None:
    get_pdfix_config(args.output)


def get_pdfix_config(path: str) -> None:
    """
    If Path is not provided, output content of config.
    If Path is provided, copy config to destination path.

    Args:
        path (string): Destination path for config.json file
    """
    config_path: Path = Path(__file__).parent.parent.joinpath(CONFIG_FILE).resolve()

    with open(config_path, "r", encoding="utf-8") as file:
        if path is None:
            print(file.read())
        else:
            with open(path, "w") as out:
                out.write(file.read())


def check_output_file(output_path: str) -> None:
    """
    Check the output file extension and that its folder exists before any processing.

    Args:
        output_path (str): Path to the output PDF file.
    """
    if Path(output_path).suffix.lower() != ".pdf":
        raise ArgumentOutputNotPdfException()
    output_folder: Path = Path(output_path).resolve().parent
    if not output_folder.is_dir():
        raise ArgumentOutputFolderNotExistsException(output_folder.as_posix())


def check_input_file(input_path: str) -> None:
    """
    Check that the input is an existing PDF file.

    Args:
        input_path (str): Path to the input PDF file.
    """
    path: Path = Path(input_path)
    if path.suffix.lower() != ".pdf" or not path.is_file():
        raise ArgumentInputNotPdfException(input_path)


def read_params(params_path: str) -> dict[str, Any]:
    """
    Read the params JSON file into a dictionary of param name and value.

    Args:
        params_path (str): Path to params JSON file.

    Returns:
        Param values by name.
    """
    params_parser = ParamsParser(params_path, [])
    params_parser.parse()
    return params_parser.params


def check_regex_or_template(params: dict[str, Any], name: str) -> Any:
    """
    Selection of page objects from params: regex text or template object.

    Args:
        params (dict[str, Any]): Params from the params JSON file.
        name (str): Param name, "object_types".

    Returns:
        Regex (str) or template (dict).
    """
    try:
        value: Any = params[name]
    except KeyError:
        raise ArgumentParamsException(f"Missing parameter '{name}'.")
    if not isinstance(value, (str, dict)):
        raise InvalidRegexOrTemplateException()
    return value


def check_language(params: dict[str, Any]) -> str:
    """
    Tesseract language from params; every language of it must be installed.

    Args:
        params (dict[str, Any]): Params from the params JSON file.

    Returns:
        Tesseract language, for example "eng" or "slk+eng". Empty means the document language.
    """
    try:
        language: str = str(params["language"])
    except KeyError:
        raise ArgumentParamsException("Missing parameter 'language'.")
    if not language:
        return language
    installed: list[str] = pytesseract.get_languages(config="")
    for code in language.split("+"):
        if code not in installed:
            raise ArgumentLanguageException(language)
    return language


def check_zoom(params: dict[str, Any]) -> float:
    """
    Zoom level for rendering pages, from params.

    Args:
        params (dict[str, Any]): Params from the params JSON file.

    Returns:
        Zoom level from 1.0 to 4.0.
    """
    try:
        # PDFix Desktop writes the value as text ("2.0") or as number when the user changes it
        zoom: float = float(params["zoom"])
    except KeyError:
        raise ArgumentParamsException("Missing parameter 'zoom'.")
    except (TypeError, ValueError):
        raise ArgumentParamsException(f"Parameter 'zoom' must be a number, not '{params['zoom']}'.")
    if zoom < 1.0 or zoom > 4.0:
        raise ArgumentZoomException()
    return zoom


# @KA:action pdfix_ocr_tesseract
# @KA:desc Makes the text of scanned pages and of text in images searchable, selectable and readable. Every page is
# rendered as an image, Tesseract OCR recognizes the text and the text is added to the page as invisible text, so the
# page looks the same. Text that is already in the document is not recognized again. The input file is not changed; the
# result is saved as the output file.
# @KA:context Run on scanned PDFs or PDFs with text in images before you tag the document (for example before
# autotagging), because the recognized text is not tagged. Runs locally in Docker and nothing leaves your computer; the
# first run downloads the image and takes longer.
# @KA:param input_pdf
# @KA:desc PDF document to recognize. It is only read, never changed.
# @KA:problem "Input file must be an existing PDF document." (error 14)
# @KA:solution The file shown in the message was not found or does not have the `.pdf` extension. Select an existing PDF
# file.
# @KA:problem "Failed to open PDF document." and the next log line shows "PDFix SDK error 30" (error 24)
# @KA:solution The file is not a valid PDF. Open and save it again in a PDF editor and run the action again.
# @KA:problem "PDF document is password-protected. Remove the password with another action first." (error 30)
# @KA:solution The PDF needs a password to open. Remove the password with another action or in a PDF editor and run the
# action again. From the command line, pass the password with `--password`.
# @KA:param output_pdf
# @KA:desc Where the PDF with the recognized text is saved, a file with the `.pdf` extension. The folder must already
# exist; an existing file with the same name is overwritten. Both are checked before the document is processed.
# @KA:problem "Output file must be PDF document." (error 15)
# @KA:solution Select an output file with the `.pdf` extension.
# @KA:problem "Output folder does not exist." (error 13)
# @KA:solution Create the folder shown in the message or select another output file.
# @KA:problem "Failed to save PDF document." (error 25)
# @KA:solution The PDF could not be written. Check that the output folder is writable and that the file is not open in
# another application.
# @KA:param language
# @KA:desc Language of the text (default English). Tesseract recognizes letters of the selected language only, so select
# the language of the document; with English, letters with accents lose them (for example Slovak "Zásady" becomes
# "Zasady"). "Document language" uses the language set in the PDF, or English when the PDF has none or it is not known.
# The log shows the language used.
# @KA:problem "Language is not supported by Tesseract OCR." (error 17)
# @KA:solution The language code is not one of the installed Tesseract languages. Select a language from the list.
# @KA:problem Letters with accents or other special letters are recognized wrongly.
# @KA:solution Select the language of the document instead of English and run the action again on the original PDF.
# @KA:param zoom
# @KA:desc Zoom level used to render pages for recognition, from 1.0 to 4.0 (default 2.0, about 144 DPI). Zoom 1.0
# misses much of small text; 2.0 to 4.0 give nearly the same text, and a higher zoom takes longer. A higher zoom can
# help with very small text.
# @KA:problem "Zoom level must be between 1.0 and 4.0." (error 16)
# @KA:solution Enter a zoom level from 1.0 to 4.0.
# @KA:param object_types
# @KA:desc Which page objects are recognized: a regular expression of object types (`pds_text`, `pds_path`, `pds_image`,
# `pds_shading`, `pds_form`), or a template `object_update` that selects objects by their properties, for example images
# on the first page. Only the selected objects are rendered for recognition. The default `.*` (All page objects except
# existing text) recognizes everything except text that is already in the document.
# @KA:desc Presets in PDFix Desktop: "All page objects except existing text" (`.*`), "Images only" (`pds_image`) for
# text in photos, scanned inserts and logos, and "Vector graphics only" (`pds_path|pds_shading`) for text converted to
# outlines and charts drawn as vectors.
# @KA:problem "Missing or invalid parameters." (error 12)
# @KA:solution The parameters from PDFix Desktop could not be read or do not contain **Objects**, **Language** or
# **Rendering Zoom Level**. Select them again and run the action again.
# @KA:problem "Invalid regex or template. Please check the usage and try again." (error 11)
# @KA:solution **Objects** is neither a regular expression nor a template. Enter a regular expression such as
# `pds_image`, or a template.
# @KA:problem No text was added and the log shows no error.
# @KA:solution No page object matches **Objects**. An invalid regular expression is not reported and matches nothing.
# Check the expression, for example use `.*`.
# @KA:logic Existing text
# @KA:desc With the default **Objects**, text that is already in the document is not rendered, so it is not recognized
# again and not duplicated; a page with text only is skipped and the log says so. Only text that is part of images or
# drawings is added. To recognize existing text too, select it in **Objects** (for example `pds_text`).
# @KA:problem The text of a page is there twice, for example screen readers read it twice.
# @KA:solution The page was recognized twice: the action was run again on its own output, or the PDF already had OCR
# text. Run the action on the original PDF only once.
# @KA:problem Copied text of the document is garbled or empty although the text looks right.
# @KA:solution The fonts of the text have no or wrong Unicode. Enter `pds_text` in **Objects**: only the existing text
# is recognized and added as invisible text next to it, so searching and copying find the recognized text. The broken
# text stays in the document.
# @KA:logic Recognized text in tagged documents
# @KA:desc The recognized text is added as invisible text without tags. In an already tagged PDF it is untagged content,
# which accessibility checkers report. Run OCR first and tag the document afterwards.
# @KA:problem After OCR an accessibility checker reports content that is not tagged.
# @KA:solution OCR was run on a tagged PDF. Run OCR on the untagged document and tag it afterwards, for example with an
# autotagging action.
# @KA:logic Rotated pages
# @KA:desc Pages are recognized as they are displayed. Scans stored rotated and shown upright by the page rotation are
# recognized correctly. A page that is displayed upside down or sideways gives wrong text.
# @KA:problem The recognized text of a page is nonsense, for example "“Ainjuad ay} Jo".
# @KA:solution The page is displayed upside down or sideways. Rotate the page so that it is upright and run the action
# again on the original PDF.
# @KA:logic Recognition quality
# @KA:desc Tesseract recognizes printed text best: clean, straight scans with dark text on a light background.
# Handwriting, very small text, low-quality scans and text on photos or colourful backgrounds are often recognized with
# mistakes. The rendered page is kept in the working folder as `ocr_page_<n>.jpg` while it is recognized.
# @KA:logic PDFix license
# @KA:desc PDFix Desktop passes your PDFix license to the action automatically. Without a license the action runs in
# trial mode, which adds watermarks and may redact random content in the output PDF.
# @KA:problem The output PDF has watermarks or randomly redacted content.
# @KA:solution Trial mode is active. Activate your PDFix license in PDFix Desktop and run the action again.
# @KA:problem "Failed to authorize PDFix SDK account." and the next log line shows "PDFix SDK error 420" (error 22)
# @KA:solution The license name or key is not valid. Check the license in PDFix Desktop settings.
# @KA:problem "Failed to activate PDFix SDK account." and the next log line shows "PDFix SDK error 1205" (error 21)
# @KA:solution The license key is not valid. Check the license in PDFix Desktop settings.
def run_ocr_subcommand(args) -> None:
    check_output_file(args.output)
    check_input_file(args.input)
    params: dict[str, Any] = read_params(args.params)
    object_types: Any = check_regex_or_template(params, "object_types")
    language: str = check_language(params)
    zoom: float = check_zoom(params)

    # Filter selecting every page object is a no-op: skip content enumeration (fast for heavy pages)
    if selects_all_page_objects(object_types):
        ocr_file(args.input, args.output, args.name, args.key, language, zoom, args.password)
    elif isinstance(object_types, str):
        ocr_content_file(args.input, args.output, args.name, args.key, language, zoom, object_types, args.password)
    else:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json") as template_file:
            with open(template_file.name, "w", encoding="utf-8") as template_file_write:
                json.dump(object_types, template_file_write)
            ocr_content_file(
                args.input,
                args.output,
                args.name,
                args.key,
                language,
                zoom,
                Path(template_file.name),
                args.password,
            )


def ocr_file(
    input_file: str, output_file: str, name: str, key: str, lang: str, zoom: float, password: str = ""
) -> None:
    """
    Run OCR on a PDF file using Tesseract.

    Args:
        input_file (str): Path to the input PDF file.
        output_file (str): Path to the output PDF file.
        name (str): PDFix license name.
        key (str): PDFix license key.
        lang (str): Language identifier for OCR Tesseract.
        zoom (float): Zoom level for rendering the page.
        password (str): Password of the PDF document, empty when it has none.
    """
    ocr_document = OcrDocument(name, key, input_file, output_file, lang, zoom, password)
    ocr_document.ocr()


def ocr_content_file(
    input_file: str,
    output_file: str,
    name: str,
    key: str,
    lang: str,
    zoom: float,
    regex_template: str | Path,
    password: str = "",
) -> None:
    """
    Run content-filtered OCR on a PDF file using Tesseract.

    Args:
        input_file (str): Path to the input PDF file.
        output_file (str): Path to the output PDF file.
        name (str): PDFix license name.
        key (str): PDFix license key.
        lang (str): Language identifier for OCR Tesseract.
        zoom (float): Zoom level for rendering the page.
        regex_template (str | Path): Regex or path to a template JSON file.
        password (str): Password of the PDF document, empty when it has none.
    """
    ocr_content = OcrContent(name, key, input_file, output_file, lang, zoom, regex_template, password)
    ocr_content.ocr_content()


def main() -> None:  # noqa: D103
    parser = argparse.ArgumentParser(
        description="Process a PDF or image with Tesseract OCR",
    )
    subparsers = parser.add_subparsers(title="Commands", dest="command", required=True)

    # Config subparser
    config_subparser = subparsers.add_parser(
        "config",
        help="Extract config file for integration",
    )
    set_arguments(
        config_subparser,
        ["output"],
        False,
        "Output to save the config JSON file. Application output is used if not provided",
    )
    config_subparser.set_defaults(func=run_config_subcommand)

    # OCR subparser
    ocr_subparser = subparsers.add_parser(
        "ocr",
        help="Run OCR in PDF document with predefined language, optionally only on filtered page content.",
    )
    set_arguments(
        ocr_subparser,
        ["name", "key", "input", "output", "password", "params"],
        True,
        "The output PDF file",
    )
    ocr_subparser.set_defaults(func=run_ocr_subcommand)

    # Parse arguments
    try:
        args = parser.parse_args()
    except ExpectedException as e:
        logger.error(e.message)
        sys.exit(e.error_code)
    except SystemExit as e:
        if e.code != 0:
            logger.error(MESSAGE_ARG_GENERAL)
            sys.exit(EC_ARG_GENERAL)
        # This happens when --help is used, exit gracefully
        sys.exit(0)
    except Exception as e:
        logger.error("Failed to run the program:")
        logger.exception(e)
        sys.exit(1)

    if hasattr(args, "func"):
        # Check for updates only when help is not checked
        update_checker = DockerImageContainerUpdateChecker()
        # Check it in separate thread not to be delayed when there is slow or no internet connection
        update_thread = threading.Thread(target=update_checker.check_for_image_updates)
        update_thread.start()

        # Measure the time it takes to process the input
        start_time: float = time.time()
        current_time: str = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        logger.info(f"Processing started at: {current_time}")

        # Run subcommand
        try:
            args.func(args)
        except ExpectedException as e:
            logger.error(e.message)
            if e.sdk_error:
                logger.error(e.sdk_error)
            sys.exit(e.error_code)
        except Exception as e:
            # not expected exception -> print stack trace and what exception happened
            logger.error("Failed to run the program:")
            logger.exception(e)
            sys.exit(1)
        finally:
            elapsed_time: float = time.time() - start_time
            current_time = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            logger.info(f"Processing finished at: {current_time}. Elapsed time: {elapsed_time:.2f} seconds")

            # Make sure to let update thread finish before exiting
            update_thread.join()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
