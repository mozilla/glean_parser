# -*- coding: utf-8 -*-

# Any copyright is dedicated to the Public Domain.
# http://creativecommons.org/publicdomain/zero/1.0/

from pathlib import Path

from click.testing import CliRunner
import pytest

from glean_parser import __main__, lint, parser, purposes, translate

import util


ROOT = Path(__file__).parent
PURPOSES = ROOT / "data" / "purposes.yaml"
PINGS = ROOT / "data" / "purposes_pings.yaml"

EXPECTED_MEMBERSHIP = {
    "onboarding-opt-out": ["onboarding-opt-out"],
    "sponsored-content": ["quick-suggest", "quick-suggest-deletion-request"],
    "unused-purpose": [],
}


def purposes_content(**overrides):
    content = {
        "$schema": parser.PURPOSES_ID,
        "telemetry": {
            "description": "The default purpose",
            "collection_toggles": ["telemetry.enabled"],
            "endpoint": "telemetry",
            "default": True,
        },
        "other": {
            "description": "Another purpose",
            "collection_toggles": ["other.enabled"],
            "endpoint": "service-data",
        },
    }
    content.update(overrides)
    return content


def ping_content(**metadata):
    content = {"my-data": {"include_client_id": False, "metadata": metadata}}
    util.add_required_ping(content)
    return content


def test_parse_purposes():
    objs = parser.parse_objects([PURPOSES, PINGS])
    assert list(objs) == []

    found = purposes.purposes_in(objs.value)
    assert set(found) == {
        "telemetry",
        "sponsored-content",
        "onboarding-opt-out",
        "unused-purpose",
    }
    assert found["telemetry"].default is True
    assert found["sponsored-content"].default is False
    assert found["sponsored-content"].endpoint == "service-data"
    assert found["sponsored-content"].collection_toggles == [
        "browser.urlbar.suggest.quicksuggest.sponsored",
        "browser.newtabpage.activity-stream.showSponsored",
    ]
    assert found["onboarding-opt-out"].collection_toggles == []
    # The control and the destination are independent of each other.
    assert found["onboarding-opt-out"].endpoint == found["telemetry"].endpoint


def test_purpose_resolves_to_follows_collection_enabled():
    objs = parser.parse_objects([PURPOSES, PINGS])
    assert list(objs) == []
    pings = objs.value["pings"]

    for name in ("no-purpose", "default-purpose"):
        assert pings[name].follows_collection_enabled is True
        assert pings[name].enabled is True

    for name in (
        "quick-suggest",
        "quick-suggest-deletion-request",
        "onboarding-opt-out",
        "legacy-boolean",
    ):
        assert pings[name].follows_collection_enabled is False
        assert pings[name].enabled is False

    assert pings["no-purpose"].collection_purpose is None
    assert pings["quick-suggest"].collection_purpose == "sponsored-content"


def test_file_order_does_not_matter():
    objs = parser.parse_objects([PINGS, PURPOSES])
    assert list(objs) == []
    assert objs.value["pings"]["quick-suggest"].follows_collection_enabled is False


@pytest.mark.parametrize("missing", ["description", "collection_toggles", "endpoint"])
def test_required_properties(missing):
    content = purposes_content()
    del content["other"][missing]
    errors = list(parser.parse_objects([content]))
    assert len(errors) == 1
    assert f"Missing required properties: {missing}" in errors[0]


def test_extra_keys_not_allowed():
    content = purposes_content()
    content["other"]["pings"] = ["my-ping"]
    errors = list(parser.parse_objects([content]))
    assert len(errors) == 1
    assert "Additional properties are not allowed" in errors[0]


def test_purpose_names_are_kebab_case():
    content = purposes_content()
    content["Not_Kebab"] = content.pop("other")
    errors = list(parser.parse_objects([content]))
    assert len(errors) == 1
    assert "Not_Kebab" in errors[0]


