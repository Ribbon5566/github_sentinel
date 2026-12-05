from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from github_sentinel.cli import app
from github_sentinel.core.config import DEFAULT_CONFIG_YAML
from github_sentinel.utils.timeutil import utcnow

FIXTURES = (Path(__file__).parent / "fixtures").resolve()
runner = CliRunner()


def _write_config(tmp_path: Path) -> Path:
    config_path = tmp_path / "config.yaml"
    content = DEFAULT_CONFIG_YAML.replace(
        "fixture_dir: tests/fixtures",
        f'fixture_dir: "{FIXTURES.as_posix()}"',
    )
    config_path.write_text(content, encoding="utf-8")
    return config_path


def test_init_creates_config_and_data_dirs(tmp_path: Path):
    config_path = tmp_path / "config.yaml"
    result = runner.invoke(app, ["init", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    assert config_path.exists()
    assert (tmp_path / ".env").exists()
    assert (tmp_path / "data").is_dir()
    assert (tmp_path / "data" / "reports").is_dir()


def test_subscription_crud(tmp_path: Path):
    config_path = _write_config(tmp_path)
    result = runner.invoke(
        app,
        ["sub", "add", "pallets/flask", "--config", str(config_path), "--no-releases"],
    )
    assert result.exit_code == 0, result.output

    result = runner.invoke(app, ["sub", "list", "--json", "--config", str(config_path)])
    assert result.exit_code == 0, result.output
    assert "pallets/flask" in result.output

    result = runner.invoke(app, ["sub", "add", "bad", "--config", str(config_path)])
    assert result.exit_code == 2

    result = runner.invoke(app, ["sub", "remove", "pallets/flask", "--config", str(config_path)])
    assert result.exit_code == 0, result.output


def test_fetch_with_fixture_source_and_report(tmp_path: Path):
    config_path = _write_config(tmp_path)
    runner.invoke(app, ["sub", "add", "pallets/flask", "--config", str(config_path)])

    result = runner.invoke(
        app,
        [
            "fetch",
            "--config",
            str(config_path),
            "--source",
            "fixture",
            "--lookback-days",
            "3650",
            "--no-notify",
        ],
    )
    assert result.exit_code == 0, result.output

    reports = sorted((tmp_path / "data" / "reports").glob("*.md"))
    assert len(reports) == 1
    assert "pallets/flask" in reports[0].read_text(encoding="utf-8")

    today = utcnow().date().isoformat()
    result = runner.invoke(app, ["report", "--config", str(config_path), "--date", today, "--json"])
    assert result.exit_code == 0, result.output
    assert "pallets/flask" in result.output


def test_missing_config_exits_with_usage_error(tmp_path: Path):
    result = runner.invoke(app, ["sub", "list", "--config", str(tmp_path / "nope.yaml")])
    assert result.exit_code == 2
