"""
main.py
-------
Application entry point for the RPG Maker AI Translation System.

Usage examples
~~~~~~~~~~~~~~
Translate all files defined in config/settings.yaml::

    python main.py

Run pre-scan only (build glossary, do not translate)::

    python main.py --scan-only

Translate without running pre-scan (use existing glossary)::

    python main.py --skip-scan

Override the config file location::

    python main.py --config path/to/my_settings.yaml

Translate specific file(s)::

    python main.py --files Map001.json Map002.json
"""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from config.models import AppSettings
from core.engine import EngineFactory
from core.scanner import GlossaryScanner
from translators.rpgmaker import RPGMakerTranslator
from utils.file_handler import (
    discover_files,
    load_json,
    save_json,
)
from utils.logger import setup_logging

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# CLI argument parsing
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="RPG Maker AI Translation System",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--config",
        default="config/settings.yaml",
        help="Path to settings YAML file (default: config/settings.yaml)",
    )
    parser.add_argument(
        "--scan-only",
        action="store_true",
        help="Run pre-scan and build glossary, then exit without translating.",
    )
    parser.add_argument(
        "--skip-scan",
        action="store_true",
        help="Skip pre-scan; use existing glossary.json if available.",
    )
    parser.add_argument(
        "--files",
        nargs="+",
        metavar="FILE",
        help="Translate specific file(s) instead of the full data folder.",
    )
    parser.add_argument(
        "--async-mode",
        action="store_true",
        help="Use async parallel translation (recommended for vLLM).",
    )
    parser.add_argument(
        "--reset-glossary",
        action="store_true",
        help="Delete existing glossary.json before running (use when starting a new game).",
    )
    return parser.parse_args()


# ---------------------------------------------------------------------------
# Core workflow helpers
# ---------------------------------------------------------------------------

def _build_file_list(cfg: AppSettings, explicit_files: list[str] | None) -> list[Path]:
    """Resolve the list of files to translate.

    Args:
        cfg: Application settings.
        explicit_files: Files passed via ``--files`` CLI flag (or None).

    Returns:
        List of resolved Path objects.
    """
    if explicit_files:
        paths = []
        data_folder = Path(cfg.paths.data_folder)
        for f in explicit_files:
            p = Path(f)
            if not p.is_absolute():
                p = data_folder / p
            if not p.exists():
                logger.warning("File not found, skipping: %s", p)
            else:
                paths.append(p)
        return paths

    return discover_files(
        folder=cfg.paths.data_folder,
        pattern=cfg.paths.file_pattern,
        start_file=cfg.paths.start_file,
        end_file=cfg.paths.end_file,
    )


def _run_scanner(cfg: AppSettings, engine: any, file_paths: list[Path]) -> dict[str, str]:
    """Execute the pre-scan / glossary build phase.

    Skips re-building if the glossary file already exists and
    ``scanner.rebuild_if_exists`` is False.

    Args:
        cfg: Application settings.
        engine: Initialised inference engine.
        file_paths: Source files to scan.

    Returns:
        Glossary dictionary (source term → translation).
    """
    glossary_path = Path(cfg.paths.glossary_file)
    scanner = GlossaryScanner(
        engine=engine,
        glossary_path=glossary_path,
        source_lang=cfg.source_lang,
        target_lang=cfg.target_lang,
        min_occurrences=cfg.scanner.min_occurrences,
    )

    if glossary_path.exists() and not cfg.scanner.rebuild_if_exists:
        logger.info("Loading existing glossary from %s", glossary_path)
        return scanner.load()

    logger.info("Starting pre-scan over %d file(s)…", len(file_paths))
    candidates = scanner.scan_files(file_paths)
    logger.info("Found %d candidate terms. Building glossary with LLM…", len(candidates))
    glossary = scanner.build_glossary(candidates, chunk_size=cfg.scanner.chunk_size)
    scanner.save(glossary)
    return glossary


def _translate_file_sync(
    file_path: Path,
    translator: RPGMakerTranslator,
    output_folder: str,
) -> tuple[int, int]:
    """Translate a single RPG Maker JSON file (synchronous).

    Args:
        file_path: Path to the source JSON file.
        translator: Configured RPGMakerTranslator.
        output_folder: Directory to write the output file (empty = overwrite source).

    Returns:
        Tuple of ``(translated_count, total_count)``.
    """
    logger.info("Processing: %s", file_path.name)
    data = load_json(file_path)

    pending = _collect_event_strings(data)
    if not pending:
        logger.info("  No translatable strings found.")
        return 0, 0

    originals = [item["value"] for item in pending]
    translated = translator.translate_batch(originals)

    changed = 0
    for item, new_val in zip(pending, translated):
        if new_val != item["value"]:
            item["ref"][item["idx"]] = new_val
            changed += 1

    out_path = _resolve_output_path(file_path, output_folder)
    save_json(data, out_path)
    logger.info("  Done: %d/%d strings translated → %s", changed, len(pending), out_path)
    return changed, len(pending)