@pytest.mark.parametrize("value", ["other.enabled", [""], ["a.pref", "a.pref"]])
def test_invalid_collection_toggles(value):
    content = purposes_content()
    content["other"]["collection_toggles"] = value
    errors = list(parser.parse_objects([content]))
    assert len(errors) == 1


def test_no_default_purpose():
    content = purposes_content()
    del content["telemetry"]["default"]
    errors = list(parser.parse_objects([content]))
    assert len(errors) == 1
    assert "Exactly one purpose must set `default: true`, found 0." in errors[0]


def test_two_default_purposes():
    content = purposes_content()
    content["other"]["default"] = True
    errors = list(parser.parse_objects([content]))
    assert len(errors) == 1
    assert "found 2: other, telemetry" in errors[0]


def test_duplicate_purpose_across_files():
    errors = list(parser.parse_objects([purposes_content(), purposes_content()]))
    assert any("Duplicate purpose name 'other'" in e for e in errors)


def test_duplicate_purpose_in_one_file(tmp_path):
    path = tmp_path / "purposes.yaml"
    text = PURPOSES.read_text()
    text += (
        "\nunused-purpose:\n"
        "  description: Again.\n"
        "  collection_toggles: []\n"
        "  endpoint: telemetry\n"
    )
    path.write_text(text)
    errors = list(parser.parse_objects([path]))
    assert len(errors) == 1
    assert "Duplicate purpose named 'unused-purpose'" in errors[0]


def test_unknown_purpose():
    errors = list(
        parser.parse_objects(
            [purposes_content(), ping_content(collection_purpose="missing")]
        )
    )
    assert len(errors) == 1
    assert "Unknown purpose 'missing'" in errors[0]
    assert "Known purposes: other, telemetry" in errors[0]


def test_purpose_without_manifest():
    errors = list(parser.parse_objects([ping_content(collection_purpose="other")]))
    assert len(errors) == 1
    assert "no purposes.yaml file was given" in errors[0]


@pytest.mark.parametrize("value", [True, False])
def test_purpose_and_boolean_together(value):
    errors = list(
        parser.parse_objects(
            [
                purposes_content(),
                ping_content(
                    collection_purpose="other", follows_collection_enabled=value
                ),
            ]
        )
    )
    assert len(errors) == 1
    assert (
        "can't set both `collection_purpose` and `follows_collection_enabled`"
        in errors[0]
    )


def test_metrics_category_named_purposes():
    metrics = {"purposes": {"metric": {"type": "string"}}}
    util.add_required(metrics)

    # Without a manifest, `purposes` is an ordinary category.
    objs = parser.parse_objects([metrics])
    assert list(objs) == []
    assert purposes.purposes_in(objs.value) == {}

    errors = list(parser.parse_objects([metrics, purposes_content()]))
    assert len(errors) == 1
    assert "category named 'purposes'" in errors[0]


def test_boolean_alone_is_deprecated():
    objs = parser.parse_objects(
        [purposes_content(), ping_content(follows_collection_enabled=False)]
    )
    assert list(objs) == []
    assert objs.value["pings"]["my-data"].follows_collection_enabled is False

    nits = lint.lint_metrics(objs.value)
    assert [nit.check_name for nit in nits] == ["FOLLOWS_COLLECTION_ENABLED_DEPRECATED"]
    assert nits[0].check_type == lint.CheckType.warning


def test_lint_clean():
    objs = parser.parse_objects([PURPOSES, PINGS])
    assert list(objs) == []
    assert lint.lint_metrics(objs.value) == []


def test_transform_metrics_skips_purposes():
    objs = parser.parse_objects([PURPOSES, PINGS])
    assert list(objs) == []
    translate.transform_metrics(objs.value)
    assert set(purposes.purposes_in(objs.value)) >= {"telemetry"}


def test_membership():
    objs = parser.parse_objects([PURPOSES, PINGS])
    assert list(objs) == []
    found = purposes.membership(objs.value)
    assert found == EXPECTED_MEMBERSHIP
    # The default purpose is never enumerated, nor is the deprecated boolean.
    assert "telemetry" not in found
    assert not any("legacy-boolean" in pings for pings in found.values())


