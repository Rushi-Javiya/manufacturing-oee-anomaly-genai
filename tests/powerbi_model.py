"""Minimal reader for the TMDL semantic model, shared by the Power BI tests."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PBIP_DIR = ROOT / "powerbi"
MODEL_DIR = PBIP_DIR / "OEE_Dashboard.SemanticModel" / "definition"
REPORT_DIR = PBIP_DIR / "OEE_Dashboard.Report" / "definition"
DATA_DIR = PBIP_DIR / "data"


def unquote(name: str) -> str:
    name = name.strip()
    return name[1:-1].replace("''", "'") if name.startswith("'") and name.endswith("'") else name


@dataclass
class Column:
    name: str
    props: dict[str, str] = field(default_factory=dict)
    flags: set[str] = field(default_factory=set)


@dataclass
class Measure:
    name: str
    expression: str
    props: dict[str, str] = field(default_factory=dict)


@dataclass
class Table:
    name: str
    columns: dict[str, Column] = field(default_factory=dict)
    measures: dict[str, Measure] = field(default_factory=dict)
    partition_kind: str = ""
    partition_source: str = ""


def parse_table(path: Path) -> Table:
    lines = path.read_text(encoding="utf-8").split("\n")
    table = Table(unquote(lines[0].removeprefix("table ")))
    i = 1
    while i < len(lines):
        line = lines[i]
        if line.startswith("\tcolumn "):
            col = Column(unquote(line.removeprefix("\tcolumn ")))
            i += 1
            while i < len(lines) and lines[i].startswith("\t\t"):
                body = lines[i].strip()
                if ": " in body:
                    k, v = body.split(": ", 1)
                    col.props[k] = v
                else:
                    col.flags.add(body)
                i += 1
            table.columns[col.name] = col
        elif line.startswith("\tmeasure "):
            head = line.removeprefix("\tmeasure ")
            name, _, rest = head.partition(" =")
            expr = [rest.strip()] if rest.strip() else []
            i += 1
            while i < len(lines) and lines[i].startswith("\t\t\t"):
                expr.append(lines[i][3:])
                i += 1
            m = Measure(unquote(name), "\n".join(expr))
            while i < len(lines) and lines[i].startswith("\t\t"):
                k, _, v = lines[i].strip().partition(": ")
                m.props[k] = v
                i += 1
            table.measures[m.name] = m
        elif line.startswith("\tpartition "):
            head = line.removeprefix("\tpartition ")
            table.partition_kind = head.rsplit(" = ", 1)[1].strip()
            i += 1
            src: list[str] = []
            while i < len(lines) and lines[i].startswith("\t\t"):
                body = lines[i]
                if body.startswith("\t\tsource ="):
                    first = body.split("=", 1)[1].strip()
                    if first:
                        src.append(first)
                    i += 1
                    while i < len(lines) and lines[i].startswith("\t\t\t"):
                        src.append(lines[i][3:])
                        i += 1
                    continue
                i += 1
            table.partition_source = "\n".join(src)
        else:
            i += 1
    return table


def load_tables() -> dict[str, Table]:
    return {t.name: t for t in (parse_table(p) for p in sorted((MODEL_DIR / "tables").glob("*.tmdl")))}


def load_relationships() -> list[tuple[str, str, str, str]]:
    text = (MODEL_DIR / "relationships.tmdl").read_text(encoding="utf-8")
    pair = re.compile(r"^\t(fromColumn|toColumn): (.+?)\.('(?:[^']|'')+'|\S+)$", re.M)
    refs = {k: [] for k in ("fromColumn", "toColumn")}
    for kind, table, col in pair.findall(text):
        refs[kind].append((unquote(table), unquote(col)))
    return [(f[0], f[1], t[0], t[1]) for f, t in zip(refs["fromColumn"], refs["toColumn"])]
