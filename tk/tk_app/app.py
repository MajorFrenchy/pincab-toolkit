import json
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .tabs import build_tabs


APP_TITLE = "Pincab Toolset Tk"
WINDOW_STATE_PATH = Path(__file__).resolve().parents[1] / ".window_state.json"
_BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
ASSETS_DIR = _BUNDLE_ROOT / "assets"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self._app_icon = None
        self._default_geometry = "1580x960"
        self.geometry(self._default_geometry)
        self.minsize(1380, 860)
        self.log_queue = queue.Queue()
        self.tabs = []
        self.screen_var = tk.StringVar()
        self.screen_options = []
        self.log_popup = None
        self.log_popup_text = None
        self.notebook = None
        self.log_box = None
        self._restore_window_geometry()
        self._load_app_icon()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._drain_log_queue)
        self.refresh_current_tab()

    def _load_app_icon(self):
        candidates = [
            _BUNDLE_ROOT / "_internal" / "assets" / "AledCabMaker.png",
            ASSETS_DIR / "AledCabMaker.png",
            Path(__file__).resolve().parents[2] / "assets" / "AledCabMaker.png",
        ]
        for icon_path in candidates:
            if not icon_path.exists():
                continue
            try:
                self._app_icon = tk.PhotoImage(file=str(icon_path))
                self.iconphoto(True, self._app_icon)
                with contextlib.suppress(Exception):
                    self.call("wm", "iconphoto", self._w, self._app_icon)
                with contextlib.suppress(Exception):
                    self.iconname(APP_TITLE)
                return
            except Exception:
                self._app_icon = None

    def _build_ui(self):
        root = ttk.Frame(self, padding=10)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        header = ttk.Frame(root)
        header.grid(row=0, column=0, sticky="ew")

        ttk.Label(header, text=APP_TITLE, font=("TkDefaultFont", 14, "bold")).pack(side="left")
        screen_row = ttk.Frame(header)
        screen_row.pack(side="right")
        ttk.Button(screen_row, text="Move", command=self._move_to_selected_screen).pack(side="right")
        self.screen_combo = ttk.Combobox(screen_row, textvariable=self.screen_var, state="readonly", width=28)
        self.screen_combo.pack(side="right", padx=(8, 8))
        ttk.Label(screen_row, text="Switch To Screen").pack(side="right")

        notebook = ttk.Notebook(root)
        notebook.grid(row=1, column=0, sticky="nsew", pady=(10, 10))
        notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self.notebook = notebook
        self.tabs = build_tabs(notebook, self)

        log_box = ttk.LabelFrame(root, text="Log", padding=8)
        log_box.grid(row=2, column=0, sticky="nsew", pady=(12, 0))
        log_box.grid_propagate(False)
        log_box.configure(height=220)
        self.log_box = log_box

        log_top = ttk.Frame(log_box)
        log_top.pack(fill="x", pady=(0, 8))
        ttk.Button(log_top, text="Clear", command=self._clear_log).pack(side="right")
        ttk.Button(log_top, text="LOG", command=self._open_log_popup).pack(side="right", padx=(0, 8))

        self.log_widget = tk.Text(log_box, height=12, wrap="word")
        self.log_widget.pack(fill="both", expand=True)

    def log(self, message: str):
        self.log_queue.put(str(message))

    def run_async(self, fn, on_error_message="Task failed"):
        def wrapped():
            try:
                fn()
            except Exception as exc:
                self.log(f"{on_error_message}: {exc}")

        threading.Thread(target=wrapped, daemon=True).start()

    def _drain_log_queue(self):
        try:
            while True:
                line = self.log_queue.get_nowait()
                self.log_widget.insert("end", line + "\n")
                self.log_widget.see("end")
                if self.log_popup_text is not None and self.log_popup_text.winfo_exists():
                    self.log_popup_text.insert("end", line + "\n")
                    self.log_popup_text.see("end")
        except queue.Empty:
            pass
        self.after(100, self._drain_log_queue)

    def _open_log_popup(self):
        if self.log_popup is not None and self.log_popup.winfo_exists():
            self.log_popup.deiconify()
            self.log_popup.lift()
            return

        dlg = tk.Toplevel(self)
        dlg.title("Log Viewer")
        dlg.geometry("1100x700")
        dlg.transient(self)

        outer = ttk.Frame(dlg, padding=10)
        outer.pack(fill="both", expand=True)

        top = ttk.Frame(outer)
        top.pack(fill="x", pady=(0, 8))
        ttk.Button(top, text="Copy Text", command=self._copy_log_text).pack(side="left")
        ttk.Button(top, text="Close", command=dlg.withdraw).pack(side="right")

        text = tk.Text(outer, wrap="word")
        text.pack(fill="both", expand=True)
        text.insert("1.0", self.log_widget.get("1.0", "end-1c"))
        text.see("end")

        self.log_popup = dlg
        self.log_popup_text = text

    def _copy_log_text(self):
        src = self.log_popup_text if self.log_popup_text is not None and self.log_popup_text.winfo_exists() else self.log_widget
        text = src.get("1.0", "end-1c")
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update_idletasks()
        self.log("Copied log text to clipboard.")

    def _clear_log(self):
        self.log_widget.delete("1.0", "end")
        if self.log_popup_text is not None and self.log_popup_text.winfo_exists():
            self.log_popup_text.delete("1.0", "end")

    def refresh_all(self):
        self._refresh_screens()
        for tab in self.tabs:
            tab.refresh()
        self.log("Refreshed Tk device lists.")

    def refresh_current_tab(self):
        self._refresh_screens()
        if not self.notebook or not self.tabs:
            return
        try:
            current_index = self.notebook.index(self.notebook.select())
        except Exception:
            current_index = 0
        if 0 <= current_index < len(self.tabs):
            current_tab = self.tabs[current_index]
            self._update_log_visibility(current_tab)
            current_tab.refresh()

    def _update_log_visibility(self, current_tab):
        if self.log_box is None:
            return
        show_log = getattr(current_tab, "title", "") != "About"
        is_mapped = bool(self.log_box.winfo_manager())
        if show_log and not is_mapped:
            self.log_box.grid(row=2, column=0, sticky="ew")
        elif not show_log and is_mapped:
            self.log_box.grid_remove()

    def _on_tab_changed(self, _event=None):
        self.refresh_current_tab()

    def _restore_window_geometry(self):
        try:
            state = json.loads(WINDOW_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            return
        geometry = str(state.get("geometry", "")).strip()
        if geometry and "x" in geometry and "+" in geometry:
            self.geometry(geometry)

    def _save_window_geometry(self):
        try:
            WINDOW_STATE_PATH.write_text(
                json.dumps({"geometry": self.geometry()}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _on_close(self):
        self._save_window_geometry()
        self.destroy()

    def _detect_screens(self):
        screens = []
        try:
            cp = subprocess.run(
                ["xrandr", "--query"],
                capture_output=True,
                text=True,
                check=False,
            )
            if cp.returncode == 0:
                for line in cp.stdout.splitlines():
                    match = re.match(r"^(\S+)\s+connected(?:\s+primary)?\s+(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", line)
                    if match:
                        name = match.group(1)
                        width = int(match.group(2))
                        height = int(match.group(3))
                        x = int(match.group(4))
                        y = int(match.group(5))
                        screens.append(
                            {
                                "label": f"{name} ({width}x{height})",
                                "name": name,
                                "width": width,
                                "height": height,
                                "x": x,
                                "y": y,
                            }
                        )
        except Exception:
            pass
        if not screens:
            screens.append(
                {
                    "label": f"Current Screen ({self.winfo_screenwidth()}x{self.winfo_screenheight()})",
                    "name": "current",
                    "width": self.winfo_screenwidth(),
                    "height": self.winfo_screenheight(),
                    "x": 0,
                    "y": 0,
                }
            )
        return screens

    def _refresh_screens(self):
        current = self.screen_var.get().strip()
        self.screen_options = self._detect_screens()
        labels = [screen["label"] for screen in self.screen_options]
        self.screen_combo["values"] = labels
        if current in labels:
            self.screen_var.set(current)
        elif labels:
            self.screen_var.set(labels[0])

    def _move_to_selected_screen(self):
        label = self.screen_var.get().strip()
        screen = next((item for item in self.screen_options if item["label"] == label), None)
        if not screen:
            return
        self.update_idletasks()
        width = self.winfo_width()
        height = self.winfo_height()
        x = screen["x"] + max((screen["width"] - width) // 2, 0)
        y = screen["y"] + max((screen["height"] - height) // 2, 0)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.log(f"Moved window to {screen['label']}.")


def main():
    app = App()
    app.mainloop()
