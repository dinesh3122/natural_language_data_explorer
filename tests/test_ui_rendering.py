from hmda_explorer.ui.rendering import dataset_coverage, table_rows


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
