# Trae Chat Exporter

[中文说明](./README.md) | English

Export the currently opened Trae conversation into:

- `HTML` for local reading
- `Markdown` for clean text review
- `JSON` for post-processing

Example outputs: [examples](./examples)

A local exporter built on top of Trae's remote-debug page, designed for archiving long conversations and reusing chat data outside the app.

![Preview](./screenshots/sample-conversation-preview.png)

## Requirements

- Windows desktop Trae
- Python 3.10+
- Ability to launch Trae with a remote debugging port

## Features

- Multi-pass history warmup and scrolling for long conversations
- Conversation-title based filenames
- Clean Markdown output focused on core dialogue
- HTML viewer styled like a chat transcript
- Raw JSON export preserved for downstream processing

## Quick Start

Install dependencies:

```powershell
python -m pip install -r .\requirements.txt
```

Run:

```powershell
powershell -ExecutionPolicy Bypass -File .\launch_trae_export.ps1
```

Default output directory:

```text
.\exports
```

Usage:

1. Run the launcher.
2. The script closes old Trae processes and restarts Trae in remote-debug mode.
3. Log in to Trae.
4. Open the conversation you want to export.
5. Wait for the terminal to finish the warmup and scan.
6. Open the generated `html / md / json` files in `exports`.

## Project Layout

- `launch_trae_export.ps1`: entry script
- `trae_export_current_chat.py`: main exporter
- `requirements.txt`: Python dependencies
- `examples/`: sample outputs
- `exports/`: generated output files

## Configuration

The PowerShell launcher supports these optional environment variables:

- `TRAE_EXE`
  Absolute path to `Trae.exe`
- `TRAE_DEBUG_PORT`
  Remote debugging port, default: `9223`
- `TRAE_EXPORT_DIR`
  Export directory, default: `.\exports`

Example:

```powershell
$env:TRAE_EXE = 'C:\Software\Code\Trae\Trae.exe'
$env:TRAE_DEBUG_PORT = '9223'
$env:TRAE_EXPORT_DIR = 'C:\Temp\trae_exports'
powershell -ExecutionPolicy Bypass -File .\launch_trae_export.ps1
```

## Limitations

- The tool does not automatically choose which conversation to open.
- You still need to manually click the target conversation after login.
- Export completeness depends on what Trae actually restores into the frontend.
- The HTML output is structure-preserving, but not a pixel-perfect clone of Trae.
