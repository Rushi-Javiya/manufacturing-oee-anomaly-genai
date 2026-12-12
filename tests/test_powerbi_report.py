"""Offline checks on the PBIR report: every field a visual uses must exist in the model.

(scripts/validate_pbip.py additionally validates each file against Microsoft's JSON
schemas; that needs internet access, so it is not part of the test suite.)
"""

import json

import pytest

import powerbi_model as pm

TABLES = pm.load_tables()
PAGES_DIR = pm.REPORT_DIR / "pages"

ROLES = {
    "card": {"Values"},
    "slicer": {"Values"},
    "lineChart": {"Category", "Series", "Y"},
    "clusteredBarChart": {"Category", "Series", "Y"},
    "clusteredColumnChart": {"Category", "Series", "Y"},
    "lineClusteredColumnComboChart": {"Category", "Series", "Y", "Y2"},
    "waterfallChart": {"Category", "Breakdown", "Y"},
    "pivotTable": {"Rows", "Columns", "Values"},
    "tableEx": {"Values"},
    "textbox": set(),
}
CANVAS = (1280, 720)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def pages():
    order = load(PAGES_DIR / "pages.json")["pageOrder"]
    return [(name, load(PAGES_DIR / name / "page.json")) for name in order]


def visuals(page_name):
    folder = PAGES_DIR / page_name / "visuals"
    return [(p.parent.name, load(p)) for p in sorted(folder.glob("*/visual.json"))]


ALL_VISUALS = [(pn, vn, v) for pn, _ in pages() for vn, v in visuals(pn)]


def projections(visual):
    state = visual["visual"].get("query", {}).get("queryState", {})
    for role, body in state.items():
        for proj in body["projections"]:
            yield role, proj


def test_report_has_three_pages_in_order():
    assert [p["displayName"] for _, p in pages()] == ["Overview", "Loss analysis", "Anomaly alerts"]
    active = load(PAGES_DIR / "pages.json")["activePageName"]
    assert active == pages()[0][0]


def test_page_and_visual_names_match_their_folders():
    for page_name, page in pages():
        assert page["name"] == page_name
        assert (page["width"], page["height"]) == CANVAS
    for page_name, folder, v in ALL_VISUALS:
        assert v["name"] == folder, (page_name, folder)
    names = [folder for _, folder, _ in ALL_VISUALS]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("page_name,folder,v", ALL_VISUALS, ids=[f"{p[:4]}-{f[:6]}" for p, f, _ in ALL_VISUALS])
def test_every_field_exists_in_the_model(page_name, folder, v):
    vtype = v["visual"]["visualType"]
    assert vtype in ROLES, f"untested visual type {vtype}"
    for role, proj in projections(v):
        assert role in ROLES[vtype], f"{vtype} has no role {role}"
        field = proj["field"]
        (kind, body), = field.items()
        entity = body["Expression"]["SourceRef"]["Entity"]
        prop = body["Property"]
        assert entity in TABLES, f"unknown table {entity}"
        if kind == "Measure":
            assert prop in TABLES[entity].measures, f"{entity}[{prop}] is not a measure"
        else:
            assert kind == "Column"
            assert prop in TABLES[entity].columns, f"{entity}[{prop}] is not a column"
        assert proj["queryRef"] == f"{entity}.{prop}"
        assert proj["nativeQueryRef"] == prop


def test_sort_fields_exist_in_the_model():
    for _, _, v in ALL_VISUALS:
        sort = v["visual"].get("query", {}).get("sortDefinition", {}).get("sort", [])
        for s in sort:
            (kind, body), = s["field"].items()
            entity, prop = body["Expression"]["SourceRef"]["Entity"], body["Property"]
            assert prop in (TABLES[entity].measures if kind == "Measure" else TABLES[entity].columns)


def test_visuals_fit_the_canvas_and_do_not_overlap():
    for page_name, _ in pages():
        boxes = []
        for folder, v in visuals(page_name):
            p = v["position"]
            assert p["x"] >= 0 and p["y"] >= 0
            assert p["x"] + p["width"] <= CANVAS[0], (page_name, folder)
            assert p["y"] + p["height"] <= CANVAS[1], (page_name, folder)
            boxes.append((folder, p["x"], p["y"], p["x"] + p["width"], p["y"] + p["height"]))
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                overlap = a[1] < b[3] and b[1] < a[3] and a[2] < b[4] and b[2] < a[4]
                assert not overlap, f"{page_name}: {a[0]} overlaps {b[0]}"


def test_slicers_are_synced_across_pages():
    groups = {}
    for page_name, _ in pages():
        found = {}
        for _, v in visuals(page_name):
            if v["visual"]["visualType"] == "slicer":
                prop = v["visual"]["query"]["queryState"]["Values"]["projections"][0]["nativeQueryRef"]
                found[prop] = v["visual"]["syncGroup"]["groupName"]
        assert set(found) == {"Week", "Line", "Shift"}, page_name
        groups[page_name] = found
    assert len({tuple(sorted(g.items())) for g in groups.values()}) == 1


def test_charts_use_measures_for_values_and_columns_for_axes():
    for _, _, v in ALL_VISUALS:
        vtype = v["visual"]["visualType"]
        for role, proj in projections(v):
            kind = next(iter(proj["field"]))
            if role in {"Y", "Y2"} or (vtype == "card" and role == "Values"):
                assert kind == "Measure", (vtype, role)
            if role in {"Category", "Series"}:
                assert kind == "Column", (vtype, role)


def test_every_page_has_a_title_and_cards():
    for page_name, _ in pages():
        kinds = [v["visual"]["visualType"] for _, v in visuals(page_name)]
        assert kinds.count("textbox") == 1
        assert kinds.count("card") >= 4
        assert kinds.count("slicer") == 3


def test_report_points_at_the_semantic_model():
    pbir = load(pm.PBIP_DIR / "OEE_Dashboard.Report" / "definition.pbir")
    target = (pm.PBIP_DIR / "OEE_Dashboard.Report" / pbir["datasetReference"]["byPath"]["path"]).resolve()
    assert (target / "definition.pbism").exists()
    pbip = load(pm.PBIP_DIR / "OEE_Dashboard.pbip")
    assert [a["report"]["path"] for a in pbip["artifacts"]] == ["OEE_Dashboard.Report"]
    assert (pm.PBIP_DIR / "OEE_Dashboard.Report" / "definition" / "report.json").exists()


def test_report_uses_a_substantial_set_of_model_measures():
    used = {
        p["field"]["Measure"]["Property"]
        for _, _, v in ALL_VISUALS
        for _, p in projections(v)
        if "Measure" in p["field"]
    }
    all_measures = {m.name for t in TABLES.values() for m in t.measures.values()}
    assert used <= all_measures
    assert len(used) >= 20
