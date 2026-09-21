"""Config file loading, precedence and read-only protection."""
import sys

import pytest

from acapilot import config as config_mod
from acapilot.cli import build_parser, resolve

pytestmark = pytest.mark.skipif(sys.version_info < (3, 11), reason="TOML needs Python 3.11+")


def write(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_defaults_without_a_file():
    cfg = config_mod.load("/does/not/exist.toml")
    assert (cfg.refresh, cfg.parallel, cfg.shell, cfg.path) == (30, 8, "sh", "")
    assert cfg.is_read_only("rfc-compass-cae-prd")
    assert not cfg.is_read_only("rfc-compass-cae-dev")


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
    assert config_mod.load(path).env == "dev"


def test_auth_actions_are_mutually_exclusive():
    assert build_parser().parse_args(["--login"]).login
    assert build_parser().parse_args(["--logout"]).logout
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--login", "--logout"])