def test_format_membership():
    assert purposes.format_membership(EXPECTED_MEMBERSHIP, header="One\nTwo") == (
        "# One\n"
        "# Two\n"
        "\n"
        "---\n"
        "onboarding-opt-out:\n"
        "  - onboarding-opt-out\n"
        "sponsored-content:\n"
        "  - quick-suggest\n"
        "  - quick-suggest-deletion-request\n"
        "unused-purpose: []\n"
    )
    assert purposes.format_membership({}) == "---\n{}\n"


def test_cli_membership(tmp_path):
    runner = CliRunner()
    output = tmp_path / "membership.yaml"

    result = runner.invoke(
        __main__.main, ["purposes", str(PURPOSES), str(PINGS), "-o", str(output)]
    )
    assert result.exit_code == 0, result.output
    assert util_load(output) == EXPECTED_MEMBERSHIP

    result = runner.invoke(
        __main__.main, ["purposes", str(PURPOSES), str(PINGS), "--check", str(output)]
    )
    assert result.exit_code == 0, result.output

    # A new ping of a purpose other than the default one is drift.
    more_pings = tmp_path / "pings.yaml"
    more_pings.write_text(
        PINGS.read_text()
        .replace("\nno-purpose:", "\nanother:", 1)
        .replace(
            "  include_client_id: true\n",
            "  include_client_id: true\n  metadata:\n    collection_purpose: unused-purpose\n",
            1,
        )
    )
    result = runner.invoke(
        __main__.main,
        ["purposes", str(PURPOSES), str(more_pings), "--check", str(output)],
    )
    assert result.exit_code == 1
    assert "does not match" in result.output

    result = runner.invoke(
        __main__.main,
        ["purposes", str(PURPOSES), str(PINGS), "--check", str(tmp_path / "nope")],
    )
    assert result.exit_code == 1


def test_cli_membership_reports_errors(tmp_path):
    pings = tmp_path / "pings.yaml"
    pings.write_text(PINGS.read_text().replace("sponsored-content", "missing"))
    result = CliRunner().invoke(__main__.main, ["purposes", str(PURPOSES), str(pings)])
    assert result.exit_code == 1


def util_load(path):
    from glean_parser.util import load_yaml_or_json

    return {key: list(value) for key, value in load_yaml_or_json(path).items()}


# The value of `follows_collection_enabled` each ping has to be generated with.
EXPECTED_FLAG = {
    "no-purpose": True,
    "default-purpose": True,
    "quick-suggest": False,
    "onboarding-opt-out": False,
    "legacy-boolean": False,
}


def test_rust_output(tmp_path):
    translate.translate([PURPOSES, PINGS], "rust", tmp_path, {})
    content = (tmp_path / "glean_metrics.rs").read_text()
    for name, flag in EXPECTED_FLAG.items():
        flag = str(flag).lower()
        # ..., enabled, schedules_pings, reason_codes, follows_collection_enabled, ...
        assert (
            f'PingType::new("{name}", {str(name.endswith("purpose")).lower()}, false, '
            f"true, true, {flag}, vec![], vec![], {flag}, vec![])" in content
        ), name


def test_swift_output(tmp_path):
    translate.translate([PURPOSES, PINGS], "swift", tmp_path, {})
    content = (tmp_path / "Metrics.swift").read_text()
    for name, flag in EXPECTED_FLAG.items():
        definition = content.split(f'name: "{name}"', 1)[1].split("Ping<", 1)[0]
        assert f"followsCollectionEnabled: {str(flag).lower()}" in definition, name


def test_kotlin_output(tmp_path):
    translate.translate([PURPOSES, PINGS], "kotlin", tmp_path, {})
    content = (tmp_path / "Pings.kt").read_text()
    for name, flag in EXPECTED_FLAG.items():
        definition = content.split(f'name = "{name}"', 1)[1].split("PingType", 1)[0]
        assert f"followsCollectionEnabled = {str(flag).lower()}" in definition, name
