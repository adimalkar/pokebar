"""Unit tests for scripts/pokecycle.c and scripts/pokecycle.sh."""

from concurrent.futures import ThreadPoolExecutor
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
POKECYCLE_SRC = REPO_ROOT / "scripts" / "pokecycle.c"
POKECYCLE_SH = REPO_ROOT / "scripts" / "pokecycle.sh"
POKEBAR_BIN = REPO_ROOT / "bin" / "pokebar"


@pytest.fixture(scope="module")
def pokecycle_bin(tmp_path_factory):
    """Compile scripts/pokecycle.c once into a temporary test binary."""
    compiler = shutil.which("gcc") or shutil.which("clang")
    if not compiler:
        pytest.fail("C compiler (gcc/clang) not available")

    out_dir = tmp_path_factory.mktemp("pokecycle_build")
    binary = out_dir / "pokecycle"
    res = subprocess.run(
        [
            compiler,
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-O3",
            str(POKECYCLE_SRC),
            "-o",
            str(binary),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Compilation failed:\n{res.stderr}"
    assert res.stderr == "", f"Unexpected compiler warnings:\n{res.stderr}"
    return binary


@pytest.fixture(scope="module")
def pokecycle_sh_copy(tmp_path_factory):
    """Copy scripts/pokecycle.sh into an isolated dir without a sibling C binary."""
    sh_dir = tmp_path_factory.mktemp("pokecycle_sh")
    target = sh_dir / "pokecycle.sh"
    shutil.copy2(POKECYCLE_SH, target)
    target.chmod(0o755)
    return target


@pytest.fixture(params=["c", "sh"])
def cycler_target(request, pokecycle_bin, pokecycle_sh_copy):
    """Parametrize tests across both the C binary and the shell fallback."""
    if request.param == "c":
        return pokecycle_bin
    return pokecycle_sh_copy


def run_cycler(binary, *, env_overrides):
    """Execute the compiled pokecycle binary with isolated environment."""
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    env.update(env_overrides)
    res = subprocess.run(
        [str(binary)],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


class TestPokecycleFrameStepping:
    def test_starts_at_frame_zero_and_wraps(self, cycler_target, tmp_path):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "meta.txt").write_text("4\n", encoding="utf-8")
        state_file = tmp_path / "state"

        env = {
            "POKEBAR_CURRENT_DIR": str(current_dir),
            "POKEBAR_STATE_FILE": str(state_file),
        }

        outputs = [run_cycler(cycler_target, env_overrides=env) for _ in range(6)]
        assert outputs == [
            f"{current_dir}/frame_0.png",
            f"{current_dir}/frame_1.png",
            f"{current_dir}/frame_2.png",
            f"{current_dir}/frame_3.png",
            f"{current_dir}/frame_0.png",
            f"{current_dir}/frame_1.png",
        ]
        assert state_file.read_text(encoding="utf-8") == "2\n"

    def test_single_frame_sprite(self, cycler_target, tmp_path):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "meta.txt").write_text("1\n", encoding="utf-8")
        state_file = tmp_path / "state"

        env = {
            "POKEBAR_CURRENT_DIR": str(current_dir),
            "POKEBAR_STATE_FILE": str(state_file),
        }

        for _ in range(3):
            assert run_cycler(cycler_target, env_overrides=env) == (
                f"{current_dir}/frame_0.png"
            )
        assert state_file.read_text(encoding="utf-8") == "0\n"

    def test_truncates_state_file_when_digit_count_shrinks(
        self, cycler_target, tmp_path
    ):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "meta.txt").write_text("12\n", encoding="utf-8")
        state_file = tmp_path / "state"
        state_file.write_text("10\n", encoding="utf-8")

        env = {
            "POKEBAR_CURRENT_DIR": str(current_dir),
            "POKEBAR_STATE_FILE": str(state_file),
        }

        assert run_cycler(cycler_target, env_overrides=env) == (
            f"{current_dir}/frame_10.png"
        )
        assert state_file.read_text(encoding="utf-8") == "11\n"

        assert run_cycler(cycler_target, env_overrides=env) == (
            f"{current_dir}/frame_11.png"
        )
        assert state_file.read_text(encoding="utf-8") == "0\n"

        assert run_cycler(cycler_target, env_overrides=env) == (
            f"{current_dir}/frame_0.png"
        )
        assert state_file.read_text(encoding="utf-8") == "1\n"

    def test_clamps_out_of_range_state_when_sprite_shrinks(
        self, cycler_target, tmp_path
    ):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "meta.txt").write_text("4\n", encoding="utf-8")
        state_file = tmp_path / "state"
        state_file.write_text("17\n", encoding="utf-8")

        env = {
            "POKEBAR_CURRENT_DIR": str(current_dir),
            "POKEBAR_STATE_FILE": str(state_file),
        }

        assert run_cycler(cycler_target, env_overrides=env) == (
            f"{current_dir}/frame_1.png"
        )
        assert state_file.read_text(encoding="utf-8") == "2\n"

    @pytest.mark.parametrize(
        "bad_state",
        [
            "-5\n",
            "+5\n",
            "12abc\n",
            "garbage\n",
            "",
            "99999999999999999999\n",
            "2\rgarbage\n",
            "3\r   \n",
            "3\r\r\n",
            "\v3\n",
            "\f3\n",
            "5\x00abc\n",
        ],
    )
    def test_recovers_from_invalid_state_file(
        self, cycler_target, tmp_path, bad_state
    ):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "meta.txt").write_text("4\n", encoding="utf-8")
        state_file = tmp_path / "state"
        state_file.write_bytes(bad_state.encode("utf-8"))

        env = {
            "POKEBAR_CURRENT_DIR": str(current_dir),
            "POKEBAR_STATE_FILE": str(state_file),
        }

        assert run_cycler(cycler_target, env_overrides=env) == (
            f"{current_dir}/frame_0.png"
        )
        assert state_file.read_text(encoding="utf-8") == "1\n"

    def test_leading_zero_state_is_not_parsed_as_octal(
        self, cycler_target, tmp_path
    ):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "meta.txt").write_text("12\n", encoding="utf-8")
        state_file = tmp_path / "state"
        state_file.write_text("08\n", encoding="utf-8")

        env = {
            "POKEBAR_CURRENT_DIR": str(current_dir),
            "POKEBAR_STATE_FILE": str(state_file),
        }

        assert run_cycler(cycler_target, env_overrides=env) == (
            f"{current_dir}/frame_8.png"
        )
        assert state_file.read_text(encoding="utf-8") == "9\n"

    def test_accepts_crlf_state_and_meta(self, cycler_target, tmp_path):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "meta.txt").write_bytes(b"5\r\n")
        state_file = tmp_path / "state"
        state_file.write_bytes(b"3\r\n")

        env = {
            "POKEBAR_CURRENT_DIR": str(current_dir),
            "POKEBAR_STATE_FILE": str(state_file),
        }
        assert run_cycler(cycler_target, env_overrides=env) == (
            f"{current_dir}/frame_3.png"
        )
        assert state_file.read_text(encoding="utf-8") == "4\n"