async def _translate_file_async(
    file_path: Path,
    translator: RPGMakerTranslator,
    output_folder: str,
    concurrency: int = 4,
) -> tuple[int, int]:
    """Translate a single RPG Maker JSON file (async).

    Args:
        file_path: Path to the source JSON file.
        translator: Configured RPGMakerTranslator.
        output_folder: Directory to write the output file.
        concurrency: Max simultaneous LLM requests.

    Returns:
        Tuple of ``(translated_count, total_count)``.
    """
    logger.info("Processing (async): %s", file_path.name)
    data = load_json(file_path)

    pending = _collect_event_strings(data)
    if not pending:
        return 0, 0

    originals = [item["value"] for item in pending]
    translated = await translator.translate_batch_async(
        originals,
        concurrency=concurrency,
    )

    changed = 0
    for item, new_val in zip(pending, translated):
        if new_val != item["value"]:
            item["ref"][item["idx"]] = new_val
            changed += 1

    out_path = _resolve_output_path(file_path, output_folder)
    save_json(data, out_path)
    logger.info("  Done: %d/%d strings translated → %s", changed, len(pending), out_path)
    return changed, len(pending)


def _collect_event_strings(data: dict) -> list[dict]:
    """Extract translatable event strings from RPG Maker JSON data.

    Mirrors the original ``collect_from_event_list`` logic but returns
    a list of dicts that carry a mutable reference so values can be
    written back directly.

    Args:
        data: Parsed RPG Maker JSON.

    Returns:
        List of dicts with keys ``value``, ``ref`` (list), ``idx`` (int).
    """
    result = []
    for event in data.get("events", []) or []:
        if not event:
            continue
        for page in event.get("pages", []) or []:
            for cmd in page.get("list", []) or []:
                code = cmd.get("code")
                params = cmd.get("parameters")
                if not params:
                    continue
                if code in (401, 405) and isinstance(params[0], str) and params[0].strip():
                    result.append({"value": params[0], "ref": params, "idx": 0})
                elif code == 102 and isinstance(params[0], list):
                    for i, choice in enumerate(params[0]):
                        if isinstance(choice, str) and choice.strip():
                            result.append({"value": choice, "ref": params[0], "idx": i})
    return result


def _resolve_output_path(source: Path, output_folder: str) -> Path:
    """Resolve the output path for a translated file.

    Args:
        source: Original source file path.
        output_folder: Output directory (empty string → overwrite source).

    Returns:
        Destination ``Path`` for the translated file.
    """
    if output_folder:
        out = Path(output_folder)
        out.mkdir(parents=True, exist_ok=True)
        return out / source.name
    return source


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    """Application entry point.

    Returns:
        Exit code (0 = success, 1 = error).
    """
    args = _parse_args()

    # --- Load config ---
    try:
        cfg = AppSettings.from_yaml(args.config)
    except FileNotFoundError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    # --- Setup logging ---
    setup_logging(level=cfg.logging.level, log_file=cfg.paths.log_file or None)
    logger.info("RPG Maker AI Translation System starting…")
    logger.info("Engine: %s | Model: %s", cfg.engine.provider, cfg.engine.model)

    # --- Build inference engine ---
    engine_kwargs: dict = {
        "base_url": cfg.engine.base_url,
        "model": cfg.engine.model,
        "timeout": cfg.engine.timeout,
    }
    if cfg.engine.provider in ("vllm", "openai"):
        engine_kwargs["temperature"] = cfg.engine.temperature
        engine_kwargs["max_tokens"] = cfg.engine.max_tokens
    if cfg.engine.provider == "openai" and cfg.engine.api_key:
        engine_kwargs["api_key"] = cfg.engine.api_key

    engine = EngineFactory.create(cfg.engine.provider, **engine_kwargs)

    # --- Resolve file list ---
    file_paths = _build_file_list(cfg, args.files)
    if not file_paths:
        logger.error("No files to process. Check paths.data_folder and file_pattern in settings.")
        return 1
    logger.info("Files to process: %d", len(file_paths))

    # --- Pre-scan / Glossary ---
    glossary: dict = {}
    if args.reset_glossary:
        glossary_path = Path(cfg.paths.glossary_file)
        if glossary_path.exists():
            glossary_path.unlink()
            logger.info("Glossary reset: deleted %s", glossary_path)
        else:
            logger.info("--reset-glossary: no existing glossary file found, skipping.")

    if args.scan_only:
        # Force rebuild when explicitly requested
        cfg.scanner.rebuild_if_exists = True

    if cfg.scanner.enabled and not args.skip_scan:
        glossary = _run_scanner(cfg, engine, file_paths)
    elif Path(cfg.paths.glossary_file).exists():
        from core.scanner import GlossaryScanner
        glossary = GlossaryScanner(engine, cfg.paths.glossary_file).load()

    if args.scan_only:
        logger.info("--scan-only flag set. Exiting after pre-scan.")
        return 0

    # --- Create translator ---
    translator = RPGMakerTranslator(config=cfg, engine=engine)
    translator.set_glossary(glossary)

    # --- Translate files ---
    total_changed = 0
    total_strings = 0

    if args.async_mode:
        async def _run_all_async() -> None:
            nonlocal total_changed, total_strings
            for fp in file_paths:
                c, t = await _translate_file_async(fp, translator, cfg.paths.output_folder, cfg.translation.async_concurrency)
                total_changed += c
                total_strings += t

        asyncio.run(_run_all_async())
    else:
        for fp in file_paths:
            c, t = _translate_file_sync(fp, translator, cfg.paths.output_folder)
            total_changed += c
            total_strings += t

    logger.info(
        "All done! %d/%d strings translated across %d file(s).",
        total_changed,
        total_strings,
        len(file_paths),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
