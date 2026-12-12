"""Static checks on the Power BI semantic model (no Power BI Desktop needed).

These catch the mistakes most likely when a model is written as text: a DAX
reference to a column or measure that does not exist, a column that does not match
the CSV it loads, an unbalanced bracket, or a relationship pointing at nothing.
They do NOT prove the DAX evaluates correctly; test_powerbi_parity.py checks the
numbers, and the model should still be opened in Power BI Desktop for a final check.
"""

import re

import pandas as pd
import pytest

import powerbi_model as pm

KNOWN_FUNCTIONS = {
    "SUM", "SUMX", "DIVIDE", "RELATED", "CALCULATE", "DATEADD", "DATESINPERIOD", "MAX",
    "IF", "NOT", "ISBLANK", "SWITCH", "SELECTEDVALUE", "FILTER", "ALLSELECTED", "COUNTROWS",
    "DATATABLE", "ROW", "HASONEVALUE",
}
DAX_KEYWORDS = {"VAR", "RETURN", "DAY", "STRING", "INTEGER"}

TABLES = pm.load_tables()
MEASURES = {m.name: (t.name, m) for t in TABLES.values() for m in t.measures.values()}
CALC_TABLES = {n for n, t in TABLES.items() if t.partition_kind == "calculated"}


def strip_literals(dax: str) -> str:
    return re.sub(r'"(?:[^"]|"")*"', '""', dax)


def references(dax: str):
    """Yield ('column', table, column) and ('measure', None, name) from a DAX expression."""
    text = strip_literals(dax)
    for table, col in re.findall(r"((?:'[^']+')|(?:\b[A-Za-z_]\w*))\[([^\]]+)\]", text):
        yield "column", pm.unquote(table), col
    for name in re.findall(r"(?<![\w'])\[([^\]]+)\]", text):
        yield "measure", None, name


def test_expected_objects_exist():
    assert {"dim_date", "dim_line", "dim_shift", "fact_production", "_Measures"} <= set(TABLES)
    assert len(MEASURES) >= 30
    for name in ("Availability", "Performance", "Quality", "OEE", "OEE Prior Week", "Loss Waterfall (h)"):
        assert name in MEASURES


def test_measure_names_unique_across_model():
    names = [m.name for t in TABLES.values() for m in t.measures.values()]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("name", sorted(MEASURES))
def test_dax_references_resolve(name):
    _, measure = MEASURES[name]
    for kind, table, target in references(measure.expression):
        if kind == "column":
            assert table in TABLES, f"{name}: unknown table {table!r}"
            t = TABLES[table]
            assert target in t.columns or target in t.measures, f"{name}: {table}[{target}] not found"
        else:
            assert target in MEASURES, f"{name}: unknown measure [{target}]"


@pytest.mark.parametrize("name", sorted(MEASURES))
def test_dax_is_balanced_and_uses_known_functions(name):
    expr = MEASURES[name][1].expression
    text = strip_literals(expr)
    for open_, close in ("()", "[]", "{}"):
        assert text.count(open_) == text.count(close), f"{name}: unbalanced {open_}{close}"
    assert expr.count('"') % 2 == 0
    funcs = set(re.findall(r"\b([A-Z][A-Z0-9]*)\s*\(", text))
    assert funcs <= KNOWN_FUNCTIONS, f"{name}: unvetted functions {funcs - KNOWN_FUNCTIONS}"
    if "VAR " in text:
        assert "RETURN" in text, f"{name}: VAR without RETURN"


def test_every_measure_is_formatted_and_foldered():
    for name, (_, m) in MEASURES.items():
        assert m.props.get("formatString"), name
        assert m.props.get("displayFolder"), name


def test_relationships_point_at_real_columns():
    rels = pm.load_relationships()
    assert len(rels) == 14
    for ft, fc, tt, tc in rels:
        assert fc in TABLES[ft].columns, f"{ft}.{fc}"
        assert tc in TABLES[tt].columns, f"{tt}.{tc}"
        assert "isKey" in TABLES[tt].columns[tc].flags, f"{tt}.{tc} (one side) should be a key"
        assert ft.startswith("fact_") and tt.startswith("dim_"), "relationships run fact -> dimension"


def test_every_fact_has_a_date_relationship_and_hidden_keys():
    rels = pm.load_relationships()
    for fact in (t for t in TABLES if t.startswith("fact_")):
        assert any(r[0] == fact and r[2] == "dim_date" for r in rels), fact
        for fc in (r[1] for r in rels if r[0] == fact):
            assert "isHidden" in TABLES[fact].columns[fc].flags, f"{fact}.{fc} should be hidden"


def test_date_table_is_marked_and_has_a_key():
    t = TABLES["dim_date"]
    assert "Time" in (pm.MODEL_DIR / "tables" / "dim_date.tmdl").read_text(encoding="utf-8")
    assert "isKey" in t.columns["Date"].flags


@pytest.mark.parametrize("table", [n for n, t in TABLES.items() if t.partition_kind == "m"])
def test_columns_match_the_csv_they_load(table):
    t = TABLES[table]
    csv = pm.DATA_DIR / f"{table}.csv"
    assert csv.exists(), csv
    header = list(pd.read_csv(csv, nrows=0).columns)
    sources = [c.props["sourceColumn"] for c in t.columns.values()]
    assert sources == header, f"{table}: model columns {sources} != CSV header {header}"
    assert f'DataFolder & "{table}.csv"' in t.partition_source
    typed = re.findall(r'\{"(\w+)",', t.partition_source)
    assert typed == header, f"{table}: Table.TransformColumnTypes list does not match the CSV"


def test_sort_by_columns_exist():
    for t in TABLES.values():
        for c in t.columns.values():
            target = c.props.get("sortByColumn")
            if target:
                assert pm.unquote(target) in t.columns, f"{t.name}.{c.name} sorts by missing {target}"


def test_data_folder_parameter_exists_and_is_a_placeholder():
    text = (pm.MODEL_DIR / "expressions.tmdl").read_text(encoding="utf-8")
    assert text.startswith("expression DataFolder =")
    assert "IsParameterQuery=true" in text
    assert "C:\\Users\\" not in text, "do not commit a personal absolute path"


def test_calculated_tables_have_sources():
    assert CALC_TABLES == {"_Measures", "loss_stage"}
    assert "DATATABLE" in TABLES["loss_stage"].partition_source


def test_no_tab_space_mixing_in_tmdl():
    for path in pm.MODEL_DIR.rglob("*.tmdl"):
        for n, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
            indent = line[: len(line) - len(line.lstrip())]
            assert " " not in indent, f"{path.name}:{n} indents with spaces"
