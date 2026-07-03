"""
translators/rpgmaker.py
-----------------------
RPG Maker-aware translator.

This module integrates the original ``RPG_Game_Translate.py`` preprocessing /
postprocessing logic (Escape Code protection, language detection, batch
splitting) and replaces the Google/Argos back-end with the pluggable
``BaseInferenceEngine`` (Ollama / vLLM / OpenAI).

Key responsibilities
~~~~~~~~~~~~~~~~~~~~
* Protect RPG Maker Escape Codes (``\\n``, ``\\c[N]``, ``\\i[N]``, ``\\v[N]``,
  ``\\{``, ``\\}``, ``<…>`` HTML-like tags) so the LLM never corrupts them.
* Detect source language (Japanese / English) and skip irrelevant strings.
* Translate individual texts or whole batches with retry logic.
* Inject the glossary into every system prompt.
"""

import asyncio
import logging
import re
import time
from typing import Any

from core.base import BaseInferenceEngine, BaseTranslator

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Separator used when joining multiple strings into one LLM request.
_BATCH_SEP = "\n<<<SEP>>>\n"

_NOTE_RE = re.compile(
    r"(\n|\r\n?)(\s*)(Note|Translation|Translator|\(Note)[:\s].*$",
    re.IGNORECASE | re.DOTALL,
)

# Also strip inline bracketed commentary like [Translation: ...]
_BRACKET_NOTE_RE = re.compile(
    r"\s*[\[\(]\s*(?:Note|Translation|Translator)[:\s][^\]\)]*[\]\)]",
    re.IGNORECASE,
)


def _strip_model_commentary(text: str) -> str:
    """Remove 'Note: ...' / 'Translation: ...' suffixes that some models append."""
    # Remove trailing note blocks (newline-prefixed)
    text = _NOTE_RE.sub("", text)
    # Remove inline bracketed notes like (Note: ...) or [Translation: ...]
    text = _BRACKET_NOTE_RE.sub("", text)
    # Remove leading label like "Translation: " on first line
    text = re.sub(r"^(Translation|Translated):\s*", "", text, flags=re.IGNORECASE)
    return text.strip()


# Maximum number of items per LLM batch call.
_DEFAULT_BATCH_SIZE = 10

# Maximum characters per LLM batch call.
_DEFAULT_MAX_BATCH_CHARS = 3000

# How many times to retry a single translation on format errors.
_DEFAULT_MAX_RETRIES = 3

# ---------------------------------------------------------------------------
# Language detection helpers (ported from RPG_Game_Translate.py)
# ---------------------------------------------------------------------------

_JAPANESE_RATIO = 0.05
_ENGLISH_RATIO = 0.92


def _is_japanese(text: str) -> bool:
    """Return True if *text* contains enough Japanese characters.

    Args:
        text: Input string to test.

    Returns:
        True if the Japanese character ratio meets the threshold.
    """
    chars = [c for c in text if c.strip()]
    if not chars:
        return False
    jp = sum(
        1
        for c in chars
        if "\u3040" <= c <= "\u9fff" or "\uff00" <= c <= "\uffef"
    )
    return jp / len(chars) >= _JAPANESE_RATIO


def _is_english(text: str) -> bool:
    """Return True if *text* looks predominantly English (ASCII letters).

    Args:
        text: Input string to test.

    Returns:
        True if the ASCII letter ratio meets the threshold.
    """
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 2:
        return False
    ascii_count = sum(1 for c in letters if ord(c) < 128)
    return ascii_count / len(letters) > _ENGLISH_RATIO


# ---------------------------------------------------------------------------
# Escape Code protection helpers (ported & extended)
# ---------------------------------------------------------------------------

# Matches HTML-like tags such as <b>, </b>, <color=#fff>
_TAG_RE = re.compile(r"<[^>]+>")

