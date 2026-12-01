# Meridian Desk — Engineering & "Break It" Lab Notes

> Living lab notebook recording "Done When" verification, metrics, and "Break It" experiment outputs across Challenges 01 through 15.

---

## Phase 0: Repository & Seed Data Setup
- **Build Summary:** Created repo blueprint (`.env.example`, `.gitignore`, `pyproject.toml`, `requirements.txt`, `README.md`, `NOTES.md`, `ARCHITECTURE.md`) and deterministic seed generator (`seed/generate_seed.py`).
- **Verification:** Generated 200 catalog SKUs (including `MS-VLV-0200`), 500 SQLite orders (including `MS-10422` and delayed `Apex Industries` orders), exact 10 planted pricing mismatches in `seed/anomaly_key.json`, 12 Markdown policy docs (3 tables + contradicting `returns_2024.md` vs `returns_2026.md`), and 30 messy/multi-intent customer emails.
