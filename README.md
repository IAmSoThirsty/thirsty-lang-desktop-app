# Thirsty Notes

A Linux desktop note-taking app built on Thirsty-Lang 0.9.25. Create, edit,
search, reopen, import and export notes without a server. Thirsty-Lang decides
which operations may run and validates note input; the Python adapter renders
Tk widgets and carries out approved local SQLite and file operations.

## Start

On Linux with Python 3.11+ and Tk installed:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
mkdir -m 700 notes
tl-notes --workspace notes gui
```

The same governed store is usable without a display:

```sh
tl-notes --workspace notes create "Book list" "Finish the first chapter."
tl-notes --workspace notes search chapter
tl-notes --workspace notes get NOTE_ID
```

Select a file and confirm the **exact** read or write in the GUI. In the CLI,
pass the same absolute path twice, once as the operation's destination and
once as `--approve-file`. Export creates a new file and never replaces an
existing one. Import reads one JSON note and creates a separate local note.

## Offline updates and recovery

`check-update` reports the installed app version and detects a supported local
storage migration without contacting any service. Opening a supported older
workspace or running `migrate` saves a recovery copy before a transactional
migration. Use `backup --approve` and `restore --approve` to manage that local
copy. Restoring replaces current saved workspace contents. The app does not
download or install program updates, and no remote updater is claimed.

An optional Linux tray bridge can be enabled with `pip install '.[tray]'`,
then `gui --tray`. It depends on a desktop-provided tray host; the normal
desktop window remains available if the tray is unavailable.

## Verification

```sh
NOTES_INSTALLED=1 python tests/verify.py
# On a Linux workstation with a real display:
NOTES_INSTALLED=1 python tests/smoke_gui.py
```

The headless Linux package and storage paths were tested against the
published wheel, exact source release, and a clean install. This cloud test
environment could not start a local X display. The real window input,
visual behavior and tray integration are implemented but not verified here.
No Windows/macOS builds, release installers or remote update support are
claimed. See the [workspace contract](contracts/workspace.md), evidence and
feature ledger. MIT license.
