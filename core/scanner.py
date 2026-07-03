"""
core/scanner.py
---------------
Pre-scan module: extracts candidate proper nouns / recurring terms from
source files, asks the LLM to classify and suggest translations, then
saves the result as a human-editable Glossary JSON file.

Workflow
~~~~~~~~
1. ``GlossaryScanner.scan_files()``  – collect raw candidate terms
2. ``GlossaryScanner.build_glossary()`` – ask LLM for suggestions
3. ``GlossaryScanner.save()``        – write glossary.json
4. ``GlossaryScanner.load()``        – load existing glossary.json
"""

import json
import logging
import re
from pathlib import Path
from typing import Any

from core.base import BaseInferenceEngine

logger = logging.getLogger(__name__)


class GlossaryScanner:
    """Scans source files to build a translation glossary with LLM assistance.

    Args:
        engine: An inference engine used to classify and suggest translations.
        glossary_path: Path to the JSON file where the glossary is stored.
        source_lang: Source language code (e.g. ``"ja"`` or ``"en"``).
        target_lang: Target language code (e.g. ``"vi"``).
        min_occurrences: Minimum times a term must appear to be a candidate.
    """

    def __init__(
        self,
        engine: BaseInferenceEngine,
        glossary_path: str | Path = "config/glossary.json",
        source_lang: str = "ja",
        target_lang: str = "vi",
        min_occurrences: int = 3,
    ) -> None:
        self.engine = engine
        self.glossary_path = Path(glossary_path)
        self.source_lang = source_lang
        self.target_lang = target_lang
        self.min_occurrences = min_occurrences
        self._glossary: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def scan_files(self, file_paths: list[Path]) -> list[str]:
        """Collect recurring candidate terms from a list of source files.

        Currently supports ``.json`` (RPG Maker format) and plain ``.txt``.

        Args:
            file_paths: List of paths to source files.

        Returns:
            Sorted list of candidate term strings.
        """
        freq: dict[str, int] = {}
        for path in file_paths:
            texts = self._extract_texts_from_file(path)
            for text in texts:
                for term in self._extract_candidates(text):
                    freq[term] = freq.get(term, 0) + 1

        candidates = sorted(
            [term for term, count in freq.items() if count >= self.min_occurrences],
            key=lambda t: freq[t],
            reverse=True,
        )
        logger.info("Pre-scan found %d candidate terms.", len(candidates))
        return candidates

    def build_glossary(
        self,
        candidates: list[str],
        chunk_size: int = 30,
    ) -> dict[str, dict]:
        """Ask the LLM to classify and translate each candidate term.

        Sends candidates in chunks to stay within context window limits.

        Args:
            candidates: List of raw term strings from :meth:`scan_files`.
            chunk_size: Number of candidates per LLM request.

        Returns:
            Dictionary mapping source term → {type, notes, translation}.
        """
        result: dict[str, dict] = {}
        chunks = [candidates[i : i + chunk_size] for i in range(0, len(candidates), chunk_size)]

        for idx, chunk in enumerate(chunks, start=1):
            logger.info("Building glossary chunk %d/%d (%d terms)…", idx, len(chunks), len(chunk))
            suggestions = self._ask_llm_for_translations(chunk)
            result.update(suggestions)

        self._glossary = result
        return result

    def save(self, glossary: dict[str, str] | None = None) -> None:
        """Persist the glossary to disk as a JSON file.

        Args:
            glossary: Glossary dict to save. Falls back to the in-memory glossary.
        """
        data = glossary if glossary is not None else self._glossary
        self.glossary_path.parent.mkdir(parents=True, exist_ok=True)
        with self.glossary_path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        logger.info("Glossary saved to %s (%d entries).", self.glossary_path, len(data))

    def load(self) -> dict[str, dict]:
        """Load a previously saved glossary from disk.

        Returns:
            Glossary dictionary. Empty dict if the file does not exist.
        """
        if not self.glossary_path.exists():
            logger.warning("Glossary file not found: %s", self.glossary_path)
            return {}
        with self.glossary_path.open("r", encoding="utf-8") as fh:
            self._glossary = json.load(fh)
        logger.info("Glossary loaded from %s (%d entries).", self.glossary_path, len(self._glossary))
        return self._glossary

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _extract_texts_from_file(self, path: Path) -> list[str]:
        """Extract displayable text strings from a single source file.

        Args:
            path: Path to a ``.json`` or ``.txt`` source file.

        Returns:
            List of raw text strings found in the file.
        """
        texts: list[str] = []
        try:
            if path.suffix.lower() == ".json":
                with path.open("r", encoding="utf-8") as fh:
                    data = json.load(fh)
                texts = self._walk_json(data)
            else:
                with path.open("r", encoding="utf-8") as fh:
                    texts = [line.strip() for line in fh if line.strip()]
        except Exception as exc:
            logger.warning("Could not read %s: %s", path, exc)
        return texts

    def _walk_json(self, node: Any, _depth: int = 0) -> list[str]:
        """Recursively collect string values from a JSON structure.

        Args:
            node: Any JSON-deserialized value.

        Returns:
            Flat list of string values found in the structure.
        """
        results: list[str] = []
        if isinstance(node, str) and len(node) > 1:
            results.append(node)
        elif isinstance(node, list):
            for item in node:
                results.extend(self._walk_json(item, _depth + 1))
        elif isinstance(node, dict):
            for val in node.values():
                results.extend(self._walk_json(val, _depth + 1))
        return results

    def _extract_candidates(self, text: str) -> list[str]:
        """Extract proper-noun candidates from a single text string.

        Simple heuristic: CamelCase tokens, katakana runs, and words that
        appear inside quotation marks.

        Args:
            text: A raw source text string.

        Returns:
            List of candidate token strings.
        """
        candidates: list[str] = []
        # Katakana words (Japanese names / foreign loanwords)
        candidates += re.findall(r"[\u30A0-\u30FF]{2,}", text)
        # CamelCase / PascalCase tokens (e.g. ShadowStrike)
        candidates += re.findall(r"\b[A-Z][a-z]+(?:[A-Z][a-z]+)+\b", text)
        # Single capitalised words inside quotes
        candidates += re.findall(r'["「『]([\w\s]{2,20})["」』]', text)
        # English: Title Case phrases (2–4 capitalised words in a row, mid-text)
        # e.g. "Fire Sword", "Shadow Strike", "Castle of Doom"
        candidates += re.findall(r"\b(?:[A-Z][a-zA-Z']{1,}(?:\s+[A-Z][a-zA-Z']{1,}){1,3})\b", text)
        # English: single capitalised word not at the very start of the string
        # (likely a proper noun / character name)
        for m in re.finditer(r"(?<=[\s,.:!?\"'])([A-Z][a-z]{2,})", text):
            candidates.append(m.group(1))
        return candidates

    def _ask_llm_for_translations(self, terms: list[str]) -> dict[str, dict]:
        """Send a chunk of terms to the LLM and parse the JSON response.

        Args:
            terms: List of source-language term strings.

        Returns:
            Dict of term → {type, translation, notes}. Falls back to defaults on parse failure.
        """
        lang_label = {
            "ja": "Japanese", "en": "English", "zh": "Chinese",
            "ko": "Korean", "fr": "French", "de": "German",
        }.get(self.source_lang, self.source_lang.upper())
        tgt_label = {
            "vi": "Vietnamese", "en": "English", "ja": "Japanese",
            "zh": "Chinese", "ko": "Korean", "fr": "French",
            "de": "German", "es": "Spanish", "th": "Thai",
        }.get(self.target_lang, self.target_lang.upper())
        system_prompt = (
            f"You are a professional game localization expert for a {lang_label} RPG game. "
            f"Given a list of terms, for each term provide: "
            f"(1) 'type': one of character, location, item, skill, or noun; "
            f"(2) 'translation': the best {tgt_label} translation or phonetic adaptation; "
            f"(3) 'notes': brief context such as role, relationship, or description (leave empty string if unknown). "
            f"Respond ONLY with a valid JSON object in this exact format: "
            f'{{"TermName": {{"type": "character", "translation": "...", "notes": "..."}}, ...}}. '
            f"Do not add any text outside the JSON object."
        )
        user_prompt = "Terms:\n" + "\n".join(f"- {t}" for t in terms)

        raw = ""
        try:
            raw = self.engine.complete(system_prompt, user_prompt)
            # Model sometimes returns multiple JSON objects — merge them into one
            # First try parsing the whole response as a single object
            merged: dict = {}
            single = re.search(r"\{.*\}", raw, re.DOTALL)
            if single:
                try:
                    merged = json.loads(single.group())
                except json.JSONDecodeError:
                    # Fall back: find all top-level {...} blocks and merge
                    for block in re.finditer(r"\{[^{}]+\}", raw, re.DOTALL):
                        try:
                            merged.update(json.loads(block.group()))
                        except json.JSONDecodeError:
                            pass
            if not merged:
                raise ValueError("No JSON object found in LLM response.")
            # Normalise: ensure every value is a dict with required keys
            result: dict[str, dict] = {}
            for term, info in merged.items():
                if isinstance(info, dict):
                    result[term] = {
                        "type": info.get("type", ""),
                        "translation": info.get("translation", term),
                        "notes": info.get("notes", ""),
                    }
                else:
                    result[term] = {"type": "", "translation": str(info), "notes": ""}
            return result
        except Exception as exc:
            logger.error("Glossary LLM parse error: %s | raw=%s", exc, raw[:200])
            return {t: {"type": "", "translation": t, "notes": ""} for t in terms}
