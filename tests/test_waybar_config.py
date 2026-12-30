"""Unit tests for Waybar config detection and patching in bin/pokebar."""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
POKEBAR_PATH = REPO_ROOT / "bin" / "pokebar"


def load_pokebar():
    """Load the standalone bin/pokebar CLI script as a Python module."""
    loader = importlib.machinery.SourceFileLoader("pokebar_cli", str(POKEBAR_PATH))
    spec = importlib.util.spec_from_loader("pokebar_cli", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


pokebar = load_pokebar()


class TestFindWaybarPosition:
    def test_detects_left_center_right(self):
        cfg = json.dumps(
            {
                "modules-left": ["hyprland/workspaces"],
                "modules-center": ["image#pokemon", "clock"],
                "modules-right": ["tray"],
            },
            indent=4,
        )
        assert pokebar.find_waybar_position(cfg) == "modules-center"

    def test_detects_legacy_image_pikachu(self):
        cfg = '{"modules-right": ["clock", "image#pikachu"]}'
        assert pokebar.find_waybar_position(cfg) == "modules-right"

    def test_ignores_commented_out_module_and_group(self):
        cfg = """{
            // "modules-left": ["image#pokemon"],
            "modules-left": [
                // "image#pokemon",
                /* "image#pikachu", */
                "hyprland/workspaces"
            ],
            "modules-right": [
                "clock",
                "image#pokemon"
            ]
        }"""
        assert pokebar.find_waybar_position(cfg) == "modules-right"

    def test_ignores_module_definition_object(self):
        cfg = """{
            "modules-left": ["hyprland/workspaces"],
            "image#pokemon": {
                "exec": "$HOME/.config/pokebar/scripts/pokecycle"
            }
        }"""
        assert pokebar.find_waybar_position(cfg) is None

    def test_ignores_nested_modules_group_keys(self):
        cfg = """{
            "modules-left": ["hyprland/workspaces"],
            "group/nested": {
                "modules-left": ["image#pokemon"],
                "modules-right": ["clock"]
            },
            "modules-right": ["tray"]
        }"""
        assert pokebar.find_waybar_position(cfg) is None


class TestPatchWaybarConfig:
    def test_move_from_last_element_keeps_valid_json(self):
        cfg = """{
    "modules-left": [
        "hyprland/workspaces"
    ],
    "modules-right": [
        "pulseaudio",
        "clock",
        "image#pokemon"
    ]
}"""
        patched = pokebar.patch_waybar_config(cfg, "modules-left")
        parsed = json.loads(patched)
        assert parsed["modules-left"] == ["image#pokemon", "hyprland/workspaces"]
        assert parsed["modules-right"] == ["pulseaudio", "clock"]

    def test_move_from_only_element_keeps_valid_json(self):
        cfg = """{
    "modules-center": [
        "image#pokemon"
    ],
    "modules-right": [
        "clock"
    ]
}"""
        patched = pokebar.patch_waybar_config(cfg, "modules-right")
        parsed = json.loads(patched)
        assert parsed["modules-center"] == []
        assert parsed["modules-right"] == ["image#pokemon", "clock"]

    def test_insert_into_empty_single_line_array(self):
        cfg = '{"modules-left": ["workspaces", "image#pokemon"], "modules-center": []}'
        patched = pokebar.patch_waybar_config(cfg, "modules-center")
        parsed = json.loads(patched)
        assert parsed["modules-left"] == ["workspaces"]
        assert parsed["modules-center"] == ["image#pokemon"]

    def test_insert_into_empty_multiline_array(self):
        cfg = """{
  "modules-center": [
  ],
  "modules-right": [
    "image#pokemon"
  ]
}"""
        patched = pokebar.patch_waybar_config(cfg, "modules-center")
        parsed = json.loads(patched)
        assert parsed["modules-center"] == ["image#pokemon"]
        assert parsed["modules-right"] == []

    def test_single_line_arrays_and_middle_removal(self):
        cfg = (
            '{"modules-left": ["a", "image#pokemon", "b"], '
            '"modules-right": ["clock"]}'
        )
        patched = pokebar.patch_waybar_config(cfg, "modules-right")
        parsed = json.loads(patched)
        assert parsed["modules-left"] == ["a", "b"]
        assert parsed["modules-right"] == ["image#pokemon", "clock"]

    def test_preserves_jsonc_comments_and_module_block(self):
        cfg = """// Top-level Waybar config
{
    "modules-left": [
        // keep this comment
        "hyprland/workspaces"
    ],
    "modules-right": [
        "clock",
        "image#pikachu"
    ],
    "image#pokemon": {
        "exec": "~/.config/pokebar/scripts/pokecycle",
        "format": "[demo]"
    }
}"""
        patched = pokebar.patch_waybar_config(cfg, "modules-left")
        assert "// Top-level Waybar config" in patched
        assert "// keep this comment" in patched
        assert '"image#pokemon": {' in patched
        assert pokebar.find_waybar_position(patched) == "modules-left"
        assert '"image#pikachu"' not in patched

    def test_deduplicates_multiple_entries_and_is_idempotent(self):
        cfg = """{
    "modules-left": [
        "image#pikachu",
        "workspaces"
    ],
    "modules-right": [
        "clock",
        "image#pokemon"
    ]
}"""
        once = pokebar.patch_waybar_config(cfg, "modules-left")
        twice = pokebar.patch_waybar_config(once, "modules-left")
        parsed = json.loads(twice)
        assert parsed["modules-left"] == ["image#pokemon", "workspaces"]
        assert parsed["modules-right"] == ["clock"]

    def test_multi_bar_array_config(self):
        cfg = json.dumps(
            [
                {"modules-left": ["workspaces"], "modules-right": ["clock"]},
                {"modules-left": ["taskbar"], "modules-right": ["image#pokemon"]},
            ],
            indent=2,
        )
        patched_left = pokebar.patch_waybar_config(cfg, "modules-left")
        parsed = json.loads(patched_left)
        assert parsed[0]["modules-left"] == ["image#pokemon", "workspaces"]
        assert parsed[1]["modules-right"] == []

    def test_missing_target_group_raises_value_error(self):
        cfg = '{"modules-left": ["clock"]}'
        with pytest.raises(ValueError, match="modules-center"):
            pokebar.patch_waybar_config(cfg, "modules-center")

    def test_patch_ignores_nested_modules_groups_in_single_and_multi_bar(self):
        nested = """{
    "modules-left": ["image#pokemon", "workspaces"],
    "group/nested": {
        "modules-left": ["image#pokemon"],
        "modules-right": ["clock"]
    }
}"""
        with pytest.raises(ValueError, match="modules-right"):
            pokebar.patch_waybar_config(nested, "modules-right")

        single = """{
    "modules-left": ["workspaces"],
    "group/nested": {
        "modules-left": ["image#pokemon"]
    },
    "modules-right": ["clock"]
}"""
        patched = json.loads(pokebar.patch_waybar_config(single, "modules-right"))
        assert patched["modules-right"] == ["image#pokemon", "clock"]
        assert patched["group/nested"]["modules-left"] == ["image#pokemon"]

        multi = json.dumps(
            [
                {
                    "modules-left": ["workspaces"],
                    "custom/sub": {"modules-right": ["image#pokemon"]},
                },
                {
                    "modules-left": ["taskbar"],
                    "modules-right": ["clock"],
                },
            ],
            indent=2,
        )
        patched_multi = json.loads(pokebar.patch_waybar_config(multi, "modules-right"))
        assert patched_multi[0]["custom/sub"]["modules-right"] == ["image#pokemon"]
        assert patched_multi[1]["modules-right"] == ["image#pokemon", "clock"]

    def test_insert_into_empty_array_with_block_comment_before_close(self):
        cfg = """{
    "modules-left": ["image#pokemon"],
    "modules-center": [
        /* empty
        */ ]
}"""
        patched = pokebar.patch_waybar_config(cfg, "modules-center")
        assert '        /* empty\n        */ ]' in patched
        assert '*/ \t"image#pokemon"' not in patched
        assert '            "image#pokemon"\n' in patched
        assert pokebar.find_waybar_position(patched) == "modules-center"

    def test_remove_last_item_preserves_inline_block_comment(self):
        cfg = """{
    "modules-left": ["workspaces"],
    "modules-right": ["clock", /* keep */ "image#pokemon"]
}"""
        patched = pokebar.patch_waybar_config(cfg, "modules-left")
        assert "/* keep */" in patched
        assert pokebar.find_waybar_position(patched) == "modules-left"
        stripped = patched.replace("/* keep */", "")
        parsed = json.loads(stripped)
        assert parsed["modules-left"] == ["image#pokemon", "workspaces"]
        assert parsed["modules-right"] == ["clock"]


class TestWaybarConfigDiscoveryAndCli:
    def test_set_and_get_waybar_position_with_xdg_config_home(
        self, tmp_path, monkeypatch
    ):
        waybar_dir = tmp_path / "waybar"
        waybar_dir.mkdir()
        # Stub empty `config` plus real `config.jsonc` with modules-*
        (waybar_dir / "config").write_text('{"layer": "top"}\n', encoding="utf-8")
        jsonc_path = waybar_dir / "config.jsonc"
        jsonc_path.write_text(
            json.dumps(
                {
                    "modules-left": ["workspaces"],
                    "modules-center": [],
                    "modules-right": ["clock", "image#pokemon"],
                },
                indent=4,
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

        group, path = pokebar.get_waybar_position()
        assert group == "modules-right"
        assert path == str(jsonc_path.resolve())

        pokebar.set_waybar_position("center", reload_waybar=False)
        group_after, _ = pokebar.get_waybar_position()
        assert group_after == "modules-center"

        updated = json.loads(jsonc_path.read_text(encoding="utf-8"))
        assert updated["modules-center"] == ["image#pokemon"]
        assert updated["modules-right"] == ["clock"]

    def test_cli_position_command_end_to_end(self, tmp_path):
        waybar_dir = tmp_path / "waybar"
        waybar_dir.mkdir()
        cfg_file = waybar_dir / "config.jsonc"
        cfg_file.write_text(
            '{\n  "modules-left": ["workspaces"],\n'
            '  "modules-right": ["image#pokemon"]\n}\n',
            encoding="utf-8",
        )
        env = os.environ.copy()
        env["XDG_CONFIG_HOME"] = str(tmp_path)
        env["PATH"] = "/usr/bin:/bin"

        res = subprocess.run(
            [sys.executable, str(POKEBAR_PATH), "position", "left"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "modules-left" in res.stdout

        check_res = subprocess.run(
            [sys.executable, str(POKEBAR_PATH), "position"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "Waybar Position: modules-left" in check_res.stdout
        assert json.loads(cfg_file.read_text(encoding="utf-8")) == {
            "modules-left": ["image#pokemon", "workspaces"],
            "modules-right": [],
        }

    def test_set_waybar_position_handles_missing_pkill_and_failed_reload(
        self, tmp_path, monkeypatch, capsys
    ):
        cfg_file = tmp_path / "config.jsonc"
        cfg_file.write_text(
            '{\n  "modules-left": ["workspaces"],\n'
            '  "modules-right": ["image#pokemon"]\n}\n',
            encoding="utf-8",
        )

        # Missing pkill should not raise FileNotFoundError
        monkeypatch.setattr(
            pokebar.shutil,
            "which",
            lambda cmd: "/usr/bin/waybar" if cmd == "waybar" else None,
        )
        pokebar.set_waybar_position(
            "left", config_path=str(cfg_file), reload_waybar=True
        )
        out = capsys.readouterr().out
        assert "Moved Pokémon module" in out
        assert "Reloaded Waybar" not in out

        # Non-zero pkill exit status should not claim reload succeeded
        monkeypatch.setattr(
            pokebar.shutil,
            "which",
            lambda cmd: f"/usr/bin/{cmd}" if cmd in {"waybar", "pkill"} else None,
        )
        monkeypatch.setattr(
            pokebar.subprocess,
            "run",
            lambda *args, **kwargs: type("Res", (), {"returncode": 1})(),
        )
        pokebar.set_waybar_position(
            "right", config_path=str(cfg_file), reload_waybar=True
        )
        out = capsys.readouterr().out
        assert "Reloaded Waybar" not in out

        # Zero pkill exit status prints reload confirmation
        monkeypatch.setattr(
            pokebar.subprocess,
            "run",
            lambda *args, **kwargs: type("Res", (), {"returncode": 0})(),
        )
        pokebar.set_waybar_position(
            "left", config_path=str(cfg_file), reload_waybar=True
        )
        out = capsys.readouterr().out
        assert "Reloaded Waybar successfully!" in out

    def test_set_waybar_position_writes_atomically_and_preserves_mode(
        self, tmp_path, monkeypatch
    ):
        cfg_file = tmp_path / "config.jsonc"
        cfg_file.write_text(
            '{\n  "modules-left": ["workspaces"],\n'
            '  "modules-right": ["image#pokemon"]\n}\n',
            encoding="utf-8",
        )
        cfg_file.chmod(0o644)

        replaced = []
        orig_replace = pokebar.os.replace

        def track_replace(src, dst):
            replaced.append((src, dst))
            return orig_replace(src, dst)

        monkeypatch.setattr(pokebar.os, "replace", track_replace)
        pokebar.set_waybar_position(
            "left", config_path=str(cfg_file), reload_waybar=False
        )
        assert len(replaced) == 1
        assert replaced[0][1] == str(cfg_file.resolve())
        assert (cfg_file.stat().st_mode & 0o777) == 0o644
        assert json.loads(cfg_file.read_text(encoding="utf-8")) == {
            "modules-left": ["image#pokemon", "workspaces"],
            "modules-right": [],
        }
