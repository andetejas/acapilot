"""Config file loading, precedence and read-only protection."""

import pytest

from acapilot import config as config_mod
from acapilot.cli import build_parser, resolve


def write(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_defaults_without_a_file():
    cfg = config_mod.load("/does/not/exist.toml")
    assert (cfg.refresh, cfg.parallel, cfg.shell, cfg.path) == (30, 4, "sh", "")
    assert cfg.is_read_only("demo-aca-prd")
    assert not cfg.is_read_only("demo-aca-dev")


def test_file_values_are_read(tmp_path):
    cfg = config_mod.load(write(tmp_path, 'env = "qa"\nrefresh = 90\nshell = "bash"\n'
                                          'read_only = ["*uat*"]\nshow_secrets = false\n'
                                          '[theme]\nlabel = "#ff0000"\n'))
    assert (cfg.env, cfg.refresh, cfg.shell, cfg.show_secrets) == ("qa", 90, "bash", False)
    assert cfg.is_read_only("cae-uat") and not cfg.is_read_only("cae-prd")
    assert cfg.theme["label"] == "#ff0000"


def test_ca_bundle_is_read(tmp_path):
    cfg = config_mod.load(write(tmp_path, 'ca_bundle = "C:/certs/company-ca.pem"\n'))
    assert cfg.ca_bundle == "C:/certs/company-ca.pem"


def test_command_line_wins_over_file(tmp_path):
    path = write(tmp_path, 'env = "qa"\nrefresh = 90\n')
    args = build_parser().parse_args(["--config", path, "-e", "dev", "--refresh", "15"])
    cfg = resolve(args)
    assert (cfg.env, cfg.refresh) == ("dev", 15)


def test_refresh_and_parallel_are_clamped(tmp_path):
    args = build_parser().parse_args(["--config", write(tmp_path, "refresh = 1\nparallel = 99\n")])
    cfg = resolve(args)
    assert (cfg.refresh, cfg.parallel) == (10, 32)


def test_read_only_flag_locks_everything(tmp_path):
    args = build_parser().parse_args(["--config", write(tmp_path, ""), "--read-only"])
    cfg = resolve(args)
    assert cfg.is_read_only("anything") and not cfg.show_secrets


def test_broken_file_is_reported_not_fatal(tmp_path):
    cfg = config_mod.load(write(tmp_path, "this is not = valid = toml"))
    assert cfg.note and cfg.refresh == 30


def test_write_sample_creates_a_usable_file(tmp_path):
    path = config_mod.write_sample(str(tmp_path / "new.toml"))
    cfg = config_mod.load(path)
    assert not cfg.note, cfg.note
    # The first run must not be silently filtered: environment, subscriptions and columns are only examples.
    assert cfg.env == "" and cfg.subscriptions == [] and cfg.columns == []
    for key in ("env", "subscriptions", "columns"):
        assert f"# {key} = " in config_mod.SAMPLE
    assert cfg.refresh == 30 and cfg.read_only == ["*prd*", "*prod*"]


def test_auth_actions_are_mutually_exclusive():
    assert build_parser().parse_args(["--login"]).login
    assert build_parser().parse_args(["--logout"]).logout
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--login", "--logout"])


def test_set_value_adds_replaces_and_keeps_tables(tmp_path):
    path = str(tmp_path / "c.toml")
    config_mod.set_value("update_source", r"C:\packages\acapilot", path)
    assert config_mod.load(path).update_source == r"C:\packages\acapilot"
    with open(path, "a", encoding="utf-8") as fh:
        fh.write('\n[theme]\nlabel = "#ff0000"\n')
    config_mod.set_value("update_source", r"\\server\share", path)
    text = open(path, encoding="utf-8").read()
    assert text.count("update_source") == 1 and text.index("update_source") < text.index("[theme]")
    cfg = config_mod.load(path)
    assert cfg.update_source == r"\\server\share" and cfg.theme == {"label": "#ff0000"} and not cfg.note
    with pytest.raises(ValueError):
        config_mod.set_value("update_source", "it's", path)


def test_config_with_a_byte_order_mark_is_read(tmp_path):
    path = tmp_path / "bom.toml"
    path.write_bytes("\ufeffrefresh = 45\nupdate_source = 'C:\\pkgs'\n".encode("utf-8"))
    cfg = config_mod.load(str(path))
    assert cfg.refresh == 45 and cfg.update_source == "C:\\pkgs" and not cfg.note


def test_validation_keys_match_the_config_dataclass():
    """A new setting must be added to both Config and KNOWN_KEYS, with the same type, or validation skips it."""
    import dataclasses

    from acapilot import config as config_mod
    file_key = {"exec_mode": "exec"}                  # attribute name -> name in config.toml
    internal = {"path", "note"}                       # set by acapilot, never read from the file
    fields = {file_key.get(f.name, f.name): f.type for f in dataclasses.fields(config_mod.Config)
              if f.name not in internal}
    assert set(fields) == set(config_mod.KNOWN_KEYS)
    for key, kind in config_mod.KNOWN_KEYS.items():
        if key == "ai":   # a [ai] table in the file, a dataclass in Config
            assert kind is dict and str(fields[key]) == "AIConfig"
            continue
        assert str(fields[key]).split("[")[0] == kind.__name__, key
