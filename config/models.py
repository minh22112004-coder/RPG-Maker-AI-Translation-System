"""
config/models.py
----------------
Pydantic models for type-safe configuration loading from ``settings.yaml``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator


class EngineConfig(BaseModel):
    """Inference engine configuration."""

    provider: Literal["ollama", "vllm", "openai"] = "ollama"
    base_url: str = "http://localhost:11434"
    model: str = "llama3:8b"
    timeout: float = 120.0
    temperature: float = 0.2
    max_tokens: int = 2048
    api_key: str = ""


class TranslationConfig(BaseModel):
    """Translation behaviour configuration."""

    source_lang: str = "ja"
    target_lang: str = "vi"
    batch_size: int = Field(10, ge=1, le=100)
    max_batch_chars: int = Field(3000, ge=100)
    max_retries: int = Field(3, ge=1, le=10)
    request_delay: float = Field(0.1, ge=0.0)
    async_concurrency: int = Field(4, ge=1)
    length_ratio: float = Field(1.3, ge=1.0)


class PathsConfig(BaseModel):
    """File and directory path configuration."""

    data_folder: str = ""
    file_pattern: str = "Map*.json"
    output_folder: str = ""
    glossary_file: str = "config/glossary.json"
    log_file: str = "logs/translate.log"
    start_file: str = ""
    end_file: str = ""


class ScannerConfig(BaseModel):
    """Pre-scan and glossary configuration."""

    enabled: bool = True
    min_occurrences: int = Field(3, ge=1)
    chunk_size: int = Field(30, ge=1)
    rebuild_if_exists: bool = False


class LoggingConfig(BaseModel):
    """Logging configuration."""

    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class AppSettings(BaseModel):
    """Root application settings assembled from ``config/settings.yaml``."""

    engine: EngineConfig = Field(default_factory=EngineConfig)
    translation: TranslationConfig = Field(default_factory=TranslationConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    scanner: ScannerConfig = Field(default_factory=ScannerConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)

    # Convenience properties so callers can write ``cfg.source_lang`` instead
    # of ``cfg.translation.source_lang``.
    @property
    def source_lang(self) -> str:
        return self.translation.source_lang

    @property
    def target_lang(self) -> str:
        return self.translation.target_lang

    @property
    def batch_size(self) -> int:
        return self.translation.batch_size

    @property
    def max_batch_chars(self) -> int:
        return self.translation.max_batch_chars

    @property
    def max_retries(self) -> int:
        return self.translation.max_retries

    @property
    def request_delay(self) -> float:
        return self.translation.request_delay

    @property
    def length_ratio(self) -> float:
        return self.translation.length_ratio

    @classmethod
    def from_yaml(cls, path: str | Path = "config/settings.yaml") -> "AppSettings":
        """Load and validate settings from a YAML file.

        Environment variable overrides (takes precedence over YAML):
          DATA_FOLDER      → paths.data_folder
          ENGINE_BASE_URL  → engine.base_url
          SOURCE_LANG      → translation.source_lang
          TARGET_LANG      → translation.target_lang

        Args:
            path: Path to the YAML configuration file.

        Returns:
            Validated ``AppSettings`` instance.

        Raises:
            FileNotFoundError: If *path* does not exist.
            pydantic.ValidationError: If the YAML content fails validation.
        """
        import os
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"Config file not found: {p}")
        with p.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        # Apply environment variable overrides
        if data_folder := os.environ.get("DATA_FOLDER"):
            raw.setdefault("paths", {})["data_folder"] = data_folder
        if output_folder := os.environ.get("OUTPUT_FOLDER"):
            raw.setdefault("paths", {})["output_folder"] = output_folder
        if base_url := os.environ.get("ENGINE_BASE_URL"):
            raw.setdefault("engine", {})["base_url"] = base_url
        if source_lang := os.environ.get("SOURCE_LANG"):
            raw.setdefault("translation", {})["source_lang"] = source_lang
        if target_lang := os.environ.get("TARGET_LANG"):
            raw.setdefault("translation", {})["target_lang"] = target_lang
        return cls.model_validate(raw)