# Matches RPG Maker escape codes:
#   Single-letter : \C[N], \I[N], \V[N], \N[N], \G, \{, \}, \., \|, \!, \<, \>, \^
#   Two-letter    : \PX[N], \PY[N], \FS[N]  (MV/MZ position & font-size codes)
#   Name-bracket  : \NC<Name>, \N<Name>  (plugin name display codes)
_ESCAPE_RE = re.compile(
    r"\\[a-zA-Z]{1,2}\[\d+\]"   # \px[150], \c[2], \i[N]
    r"|\\[a-zA-Z]{1,2}<[^>]+>"  # \nc<Name>, \n<Name>  (plugin name codes)
    r"|\\[a-zA-Z]"              # \G, \W, \n, \{ etc.
    r"|\\\{"                    # \{  (explicit, before generic)
    r"|\\[nN{}\.\|\^!<>]"       # various single-char escapes
)

# Matches 3+ consecutive identical letters — marks untranslatable sound effects
# like Kyaaaah!, ahhhh..., Hahaha (repeated vowels/consonants).
_SOUND_EFFECT_RUN_RE = re.compile(r'([A-Za-z])\1\1')


def _is_sound_effect(text: str) -> bool:
    """Return True if *text* is an untranslatable onomatopoeia/exclamation.

    Detects strings like ``Kyaaaah!``, ``ahhhh...``, ``Hahaha`` by checking
    whether any word contains a run of 3+ identical consecutive letters.
    """
    words = re.findall(r'[A-Za-z]+', text)
    return bool(words) and any(_SOUND_EFFECT_RUN_RE.search(w) for w in words)


# Splits on \n that is NOT part of an escape code like \nc<Name> or \N[1].
# Negative lookahead: \n followed by a letter then < or [ is an escape code.
_NEWLINE_SPLIT_RE = re.compile(r'\\n(?![a-zA-Z][\[<])')

# Strips the "[Name] " hint added by preprocess_escape_codes from a translated line.
_HINT_PREFIX_RE = re.compile(r'^\[.*?\]\s*')


def _visible_len(text: str) -> int:
    """Return visible character count of *text* after stripping escape codes and tags."""
    t = _ESCAPE_RE.sub("", text)
    t = _TAG_RE.sub("", t)
    t = t.replace("\\n", "").strip()
    return len(t)

# Matches only position/font/display codes that PRECEDE the name tag.
# e.g. \px[150], \py[100], \fs[20], \{ — NOT \nc<Name>.
_LINE_PREFIX_RE = re.compile(
    r"^(?:"
    r"\\[a-zA-Z]{1,2}\[\d+\]"   # \px[N], \py[N], \fs[N], \i[N]
    r"|\\\{"                    # \{
    r"|\\[a-zA-Z](?![cC]<)"     # single-letter codes, but NOT \nc or \Nc
    r"|<[^>]+>"                  # HTML-like tags
    r")+"
)

# Matches \nc<Name> or \Nc<Name> or \N[N] character-name tags.
_NAME_CODE_RE = re.compile(r"\\[nN][cC]?<([^>]+)>")


def preprocess_escape_codes(raw: str) -> tuple[str, dict]:
    """Strip position/font escape codes; keep character-name visible as context.

    Per line (split on bare ``\\n``):
    - Position codes (``\\px[N]``, ``\\{``, etc.) are saved as per-line
      prefixes and prepended back after translation.
    - ``\\nc<Name>`` is saved separately and visible to the LLM as ``Name: ``
      so the LLM has dialogue context and is more likely to translate short
      lines.  The original code is restored in postprocess.
    - All remaining inline escape codes are stripped entirely.

    Args:
        raw: Original RPG Maker text string (may contain ``\\n`` line breaks).

    Returns:
        A 2-tuple of:
        - ``work``: plain text with ``\\n`` markers and ``Name: `` hints.
        - ``placeholders``: dict with ``"__prefixes__"`` and ``"__names__"``
          lists, one entry per logical line.
    """
    segments = _NEWLINE_SPLIT_RE.split(raw)
    prefixes: list[str] = []
    name_codes: list[str] = []   # original \nc<Name> per line
    clean_segs: list[str] = []

    for seg in segments:
        # ── 1. Extract position/font prefix codes ─────────────────────────
        m = _LINE_PREFIX_RE.match(seg)
        if m:
            prefixes.append(m.group(0))
            seg = seg[m.end():]
        else:
            prefixes.append("")

        # ── 2. Extract \nc<Name> and expose it as "[Name] " to the LLM ────
        # Use bracket format so the LLM treats it as a tag and won't translate it.
        nm = _NAME_CODE_RE.match(seg)
        if nm:
            name_codes.append(nm.group(0))         # e.g. \nc<Thug 2>
            visible_name = "[" + nm.group(1) + "] "  # e.g. "[Thug 2] "
            seg = visible_name + seg[nm.end():]     # prefix readable name
        else:
            name_codes.append("")

        # ── 3. Strip ALL remaining inline escape codes ────────────────────
        seg = _ESCAPE_RE.sub("", seg)
        seg = _TAG_RE.sub("", seg)
        clean_segs.append(seg)

    work = "\\n".join(clean_segs)
    return work, {"__prefixes__": prefixes, "__names__": name_codes}


