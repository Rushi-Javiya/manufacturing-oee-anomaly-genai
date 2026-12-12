"""Validate the Power BI project's JSON files against Microsoft's published schemas.

    pip install jsonschema referencing
    python scripts/validate_pbip.py

Covers the .pbip, .pbir, .pbism, .platform files and every PBIR page/visual/report
file. Schemas are downloaded from github.com/microsoft/json-schemas on first use and
cached in .cache/pbip-schemas. Needs internet access once; the pytest suite does not.

This checks the *structure* of the files. It cannot tell you the report renders as
intended: open powerbi/OEE_Dashboard.pbip in Power BI Desktop for that.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

from jsonschema import Draft7Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT7

ROOT = Path(__file__).resolve().parents[1]
PBIP_DIR = ROOT / "powerbi"
CACHE = ROOT / ".cache" / "pbip-schemas"
PREFIX = "https://developer.microsoft.com/json-schemas/"
RAW = "https://raw.githubusercontent.com/microsoft/json-schemas/main/"
SUFFIXES = {".json", ".pbir", ".pbism", ".pbip"}


def schema_text(uri: str) -> str:
    rel = uri.removeprefix(PREFIX).split("#")[0]
    cached = CACHE / rel
    if not cached.exists():
        cached.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(RAW + rel, timeout=30) as resp:
            cached.write_text(resp.read().decode("utf-8"), encoding="utf-8")
    return cached.read_text(encoding="utf-8")


def retrieve(uri: str) -> Resource:
    return Resource.from_contents(json.loads(schema_text(uri)), default_specification=DRAFT7)


def project_files() -> list[Path]:
    skip = {"data", ".pbi"}
    return sorted(
        p
        for p in PBIP_DIR.rglob("*")
        if p.is_file()
        and (p.suffix in SUFFIXES or p.name == ".platform")
        and not skip & set(p.relative_to(PBIP_DIR).parts)
        and p.name != ".gitignore"
    )


def main() -> int:
    registry = Registry(retrieve=retrieve)
    problems = 0
    files = project_files()
    for path in files:
        doc = json.loads(path.read_text(encoding="utf-8"))
        uri = doc.get("$schema")
        rel = path.relative_to(PBIP_DIR)
        if not uri:
            print(f"skip  {rel} (no $schema)")
            continue
        schema = json.loads(schema_text(uri))
        errors = sorted(Draft7Validator(schema, registry=registry).iter_errors(doc), key=lambda e: list(e.path))
        if errors:
            problems += 1
            print(f"FAIL  {rel}")
            for e in errors[:5]:
                print(f"      {'/'.join(map(str, e.path))}: {e.message[:200]}")
        else:
            print(f"ok    {rel}")
    print(f"\n{len(files)} files checked, {problems} with problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
