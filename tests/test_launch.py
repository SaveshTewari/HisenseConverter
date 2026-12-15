"""Launcher, relocation, startup-check and permission regressions."""
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from src.preflight import check_environment

PROJECT = Path(__file__).resolve().parents[1]


def make_fake_launcher(project_dir, program):
    (project_dir / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
    launcher = project_dir / "launch.sh"
    shutil.copy2(PROJECT / "launch.sh", launcher)
    fake_python = project_dir / ".venv" / "bin" / "python"
    fake_python.write_text(
        "#!/bin/sh\n"
        f"printf 'CWD=%s\\n' \"$PWD\"\n"
        f"printf 'PROGRAM={program}\\n'\n"
        "printf 'ARGS=%s\\n' \"$*\"\n",
        encoding="utf-8",
    )
    fake_python.chmod(0o700)
    return launcher


def test_launcher_works_with_spaces_and_symlink(tmp_path):
    project_dir = tmp_path / "moved project" / "Hisense Converter"
    launcher = make_fake_launcher(project_dir, "venv-python")
    elsewhere = tmp_path / "somewhere else"
    elsewhere.mkdir()

    result = subprocess.run(
        [str(launcher)], cwd=elsewhere, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert f"CWD={project_dir}" in result.stdout
    assert "PROGRAM=venv-python" in result.stdout
    assert "ARGS=-m src.app" in result.stdout

    shortcut = tmp_path / "desktop shortcut.sh"
    shortcut.symlink_to(launcher)
    result = subprocess.run(
        [str(shortcut)], cwd=elsewhere, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert f"CWD={project_dir}" in result.stdout
    assert "PROGRAM=venv-python" in result.stdout
    assert "ARGS=-m src.app" in result.stdout


def test_launcher_falls_back_to_python3(tmp_path):
    project_dir = tmp_path / "fallback project"
    project_dir.mkdir()
    launcher = project_dir / "launch.sh"
    shutil.copy2(PROJECT / "launch.sh", launcher)
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_python = fake_bin / "python3"
    fake_python.write_text(
        "#!/bin/sh\nprintf 'FALLBACK_CWD=%s\\n' \"$PWD\"\nprintf 'ARGS=%s\\n' \"$*\"\n",
        encoding="utf-8",
    )
    fake_python.chmod(0o700)

    environment = os.environ.copy()
    environment["PATH"] = f"{fake_bin}:{environment.get('PATH', '/usr/bin:/bin')}"
    result = subprocess.run(
        [str(launcher)], cwd=tmp_path, env=environment, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert f"FALLBACK_CWD={project_dir}" in result.stdout
    assert "ARGS=-m src.app" in result.stdout


def test_project_launcher_and_console_scripts_are_relocated_safe():
    launcher_mode = stat.S_IMODE((PROJECT / "launch.sh").stat().st_mode)
    assert launcher_mode & 0o111
    assert not (launcher_mode & 0o022), "launcher is group/world writable"
    for script in ("pytest", "pip"):
        result = subprocess.run(
            [str(PROJECT / ".venv" / "bin" / script), "--version"],
            cwd=PROJECT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=30,
        )
        assert result.returncode == 0, result.stderr
        assert "/home/oc-review/" not in (result.stdout + result.stderr)


def test_no_obsolete_project_path_remains():
    old_path = "/home/oc-review/" + "Projects/HisenseConverter"
    files = [
        PROJECT / "README.md",
        PROJECT / ".venv" / "bin" / "activate",
        PROJECT / ".venv" / "bin" / "pytest",
        PROJECT / ".venv" / "bin" / "pip",
        PROJECT / ".venv" / "pyvenv.cfg",
    ]
    for path in files:
        if path.exists():
            assert old_path not in path.read_text(encoding="utf-8", errors="replace")
    result = subprocess.run(
        ["bash", "-c", ". .venv/bin/activate && printf '%s\\n' \"$VIRTUAL_ENV\""],
        cwd=PROJECT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert str(PROJECT / ".venv") in result.stdout.strip()


def test_supported_venv_import_after_relocation():
    result = subprocess.run(
        [
            str(PROJECT / ".venv" / "bin" / "python"), "-B", "-c",
            "import customtkinter, src.app, src.ui; print('imports-ok')",
        ],
        cwd=PROJECT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "imports-ok" in result.stdout


def test_startup_environment_checks_pass():
    errors, warnings = check_environment()
    assert not errors, errors
    assert not warnings, warnings


def test_startup_check_reports_missing_tools(monkeypatch):
    from src import preflight

    monkeypatch.setattr(preflight.shutil, "which", lambda _name: None)
    errors, _warnings = check_environment()
    assert any("ffmpeg" in error for error in errors)
    assert any("ffprobe" in error for error in errors)


def test_headless_startup_reports_display_error_without_traceback():
    environment = os.environ.copy()
    environment.pop("DISPLAY", None)
    environment.pop("WAYLAND_DISPLAY", None)
    result = subprocess.run(
        [str(PROJECT / ".venv" / "bin" / "python"), "-B", "-m", "src.app"],
        cwd=PROJECT, env=environment, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, timeout=30,
    )
    assert result.returncode == 1
    assert "could not open a graphical display" in result.stderr
    assert "Traceback" not in result.stderr


def test_project_source_files_are_not_group_or_world_writable():
    candidates = [PROJECT / "README.md", PROJECT / "launch.sh"]
    candidates.extend((PROJECT / "src").glob("*.py"))
    candidates.extend((PROJECT / "tests").glob("*.py"))
    for path in candidates:
        mode = stat.S_IMODE(path.stat().st_mode)
        assert not (mode & 0o022), f"group/world writable: {path} ({oct(mode)})"
