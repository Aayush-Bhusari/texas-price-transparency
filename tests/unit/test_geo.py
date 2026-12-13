"""Unit tests for reading the OMB metro delineation workbook."""

import openpyxl
import pytest

from pricetx.geo import read_delineation

HEADER = [
    "CBSA Code",
    "Metropolitan Division Code",
    "CSA Code",
    "CBSA Title",
    "Metropolitan/Micropolitan Statistical Area",
    "Metropolitan Division Title",
    "CSA Title",
    "County/County Equivalent",
    "State Name",
    "FIPS State Code",
    "FIPS County Code",
    "Central/Outlying County",
]


def workbook(tmp_path, rows):
    wb = openpyxl.Workbook()
    for row in rows:
        wb.active.append(row)
    path = tmp_path / "delineation.xlsx"
    wb.save(path)
    return path


def test_finds_header_below_title_rows_and_skips_footnotes(tmp_path):
    path = workbook(
        tmp_path,
        [
            ["List 1. Core Based Statistical Areas"],
            [],
            HEADER,
            [
                "19100",
                None,
                "206",
                "Dallas-Fort Worth-Arlington, TX",
                "Metropolitan Statistical Area",
                None,
                None,
                "Dallas County",
                "Texas",
                "48",
                "113",
                "Central",
            ],
            ["Note: footnote text"],
        ],
    )
    assert read_delineation(path).to_pylist() == [
        {
            "county_fips": "48113",
            "cbsa_code": "19100",
            "cbsa_title": "Dallas-Fort Worth-Arlington, TX",
            "area_type": "Metropolitan Statistical Area",
        }
    ]


def test_missing_header_raises(tmp_path):
    with pytest.raises(ValueError, match="CBSA Code"):
        read_delineation(workbook(tmp_path, [["no header here"]]))