class TestPokecycleDirectoryAndMetaResolution:
    def test_pokebar_dir_and_precedence_and_trailing_slashes(
        self, cycler_target, tmp_path
    ):
        pb_dir = tmp_path / "pb"
        pb_current = pb_dir / "current"
        pb_current.mkdir(parents=True)
        (pb_current / "meta.txt").write_text("2\n", encoding="utf-8")

        override_current = tmp_path / "override_current"
        override_current.mkdir()
        (override_current / "meta.txt").write_text("3\n", encoding="utf-8")

        home_dir = tmp_path / "home"
        home_current = home_dir / ".config" / "pokebar" / "current"
        home_current.mkdir(parents=True)
        (home_current / "meta.txt").write_text("5\n", encoding="utf-8")

        state_file = tmp_path / "state"

        # 1. POKEBAR_DIR used when POKEBAR_CURRENT_DIR is absent
        out_pb = run_cycler(
            cycler_target,
            env_overrides={
                "HOME": str(home_dir),
                "POKEBAR_DIR": f"{pb_dir}/",
                "POKEBAR_STATE_FILE": str(state_file),
            },
        )
        assert out_pb == f"{pb_current}/frame_0.png"

        # 2. POKEBAR_CURRENT_DIR takes precedence over POKEBAR_DIR
        out_override = run_cycler(
            cycler_target,
            env_overrides={
                "HOME": str(home_dir),
                "POKEBAR_DIR": str(pb_dir),
                "POKEBAR_CURRENT_DIR": f"{override_current}//",
                "POKEBAR_STATE_FILE": str(state_file),
            },
        )
        assert out_override == f"{override_current}/frame_1.png"

        # 3. HOME/.config/pokebar/current used when both overrides are unset
        out_home = run_cycler(
            cycler_target,
            env_overrides={
                "HOME": str(home_dir),
                "POKEBAR_STATE_FILE": str(state_file),
            },
        )
        assert out_home == f"{home_current}/frame_2.png"

    @pytest.mark.parametrize(
        "meta_content",
        [
            None,
            "",
            "0\n",
            "-3\n",
            "+3\n",
            "3abc\n",
            "abc\n",
            "99999999999999999999\n",
            "6\rfoo\n",
            "5\x00abc\n",
        ],
    )
    def test_counts_frames_when_meta_missing_or_invalid(
        self, cycler_target, tmp_path, meta_content
    ):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        for idx in range(3):
            (current_dir / f"frame_{idx}.png").write_bytes(b"png")
        if meta_content is not None:
            (current_dir / "meta.txt").write_bytes(meta_content.encode("utf-8"))

        state_file = tmp_path / "state"
        env = {
            "POKEBAR_CURRENT_DIR": str(current_dir),
            "POKEBAR_STATE_FILE": str(state_file),
        }

        outputs = [run_cycler(cycler_target, env_overrides=env) for _ in range(4)]
        assert outputs == [
            f"{current_dir}/frame_0.png",
            f"{current_dir}/frame_1.png",
            f"{current_dir}/frame_2.png",
            f"{current_dir}/frame_0.png",
        ]

    def test_falls_back_to_four_frames_when_no_meta_or_frames(
        self, cycler_target, tmp_path
    ):
        current_dir = tmp_path / "empty_current"
        current_dir.mkdir()
        state_file = tmp_path / "state"
        env = {
            "POKEBAR_CURRENT_DIR": str(current_dir),
            "POKEBAR_STATE_FILE": str(state_file),
        }

        outputs = [run_cycler(cycler_target, env_overrides=env) for _ in range(5)]
        assert outputs == [
            f"{current_dir}/frame_0.png",
            f"{current_dir}/frame_1.png",
            f"{current_dir}/frame_2.png",
            f"{current_dir}/frame_3.png",
            f"{current_dir}/frame_0.png",
        ]

    def test_interoperates_with_pokebar_cli(self, cycler_target, tmp_path):
        pokebar_dir = tmp_path / "pokebar_cfg"
        state_file = tmp_path / "state"
        cli_env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path),
            "POKEBAR_DIR": str(pokebar_dir),
        }
        subprocess.run(
            [sys.executable, str(POKEBAR_BIN), "set", "pikachu-run"],
            env=cli_env,
            capture_output=True,
            text=True,
            check=True,
        )

        cycler_env = {
            "POKEBAR_DIR": str(pokebar_dir),
            "POKEBAR_STATE_FILE": str(state_file),
        }
        outputs = [
            run_cycler(cycler_target, env_overrides=cycler_env) for _ in range(5)
        ]
        expected_dir = pokebar_dir / "current"
        assert outputs == [
            f"{expected_dir}/frame_0.png",
            f"{expected_dir}/frame_1.png",
            f"{expected_dir}/frame_2.png",
            f"{expected_dir}/frame_3.png",
            f"{expected_dir}/frame_0.png",
        ]


