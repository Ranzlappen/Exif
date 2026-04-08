# MetaTable

**Ultra-lightweight, portable EXIF & metadata editor for Windows.**

One `.exe`. No installation. Works offline. Reads everything.

![MetaTable Screenshot](docs/screenshot_placeholder.png)

---

## What is MetaTable?

MetaTable is a minimal, fast GUI application that reads **all** metadata from **any** file type — images, videos, audio, PDFs, Office documents, and more — using [ExifTool](https://exiftool.org) under the hood. It displays every tag in a clean, sortable, searchable table and lets you edit values and write them back safely.

### Key Features

- **Universal metadata support** — EXIF, IPTC, XMP, QuickTime, ID3, PDF, Office, and hundreds more formats via ExifTool
- **Interactive table** — Sort by any column, filter/search in real-time, inline editing
- **Batch file loading** — Load individual files or entire folders
- **Safe editing** — Automatic `_original` backup files before any write operation
- **Portable** — Single `.exe`, no Python or ExifTool installation needed on the target machine
- **Fast** — Persistent ExifTool process (`-stay_open` mode), threaded I/O, GPU-accelerated UI
- **Dark theme** — Clean, modern look out of the box
- **Add any tag** — Searchable dialog with all known writable tags, or type custom tag names

---

## Quick Start

### Option A: Run from Source

1. **Install Python 3.11+**

2. **Download ExifTool:**
   - Go to [https://exiftool.org](https://exiftool.org)
   - Download the **Windows Executable** (the standalone `.exe` version)
   - Rename it to `exiftool.exe`
   - Place it in the project root directory (same folder as `main.py`)

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Run:**
   ```bash
   python main.py
   ```

### Option B: Build Portable .exe

1. Complete steps 1-3 from Option A

2. **Build with the included script:**
   ```cmd
   build.bat
   ```

   Or manually:
   ```bash
   pyinstaller --onefile --windowed --name MetaTable --add-data "exiftool.exe;." --clean --noconfirm main.py
   ```

3. **Output:** `dist/MetaTable.exe` (~15-20 MB)

The built `.exe` includes `exiftool.exe` bundled inside — no external dependencies needed on the target machine.

---

## Usage

### Loading Files

- Click **"Load File(s)"** to select one or more files via file dialog
- Click **"Load Folder"** to load all supported files from a directory
- Files appear in the left panel; click any file to view its metadata

### Viewing Metadata

- All metadata tags are shown in the main table with columns:
  - **Group** — The metadata group (EXIF, IPTC, XMP, etc.)
  - **Tag** — The tag name
  - **Value** — The current value
  - **Writable** — Whether ExifTool can modify this tag
  - **Description** — Human-readable tag description
- Click any **column header** to sort ascending/descending
- Use the **search/filter box** to filter tags in real-time

### Editing Metadata

1. Click on a **Value** cell in the table to edit it
2. Modified values are highlighted and stored in memory
3. Click **"Write Changes"** to apply — a confirmation dialog shows all pending changes
4. ExifTool automatically creates `_original` backup files

### Adding New Tags

1. Click **"Add New Tag"**
2. Search through known writable tags or type a custom tag (e.g., `XMP:Creator`)
3. Enter the value and confirm
4. The new tag appears in the table as a pending change

---

## Supported File Types

MetaTable supports **every format that ExifTool supports**, including but not limited to:

| Category | Formats |
|----------|---------|
| Images | JPEG, PNG, TIFF, WebP, HEIC, AVIF, GIF, BMP, PSD, RAW (CR2, NEF, ARW, DNG, ...) |
| Video | MP4, MOV, AVI, MKV, WebM, FLV, WMV |
| Audio | MP3, FLAC, WAV, AAC, OGG, WMA, M4A |
| Documents | PDF, DOCX, XLSX, PPTX |
| Other | SVG, HTML, ICC profiles, fonts, and [400+ more formats](https://exiftool.org/#supported) |

---

## Tech Stack

| Component | Technology |
|-----------|-----------|
| Language | Python 3.11+ |
| GUI | [Dear PyGui](https://github.com/hoffstadt/DearPyGui) — GPU-accelerated, lightweight |
| Metadata Engine | [ExifTool](https://exiftool.org) by Phil Harvey (called via subprocess) |
| Packaging | [PyInstaller](https://pyinstaller.org) — single-file `.exe` |

---

## Project Structure

```
MetaTable/
├── main.py              # Complete application (single-file)
├── requirements.txt     # Python dependencies
├── build.bat            # Windows build script
├── exiftool.exe         # (you provide) ExifTool executable
├── .gitignore
└── README.md
```

---

## How ExifTool is Bundled

When running from a PyInstaller-built `.exe`, the app automatically locates the bundled `exiftool.exe`:

```python
def get_exiftool_path() -> str:
    # PyInstaller extracts bundled files to sys._MEIPASS
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        path = os.path.join(sys._MEIPASS, 'exiftool.exe')
        if os.path.isfile(path):
            return path
    # Development: look in current directory
    if os.path.isfile('exiftool.exe'):
        return os.path.abspath('exiftool.exe')
    # Fallback: rely on system PATH
    return 'exiftool'
```

---

## Safety

- **Backups always created:** ExifTool writes `filename_original` before modifying any file
- **Confirmation required:** All writes show a summary dialog before applying
- **Read-only detection:** Files without write permission are flagged in the UI
- **Non-destructive:** Original files are never modified without a backup

---

## Development

### Requirements

- Python 3.11+
- Windows 10/11 (Dear PyGui requires Windows/Linux/macOS with GPU support)
- ExifTool executable

### Running Tests

```bash
python -m pytest tests/  # (tests coming in v0.2)
```

### Contributing

This is an early prototype (v0.1.0). Contributions welcome! Please open an issue first to discuss changes.

---

## Roadmap

- [ ] Multi-file batch editing
- [ ] GPS coordinate map preview
- [ ] Image thumbnail preview in file list
- [ ] Tag value validation (date formats, GPS coordinates, etc.)
- [ ] Export metadata to CSV/JSON
- [ ] Custom tag presets / templates
- [ ] Undo/redo support
- [ ] Linux & macOS packaging

---

## License

MIT License. See [LICENSE](LICENSE) for details.

ExifTool is Copyright (c) 2003-2024 by Phil Harvey and distributed under the Perl Artistic License.

---

## Acknowledgments

- [Phil Harvey](https://exiftool.org) — ExifTool, the incredible metadata Swiss Army knife
- [Dear PyGui](https://github.com/hoffstadt/DearPyGui) — Fast, minimal Python GUI framework
- [PyInstaller](https://pyinstaller.org) — Python application packaging
