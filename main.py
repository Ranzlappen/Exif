"""
MetaTable v0.1.0 - Ultra-lightweight portable EXIF & metadata editor.

Single-file application using Dear PyGui for the GUI and ExifTool for
metadata reading/writing. Designed to be packaged into one portable .exe
via PyInstaller.

Copyright (c) 2024 MetaTable Contributors
License: MIT
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

import dearpygui.dearpygui as dpg

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

APP_NAME = "MetaTable"
APP_VERSION = "0.1.0"
WINDOW_WIDTH = 1400
WINDOW_HEIGHT = 900
FILE_PANEL_WIDTH = 260
TABLE_ROW_HEIGHT = 22

# Tag used to mark the end of ExifTool output in stay_open mode
_ET_SENTINEL = "{ready}"


def get_exiftool_path() -> str:
    """Locate the exiftool executable.

    Search order:
      1. PyInstaller bundle (sys._MEIPASS)
      2. Same directory as this script / exe
      3. System PATH
    """
    # 1. PyInstaller frozen bundle
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        bundled = os.path.join(sys._MEIPASS, "exiftool.exe")
        if os.path.isfile(bundled):
            return bundled

    # 2. Next to the script / exe
    if getattr(sys, "frozen", False):
        app_dir = os.path.dirname(sys.executable)
    else:
        app_dir = os.path.dirname(os.path.abspath(__file__))

    local = os.path.join(app_dir, "exiftool.exe")
    if os.path.isfile(local):
        return local

    # Also check without .exe for Linux/macOS
    local_nix = os.path.join(app_dir, "exiftool")
    if os.path.isfile(local_nix):
        return local_nix

    # 3. Fallback to PATH
    which = shutil.which("exiftool")
    if which:
        return which

    return "exiftool"


# ---------------------------------------------------------------------------
# ExifTool Backend — persistent process for speed
# ---------------------------------------------------------------------------

class ExifToolBackend:
    """Manages a persistent ExifTool process using -stay_open mode."""

    def __init__(self, executable: str | None = None) -> None:
        self.executable: str = executable or get_exiftool_path()
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        """Start the persistent ExifTool process."""
        if self._process is not None:
            return
        try:
            startupinfo = None
            if sys.platform == "win32":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE

            self._process = subprocess.Popen(
                [
                    self.executable,
                    "-stay_open",
                    "True",
                    "-@",
                    "-",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                startupinfo=startupinfo,
            )
        except FileNotFoundError:
            raise RuntimeError(
                f"ExifTool not found at '{self.executable}'. "
                "Download it from https://exiftool.org and place "
                "exiftool.exe in the application directory."
            )
        except OSError as e:
            self._process = None
            raise RuntimeError(
                f"Failed to start ExifTool: {e}"
            )

    def stop(self) -> None:
        """Gracefully shut down the ExifTool process."""
        if self._process is None:
            return
        try:
            self._send_command("-stay_open", "False")
            self._process.communicate(timeout=5)
        except Exception:
            self._process.kill()
        finally:
            self._process = None

    def _send_command(self, *args: str) -> None:
        """Write arguments to ExifTool's stdin (one per line)."""
        assert self._process and self._process.stdin
        for arg in args:
            self._process.stdin.write((arg + "\n").encode("utf-8"))
        self._process.stdin.flush()

    # -- core execute --------------------------------------------------------

    def execute(self, *args: str) -> str:
        """Send a command to the running ExifTool and return stdout."""
        with self._lock:
            if self._process is None:
                self.start()

            # Restart if the process died since last call
            if self._process is not None and self._process.poll() is not None:
                self._process = None
                self.start()

            assert self._process and self._process.stdin and self._process.stdout

            try:
                # Write args + execute sentinel
                for arg in args:
                    self._process.stdin.write((arg + "\n").encode("utf-8"))
                self._process.stdin.write(b"-execute\n")
                self._process.stdin.flush()

                # Read until sentinel line
                output_lines: list[str] = []
                while True:
                    line = self._process.stdout.readline()
                    if not line:
                        break
                    text = line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if text.strip() == _ET_SENTINEL:
                        break
                    output_lines.append(text)

                return "\n".join(output_lines)
            except OSError as e:
                self._process = None
                raise RuntimeError(
                    f"ExifTool communication failed: {e}. "
                    f"The process may have crashed."
                )

    # -- high-level methods --------------------------------------------------

    def read_metadata(self, filepath: str) -> list[dict[str, Any]]:
        """Read all metadata from a file, returned as list of tag dicts.

        Each dict has: Group, Tag, Value, Writable, Description.
        """
        raw = self.execute("-j", "-G", "-n", "-all", filepath)
        if not raw.strip():
            return []

        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []

        if not data or not isinstance(data, list):
            return []

        result: list[dict[str, Any]] = []
        record = data[0]  # single-file mode

        for full_tag, value in record.items():
            if full_tag == "SourceFile":
                continue

            # Parse "Group:TagName" format
            if ":" in full_tag:
                group, tag_name = full_tag.split(":", 1)
            else:
                group = "Other"
                tag_name = full_tag

            # Determine writability heuristic
            writable = self._is_writable(group)

            # Format the value for display
            display_value = self._format_value(value)

            result.append({
                "Group": group,
                "Tag": tag_name,
                "Value": display_value,
                "RawValue": value,
                "FullTag": full_tag,
                "Writable": "Yes" if writable else "No",
                "Description": "",
            })

        return result

    def write_metadata(
        self, filepath: str, tags: dict[str, str]
    ) -> tuple[bool, str]:
        """Write metadata tags to a file. Returns (success, message).

        Uses ExifTool's default backup mode (_original files).
        """
        if not tags:
            return False, "No tags to write."

        args: list[str] = []
        for tag, value in tags.items():
            args.append(f"-{tag}={value}")
        args.append(filepath)

        output = self.execute(*args)

        if "1 image files updated" in output or "image files updated" in output:
            return True, output.strip()
        elif "nothing to do" in output.lower():
            return True, "No changes needed."
        else:
            return False, output.strip() if output.strip() else "Unknown error."

    def list_writable_tags(self) -> list[dict[str, str]]:
        """Get a list of writable tags from ExifTool."""
        raw = self.execute("-listw")
        tags: list[dict[str, str]] = []
        current_group = ""

        for line in raw.splitlines():
            line = line.rstrip()
            if not line:
                continue
            # Group headers end with ':'
            if line.endswith(":") and not line.startswith(" "):
                current_group = line[:-1].strip()
            elif line.startswith("  "):
                tag_name = line.strip()
                if tag_name:
                    tags.append({
                        "Group": current_group,
                        "Tag": tag_name,
                        "FullTag": f"{current_group}:{tag_name}" if current_group else tag_name,
                    })
        return tags

    def get_tag_descriptions(self, filepath: str) -> dict[str, str]:
        """Get human-readable descriptions for tags in a file."""
        raw = self.execute("-j", "-G", "-all", "-s", "-f", filepath)
        # Descriptions come from -listx but that's expensive.
        # For now return empty — descriptions populated lazily.
        return {}

    # -- helpers -------------------------------------------------------------

    @staticmethod
    def _is_writable(group: str) -> bool:
        """Heuristic: most groups except computed/system ones are writable."""
        read_only_groups = {
            "ExifTool", "System", "Composite", "File",
        }
        return group not in read_only_groups

    @staticmethod
    def _format_value(value: Any) -> str:
        """Convert a metadata value to a clean display string."""
        if isinstance(value, str):
            return value
        if isinstance(value, (int, float)):
            return str(value)
        if isinstance(value, list):
            return ", ".join(str(v) for v in value)
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False)
        return str(value)

    def __del__(self) -> None:
        self.stop()


