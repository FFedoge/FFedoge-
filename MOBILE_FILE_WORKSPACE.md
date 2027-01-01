# FFEDOGE Mobile File Workspace

## Purpose
A phone-friendly, browser-local workspace for opening and editing files the owner explicitly selects. It is designed for Android browsers and does not require Termux.

## Current safeguards
- The owner chooses files through Android's file picker.
- Supports plain-text formats only: TXT, Markdown, JSON, JavaScript, CSS, HTML, and CSV.
- Maximum 10 files per selection and 2 MB per file.
- File contents are read in the browser; this module does not upload them to FFEDOGE servers.
- The editor edits a browser copy and downloads a new copy. It does not overwrite the original phone file.
- File contents are displayed as text, never executed or rendered as HTML.
- Unsupported or oversized files are rejected.

## Android use
Open Cyber Defense, select files from the phone, choose a file to edit, make changes, and download the edited copy. Android may ask where to save it. The owner remains in control of file selection and saving.

## Limitations
This is not unrestricted phone filesystem access, remote device control, or a native Android agent. Direct in-place editing and access to unrelated apps/settings are not supported. Future native integration would require a separately built Android app and explicit Android permissions.

## Tests
Run `node --test tests/mobile_file_workspace.test.js`.
