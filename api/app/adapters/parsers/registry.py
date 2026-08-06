"""Parser registry: extension → parser (§7.1)."""

from __future__ import annotations

from pathlib import Path

from app.adapters.parsers.pdf import PdfParser
from app.adapters.parsers.text_formats import CsvParser, MarkdownParser, TxtParser, XlsxParser
from app.adapters.parsers.vlm_json import OverrideStore, VlmJsonParser
from app.core.models import ParsedDocument


class ParserRegistry:
    """Chooses a parser by extension and reports what it cannot handle."""

    def __init__(self, overrides: OverrideStore | None = None) -> None:
        self._parsers = [
            VlmJsonParser(overrides),
            MarkdownParser(),
            TxtParser(),
            CsvParser(),
            XlsxParser(),
            PdfParser(),
        ]

    @property
    def supported_extensions(self) -> set[str]:
        return {ext for parser in self._parsers for ext in parser.extensions}

    def for_path(self, path: str | Path):
        suffix = Path(path).suffix.lower()
        for parser in self._parsers:
            if suffix in parser.extensions:
                return parser
        raise ValueError(
            f"no parser for {suffix!r}; supported: {sorted(self.supported_extensions)}"
        )

    def parse(self, path: str | Path) -> ParsedDocument:
        return self.for_path(path).parse(path)
