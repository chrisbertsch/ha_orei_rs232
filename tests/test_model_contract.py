"""Checks that every model in MODELS is fully wired into Home Assistant.

Adding a model is meant to be data only: a command set plus an OreiModel.
The parts Home Assistant cannot generate (translations, the static action
fields in services.yaml) are checked here, so a missing entry fails the test
suite instead of showing raw keys or missing fields in the UI.
"""

import json
from pathlib import Path
import re

import pytest
import yaml

from custom_components.orei_rs232 import WINDOW_FIELDS, select, switch
from custom_components.orei_rs232.pyorei import (
    MODELS,
    Kind,
    OreiModel,
    mv_command_set,
)

ROOT = Path(__file__).parent.parent / "custom_components" / "orei_rs232"
STRINGS = json.loads((ROOT / "strings.json").read_text())
EN = json.loads((ROOT / "translations" / "en.json").read_text())
SERVICES = yaml.safe_load((ROOT / "services.yaml").read_text())

models = pytest.mark.parametrize("model", list(MODELS.values()), ids=list(MODELS))


def _selects(model: OreiModel):
    """(setting key, option keys) of each select the model creates."""
    for setting in model.command_set.settings.values():
        if setting.set_template is None:
            continue
        if setting.kind is Kind.ENUM:
            yield setting.key, setting.option_keys
        elif (
            setting.kind is Kind.INT
            and setting.indexed
            and setting.key.endswith("_input")
        ):
            yield setting.key, [f"hdmi_{n}" for n in range(1, model.inputs + 1)]


def _switches(model: OreiModel):
    for setting in model.command_set.settings.values():
        if (
            setting.kind is Kind.BOOL
            and setting.set_template is not None
            and setting.key not in switch.EXCLUDED
        ):
            yield setting.key


def _layout_options(field: str) -> list[str]:
    return SERVICES["set_layout"]["fields"][field]["selector"]["select"]["options"]


def test_en_mirrors_strings():
    assert EN == STRINGS, "translations/en.json must mirror strings.json exactly"


def _flatten(tree, prefix=""):
    for key, value in tree.items():
        if isinstance(value, dict):
            yield from _flatten(value, f"{prefix}{key}.")
        else:
            yield f"{prefix}{key}", value


TRANSLATIONS = sorted((ROOT / "translations").glob("*.json"))


@pytest.mark.parametrize("path", TRANSLATIONS, ids=[p.stem for p in TRANSLATIONS])
def test_translation_matches_strings(path):
    """Every language has exactly the keys and placeholders of strings.json."""
    source = dict(_flatten(STRINGS))
    translated = dict(_flatten(json.loads(path.read_text())))
    assert translated.keys() == source.keys(), (
        f"{path.name}: missing {sorted(source.keys() - translated.keys())}, "
        f"extra {sorted(translated.keys() - source.keys())}"
    )
    for key, text in source.items():
        expected = set(re.findall(r"{\w+}", text))
        assert set(re.findall(r"{\w+}", translated[key])) == expected, (
            f"{path.name}: {key} must use the placeholders {sorted(expected)}"
        )


def test_services_are_described():
    icons = json.loads((ROOT / "icons.json").read_text())["services"]
    for service, spec in SERVICES.items():
        described = STRINGS["services"].get(service)
        assert described, f"add services.{service} to strings.json"
        assert set(spec.get("fields", {})) == set(described["fields"]), service
        assert service in icons, f"add services.{service} to icons.json"


@models
def test_select_translations(model):
    for key, option_keys in _selects(model):
        assert key in select.KNOWN, f"add {key!r} to KNOWN in select.py"
        entry = STRINGS["entity"]["select"].get(key)
        assert entry, f"add entity.select.{key} to strings.json"
        missing = set(option_keys) - set(entry.get("state", {}))
        assert not missing, f"entity.select.{key}.state is missing {sorted(missing)}"


@models
def test_switch_translations(model):
    for key in _switches(model):
        assert key in switch.KNOWN, f"add {key!r} to KNOWN in switch.py"
        assert key in STRINGS["entity"]["switch"], (
            f"add entity.switch.{key} to strings.json"
        )


def test_set_layout_has_a_field_per_window():
    fields = SERVICES["set_layout"]["fields"]
    described = STRINGS["services"]["set_layout"]["fields"]
    for field in WINDOW_FIELDS:
        assert field in fields, f"add {field} to set_layout in services.yaml"
        assert field in described, f"add services.set_layout.fields.{field}"


@models
def test_set_layout_options_cover_model(model):
    settings = model.command_set.settings
    selectors = STRINGS["selector"]

    def covers(field: str, translation: str | None, keys) -> None:
        offered = set(_layout_options(field))
        missing = set(keys) - offered
        assert not missing, f"set_layout {field} options lack {sorted(missing)}"
        if translation:
            missing = set(keys) - set(selectors[translation]["options"])
            assert not missing, f"selector.{translation} lacks {sorted(missing)}"

    covers("mode", "layout_mode", model.command_set.mode_windows)
    for mode in model.command_set.mode_windows:
        if layout := settings.get(f"{mode}_mode"):
            covers(
                "layout", None, [k.removeprefix("mode_") for k in layout.option_keys]
            )
        if aspect := settings.get(f"{mode}_aspect"):
            covers("aspect", "layout_aspect", aspect.option_keys)
    for key, field, translation in (
        ("window_border_color", "border_color", "layout_color"),
        ("pip_position", "pip_position", "layout_pip_position"),
        ("pip_size", "pip_size", "layout_pip_size"),
    ):
        if key in settings:
            covers(field, translation, settings[key].option_keys)


def test_command_set_follows_input_count():
    cs = mv_command_set(inputs=8)
    assert cs.settings["input"].max_value == 8
    assert cs.settings["window_input"].max_value == 8
    assert cs.settings["audio_source"].option_keys[-1] == "hdmi_8"


def test_model_rejects_mismatched_command_set():
    with pytest.raises(ValueError, match="build the command set for 8 inputs"):
        OreiModel(key="x", name="X", command_set=mv_command_set(4), inputs=8)
    with pytest.raises(ValueError, match="5 windows"):
        OreiModel(key="x", name="X", command_set=mv_command_set(4), inputs=4, windows=5)
