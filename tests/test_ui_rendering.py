from hmda_explorer.ui.rendering import dataset_coverage, table_rows
from hmda_explorer.ui.rendering import render_error
from hmda_explorer.ui.api_client import APIClientError


def test_dataset_coverage_identifies_scope():
    assert "2024" in dataset_coverage()
    assert "Los Angeles" in dataset_coverage()
    assert "Santa Barbara" in dataset_coverage()


def test_table_rows_maps_api_columns_to_rows():
    response = {
        "columns": ["county_name", "application_count"],
        "rows": [["Los Angeles County", 10], ["Santa Barbara County", 5]],
    }

    assert table_rows(response) == [
        {"county_name": "Los Angeles County", "application_count": 10},
        {"county_name": "Santa Barbara County", "application_count": 5},
    ]


def test_table_rows_handles_empty_or_missing_columns():
    assert table_rows({"columns": [], "rows": []}) == []
    assert table_rows({"columns": ["value"], "rows": [[1, 2]]}) == [
        {"value": 1}
    ]


class FakeExpander:
    def __init__(self, label):
        self.label = label

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeStreamlit:
    def __init__(self):
        self.errors = []
        self.expanders = []
        self.code_blocks = []

    def error(self, message):
        self.errors.append(message)

    def expander(self, label):
        self.expanders.append(label)
        return FakeExpander(label)

    def code(self, value, language=None):
        self.code_blocks.append((value, language))


def test_render_error_shows_failed_sql_with_execution_status():
    st = FakeStreamlit()
    error = APIClientError(
        "SQL failed",
        error_type="execution_error",
        sql="SELECT bad FROM v_hmda_applications LIMIT 1",
    )

    render_error(st, error)

    assert st.expanders == ["SQL associated with failure"]
    assert st.code_blocks == [
        ("SELECT bad FROM v_hmda_applications LIMIT 1", "sql")
    ]