# ---------------------------------------------------------------------------
# MetaTable Application
# ---------------------------------------------------------------------------

class MetaTableApp:
    """Main application class — owns the GUI and ExifTool backend."""

    def __init__(self) -> None:
        # Backend
        self.backend = ExifToolBackend()

        # File state
        self.loaded_files: list[str] = []
        self.current_file: str | None = None
        self.metadata: list[dict[str, Any]] = []

        # Edit state
        self.pending_changes: dict[str, str] = {}  # FullTag -> new value

        # UI state
        self.filter_text: str = ""
        self.sort_column: str = "Group"
        self.sort_ascending: bool = True
        self.writable_tags_cache: list[dict[str, str]] = []

        # DPG tag IDs (set during build)
        self._file_listbox: int | str = 0
        self._table_id: int | str = 0
        self._filter_input: int | str = 0
        self._status_text: int | str = 0
        self._primary_window: int | str = 0
        self._change_count_text: int | str = 0
        self._table_container: int | str = 0

    # -- DPG setup -----------------------------------------------------------

    def setup_dpg(self) -> None:
        """Initialize Dear PyGui context, viewport, and theme."""
        dpg.create_context()
        dpg.create_viewport(
            title=f"{APP_NAME} v{APP_VERSION}",
            width=WINDOW_WIDTH,
            height=WINDOW_HEIGHT,
            min_width=800,
            min_height=500,
        )

        # Apply dark theme
        theme = self._create_theme()
        dpg.bind_theme(theme)

        # Global font (use default, scales well)
        dpg.setup_dearpygui()

    def _create_theme(self) -> int:
        """Build a clean dark theme with accent colours."""
        with dpg.theme() as theme:
            with dpg.theme_component(dpg.mvAll):
                # Window background
                dpg.add_theme_color(dpg.mvThemeCol_WindowBg, (30, 30, 35, 255))
                dpg.add_theme_color(dpg.mvThemeCol_ChildBg, (35, 35, 42, 255))

                # Headers / title bar
                dpg.add_theme_color(dpg.mvThemeCol_TitleBg, (25, 25, 30, 255))
                dpg.add_theme_color(dpg.mvThemeCol_TitleBgActive, (40, 40, 50, 255))
                dpg.add_theme_color(dpg.mvThemeCol_MenuBarBg, (35, 35, 42, 255))

                # Buttons
                dpg.add_theme_color(dpg.mvThemeCol_Button, (55, 90, 160, 255))
                dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered, (70, 110, 190, 255))
                dpg.add_theme_color(dpg.mvThemeCol_ButtonActive, (45, 75, 140, 255))

                # Table
                dpg.add_theme_color(dpg.mvThemeCol_TableHeaderBg, (40, 45, 55, 255))
                dpg.add_theme_color(dpg.mvThemeCol_TableBorderStrong, (55, 60, 70, 255))
                dpg.add_theme_color(dpg.mvThemeCol_TableBorderLight, (45, 50, 58, 255))
                dpg.add_theme_color(dpg.mvThemeCol_TableRowBg, (35, 35, 42, 255))
                dpg.add_theme_color(dpg.mvThemeCol_TableRowBgAlt, (40, 40, 48, 255))

                # Frame / input backgrounds
                dpg.add_theme_color(dpg.mvThemeCol_FrameBg, (45, 48, 58, 255))
                dpg.add_theme_color(dpg.mvThemeCol_FrameBgHovered, (55, 58, 68, 255))
                dpg.add_theme_color(dpg.mvThemeCol_FrameBgActive, (60, 65, 78, 255))

                # Text
                dpg.add_theme_color(dpg.mvThemeCol_Text, (220, 220, 225, 255))

                # Scrollbar
                dpg.add_theme_color(dpg.mvThemeCol_ScrollbarBg, (30, 30, 35, 255))
                dpg.add_theme_color(dpg.mvThemeCol_ScrollbarGrab, (60, 65, 75, 255))

                # Selection / highlight
                dpg.add_theme_color(dpg.mvThemeCol_Header, (55, 90, 160, 100))
                dpg.add_theme_color(dpg.mvThemeCol_HeaderHovered, (65, 100, 175, 150))
                dpg.add_theme_color(dpg.mvThemeCol_HeaderActive, (55, 90, 160, 200))

                # Separator
                dpg.add_theme_color(dpg.mvThemeCol_Separator, (55, 60, 70, 255))

                # Popup
                dpg.add_theme_color(dpg.mvThemeCol_PopupBg, (38, 38, 45, 240))

                # Rounding
                dpg.add_theme_style(dpg.mvStyleVar_FrameRounding, 3)
                dpg.add_theme_style(dpg.mvStyleVar_GrabRounding, 3)
                dpg.add_theme_style(dpg.mvStyleVar_WindowRounding, 4)
                dpg.add_theme_style(dpg.mvStyleVar_ChildRounding, 3)

                # Spacing
                dpg.add_theme_style(dpg.mvStyleVar_ItemSpacing, 8, 4)
                dpg.add_theme_style(dpg.mvStyleVar_FramePadding, 6, 4)

        return theme

    # -- UI construction -----------------------------------------------------

    def build_ui(self) -> None:
        """Build the complete application UI."""
        with dpg.window(tag="primary_window") as self._primary_window:
            self._build_top_bar()

            # Horizontal layout: file panel | main area
            with dpg.group(horizontal=True):
                self._build_file_panel()
                self._build_main_area()

            self._build_bottom_bar()

        dpg.set_primary_window("primary_window", True)

    def _build_top_bar(self) -> None:
        """Top toolbar with load buttons and info."""
        with dpg.group(horizontal=True):
            dpg.add_button(
                label="Load File(s)",
                callback=self._on_load_files,
                width=120,
            )
            dpg.add_button(
                label="Load Folder",
                callback=self._on_load_folder,
                width=120,
            )
            dpg.add_spacer(width=20)
            dpg.add_text(
                "Drag & drop files onto this window, or use the buttons above.",
                color=(150, 150, 160, 255),
            )

        dpg.add_separator()

    def _build_file_panel(self) -> None:
        """Left panel listing loaded files."""
        with dpg.child_window(
            width=FILE_PANEL_WIDTH,
            height=-32,  # leave room for bottom bar
            border=True,
            tag="file_panel",
        ):
            dpg.add_text("Loaded Files", color=(130, 170, 220, 255))
            dpg.add_separator()
            self._file_listbox = dpg.add_listbox(
                items=[],
                num_items=30,
                callback=self._on_file_selected,
                width=-1,
                tag="file_listbox",
            )

    def _build_main_area(self) -> None:
        """Central area with filter box and metadata table."""
        with dpg.child_window(height=-32, border=True, tag="main_area"):
            # Filter / search row
            with dpg.group(horizontal=True):
                dpg.add_text("Filter:")
                self._filter_input = dpg.add_input_text(
                    hint="Type to filter tags...",
                    callback=self._on_filter_changed,
                    on_enter=False,
                    width=300,
                    tag="filter_input",
                )
                dpg.add_spacer(width=20)
                self._change_count_text = dpg.add_text(
                    "",
                    color=(255, 200, 80, 255),
                    tag="change_count_text",
                )

            dpg.add_spacer(height=4)

            # Table container (rebuilt when data changes)
            self._table_container = dpg.add_group(tag="table_container")
            self._build_empty_table()

    def _build_empty_table(self) -> None:
        """Show placeholder when no file is selected."""
        if dpg.does_item_exist("metadata_table"):
            dpg.delete_item("metadata_table")

        with dpg.table(
            parent="table_container",
            tag="metadata_table",
            header_row=True,
            resizable=True,
            sortable=True,
            scrollY=True,
            borders_innerH=True,
            borders_innerV=True,
            borders_outerH=True,
            borders_outerV=True,
            row_background=True,
            height=-1,
            callback=self._on_table_sort,
        ):
            dpg.add_table_column(label="Group", width_fixed=True, init_width_or_weight=100)
            dpg.add_table_column(label="Tag", width_fixed=True, init_width_or_weight=200)
            dpg.add_table_column(label="Value", init_width_or_weight=400)
            dpg.add_table_column(label="Writable", width_fixed=True, init_width_or_weight=70)
            dpg.add_table_column(label="Description", init_width_or_weight=200)

            # Empty state row
            with dpg.table_row():
                dpg.add_text("")
                dpg.add_text("No file selected", color=(120, 120, 130, 255))
                dpg.add_text("Load a file to view its metadata.")
                dpg.add_text("")
                dpg.add_text("")

    def _build_bottom_bar(self) -> None:
        """Bottom bar with action buttons and status."""
        dpg.add_separator()
        with dpg.group(horizontal=True):
            dpg.add_button(
                label="Add New Tag",
                callback=self._on_add_tag,
                width=120,
            )
            dpg.add_button(
                label="Write Changes",
                callback=self._on_write_changes,
                width=130,
            )
            dpg.add_spacer(width=20)
            self._status_text = dpg.add_text(
                "Ready.",
                tag="status_text",
                color=(150, 200, 150, 255),
            )

    # -- Table population ----------------------------------------------------

    def _populate_table(self) -> None:
        """Rebuild the metadata table with current data and filters."""
        # Delete old table
        if dpg.does_item_exist("metadata_table"):
            dpg.delete_item("metadata_table")

        rows = self._get_filtered_sorted_rows()

        with dpg.table(
            parent="table_container",
            tag="metadata_table",
            header_row=True,
            resizable=True,
            sortable=True,
            scrollY=True,
            borders_innerH=True,
            borders_innerV=True,
            borders_outerH=True,
            borders_outerV=True,
            row_background=True,
            height=-1,
            callback=self._on_table_sort,
        ):
            dpg.add_table_column(label="Group", width_fixed=True, init_width_or_weight=100)
            dpg.add_table_column(label="Tag", width_fixed=True, init_width_or_weight=200)
            dpg.add_table_column(label="Value", init_width_or_weight=400)
            dpg.add_table_column(label="Writable", width_fixed=True, init_width_or_weight=70)
            dpg.add_table_column(label="Description", init_width_or_weight=200)

            if not rows:
                with dpg.table_row():
                    dpg.add_text("")
                    dpg.add_text("No matching tags.", color=(120, 120, 130, 255))
                    dpg.add_text("")
                    dpg.add_text("")
                    dpg.add_text("")
                return

            for row in rows:
                full_tag = row["FullTag"]
                is_modified = full_tag in self.pending_changes
                display_value = self.pending_changes.get(full_tag, row["Value"])
                value_color = (255, 200, 80, 255) if is_modified else (220, 220, 225, 255)

                with dpg.table_row():
                    dpg.add_text(row["Group"])
                    dpg.add_text(row["Tag"])

                    # Editable value — click to edit
                    value_tag = f"val__{full_tag}"
                    if dpg.does_item_exist(value_tag):
                        dpg.delete_item(value_tag)

                    dpg.add_input_text(
                        default_value=str(display_value),
                        tag=value_tag,
                        callback=self._on_value_edited,
                        user_data=full_tag,
                        on_enter=True,
                        width=-1,
                    )
                    # Color modified values
                    if is_modified:
                        with dpg.theme() as modified_theme:
                            with dpg.theme_component(dpg.mvInputText):
                                dpg.add_theme_color(
                                    dpg.mvThemeCol_Text,
                                    (255, 200, 80, 255),
                                )
                        dpg.bind_item_theme(value_tag, modified_theme)

                    dpg.add_text(
                        row["Writable"],
                        color=(100, 200, 100, 255) if row["Writable"] == "Yes"
                        else (180, 100, 100, 255),
                    )
                    dpg.add_text(row.get("Description", ""))

        # Update change count display
        self._update_change_count()

    def _get_filtered_sorted_rows(self) -> list[dict[str, Any]]:
        """Apply filter and sort to current metadata."""
        rows = self.metadata

        # Filter
        if self.filter_text:
            pattern = self.filter_text.lower()
            rows = [
                r for r in rows
                if pattern in r["Group"].lower()
                or pattern in r["Tag"].lower()
                or pattern in str(r["Value"]).lower()
                or pattern in r.get("Description", "").lower()
            ]

        # Sort
        key = self.sort_column
        try:
            rows = sorted(
                rows,
                key=lambda r: str(r.get(key, "")).lower(),
                reverse=not self.sort_ascending,
            )
        except Exception:
            pass

        return rows

    def _update_change_count(self) -> None:
        """Update the pending changes counter in the UI."""
        count = len(self.pending_changes)
        if count > 0:
            dpg.set_value("change_count_text", f"{count} pending change(s)")
        else:
            dpg.set_value("change_count_text", "")

    # -- Callbacks -----------------------------------------------------------

    def _on_load_files(self, sender: Any = None, app_data: Any = None) -> None:
        """Open file dialog to select files."""
        with dpg.file_dialog(
            directory_selector=False,
            show=True,
            callback=self._file_dialog_callback,
            cancel_callback=lambda: None,
            width=700,
            height=400,
            modal=True,
        ):
            dpg.add_file_extension(".*", color=(200, 200, 200, 255))
            dpg.add_file_extension(
                ".jpg,.jpeg,.png,.tiff,.tif,.heic,.heif,.webp,.avif,.raw,.cr2,.nef,.arw,.dng",
                color=(0, 255, 0, 255),
                custom_text="[Images]",
            )
            dpg.add_file_extension(
                ".mp4,.mov,.avi,.mkv,.webm,.flv,.wmv",
                color=(0, 200, 255, 255),
                custom_text="[Video]",
            )
            dpg.add_file_extension(
                ".mp3,.flac,.wav,.aac,.ogg,.wma,.m4a",
                color=(255, 200, 0, 255),
                custom_text="[Audio]",
            )
            dpg.add_file_extension(
                ".pdf,.docx,.xlsx,.pptx",
                color=(255, 100, 100, 255),
                custom_text="[Documents]",
            )

    def _on_load_folder(self, sender: Any = None, app_data: Any = None) -> None:
        """Open directory selector."""
        with dpg.file_dialog(
            directory_selector=True,
            show=True,
            callback=self._folder_dialog_callback,
            cancel_callback=lambda: None,
            width=700,
            height=400,
            modal=True,
        ):
            pass

    def _file_dialog_callback(self, sender: Any, app_data: dict) -> None:
        """Handle file dialog selection."""
        selections = app_data.get("selections", {})
        if not selections:
            # Single file selected via file_path_name
            file_path = app_data.get("file_path_name", "")
            if file_path and os.path.isfile(file_path):
                self._add_files([file_path])
        else:
            paths = list(selections.values())
            self._add_files(paths)

    def _folder_dialog_callback(self, sender: Any, app_data: dict) -> None:
        """Handle folder dialog selection."""
        folder = app_data.get("file_path_name", "")
        if not folder or not os.path.isdir(folder):
            return

        files = []
        for entry in os.scandir(folder):
            if entry.is_file():
                files.append(entry.path)
        files.sort()

        if files:
            self._add_files(files)
        else:
            self._set_status("No files found in selected folder.", error=True)

    def _on_file_selected(self, sender: Any, app_data: str) -> None:
        """Handle file selection from the list."""
        if not app_data:
            return

        # Find full path from display name
        for fpath in self.loaded_files:
            if os.path.basename(fpath) == app_data:
                self._load_file_metadata(fpath)
                return

    def _on_filter_changed(self, sender: Any, app_data: str) -> None:
        """Handle filter text changes — rebuild table."""
        self.filter_text = app_data if app_data else ""
        if self.metadata:
            self._populate_table()

    def _on_table_sort(self, sender: Any, sort_specs: Any) -> None:
        """Handle column header click for sorting."""
        if sort_specs is None or len(sort_specs) == 0:
            return

        # sort_specs is list of [column_id, direction]
        try:
            sort_spec = sort_specs[0]
            col_id = sort_spec[0]
            direction = sort_spec[1]  # -1 = descending, 1 = ascending

            # Map column index to name
            col_map = {0: "Group", 1: "Tag", 2: "Value", 3: "Writable", 4: "Description"}
            # Get column index from table children
            table = sender
            columns = dpg.get_item_children(table, slot=0)
            if columns:
                for idx, col in enumerate(columns):
                    if col == col_id:
                        self.sort_column = col_map.get(idx, "Group")
                        break

            self.sort_ascending = (direction >= 0)
            self._populate_table()
        except Exception:
            pass

    def _on_value_edited(self, sender: Any, app_data: str, user_data: str) -> None:
        """Handle inline editing of a tag value."""
        full_tag = user_data
        new_value = app_data.strip()

        # Find original value
        original = ""
        for row in self.metadata:
            if row["FullTag"] == full_tag:
                original = str(row["Value"])
                break

        if new_value == original:
            # Reverted to original — remove from pending
            self.pending_changes.pop(full_tag, None)
        else:
            self.pending_changes[full_tag] = new_value

        self._update_change_count()

        # Recolor the input
        modified_tag = f"val__{full_tag}"
        if dpg.does_item_exist(modified_tag):
            if full_tag in self.pending_changes:
                with dpg.theme() as mod_theme:
                    with dpg.theme_component(dpg.mvInputText):
                        dpg.add_theme_color(
                            dpg.mvThemeCol_Text, (255, 200, 80, 255)
                        )
                dpg.bind_item_theme(modified_tag, mod_theme)

    # -- Add Tag dialog ------------------------------------------------------

    def _on_add_tag(self, sender: Any = None, app_data: Any = None) -> None:
        """Open the Add New Tag dialog."""
        if self.current_file is None:
            self._set_status("Load a file first before adding tags.", error=True)
            return

        # Build the dialog
        if dpg.does_item_exist("add_tag_dialog"):
            dpg.delete_item("add_tag_dialog")

        with dpg.window(
            label="Add New Tag",
            tag="add_tag_dialog",
            modal=True,
            width=550,
            height=350,
            pos=[
                WINDOW_WIDTH // 2 - 275,
                WINDOW_HEIGHT // 2 - 175,
            ],
            on_close=lambda: dpg.delete_item("add_tag_dialog"),
        ):
            dpg.add_text("Enter a tag name (e.g. XMP:Creator, EXIF:Artist)")
            dpg.add_spacer(height=6)

            dpg.add_input_text(
                label="Tag Name",
                tag="new_tag_name",
                hint="Group:TagName",
                width=400,
            )
            dpg.add_spacer(height=4)
            dpg.add_input_text(
                label="Value",
                tag="new_tag_value",
                hint="Enter value...",
                width=400,
            )
            dpg.add_spacer(height=10)

            # Searchable list of writable tags
            dpg.add_text("Or search known writable tags:", color=(130, 170, 220, 255))
            dpg.add_input_text(
                hint="Search writable tags...",
                callback=self._on_search_writable_tags,
                tag="writable_search",
                width=400,
            )
            dpg.add_spacer(height=4)

            dpg.add_listbox(
                items=[],
                num_items=8,
                tag="writable_tags_list",
                callback=self._on_writable_tag_selected,
                width=-1,
            )

            dpg.add_spacer(height=8)
            with dpg.group(horizontal=True):
                dpg.add_button(
                    label="Add Tag",
                    callback=self._on_confirm_add_tag,
                    width=120,
                )
                dpg.add_button(
                    label="Cancel",
                    callback=lambda: dpg.delete_item("add_tag_dialog"),
                    width=100,
                )

        # Load writable tags in background if not cached
        if not self.writable_tags_cache:
            threading.Thread(
                target=self._load_writable_tags, daemon=True
            ).start()
        else:
            self._update_writable_tags_list("")

    def _load_writable_tags(self) -> None:
        """Load writable tags from ExifTool (background thread)."""
        try:
            self.writable_tags_cache = self.backend.list_writable_tags()
            # Update UI from main thread
            if dpg.does_item_exist("writable_tags_list"):
                items = [t["FullTag"] for t in self.writable_tags_cache[:100]]
                dpg.configure_item("writable_tags_list", items=items)
        except Exception as e:
            self._set_status(f"Failed to load writable tags: {e}", error=True)

    def _on_search_writable_tags(self, sender: Any, app_data: str) -> None:
        """Filter the writable tags list."""
        self._update_writable_tags_list(app_data)

    def _update_writable_tags_list(self, search: str) -> None:
        """Update the writable tags listbox based on search."""
        if not dpg.does_item_exist("writable_tags_list"):
            return
        pattern = search.lower() if search else ""
        if pattern:
            matches = [
                t["FullTag"] for t in self.writable_tags_cache
                if pattern in t["FullTag"].lower()
                or pattern in t.get("Group", "").lower()
                or pattern in t.get("Tag", "").lower()
            ][:100]
        else:
            matches = [t["FullTag"] for t in self.writable_tags_cache[:100]]
        dpg.configure_item("writable_tags_list", items=matches)

    def _on_writable_tag_selected(self, sender: Any, app_data: str) -> None:
        """Populate tag name input when a writable tag is selected."""
        if app_data and dpg.does_item_exist("new_tag_name"):
            dpg.set_value("new_tag_name", app_data)

    def _on_confirm_add_tag(self, sender: Any = None, app_data: Any = None) -> None:
        """Add the new tag to pending changes."""
        tag_name = dpg.get_value("new_tag_name").strip() if dpg.does_item_exist("new_tag_name") else ""
        tag_value = dpg.get_value("new_tag_value").strip() if dpg.does_item_exist("new_tag_value") else ""

        if not tag_name:
            self._set_status("Tag name cannot be empty.", error=True)
            return

        # Store as pending change
        self.pending_changes[tag_name] = tag_value

        # Also add to displayed metadata so it shows in the table
        if ":" in tag_name:
            group, tag = tag_name.split(":", 1)
        else:
            group = "User"
            tag = tag_name

        self.metadata.append({
            "Group": group,
            "Tag": tag,
            "Value": tag_value,
            "RawValue": tag_value,
            "FullTag": tag_name,
            "Writable": "Yes",
            "Description": "(new tag)",
        })

        self._populate_table()
        self._set_status(f"Added tag: {tag_name} = {tag_value}")

        if dpg.does_item_exist("add_tag_dialog"):
            dpg.delete_item("add_tag_dialog")

    # -- Write Changes -------------------------------------------------------

    def _on_write_changes(self, sender: Any = None, app_data: Any = None) -> None:
        """Show confirmation and write pending changes."""
        if not self.pending_changes:
            self._set_status("No pending changes to write.")
            return

        if self.current_file is None:
            self._set_status("No file selected.", error=True)
            return

        # Check file writability
        if not os.access(self.current_file, os.W_OK):
            self._set_status(
                f"File is read-only: {os.path.basename(self.current_file)}",
                error=True,
            )
            return

        # Build confirmation dialog
        if dpg.does_item_exist("write_confirm_dialog"):
            dpg.delete_item("write_confirm_dialog")

        with dpg.window(
            label="Confirm Write Changes",
            tag="write_confirm_dialog",
            modal=True,
            width=600,
            height=400,
            pos=[WINDOW_WIDTH // 2 - 300, WINDOW_HEIGHT // 2 - 200],
            on_close=lambda: dpg.delete_item("write_confirm_dialog"),
        ):
            dpg.add_text(
                f"Write {len(self.pending_changes)} change(s) to:",
                color=(255, 200, 80, 255),
            )
            dpg.add_text(
                f"  {os.path.basename(self.current_file)}",
                color=(130, 170, 220, 255),
            )
            dpg.add_spacer(height=6)
            dpg.add_text("A backup (_original) will be created automatically.")
            dpg.add_separator()
            dpg.add_spacer(height=4)

            # List all changes
            with dpg.child_window(height=-50, border=True):
                for tag, value in self.pending_changes.items():
                    with dpg.group(horizontal=True):
                        dpg.add_text(f"{tag}:", color=(130, 170, 220, 255))
                        dpg.add_text(str(value), color=(255, 200, 80, 255))

            dpg.add_spacer(height=6)
            with dpg.group(horizontal=True):
                dpg.add_button(
                    label="Write Changes",
                    callback=self._do_write_changes,
                    width=140,
                )
                dpg.add_button(
                    label="Cancel",
                    callback=lambda: dpg.delete_item("write_confirm_dialog"),
                    width=100,
                )

    def _do_write_changes(self, sender: Any = None, app_data: Any = None) -> None:
        """Actually write the changes via ExifTool (in a thread)."""
        if dpg.does_item_exist("write_confirm_dialog"):
            dpg.delete_item("write_confirm_dialog")

        self._set_status("Writing changes...")
        filepath = self.current_file
        changes = dict(self.pending_changes)

        def _write_thread() -> None:
            success, message = self.backend.write_metadata(filepath, changes)
            if success:
                self.pending_changes.clear()
                self._set_status(f"Changes written successfully. {message}")
                # Reload metadata to reflect written changes
                self._load_file_metadata(filepath)
            else:
                self._set_status(f"Write failed: {message}", error=True)

        threading.Thread(target=_write_thread, daemon=True).start()

    # -- File loading --------------------------------------------------------

    def _add_files(self, paths: list[str]) -> None:
        """Add files to the loaded list."""
        added = 0
        for p in paths:
            if os.path.isfile(p) and p not in self.loaded_files:
                self.loaded_files.append(p)
                added += 1

        if added == 0:
            self._set_status("No new files added.", error=True)
            return

        # Update the listbox
        display_names = [os.path.basename(f) for f in self.loaded_files]
        dpg.configure_item("file_listbox", items=display_names)

        self._set_status(f"Loaded {added} file(s). Total: {len(self.loaded_files)}")

        # Auto-select the first file if none selected
        if self.current_file is None and self.loaded_files:
            self._load_file_metadata(self.loaded_files[0])
            dpg.set_value("file_listbox", os.path.basename(self.loaded_files[0]))

    def _load_file_metadata(self, filepath: str) -> None:
        """Load metadata from a file (in a background thread)."""
        self.current_file = filepath
        self.pending_changes.clear()
        self._set_status(f"Reading: {os.path.basename(filepath)}...")

        def _read_thread() -> None:
            try:
                self.metadata = self.backend.read_metadata(filepath)
                tag_count = len(self.metadata)
                self._set_status(
                    f"{os.path.basename(filepath)} — {tag_count} tags"
                )
                # Rebuild table on main thread via deferred call
                self._populate_table()
            except Exception as e:
                self.metadata = []
                self._set_status(f"Error reading file: {e}", error=True)
                self._populate_table()

        threading.Thread(target=_read_thread, daemon=True).start()

    # -- Status helpers ------------------------------------------------------

    def _set_status(self, message: str, error: bool = False) -> None:
        """Update the status bar text."""
        if dpg.does_item_exist("status_text"):
            color = (255, 100, 100, 255) if error else (150, 200, 150, 255)
            dpg.set_value("status_text", message)
            dpg.configure_item("status_text", color=color)

    # -- Drag & drop handler -------------------------------------------------

    def _setup_drag_drop(self) -> None:
        """Configure viewport-level drag-and-drop for files.

        Note: Dear PyGui's file-drop support varies by version.
        We register a handler that processes dropped file paths.
        """
        # DPG 1.x+ supports viewport drop callbacks
        try:
            dpg.set_viewport_drop_callback(self._on_viewport_drop)
        except Exception:
            pass  # Older DPG versions may not support this

    def _on_viewport_drop(self, sender: Any, app_data: Any) -> None:
        """Handle files dropped onto the viewport."""
        if isinstance(app_data, list):
            self._add_files(app_data)
        elif isinstance(app_data, str):
            # Sometimes paths come as newline-separated string
            paths = [p.strip() for p in app_data.splitlines() if p.strip()]
            self._add_files(paths)

    # -- Main run loop -------------------------------------------------------

    def run(self) -> None:
        """Start the application."""
        # Start ExifTool backend
        try:
            self.backend.start()
        except RuntimeError as e:
            print(f"[MetaTable] WARNING: {e}")
            print("[MetaTable] The app will start but metadata operations will fail.")
            print("[MetaTable] Download exiftool.exe from https://exiftool.org")

        # Build UI
        self.setup_dpg()
        self.build_ui()
        self._setup_drag_drop()

        # Show viewport and run
        dpg.show_viewport()

        try:
            dpg.start_dearpygui()
        finally:
            dpg.destroy_context()
            self.backend.stop()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    """Application entry point."""
    app = MetaTableApp()
    app.run()


if __name__ == "__main__":
    main()