def postprocess_escape_codes(
    result: str,
    raw: str,
    placeholders: dict,
) -> str:
    """Restore per-line position codes and character-name escape codes.

    Strips the ``Name: `` hint added by :func:`preprocess_escape_codes` from
    each translated line, then prepends the original position prefix and
    ``\\nc<Name>`` code.

    Args:
        result: LLM-translated string.
        raw: Original source string (returned on empty result).
        placeholders: Mapping built by :func:`preprocess_escape_codes`.

    Returns:
        Final translated string with per-line leading codes restored.
    """
    if not result:
        return raw
    prefixes: list[str] = placeholders.get("__prefixes__", [])
    names: list[str] = placeholders.get("__names__", [])
    if not prefixes and not names:
        return result

    lines = result.split("\\n")
    n = max(len(prefixes), len(names))
    while len(lines) < n:
        lines.append("")
    # Pad prefix/name lists to match actual line count
    while len(prefixes) < n:
        prefixes.append("")
    while len(names) < n:
        names.append("")

    out_lines: list[str] = []
    for i, ln in enumerate(lines[:n]):
        # Strip "[Name] " hint that was added for LLM context
        if names[i]:
            ln = _HINT_PREFIX_RE.sub('', ln)
        out_lines.append(prefixes[i] + names[i] + ln)
    return "\\n".join(out_lines)


# ---------------------------------------------------------------------------
# Main translator class
# ---------------------------------------------------------------------------

