"""Unit tests for bin/pokebar CLI fixes and scripts/pokebar-tray.py."""

import importlib.machinery
import importlib.util
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
POKEBAR_BIN = REPO_ROOT / "bin" / "pokebar"
TRAY_SCRIPT = REPO_ROOT / "scripts" / "pokebar-tray.py"
PIKACHU_GIF = REPO_ROOT / "assets" / "pokemon" / "025_pikachu.gif"


def load_pokebar_module():
    """Load bin/pokebar as a Python module."""
    loader = importlib.machinery.SourceFileLoader("pokebar_cli_test", str(POKEBAR_BIN))
    spec = importlib.util.spec_from_loader("pokebar_cli_test", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def load_tray_module(monkeypatch):
    """Load scripts/pokebar-tray.py with a lightweight GTK/gi stub."""
    fake_gi = types.ModuleType("gi")
    fake_gi.require_version = lambda *args, **kwargs: None

    class FakeWindow:
        def __init__(self, *args, **kwargs):
            pass

        def set_title(self, *args):
            pass

        def set_decorated(self, *args):
            pass

        def set_keep_above(self, *args):
            pass

        def set_skip_taskbar_hint(self, *args):
            pass

        def set_skip_pager_hint(self, *args):
            pass

        def set_app_paintable(self, *args):
            pass

        def get_screen(self):
            return types.SimpleNamespace(
                get_rgba_visual=lambda: None,
                is_composited=lambda: False,
            )

        def set_visual(self, *args):
            pass

        def connect(self, *args):
            pass

        def add(self, *args):
            pass

        def move(self, *args):
            pass

        def show_all(self):
            pass

    class FakeImage:
        def __init__(self):
            self.pixbuf = None

        def set_from_pixbuf(self, pb):
            self.pixbuf = pb

    fake_gtk = types.SimpleNamespace(
        Window=FakeWindow,
        WindowType=types.SimpleNamespace(TOPLEVEL=0),
        Image=FakeImage,
        main=lambda: None,
        main_quit=lambda *args: None,
    )
    fake_glib = types.SimpleNamespace(timeout_add=lambda *args: 1)
    fake_gdk = types.SimpleNamespace()
    fake_pixbuf = types.SimpleNamespace(
        Colorspace=types.SimpleNamespace(RGB=0),
        Pixbuf=types.SimpleNamespace(
            new_from_file_at_scale=lambda path, w, h, preserve: ("file", path, w, h),
            new=lambda cs, alpha, bits, w, h: ("blank", w, h),
        ),
    )

    fake_repo = types.ModuleType("gi.repository")
    fake_repo.Gtk = fake_gtk
    fake_repo.Gdk = fake_gdk
    fake_repo.GLib = fake_glib
    fake_repo.GdkPixbuf = fake_pixbuf
    fake_gi.repository = fake_repo

    monkeypatch.setitem(sys.modules, "gi", fake_gi)
    monkeypatch.setitem(sys.modules, "gi.repository", fake_repo)

    spec = importlib.util.spec_from_file_location("pokebar_tray_test", str(TRAY_SCRIPT))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestPokebarCliFixes:
    @pytest.mark.parametrize("flag", ["--help", "-h", "help"])
    def test_help_flags_exit_zero_and_print_usage(self, tmp_path, flag):
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path),
            "POKEBAR_DIR": str(tmp_path / "pokebar"),
        }
        res = subprocess.run(
            [sys.executable, str(POKEBAR_BIN), flag],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0
        assert "Usage: pokebar <command>" in res.stdout
        assert "Unknown Gen 1 Pokémon" not in res.stdout

    def test_ffmpeg_extractor_invokes_start_number_zero(
        self, tmp_path, monkeypatch
    ):
        pokebar = load_pokebar_module()
        out_dir = tmp_path / "frames"
        out_dir.mkdir()
        captured = []

        def fake_run(cmd, **kwargs):
            captured.append((cmd, kwargs))
            (out_dir / "frame_0.png").write_bytes(b"png")
            (out_dir / "frame_1.png").write_bytes(b"png")

        monkeypatch.setattr(pokebar.subprocess, "run", fake_run)
        count = pokebar.extract_frames_ffmpeg(str(PIKACHU_GIF), str(out_dir))
        assert count == 2
        assert len(captured) == 1
        cmd, kwargs = captured[0]
        assert cmd[:4] == ["ffmpeg", "-y", "-i", str(PIKACHU_GIF)]
        assert "-start_number" in cmd
        assert cmd[cmd.index("-start_number") + 1] == "0"
        assert cmd[-1] == str(out_dir / "frame_%d.png")
        assert kwargs.get("check") is True

    @pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")
    def test_ffmpeg_extractor_starts_at_frame_zero(self, tmp_path):
        pokebar = load_pokebar_module()
        out_dir = tmp_path / "frames"
        out_dir.mkdir()

        count = pokebar.extract_frames_ffmpeg(str(PIKACHU_GIF), str(out_dir))
        assert count > 1
        assert (out_dir / "frame_0.png").exists()
        assert (out_dir / f"frame_{count - 1}.png").exists()
        assert not (out_dir / f"frame_{count}.png").exists()

    def test_extract_gif_frames_stages_and_falls_back_cleanly(
        self, tmp_path, monkeypatch
    ):
        pokebar = load_pokebar_module()
        out_dir = tmp_path / "current"
        out_dir.mkdir()
        existing_frame = out_dir / "frame_0.png"
        existing_frame.write_bytes(b"existing-frame")

        def fail_pillow(gif_path, stage_dir):
            (Path(stage_dir) / "frame_99.png").write_bytes(b"partial")
            raise RuntimeError("pillow decode failed")

        def empty_magick(gif_path, stage_dir):
            return 0

        def ok_ffmpeg(gif_path, stage_dir):
            # Ensure partial files from earlier failed extractors were cleaned
            assert not (Path(stage_dir) / "frame_99.png").exists()
            (Path(stage_dir) / "frame_2.png").write_bytes(b"f2")
            (Path(stage_dir) / "frame_10.png").write_bytes(b"f10")
            return 2

        monkeypatch.setattr(pokebar, "extract_frames_pillow", fail_pillow)
        monkeypatch.setattr(pokebar, "extract_frames_imagemagick", empty_magick)
        monkeypatch.setattr(pokebar, "extract_frames_ffmpeg", ok_ffmpeg)
        monkeypatch.setattr(
            pokebar.importlib.util, "find_spec", lambda name: object()
        )
        monkeypatch.setattr(
            pokebar.shutil,
            "which",
            lambda tool: f"/usr/bin/{tool}" if tool in {"magick", "ffmpeg"} else None,
        )

        count = pokebar.extract_gif_frames(str(PIKACHU_GIF), str(out_dir))
        assert count == 2
        assert (out_dir / "frame_0.png").read_bytes() == b"f2"
        assert (out_dir / "frame_1.png").read_bytes() == b"f10"
        assert not (out_dir / "frame_2.png").exists()

    def test_extract_gif_frames_preserves_existing_frames_on_total_failure(
        self, tmp_path, monkeypatch
    ):
        pokebar = load_pokebar_module()
        out_dir = tmp_path / "current"
        out_dir.mkdir()
        (out_dir / "frame_0.png").write_bytes(b"keep-me")
        (out_dir / "frame_1.png").write_bytes(b"keep-me-too")

        monkeypatch.setattr(
            pokebar,
            "extract_frames_pillow",
            lambda *args: (_ for _ in ()).throw(OSError("bad gif")),
        )
        monkeypatch.setattr(
            pokebar.importlib.util, "find_spec", lambda name: object()
        )
        monkeypatch.setattr(pokebar.shutil, "which", lambda tool: None)

        with pytest.raises(RuntimeError, match="Failed to extract frames"):
            pokebar.extract_gif_frames(str(PIKACHU_GIF), str(out_dir))

        assert (out_dir / "frame_0.png").read_bytes() == b"keep-me"
        assert (out_dir / "frame_1.png").read_bytes() == b"keep-me-too"

    def test_reset_cycler_index_resets_and_truncates_custom_state_file(
        self, tmp_path, monkeypatch
    ):
        pokebar = load_pokebar_module()
        custom_state = tmp_path / "custom_idx"
        custom_state.write_text("1234\n", encoding="utf-8")
        shm_state = tmp_path / "shm_idx"
        tmp_state = tmp_path / "tmp_idx"
        shm_state.write_text("5\n", encoding="utf-8")
        tmp_state.write_text("6\n", encoding="utf-8")
        monkeypatch.setenv("POKEBAR_STATE_FILE", str(custom_state))
        monkeypatch.setattr(pokebar, "STATE_SHM", str(shm_state))
        monkeypatch.setattr(pokebar, "STATE_TMP", str(tmp_state))

        pokebar.reset_cycler_index()
        assert custom_state.read_text(encoding="utf-8") == "0\n"
        assert shm_state.read_text(encoding="utf-8") == "5\n"
        assert tmp_state.read_text(encoding="utf-8") == "6\n"

    def test_reset_cycler_index_resets_default_state_files_when_no_override(
        self, tmp_path, monkeypatch
    ):
        pokebar = load_pokebar_module()
        shm_state = tmp_path / "shm_idx"
        tmp_state = tmp_path / "tmp_idx"
        shm_state.write_text("12\n", encoding="utf-8")
        tmp_state.write_text("9\n", encoding="utf-8")
        monkeypatch.delenv("POKEBAR_STATE_FILE", raising=False)
        monkeypatch.setattr(pokebar, "STATE_SHM", str(shm_state))
        monkeypatch.setattr(pokebar, "STATE_TMP", str(tmp_state))

        pokebar.reset_cycler_index()
        assert shm_state.read_text(encoding="utf-8") == "0\n"
        assert tmp_state.read_text(encoding="utf-8") == "0\n"

    def test_atomic_write_text_uses_umask_mode_for_new_files(self, tmp_path):
        pokebar = load_pokebar_module()
        target = tmp_path / "meta.txt"
        old_umask = os.umask(0o022)
        try:
            pokebar._atomic_write_text(str(target), "4\n")
        finally:
            os.umask(old_umask)
        assert target.read_text(encoding="utf-8") == "4\n"
        assert (target.stat().st_mode & 0o777) == 0o644

    def test_frame_helpers_handle_glob_metacharacters_in_dir(
        self, tmp_path, monkeypatch
    ):
        pokebar = load_pokebar_module()
        weird_dir = tmp_path / "bar[1]" / "current"
        weird_dir.mkdir(parents=True)
        for idx in range(3):
            (weird_dir / f"frame_{idx}.png").write_bytes(f"f{idx}".encode("ascii"))

        listed = pokebar._list_numbered_frames(str(weird_dir))
        assert listed == [str(weird_dir / f"frame_{idx}.png") for idx in range(3)]

        def produce_frames(gif_path, stage_dir):
            (Path(stage_dir) / "frame_0.png").write_bytes(b"new0")
            (Path(stage_dir) / "frame_1.png").write_bytes(b"new1")
            return 2

        monkeypatch.setattr(pokebar, "extract_frames_pillow", produce_frames)
        monkeypatch.setattr(
            pokebar.importlib.util, "find_spec", lambda name: object()
        )
        monkeypatch.setattr(pokebar.shutil, "which", lambda tool: None)

        count = pokebar.extract_gif_frames(str(PIKACHU_GIF), str(weird_dir))
        assert count == 2
        assert sorted(p.name for p in weird_dir.iterdir()) == [
            "frame_0.png",
            "frame_1.png",
        ]
        assert (weird_dir / "frame_0.png").read_bytes() == b"new0"
        assert (weird_dir / "frame_1.png").read_bytes() == b"new1"

    def test_pikachu_run_works_with_glob_metacharacters_in_paths(
        self, tmp_path, monkeypatch
    ):
        pokebar = load_pokebar_module()
        assets_dir = tmp_path / "assets[test]"
        special_dir = assets_dir / "special" / "pikachu-run"
        special_dir.mkdir(parents=True)
        (special_dir / "frame_0.png").write_bytes(b"s0")
        (special_dir / "frame_1.png").write_bytes(b"s1")
        current_dir = tmp_path / "current[1]"

        monkeypatch.setattr(pokebar, "ASSETS_DIR", str(assets_dir))
        monkeypatch.setattr(pokebar, "CURRENT_DIR", str(current_dir))
        monkeypatch.setattr(pokebar, "send_notification", lambda *args: None)
        monkeypatch.setattr(pokebar, "reset_cycler_index", lambda: None)

        pokebar.set_pokemon("pikachu-run")
        assert (current_dir / "meta.txt").read_text(encoding="utf-8") == "2\n"
        assert sorted(p.name for p in current_dir.iterdir()) == [
            "frame_0.png",
            "frame_1.png",
            "info.txt",
            "meta.txt",
        ]

    def test_pokebar_current_dir_override_and_corrupt_info_handling(
        self, tmp_path
    ):
        pb_dir = tmp_path / "pokebar"
        override_current = tmp_path / "custom_current"
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path),
            "POKEBAR_DIR": str(pb_dir),
            "POKEBAR_CURRENT_DIR": str(override_current),
        }

        res_set = subprocess.run(
            [sys.executable, str(POKEBAR_BIN), "set", "pikachu"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "#025 Pikachu" in res_set.stdout
        assert (override_current / "frame_0.png").exists()
        assert not (pb_dir / "current").exists()

        # Corrupt info.txt with leading blank line and out-of-range ID should not crash
        (override_current / "info.txt").write_text(
            "\nMewtwo\n999\n", encoding="utf-8"
        )
        res_interact = subprocess.run(
            [sys.executable, str(POKEBAR_BIN), "interact"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert res_interact.stdout.strip() == "Mewtwo: ..."

        res_prev = subprocess.run(
            [sys.executable, str(POKEBAR_BIN), "prev"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "#024 Arbok" in res_prev.stdout

    def test_frame_sort_key_orders_numerically(self):
        pokebar = load_pokebar_module()
        paths = [
            "/tmp/frame_10.png",
            "/tmp/frame_2.png",
            "/tmp/frame_0.png",
            "/tmp/frame_1.png",
        ]
        assert sorted(paths, key=pokebar._frame_sort_key) == [
            "/tmp/frame_0.png",
            "/tmp/frame_1.png",
            "/tmp/frame_2.png",
            "/tmp/frame_10.png",
        ]

    def test_cli_set_status_next_prev_interact_and_invalid(self, tmp_path):
        pb_dir = tmp_path / "pokebar"
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path),
            "POKEBAR_DIR": str(pb_dir),
        }

        res_set = subprocess.run(
            [sys.executable, str(POKEBAR_BIN), "set", "25"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "#025 Pikachu" in res_set.stdout

        res_next = subprocess.run(
            [sys.executable, str(POKEBAR_BIN), "next"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "#026 Raichu" in res_next.stdout

        res_prev = subprocess.run(
            [sys.executable, str(POKEBAR_BIN), "prev"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "#025 Pikachu" in res_prev.stdout

        res_interact = subprocess.run(
            [sys.executable, str(POKEBAR_BIN), "interact"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "Pikachu: Pika Pika!" in res_interact.stdout

        res_bad = subprocess.run(
            [sys.executable, str(POKEBAR_BIN), "set", "missingno"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_bad.returncode == 1
        assert "Unknown Gen 1 Pokémon" in res_bad.stdout

    def test_set_pokemon_prunes_excess_frames_and_leaves_no_temp_files(
        self, tmp_path
    ):
        pb_dir = tmp_path / "pokebar"
        current_dir = pb_dir / "current"
        current_dir.mkdir(parents=True)
        for idx in range(12):
            (current_dir / f"frame_{idx}.png").write_bytes(b"stale")
        (current_dir / "meta.txt").write_text("12\n", encoding="utf-8")

        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path),
            "POKEBAR_DIR": str(pb_dir),
        }
        subprocess.run(
            [sys.executable, str(POKEBAR_BIN), "set", "pikachu-run"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )

        names = sorted(p.name for p in current_dir.iterdir())
        assert names == [
            "frame_0.png",
            "frame_1.png",
            "frame_2.png",
            "frame_3.png",
            "info.txt",
            "meta.txt",
        ]
        assert (current_dir / "meta.txt").read_text(encoding="utf-8") == "4\n"
        assert (current_dir / "info.txt").read_text(encoding="utf-8") == (
            "Pikachu (Running)\n25\n"
        )

        # Seed a huge stale frame index and switch to a GIF sprite
        (current_dir / "frame_99.png").write_bytes(b"stale-99")
        subprocess.run(
            [sys.executable, str(POKEBAR_BIN), "set", "diglett"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        count = int((current_dir / "meta.txt").read_text(encoding="utf-8").strip())
        assert count > 0
        assert not (current_dir / "frame_99.png").exists()
        assert sorted(p.name for p in current_dir.iterdir()) == sorted(
            ["info.txt", "meta.txt"] + [f"frame_{i}.png" for i in range(count)]
        )

    def test_pikachu_run_missing_special_dir_preserves_current_frames(
        self, tmp_path, monkeypatch
    ):
        pokebar = load_pokebar_module()
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "frame_0.png").write_bytes(b"keep-frame")
        monkeypatch.setattr(pokebar, "CURRENT_DIR", str(current_dir))
        monkeypatch.setattr(pokebar, "ASSETS_DIR", str(tmp_path / "no_assets"))
        monkeypatch.setattr(pokebar, "REPO_ROOT", str(tmp_path / "no_repo"))

        with pytest.raises(SystemExit) as exc:
            pokebar.set_pokemon("pikachu-run")
        assert exc.value.code == 1
        assert (current_dir / "frame_0.png").read_bytes() == b"keep-frame"

    @pytest.mark.parametrize("bad_target", ["²", "٢٥", "①"])
    def test_set_pokemon_rejects_non_ascii_digits_without_crashing(
        self, tmp_path, bad_target
    ):
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path),
            "POKEBAR_DIR": str(tmp_path / "pokebar"),
        }
        res = subprocess.run(
            [sys.executable, str(POKEBAR_BIN), "set", bad_target],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 1
        assert "Unknown Gen 1 Pokémon" in res.stdout
        assert "Traceback" not in res.stderr

    def test_get_status_handles_non_ascii_digit_id_safely(
        self, tmp_path, monkeypatch
    ):
        pokebar = load_pokebar_module()
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "info.txt").write_text("Mew\n²\n", encoding="utf-8")
        (current_dir / "meta.txt").write_text("4\n", encoding="utf-8")
        monkeypatch.setattr(pokebar, "CURRENT_DIR", str(current_dir))
        assert pokebar.get_status() == 25

    def test_extract_gif_frames_ignores_non_numeric_frame_files(
        self, tmp_path, monkeypatch
    ):
        pokebar = load_pokebar_module()
        out_dir = tmp_path / "current"
        out_dir.mkdir()

        def produce_with_extra(gif_path, stage_dir):
            (Path(stage_dir) / "frame_0.png").write_bytes(b"f0")
            (Path(stage_dir) / "frame_1.png").write_bytes(b"f1")
            (Path(stage_dir) / "frame_preview.png").write_bytes(b"ignored")
            return 3

        monkeypatch.setattr(pokebar, "extract_frames_pillow", produce_with_extra)
        monkeypatch.setattr(
            pokebar.importlib.util, "find_spec", lambda name: object()
        )
        monkeypatch.setattr(pokebar.shutil, "which", lambda tool: None)

        count = pokebar.extract_gif_frames(str(PIKACHU_GIF), str(out_dir))
        assert count == 2
        assert sorted(p.name for p in out_dir.iterdir()) == [
            "frame_0.png",
            "frame_1.png",
        ]

    def test_pikachu_run_ignores_non_numeric_frame_files(
        self, tmp_path, monkeypatch
    ):
        pokebar = load_pokebar_module()
        assets_dir = tmp_path / "assets"
        special_dir = assets_dir / "special" / "pikachu-run"
        special_dir.mkdir(parents=True)
        (special_dir / "frame_0.png").write_bytes(b"s0")
        (special_dir / "frame_1.png").write_bytes(b"s1")
        (special_dir / "frame_sheet.png").write_bytes(b"ignored")
        current_dir = tmp_path / "current"

        monkeypatch.setattr(pokebar, "ASSETS_DIR", str(assets_dir))
        monkeypatch.setattr(pokebar, "CURRENT_DIR", str(current_dir))
        monkeypatch.setattr(pokebar, "send_notification", lambda *args: None)
        monkeypatch.setattr(pokebar, "reset_cycler_index", lambda: None)

        pokebar.set_pokemon("pikachu-run")
        assert (current_dir / "meta.txt").read_text(encoding="utf-8") == "2\n"
        assert sorted(p.name for p in current_dir.iterdir()) == [
            "frame_0.png",
            "frame_1.png",
            "info.txt",
            "meta.txt",
        ]

    def test_status_and_interact_handle_corrupt_utf8_metadata(
        self, tmp_path, monkeypatch, capsys
    ):
        pokebar = load_pokebar_module()
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "info.txt").write_bytes(b"\xff\xfe\n")
        (current_dir / "meta.txt").write_bytes(b"\xff\xfe\n")
        monkeypatch.setattr(pokebar, "CURRENT_DIR", str(current_dir))
        monkeypatch.setattr(pokebar, "send_notification", lambda *args: None)

        assert pokebar.get_status() == 25
        status_out = capsys.readouterr().out
        assert "Unknown" in status_out
        assert "Frames: ?" in status_out

        pokebar.interact()
        assert "Pokemon:" in capsys.readouterr().out

        # Valid info.txt with corrupt meta.txt preserves name and ID
        (current_dir / "info.txt").write_text("Mew\n151\n", encoding="utf-8")
        assert pokebar.get_status() == 151
        status_out = capsys.readouterr().out
        assert "Mew (ID: #151, Frames: ?)" in status_out

    def test_list_numbered_frames_ignores_directories(self, tmp_path):
        pokebar = load_pokebar_module()
        frame_dir = tmp_path / "frames"
        frame_dir.mkdir()
        (frame_dir / "frame_0.png").write_bytes(b"png")
        (frame_dir / "frame_1.png").mkdir()
        (frame_dir / "frame_2.png").write_bytes(b"png")

        assert pokebar._list_numbered_frames(str(frame_dir)) == [
            str(frame_dir / "frame_0.png"),
            str(frame_dir / "frame_2.png"),
        ]


class TestPokebarTray:
    def test_loads_frames_in_numeric_order_and_hot_reloads(
        self, tmp_path, monkeypatch
    ):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        for idx in range(12):
            (current_dir / f"frame_{idx}.png").write_bytes(b"png")
        (current_dir / "meta.txt").write_text("12\n", encoding="utf-8")
        (current_dir / "info.txt").write_text("Bulbasaur\n1\n", encoding="utf-8")

        monkeypatch.setenv("POKEBAR_CURRENT_DIR", str(current_dir))
        tray = load_tray_module(monkeypatch)

        win = tray.PokeBuddyWindow(size=32, speed=100, x_pos=0, y_pos=0)
        loaded_paths = [frame[1] for frame in win.frames]
        assert loaded_paths == [
            str(current_dir / f"frame_{idx}.png") for idx in range(12)
        ]
        assert win.image.pixbuf == ("file", str(current_dir / "frame_0.png"), 32, 32)

        assert win.tick() is True
        assert win.idx == 1
        assert win.image.pixbuf == ("file", str(current_dir / "frame_1.png"), 32, 32)

        # Simulate hot-swap by replacing sprite metadata and frames
        for idx in range(2, 12):
            (current_dir / f"frame_{idx}.png").unlink()
        (current_dir / "meta.txt").write_text("2\n", encoding="utf-8")
        (current_dir / "info.txt").write_text("Mew\n151\n", encoding="utf-8")
        os.utime(current_dir / "meta.txt", ns=(2_000_000_000, 2_000_000_000))

        assert win.tick() is True
        assert [frame[1] for frame in win.frames] == [
            str(current_dir / "frame_0.png"),
            str(current_dir / "frame_1.png"),
        ]
        assert win.idx == 0

    def test_load_frames_respects_meta_limit_and_ignores_non_numeric(
        self, tmp_path, monkeypatch
    ):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        for idx in range(6):
            (current_dir / f"frame_{idx}.png").write_bytes(b"png")
        (current_dir / "frame_preview.png").write_bytes(b"ignored")
        # Simulate mid-swap window: meta.txt already updated to 3 before pruning
        (current_dir / "meta.txt").write_text("3\n", encoding="utf-8")
        (current_dir / "info.txt").write_text("Mew\n151\n", encoding="utf-8")

        monkeypatch.setenv("POKEBAR_CURRENT_DIR", str(current_dir))
        tray = load_tray_module(monkeypatch)
        win = tray.PokeBuddyWindow(size=32, speed=100, x_pos=0, y_pos=0)
        assert [frame[1] for frame in win.frames] == [
            str(current_dir / "frame_0.png"),
            str(current_dir / "frame_1.png"),
            str(current_dir / "frame_2.png"),
        ]

        # Invalid/missing meta falls back to all numbered frames only
        (current_dir / "meta.txt").write_text("²\n", encoding="utf-8")
        win.load_frames()
        assert [frame[1] for frame in win.frames] == [
            str(current_dir / f"frame_{idx}.png") for idx in range(6)
        ]

    def test_on_click_uses_shutil_and_spawns_nonblocking_subprocess(
        self, tmp_path, monkeypatch
    ):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        monkeypatch.setenv("POKEBAR_CURRENT_DIR", str(current_dir))
        tray = load_tray_module(monkeypatch)

        fake_bin = tmp_path / "pokebar"
        fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        fake_bin.chmod(0o755)

        spawned = []
        monkeypatch.setattr(tray.shutil, "which", lambda name: str(fake_bin))
        monkeypatch.setattr(
            tray.subprocess,
            "Popen",
            lambda cmd, **kwargs: spawned.append((cmd, kwargs)),
        )

        win = tray.PokeBuddyWindow()
        assert win.on_click(win, None) is True
        assert len(spawned) == 1
        assert spawned[0][0] == [str(fake_bin), "interact"]

    def test_sprite_signature_detects_atomic_replace_with_same_mtime(
        self, tmp_path, monkeypatch
    ):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "frame_0.png").write_bytes(b"png")
        meta = current_dir / "meta.txt"
        info = current_dir / "info.txt"
        meta.write_text("1\n", encoding="utf-8")
        info.write_text("Pikachu\n25\n", encoding="utf-8")
        fixed_ns = 1_700_000_000_000_000_000
        os.utime(meta, ns=(fixed_ns, fixed_ns))
        os.utime(info, ns=(fixed_ns, fixed_ns))

        monkeypatch.setenv("POKEBAR_CURRENT_DIR", str(current_dir))
        tray = load_tray_module(monkeypatch)
        win = tray.PokeBuddyWindow(size=32, speed=100, x_pos=0, y_pos=0)
        sig_before = win._sprite_sig

        # Replace meta.txt atomically and force identical mtime_ns
        (current_dir / "frame_1.png").write_bytes(b"png")
        tmp_meta = current_dir / ".meta.tmp"
        tmp_meta.write_text("2\n", encoding="utf-8")
        os.replace(tmp_meta, meta)
        os.utime(meta, ns=(fixed_ns, fixed_ns))

        assert tray._current_sprite_signature(str(current_dir)) != sig_before
        assert win.tick() is True
        assert len(win.frames) == 2

    def test_on_click_reaps_finished_children_and_ignores_non_executable(
        self, tmp_path, monkeypatch
    ):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        monkeypatch.setenv("POKEBAR_CURRENT_DIR", str(current_dir))
        tray = load_tray_module(monkeypatch)

        fake_bin = tmp_path / "pokebar"
        fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        fake_bin.chmod(0o644)
        monkeypatch.setattr(tray.shutil, "which", lambda name: str(fake_bin))

        spawned = []
        monkeypatch.setattr(
            tray.subprocess,
            "Popen",
            lambda cmd, **kwargs: spawned.append(cmd),
        )
        win = tray.PokeBuddyWindow()
        assert win.on_click(win, None) is True
        assert spawned == []

        fake_bin.chmod(0o755)
        state = {"rc": None}

        class FakeProc:
            def poll(self):
                return state["rc"]

        monkeypatch.setattr(tray.subprocess, "Popen", lambda cmd, **kwargs: FakeProc())
        assert win.on_click(win, None) is True
        assert len(win._child_procs) == 1

        win.tick()
        assert len(win._child_procs) == 1

        state["rc"] = 0
        win.tick()
        assert win._child_procs == []

    @pytest.mark.parametrize(
        "argv",
        [
            ["pokebar-tray.py", "--size", "0"],
            ["pokebar-tray.py", "--size", "-4"],
            ["pokebar-tray.py", "--speed", "0"],
            ["pokebar-tray.py", "--speed", "-10"],
        ],
    )
    def test_main_rejects_non_positive_size_or_speed(
        self, tmp_path, monkeypatch, argv
    ):
        monkeypatch.setenv("POKEBAR_CURRENT_DIR", str(tmp_path))
        tray = load_tray_module(monkeypatch)
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit) as exc:
            tray.main()
        assert exc.value.code == 2

    def test_load_frames_handles_glob_metacharacters_and_corrupt_meta(
        self, tmp_path, monkeypatch
    ):
        current_dir = tmp_path / "tray[1]" / "current"
        current_dir.mkdir(parents=True)
        for idx in range(3):
            (current_dir / f"frame_{idx}.png").write_bytes(b"png")
        (current_dir / "meta.txt").write_bytes(b"\xff\xfe\n")
        (current_dir / "info.txt").write_text("Mew\n151\n", encoding="utf-8")

        monkeypatch.setenv("POKEBAR_CURRENT_DIR", str(current_dir))
        tray = load_tray_module(monkeypatch)

        assert tray._read_frame_count(str(current_dir)) is None
        win = tray.PokeBuddyWindow(size=32, speed=100, x_pos=0, y_pos=0)
        assert [frame[1] for frame in win.frames] == [
            str(current_dir / f"frame_{idx}.png") for idx in range(3)
        ]

    def test_load_frames_captures_sprite_sig_before_reading_frames(
        self, tmp_path, monkeypatch
    ):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "frame_0.png").write_bytes(b"png")
        meta = current_dir / "meta.txt"
        meta.write_text("1\n", encoding="utf-8")
        info = current_dir / "info.txt"
        info.write_text("Pikachu\n25\n", encoding="utf-8")

        monkeypatch.setenv("POKEBAR_CURRENT_DIR", str(current_dir))
        tray = load_tray_module(monkeypatch)
        win = tray.PokeBuddyWindow(size=32, speed=100, x_pos=0, y_pos=0)

        orig_read_count = tray._read_frame_count

        def mutate_during_load(path):
            count = orig_read_count(path)
            (current_dir / "frame_1.png").write_bytes(b"png")
            tmp_meta = current_dir / ".meta.tmp"
            tmp_meta.write_text("2\n", encoding="utf-8")
            os.replace(tmp_meta, meta)
            return count

        monkeypatch.setattr(tray, "_read_frame_count", mutate_during_load)
        win.load_frames()
        # Next tick must notice the concurrent swap instead of masking it
        monkeypatch.setattr(tray, "_read_frame_count", orig_read_count)
        assert win.tick() is True
        assert len(win.frames) == 2

    def test_load_frames_ignores_frame_named_directories(
        self, tmp_path, monkeypatch
    ):
        current_dir = tmp_path / "current"
        current_dir.mkdir()
        (current_dir / "frame_0.png").write_bytes(b"png")
        (current_dir / "frame_1.png").mkdir()
        (current_dir / "frame_2.png").write_bytes(b"png")
        (current_dir / "meta.txt").write_text("3\n", encoding="utf-8")
        (current_dir / "info.txt").write_text("Mew\n151\n", encoding="utf-8")

        monkeypatch.setenv("POKEBAR_CURRENT_DIR", str(current_dir))
        tray = load_tray_module(monkeypatch)
        win = tray.PokeBuddyWindow(size=32, speed=100, x_pos=0, y_pos=0)
        assert [frame[1] for frame in win.frames] == [
            str(current_dir / "frame_0.png"),
            str(current_dir / "frame_2.png"),
        ]
