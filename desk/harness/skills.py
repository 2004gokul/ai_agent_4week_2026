"""Progressive-disclosure skill loader (skills/*/SKILL.md) and AGENTS.md reader."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SkillMeta:
    name: str
    description: str
    path: Path


class SkillsLoader:
    """Discovers modular skill folders dynamically; deleting a folder removes the capability."""

    def __init__(self, skills_dir: Path, agents_md_path: Path | None = None) -> None:
        self.skills_dir = skills_dir
        self.agents_md_path = agents_md_path

    def load_agents_rules(self) -> str:
        if self.agents_md_path and self.agents_md_path.exists():
            return self.agents_md_path.read_text(encoding="utf-8")
        return ""

    def list_skills(self) -> list[SkillMeta]:
        if not self.skills_dir.exists():
            return []
        found: list[SkillMeta] = []
        for skill_file in sorted(self.skills_dir.glob("*/SKILL.md")):
            raw = skill_file.read_text(encoding="utf-8")
            name = skill_file.parent.name
            desc = ""
            fm = re.match(r"^---\s*\n(.*?)\n---", raw, re.DOTALL)
            if fm:
                for line in fm.group(1).splitlines():
                    if line.startswith("name:"):
                        name = line.split(":", 1)[1].strip()
                    elif line.startswith("description:"):
                        desc = line.split(":", 1)[1].strip()
            found.append(SkillMeta(name=name, description=desc, path=skill_file))
        return found

    def load_skill_body(self, skill_name: str) -> str:
        for meta in self.list_skills():
            if meta.name == skill_name:
                return meta.path.read_text(encoding="utf-8")
        raise KeyError(f"Skill '{skill_name}' not installed.")
