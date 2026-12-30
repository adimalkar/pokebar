#!/usr/bin/env python3
"""
pokebar-tray.py - Standalone Desktop Pet & System Tray companion for any DE/WM
Author: Aditya Malkar (https://github.com/adimalkar)
License: MIT

Works on GNOME, KDE, XFCE, i3, Sway, Hyprland, Cinnamon, MATE, etc.
Can run as a floating desktop pet or in the system tray.
"""

import argparse
import glob
import os
import re
import shutil
import signal
import subprocess
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib, GdkPixbuf

HOME = os.path.expanduser("~")
POKEBAR_DIR = os.environ.get("POKEBAR_DIR") or os.path.join(HOME, ".config", "pokebar")
CURRENT_DIR = os.environ.get("POKEBAR_CURRENT_DIR") or os.path.join(POKEBAR_DIR, "current")


def _frame_sort_key(path):
    """Sort frame_<N>.png numerically by frame index."""
    match = re.search(r"frame_(\d+)\.png$", os.path.basename(path))
    return (0, int(match.group(1))) if match else (1, path)


def _read_frame_count(current_dir=None):
    """Return positive frame count from meta.txt, or None if missing/invalid."""
    target_dir = current_dir or CURRENT_DIR
    meta_path = os.path.join(target_dir, "meta.txt")
    try:
        with open(meta_path, encoding="utf-8") as mf:
            raw = mf.readline().strip()
    except (OSError, UnicodeDecodeError):
        return None
    if raw.isascii() and raw.isdigit():
        count = int(raw)
        if count > 0:
            return count
    return None


def _current_sprite_signature(current_dir=None):
    """Return stat signature of active sprite metadata to detect hot-swaps."""
    target_dir = current_dir or CURRENT_DIR
    sig = []
    for fname in ("meta.txt", "info.txt"):
        fpath = os.path.join(target_dir, fname)
        try:
            st = os.stat(fpath)
            sig.append((st.st_mtime_ns, st.st_ino, st.st_size))
        except OSError:
            sig.append(None)
    return tuple(sig)


class PokeBuddyWindow(Gtk.Window):
    def __init__(self, size=32, speed=100, x_pos=10, y_pos=10):
        super().__init__(Gtk.WindowType.TOPLEVEL)
        self.size = size
        self.speed = speed
        self.idx = 0
        self.frames = []
        self._sprite_sig = None
        self._child_procs = []

        self.set_title("PokeBar Desktop Pet")
        self.set_decorated(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_app_paintable(True)

        # Make background transparent
        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual and screen.is_composited():
            self.set_visual(visual)

        self.connect("draw", self.on_draw)
        self.connect("button-press-event", self.on_click)
        self.connect("destroy", Gtk.main_quit)

        # Image widget
        self.image = Gtk.Image()
        self.add(self.image)

        self.load_frames()
        self.move(x_pos, y_pos)
        self.show_all()

        GLib.timeout_add(self.speed, self.tick)

    def load_frames(self):
        sig = _current_sprite_signature()
        pattern = os.path.join(glob.escape(CURRENT_DIR), "frame_*.png")
        frame_limit = _read_frame_count(CURRENT_DIR)
        numbered = []
        for path in glob.glob(pattern):
            match = re.fullmatch(r"frame_(\d+)\.png", os.path.basename(path))
            if not match or not os.path.isfile(path):
                continue
            idx = int(match.group(1))
            if frame_limit is not None and idx >= frame_limit:
                continue
            numbered.append((idx, path))
        files = [path for _, path in sorted(numbered)]
        self.frames = []
        for f in files:
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(f, self.size, self.size, True)
                self.frames.append(pb)
            except Exception:
                pass
        if not self.frames:
            # Fallback
            self.frames = [GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, self.size, self.size)]
        self.idx = 0
        self._sprite_sig = sig
        self.image.set_from_pixbuf(self.frames[0])

    def _reap_children(self):
        """Reap any finished interaction subprocesses to avoid zombie accumulation."""
        alive = []
        for proc in self._child_procs:
            try:
                if proc.poll() is None:
                    alive.append(proc)
            except Exception:
                pass
        self._child_procs = alive

    def tick(self):
        self._reap_children()
        sig = _current_sprite_signature()
        if sig != self._sprite_sig:
            self.load_frames()
            return True
        if self.frames:
            self.idx = (self.idx + 1) % len(self.frames)
            self.image.set_from_pixbuf(self.frames[self.idx])
        return True

    def on_draw(self, widget, cr):
        cr.set_source_rgba(0, 0, 0, 0)
        cr.set_operator(0) # CAIRO_OPERATOR_CLEAR
        cr.paint()
        cr.set_operator(2) # CAIRO_OPERATOR_OVER
        return False

    def on_click(self, widget, event):
        # Trigger interaction without blocking the GTK main loop
        self._reap_children()
        pokebar_bin = shutil.which("pokebar") or os.path.join(
            HOME, ".local", "bin", "pokebar"
        )
        if (
            pokebar_bin
            and os.path.isfile(pokebar_bin)
            and os.access(pokebar_bin, os.X_OK)
        ):
            try:
                proc = subprocess.Popen(
                    [pokebar_bin, "interact"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                if proc is not None:
                    self._child_procs.append(proc)
            except OSError:
                pass
        return True

def main():
    parser = argparse.ArgumentParser(description="PokeBar Standalone Desktop Companion")
    parser.add_argument("--size", type=int, default=32, help="Icon size in pixels (default: 32)")
    parser.add_argument("--speed", type=int, default=100, help="Animation tick in ms (default: 100)")
    parser.add_argument("--x", type=int, default=12, help="Initial X position")
    parser.add_argument("--y", type=int, default=6, help="Initial Y position")
    args = parser.parse_args()

    if args.size <= 0:
        parser.error("--size must be a positive integer")
    if args.speed <= 0:
        parser.error("--speed must be a positive integer")

    signal.signal(signal.SIGINT, signal.SIG_DFL)
    PokeBuddyWindow(size=args.size, speed=args.speed, x_pos=args.x, y_pos=args.y)
    Gtk.main()

if __name__ == "__main__":
    main()