class TestPokecycleEdgeCases:
    def test_symlinked_shell_fallback_does_not_self_exec_loop(self, tmp_path):
        scripts_dir = tmp_path / "scripts"
        scripts_dir.mkdir()
        sh_copy = scripts_dir / "pokecycle.sh"
        shutil.copy2(POKECYCLE_SH, sh_copy)
        sh_copy.chmod(0o755)
        symlink_bin = scripts_dir / "pokecycle"
        symlink_bin.symlink_to(sh_copy)

        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "meta.txt").write_text("3\n", encoding="utf-8")
        state_file = tmp_path / "state"

        res = subprocess.run(
            [str(symlink_bin)],
            env={
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "POKEBAR_CURRENT_DIR": str(current_dir),
                "POKEBAR_STATE_FILE": str(state_file),
            },
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        assert res.stdout.strip() == f"{current_dir}/frame_0.png"
        assert state_file.read_text(encoding="utf-8") == "1\n"

    def test_concurrent_cycler_invocations_do_not_drop_ticks(
        self, cycler_target, tmp_path
    ):
        if cycler_target.suffix == ".sh" and not shutil.which("flock"):
            pytest.skip("flock is not installed")

        current_dir = tmp_path / "current"
        current_dir.mkdir()
        total_frames = 100
        (current_dir / "meta.txt").write_text(
            f"{total_frames}\n", encoding="utf-8"
        )
        state_file = tmp_path / "state"
        env = {
            "POKEBAR_CURRENT_DIR": str(current_dir),
            "POKEBAR_STATE_FILE": str(state_file),
        }

        workers = 24
        with ThreadPoolExecutor(max_workers=8) as pool:
            outputs = list(
                pool.map(
                    lambda _: run_cycler(cycler_target, env_overrides=env),
                    range(workers),
                )
            )

        assert len(set(outputs)) == workers
        assert state_file.read_text(encoding="utf-8") == f"{workers}\n"

    def test_unwritable_custom_state_file_defaults_to_frame_zero(
        self, cycler_target, tmp_path
    ):
        if os.geteuid() == 0:
            pytest.skip("root ignores read-only file permissions")

        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "meta.txt").write_text("10\n", encoding="utf-8")
        state_file = tmp_path / "readonly_state"
        state_file.write_text("7\n", encoding="utf-8")
        state_file.chmod(0o444)

        try:
            env = {
                "POKEBAR_CURRENT_DIR": str(current_dir),
                "POKEBAR_STATE_FILE": str(state_file),
            }
            assert run_cycler(cycler_target, env_overrides=env) == (
                f"{current_dir}/frame_0.png"
            )
            assert state_file.read_text(encoding="utf-8") == "7\n"
        finally:
            state_file.chmod(0o644)
