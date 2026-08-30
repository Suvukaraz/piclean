# piclean

A command-line tool for Debian-based systems (including Raspberry Pi OS) that lists all user-installed software across multiple package managers and removes it cleanly — including leftover configuration files, caches, and systemd units.

Runs as a single Python file with **zero external dependencies** (Python 3 standard library + `curses` only).

## Features

- **Multi-Source Software Discovery:**
  Scans APT/dpkg (manually installed packages), Snap, Flatpak, pip (system-wide & `--user`), pipx, global npm packages, binaries built via `cargo install`, Go binaries (`go install`), Nim packages (nimble), Zig toolchains (ZVM), Mojo/MAX SDKs (Modular/Magic), and unmanaged/hand-installed binaries in `/usr/local`, `/opt`, `~/.local/bin`, `~/bin`, and `~/go/bin`.
- **Detailed Metadata per Entry:**
  Displays source, version, disk size, installation date, and flags potentially system-critical packages (`!RISK`).
- **Flexible Sorting:**
  Sort in both the interactive UI and `--list` mode: alphabetically (default), by size (large → small), or by install date (new → old), preserving source grouping (APT, Snap, Flatpak, …).
- **Manual vs. Auto-Installed Marking (A/M Column):**
  Each APT package indicates whether it was explicitly installed (`M`) or pulled in as a dependency (`A`) — based on the actual `apt-mark` flag, not guesses. Software from other ecosystems (Snap, Flatpak, pip, …) is always tracked as `M`.
- **Three Progressive Filter Views:**
  - **Simple** (Default): Shows only genuine end-user software (e.g., `nginx`, `htop`, `gimp`, `btop`). Filters out libraries, firmware, kernel packages, fonts, build tools, language ecosystem packages, and developer package managers (pip/npm/cargo/go/nim/zig/mojo). System-critical packages are hidden.
  - **Advanced**: Adds developer ecosystems (pip, npm, cargo, go, nim, zig, mojo), dev tools (`build-essential`, `gcc`, …), firmware, fonts, and system-critical packages (marked with `!RISK`). Only pure libraries and debug/documentation packages remain hidden.
  - **All**: Completely unfiltered system inventory, including automatic dependencies (`A` packages) and all libraries.
- **Deep Leftover Hunter:**
  Finds orphaned configuration directories, caches, systemd units, cronjobs, and entries in `.bashrc` / `.profile` / `.zshrc` (these are commented out with an automatic backup created, never deleted blindly).
- **Dry-Run Mode:**
  Simulate all planned actions before making any real changes.
- **Baseline Comparison:**
  Compare against a fresh image package list (`--baseline`) to only show packages installed after initial system setup.
- **Interactive Terminal UI:**
  Mouse- and keyboard-driven `curses` interface that works smoothly over SSH.
- **Action Logging:**
  All actions and dry-run simulations are logged to `/tmp/pideclutter.log`.

## Supported Package Sources

| Source | What is Scanned | Removal Method |
|--------|-----------------|----------------|
| **APT / dpkg** | Installed Debian packages with section, size, date, and M/A flags | `apt-get purge` + `autoremove` |
| **Snap** | Installed Snaps (runtime snaps like `core` are flagged as RISK) | `snap remove --purge` |
| **Flatpak** | Installed Flatpak apps (includes `~/.var/app/` AppData cleanup) | `flatpak uninstall` + `--unused` |
| **Pip** | `dist-info` / `egg-info` in system- and user-site-packages (filesystem scan, no pip subprocess) | `pip uninstall` |
| **Pipx** | Isolated venvs in `~/.local/pipx/venvs/` or `~/.local/share/pipx/venvs/` | `pipx uninstall` |
| **Npm** | Globally installed npm packages (`npm root -g`) | `npm uninstall -g` |
| **Cargo** | `~/.cargo/.crates.toml` manifest + binaries in `~/.cargo/bin/` | `cargo uninstall` |
| **Go** | Binaries in `~/go/bin/`, `$GOPATH/bin/`, `$GOBIN` (metadata via `go version -m`) | Deletes binary |
| **Nim** | Nimble packages in `~/.nimble/pkgs2/` / `~/.nimble/pkgs/` + binaries | `nimble uninstall` or file deletion |
| **Zig** | ZVM toolchains in `~/.zvm/versions/` + ZVM itself | Deletes version directory |
| **Mojo** | Modular SDKs in `~/.modular/pkg/` + Magic environments in `~/.magic/envs/` | `modular uninstall` or file deletion |
| **Manual** | Unmanaged files in `/usr/local`, `/opt`, `~/.local/bin`, `~/bin`, `~/go/bin` | Deletes file/directory |