class RPGMakerTranslator(BaseTranslator):
    """Translates RPG Maker JSON files using a local LLM inference engine.

    Integrates:
    * Escape Code protection from the original ``RPG_Game_Translate.py``.
    * Glossary injection into system prompts.
    * Batch processing with retry logic.
    * Async parallel translation for vLLM / concurrent-capable backends.

    Args:
        config: Application settings (``AppSettings`` instance).
        engine: Inference engine to use for LLM calls.
    """

    # ISO 639-1 → full language name for LLM prompts
    _LANG_NAMES: dict[str, str] = {
        "ja": "Japanese", "en": "English", "vi": "Vietnamese",
        "zh": "Chinese", "ko": "Korean", "fr": "French",
        "de": "German", "es": "Spanish", "pt": "Portuguese",
        "ru": "Russian", "it": "Italian", "th": "Thai",
    }

    def __init__(self, config: Any, engine: BaseInferenceEngine) -> None:
        super().__init__(config, engine)
        self._glossary: dict[str, str] = {}
        self.source_lang: str = getattr(config, "source_lang", "ja")
        self.target_lang: str = getattr(config, "target_lang", "vi")
        self.batch_size: int = getattr(config, "batch_size", _DEFAULT_BATCH_SIZE)
        self.max_batch_chars: int = getattr(config, "max_batch_chars", _DEFAULT_MAX_BATCH_CHARS)
        self.max_retries: int = getattr(config, "max_retries", _DEFAULT_MAX_RETRIES)
        self.request_delay: float = getattr(config, "request_delay", 0.1)
        self.length_ratio: float = getattr(config, "length_ratio", 1.3)

    # ------------------------------------------------------------------
    # Glossary management
    # ------------------------------------------------------------------

    def set_glossary(self, glossary: dict) -> None:
        """Attach a glossary dict to be injected into every translation prompt.

        Args:
            glossary: Mapping of source term → {type, translation, notes} or plain string.
        """
        self._glossary = glossary
        logger.debug("Glossary updated: %d entries.", len(glossary))

    def _build_system_prompt(self) -> str:
        """Build the system prompt, optionally embedding the current glossary.

        Returns:
            System prompt string for the LLM.
        """
        src_name = self._LANG_NAMES.get(self.source_lang, self.source_lang.upper())
        tgt_name = self._LANG_NAMES.get(self.target_lang, self.target_lang.upper())
        base = (
            f"You are a professional game localizer. "
            f"Translate the following {src_name} game text to {tgt_name}. "
            f"Rules:\n"
            f"1. Output ONLY the translated text. No notes, no explanations, no labels.\n"
            f"2. Do NOT add 'Note:', 'Translation:', parentheses, or any commentary.\n"
            f"3. Keep \\n line-break markers exactly as-is.\n"
            f"4. If input has multiple lines separated by <<<SEP>>>, output the same number of translations separated by <<<SEP>>>.\n"
            f"5. Keep translations CONCISE — the translated text must not be significantly longer than the original. "
            f"Prefer shorter synonyms and natural contractions. If a phrase can be omitted without losing meaning, omit it."
        )
        if self._glossary:
            lines = []
            for term, info in self._glossary.items():
                if isinstance(info, dict):
                    translation = info.get("translation", term)
                    notes = info.get("notes", "")
                    entry = f"- {term}: {translation}"
                    if notes:
                        entry += f" [{notes}]"
                    lines.append(entry)
                else:
                    lines.append(f"- {term}: {info}")
            gloss_block = "\n".join(lines)
            base += f"\n\nGlossary (strictly follow):\n{gloss_block}"
        return base

    # ------------------------------------------------------------------
    # Length enforcement
    # ------------------------------------------------------------------

    def _shorten_if_needed(self, translated: str, original: str) -> str:
        """If *translated* is significantly longer than *original*, ask the LLM to shorten it.

        Compares visible character counts (escape codes stripped). If the ratio
        exceeds ``self.length_ratio``, sends a single shorten request to the LLM.
        Falls back to returning *translated* as-is if the shorten call fails or
        produces an empty result.
        """
        orig_len = _visible_len(original)
        trans_len = _visible_len(translated)
        if orig_len == 0 or trans_len <= orig_len * self.length_ratio:
            return translated

        target = max(int(orig_len * self.length_ratio), 10)
        logger.debug(
            "Translation too long (%d > %d chars limit). Requesting shorten.",
            trans_len, target,
        )
        shorten_prompt = (
            f"The following game dialogue translation is too long "
            f"(current: {trans_len} chars, max: {target} chars). "
            f"Rewrite it shorter while preserving meaning. "
            f"Output ONLY the shortened text, nothing else:\n{translated}"
        )
        try:
            raw = self.engine.complete("You are a game translation editor.", shorten_prompt)
            shortened = _strip_model_commentary(raw.strip())
            if shortened:
                logger.debug(
                    "Shortened %d → %d chars.", trans_len, _visible_len(shortened)
                )
                return shortened
        except Exception as exc:
            logger.warning("_shorten_if_needed failed: %s", exc)
        return translated

    async def _shorten_if_needed_async(self, translated: str, original: str) -> str:
        """Async variant of :meth:`_shorten_if_needed`."""
        orig_len = _visible_len(original)
        trans_len = _visible_len(translated)
        if orig_len == 0 or trans_len <= orig_len * self.length_ratio:
            return translated

        target = max(int(orig_len * self.length_ratio), 10)
        logger.debug(
            "Translation too long (%d > %d chars limit). Requesting shorten.",
            trans_len, target,
        )
        shorten_prompt = (
            f"The following game dialogue translation is too long "
            f"(current: {trans_len} chars, max: {target} chars). "
            f"Rewrite it shorter while preserving meaning. "
            f"Output ONLY the shortened text, nothing else:\n{translated}"
        )
        try:
            raw = await self.engine.complete_async(
                "You are a game translation editor.", shorten_prompt
            )
            shortened = _strip_model_commentary(raw.strip())
            if shortened:
                return shortened
        except Exception as exc:
            logger.warning("_shorten_if_needed_async failed: %s", exc)
        return translated

    # ------------------------------------------------------------------
    # Source-language detection
    # ------------------------------------------------------------------

    def _is_translatable(self, text: str) -> bool:
        """Return True if *text* is in the configured source language.

        Args:
            text: Candidate string.

        Returns:
            Boolean indicating whether the string should be translated.
        """
        if self.source_lang == "ja":
            return _is_japanese(text)
        return _is_english(text)

    # ------------------------------------------------------------------
    # Single-string translation (with retry)
    # ------------------------------------------------------------------

    def translate(self, text: str, context: dict[str, Any] | None = None) -> str:
        """Translate a single text string.

        Protects Escape Codes, calls the LLM with retry logic, then restores
        all protected tokens.

        Args:
            text: Raw source text.
            context: Optional context dict (currently unused; reserved for future use).

        Returns:
            Translated string, or the original string if translation fails.
        """
        work, placeholders = preprocess_escape_codes(text)
        visible = work.replace("\\n", " ").strip()

        if not visible or not self._is_translatable(visible) or _is_sound_effect(visible):
            return text

        system_prompt = self._build_system_prompt()
        result = text

        for attempt in range(1, self.max_retries + 1):
            try:
                raw_result = self.engine.complete(system_prompt, work)
                cleaned = _strip_model_commentary(raw_result.strip())
                result = postprocess_escape_codes(cleaned, text, placeholders)
                break
            except Exception as exc:
                logger.warning(
                    "translate() attempt %d/%d failed: %s", attempt, self.max_retries, exc
                )
                if attempt < self.max_retries:
                    time.sleep(self.request_delay * attempt)

        return self._shorten_if_needed(result, text)

    # ------------------------------------------------------------------
    # Batch translation (sync)
    # ------------------------------------------------------------------

    def translate_batch(
        self,
        texts: list[str],
        context: dict[str, Any] | None = None,
    ) -> list[str]:
        """Translate a list of strings, grouping them into LLM requests.

        Args:
            texts: List of raw source strings.
            context: Optional shared context dict.

        Returns:
            List of translated strings in the same order as input.
        """
        results = list(texts)  # pre-fill with originals as fallback
        pending = self._build_pending(texts)
        batches = self._build_batches(pending)

        logger.info(
            "translate_batch: %d string(s) → %d batch(es).", len(pending), len(batches)
        )

        for batch in batches:
            translated = self._translate_one_batch(batch)
            for item, trans in zip(batch, translated):
                results[item["orig_idx"]] = trans
            time.sleep(self.request_delay)

        return results

    # ------------------------------------------------------------------
    # Async batch translation
    # ------------------------------------------------------------------

    async def translate_batch_async(
        self,
        texts: list[str],
        context: dict[str, Any] | None = None,
        concurrency: int = 4,
    ) -> list[str]:
        """Async variant of :meth:`translate_batch` using a semaphore for concurrency control.

        Best used with vLLM or other backends that handle parallel requests.

        Args:
            texts: List of raw source strings.
            context: Optional shared context dict.
            concurrency: Max number of simultaneous LLM requests.

        Returns:
            List of translated strings in the same order as input.
        """
        results = list(texts)
        pending = self._build_pending(texts)
        batches = self._build_batches(pending)
        sem = asyncio.Semaphore(concurrency)

        async def _translate_with_sem(batch: list[dict]) -> list[str]:
            async with sem:
                return await self._translate_one_batch_async(batch)

        tasks = [_translate_with_sem(b) for b in batches]
        batch_results = await asyncio.gather(*tasks, return_exceptions=True)

        for batch, translated in zip(batches, batch_results):
            if isinstance(translated, Exception):
                logger.error("Async batch failed: %s", translated)
                continue
            for item, trans in zip(batch, translated):
                results[item["orig_idx"]] = trans

        return results

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _build_pending(self, texts: list[str]) -> list[dict]:
        """Pre-process texts and collect those that need translation.

        Args:
            texts: Raw source strings.

        Returns:
            List of pending-item dicts with keys:
            ``orig_idx``, ``raw``, ``work``, ``placeholders``.
        """
        pending = []
        for idx, text in enumerate(texts):
            work, placeholders = preprocess_escape_codes(text)
            visible = work.replace("\\n", " ").strip()
            if visible and self._is_translatable(visible) and not _is_sound_effect(visible):
                pending.append(
                    {
                        "orig_idx": idx,
                        "raw": text,
                        "work": work,
                        "placeholders": placeholders,
                    }
                )
        return pending

    def _build_batches(self, pending: list[dict]) -> list[list[dict]]:
        """Group pending items into batches respecting size and char limits.

        Args:
            pending: List of pending-item dicts.

        Returns:
            List of batches, each being a list of pending-item dicts.
        """
        batches: list[list[dict]] = []
        cur: list[dict] = []
        cur_chars = 0
        for item in pending:
            wlen = len(item["work"])
            if cur and (
                len(cur) >= self.batch_size
                or cur_chars + wlen > self.max_batch_chars
            ):
                batches.append(cur)
                cur, cur_chars = [], 0
            cur.append(item)
            cur_chars += wlen
        if cur:
            batches.append(cur)
        return batches

    def _translate_one_batch(self, batch: list[dict]) -> list[str]:
        """Send one batch to the LLM (sync) and return translated strings.

        Falls back to individual translation if the batch response cannot be
        parsed into the expected number of parts.

        Args:
            batch: List of pending-item dicts.

        Returns:
            List of translated strings matching the batch order.
        """
        system_prompt = self._build_system_prompt()
        joined = _BATCH_SEP.join(item["work"] for item in batch)

        for attempt in range(1, self.max_retries + 1):
            try:
                raw = self.engine.complete(system_prompt, joined)
                parts = raw.split(_BATCH_SEP.strip())
                if len(parts) == len(batch):
                    return [
                        self._shorten_if_needed(
                            postprocess_escape_codes(
                                _strip_model_commentary(p.strip()),
                                item["raw"], item["placeholders"]
                            ),
                            item["raw"],
                        )
                        for item, p in zip(batch, parts)
                    ]
                logger.warning(
                    "Batch size mismatch (got %d, expected %d), attempt %d/%d.",
                    len(parts),
                    len(batch),
                    attempt,
                    self.max_retries,
                )
            except Exception as exc:
                logger.warning(
                    "_translate_one_batch attempt %d/%d failed: %s",
                    attempt,
                    self.max_retries,
                    exc,
                )
            time.sleep(self.request_delay * attempt)

        # Fallback: translate one by one
        logger.warning("Falling back to individual translation for batch of %d.", len(batch))
        return [self.translate(item["raw"]) for item in batch]

    async def _translate_one_batch_async(self, batch: list[dict]) -> list[str]:
        """Async version of :meth:`_translate_one_batch`.

        Args:
            batch: List of pending-item dicts.

        Returns:
            List of translated strings matching the batch order.
        """
        system_prompt = self._build_system_prompt()
        joined = _BATCH_SEP.join(item["work"] for item in batch)

        for attempt in range(1, self.max_retries + 1):
            try:
                raw = await self.engine.complete_async(system_prompt, joined)
                parts = raw.split(_BATCH_SEP.strip())
                if len(parts) == len(batch):
                    return [
                        await self._shorten_if_needed_async(
                            postprocess_escape_codes(
                                _strip_model_commentary(p.strip()),
                                item["raw"], item["placeholders"]
                            ),
                            item["raw"],
                        )
                        for item, p in zip(batch, parts)
                    ]
            except Exception as exc:
                logger.warning(
                    "_translate_one_batch_async attempt %d/%d: %s",
                    attempt,
                    self.max_retries,
                    exc,
                )
            await asyncio.sleep(self.request_delay * attempt)

        return [self.translate(item["raw"]) for item in batch]
