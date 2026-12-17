"""Tests for orbital data parsing."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from custom_components.satpasses.elements import (
    ElementSet,
    merge,
    parse_amsat,
    parse_satnogs,
)


def test_parse_amsat(amsat_text):
    sets = parse_amsat(amsat_text)
    assert {n: s.name for n, s in sets.items()} == {
        25544: "ISS",
        44909: "RS-44",
        27607: "SO-50",
        43700: "QO-100",
    }
    assert abs(
        sets[25544].epoch - datetime(2026, 12, 16, 13, 7, 41, 783000, UTC)
    ) < timedelta(seconds=1)


def test_crlf_and_blank_lines_are_accepted(amsat_text):
    assert len(parse_amsat(amsat_text.replace("\n", "\r\n\r\n"))) == 4


def test_bad_record_is_skipped_and_good_ones_kept(amsat_text):
    sets = parse_amsat(amsat_text.replace("600022", "600029"))  # ISS checksum now wrong
    assert set(sets) == {44909, 27607, 43700}


def test_web_page_instead_of_data_gives_nothing():
    assert parse_amsat("<html><body>Maintenance</body></html>") == {}
    assert parse_amsat("") == {}


def test_parse_satnogs(amsat_text):
    iss = parse_amsat(amsat_text)[25544]
    record = {
        "tle0": "0 ISS (ZARYA)",
        "tle1": iss.line1,
        "tle2": iss.line2,
        "norad_cat_id": 25544,
    }
    assert parse_satnogs([record], 25544).name == "ISS (ZARYA)"
    assert parse_satnogs([], 63492) is None
    assert parse_satnogs([record], 63492) is None  # wrong satellite returned
    assert parse_satnogs([{"tle0": "0 X"}], 25544) is None  # fields missing


def test_merge_keeps_newest_epoch_and_preferred_name(amsat_text):
    new = parse_amsat(amsat_text)[25544]
    old = replace(new, name="OLD", epoch=new.epoch - timedelta(days=1))
    assert merge({25544: old}, {25544: new}, prefer_incoming_name=True)[25544] == new
    assert merge({25544: new}, {25544: old}, prefer_incoming_name=False)[25544] == new
    assert (
        merge({25544: old}, {25544: new}, prefer_incoming_name=False)[25544].name
        == "OLD"
    )
    assert merge({25544: old}, {}, prefer_incoming_name=True) == {25544: old}


def test_dict_round_trip(amsat_text):
    iss = parse_amsat(amsat_text)[25544]
    assert ElementSet.from_dict(json.loads(json.dumps(iss.as_dict()))) == iss
