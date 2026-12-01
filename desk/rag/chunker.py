"""Structure-aware Markdown chunker preserving whole tables and metadata headers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "root"


@dataclass
class StructuredChunk:
    chunk_id: str
    source: str
    title: str
    section: str
    effective_date: str
    supersedes: str | None
    text: str
    raw_text: str
    has_table: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "source": self.source,
            "title": self.title,
            "section": self.section,
            "effective_date": self.effective_date,
            "supersedes": self.supersedes,
            "text": self.text,
            "raw_text": self.raw_text,
            "has_table": self.has_table,
        }


def parse_markdown_policy(path: Path) -> list[StructuredChunk]:
    """Split a Markdown policy file by headings, keeping tables intact and prepending metadata."""
    content = path.read_text(encoding="utf-8")
    lines = content.splitlines()

    title = path.stem.replace("_", " ").title()
    effective_date = "1970-01-01"
    supersedes: str | None = None

    for line in lines[:12]:
        if line.startswith("# "):
            title = line[2:].strip()
        m_eff = re.search(r"\*\*Effective Date:\*\*\s*(\d{4}-\d{2}-\d{2})", line)
        if m_eff:
            effective_date = m_eff.group(1)
        m_sup = re.search(r"\*\*Supersedes:\*\*\s*([^\s(]+)", line)
        if m_sup:
            supersedes = m_sup.group(1).strip()

    sections: list[tuple[str, list[str]]] = []
    cur_section = "Overview"
    cur_lines: list[str] = []

    for line in lines:
        if re.match(r"^#{1,3}\s+", line):
            if cur_lines and any(l.strip() for l in cur_lines):
                sections.append((cur_section, cur_lines))
            cur_section = re.sub(r"^#{1,3}\s+", "", line).strip()
            cur_lines = [line]
        else:
            cur_lines.append(line)
    if cur_lines and any(l.strip() for l in cur_lines):
        sections.append((cur_section, cur_lines))

    chunks: list[StructuredChunk] = []
    seen_ids: set[str] = set()
    for sec_name, sec_lines in sections:
        body = "\n".join(sec_lines).strip()
        if not body:
            continue
        # Skip header-only title block if only metadata lines follow, or keep as overview if informative
        slug = _slugify(sec_name)
        cid = f"{path.name}#{slug}"
        if cid in seen_ids:
            suffix = 2
            while f"{cid}-{suffix}" in seen_ids:
                suffix += 1
            cid = f"{cid}-{suffix}"
        seen_ids.add(cid)

        header = f"[Title: {title} | Section: {sec_name} | Effective: {effective_date}"
        if supersedes:
            header += f" | Supersedes: {supersedes}"
        header += "]"

        has_table = "|---" in body
        chunks.append(
            StructuredChunk(
                chunk_id=cid,
                source=path.name,
                title=title,
                section=sec_name,
                effective_date=effective_date,
                supersedes=supersedes,
                text=f"{header}\n{body}",
                raw_text=body,
                has_table=has_table,
            )
        )
    return chunks


def load_all_structured_chunks(policies_dir: Path) -> list[StructuredChunk]:
    chunks: list[StructuredChunk] = []
    for p in sorted(policies_dir.glob("*.md")):
        chunks.extend(parse_markdown_policy(p))
    return chunks
