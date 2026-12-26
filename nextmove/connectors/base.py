"""Common interface for file-based commerce connectors."""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


class ValidationError(ValueError):
    """An input or destination cannot be used for import."""


@dataclass(frozen=True)
class ImportSummary:
    rows_read: dict[str, int]
    rows_loaded: dict[str, int]
    skipped: dict[str, dict[str, int]]


class BaseAdapter(ABC):
    @abstractmethod
    def load(self, files: Mapping[str, bytes], destination: Path) -> ImportSummary:
        """Load named CSVs into a dataset-specific database."""