## Installation

Run directly with `python3`, or install system-wide as `/usr/local/bin/piclean`:

```bash
sudo python3 piclean.py --install
```

Once installed, simply run:

```bash
sudo piclean
```

**Requirements:** Python 3 (standard library only — no external pip dependencies needed).

## Usage

```bash
sudo piclean                       # interactive TUI, full functionality
piclean --list                     # plain-text inventory, no UI
piclean --list --sort size         # plain-text, sorted by size (large to small)
piclean --list --type advanced     # plain-text, including dev tools, pip, npm, cargo, etc.
piclean --list --type all          # plain-text, absolutely everything
piclean --dry-run                  # simulate everything, change nothing
piclean --baseline packages.txt    # show only packages NOT in fresh-image baseline
piclean --no-mouse                 # keyboard-only navigation
piclean --version                  # display version
```

To create a baseline file on a freshly flashed system:

```bash
dpkg-query -W -f '${Package}\n' > packages.txt
```

### Interactive UI Shortcuts

| Key | Action |
|-----|--------|
| `↑` / `↓` / `j` / `k` | Navigate selection |
| `Enter` | View details and hunt leftovers for selected item |
| `U` | Uninstall selected item (including leftovers) |
| `R` | Rescan system |
| `S` | Toggle sort order (A-Z → Size → Date) |
| `F` | Toggle filter mode (Simple → Advanced → All) |
| `D` | Toggle Dry-Run mode on/off |
| `Q` / `Esc` | Quit |

All buttons at the bottom of the screen can also be clicked with the mouse; the mouse wheel scrolls lists and detail windows.

### Filter Modes

The filter views are progressively structured. Press `F` or click **Filter** to cycle through modes:

| Mode | Target Audience | What is Displayed |
|------|-----------------|-------------------|
| **Simple** (Default) | General Users | End-user software only: desktop applications, servers, and standalone CLI tools. Hides libraries, firmware, kernel packages, fonts, and build tools. Developer package managers (pip, npm, cargo, go, nim, zig, mojo) are hidden. |
| **Advanced** | Developers & Power Users | Adds all package sources (pip, npm, cargo, go, nim, zig, mojo), build tools (`build-essential`, `gcc`, …), firmware, and fonts. Only pure `lib*` packages and debug/documentation packages remain hidden. |
| **All** | Diagnostics & Debugging | Absolutely everything, including automatic dependencies (`A` packages) and all system libraries. |

Filtering is driven by:
- **dpkg section metadata** (e.g., `libs`, `devel`, `kernel`, `python`, `fonts`, …)
- **Name pattern regex** for system infrastructure (`firmware-*`, `linux-headers-*`, `gir1.2-*`, `gstreamer*`, `texlive-*`, …)
- **Source visibility** (developer package managers appear starting with "Advanced")
- **RISK classification** (system-critical packages appear starting with "Advanced")

## Safety & Security

- Packages identified as critical to OS operation (e.g., `libc6`, `systemd`, `sudo`, kernel/firmware packages) are hidden in **Simple** mode and clearly flagged with `!RISK` in **Advanced** and **All** modes.
- Before executing any removal, piclean shows a complete execution plan (commands to run, files to delete, rc lines to comment out) and requires explicit confirmation.
- Shell configuration changes (`.bashrc`, `.profile`, `.zshrc`) are non-destructive: a backup (`.pideclutter.bak`) is always created before commenting lines out.
- Use `--dry-run` to safely preview every step without modifying your system.
- Root privileges (`sudo`) are only required for operations affecting system paths (APT, Snap, system files). Many pip/pipx/npm/cargo/go/nim removals work without `sudo`.

## Logs

All performed (and dry-run simulated) steps are logged to:

```
/tmp/pideclutter.log
```

## Uninstalling piclean

```bash
sudo rm /usr/local/bin/piclean
```
