# piclean

Ein Kommandozeilen-Tool für Debian-basierte Systeme (inkl. Raspberry Pi OS),
das alle nachträglich installierte Software auf einem System auflistet und
sauber – inklusive Konfig-/Cache-Resten – deinstalliert.

Läuft als einzelne Python-Datei ohne externe Abhängigkeiten (nur Standard-
bibliothek + `curses`).

## Funktionen

- **Findet Software aus vielen Quellen:**
  APT/dpkg (manuell installierte Pakete), Snap, Flatpak, pip (systemweit &
  `--user`), pipx, globale npm-Pakete, per `cargo install` gebaute Binaries,
  Go-Binaries (`go install`), Nim-Pakete (nimble), Zig-Toolchains (ZVM),
  Mojo/MAX-SDKs (Modular/Magic) sowie unverwaltete/hand-installierte
  Programme in `/usr/local`, `/opt`, `~/.local/bin`, `~/bin`, `~/go/bin`.
- **Zeigt zu jedem Fund** Quelle, Version, Größe, Installationsdatum und
  markiert potenziell systemkritische Pakete (`!RISK`).
- **Sortierbar** in der interaktiven Oberfläche und im `--list`-Modus:
  alphabetisch (Standard), nach Größe (groß → klein) oder nach
  Installationsdatum (neu → alt). Die Gruppierung nach Quelle
  (APT, Snap, Flatpak, …) bleibt dabei in jedem Sortiermodus erhalten.
- **Manuell/Automatisch-Kennzeichnung (A/M-Spalte):** Jedes APT-Paket
  zeigt an, ob es explizit installiert wurde (`M`) oder nur als
  Abhängigkeit eines anderen Pakets mitkam (`A`) – basierend auf dem
  echten `apt-mark`-Flag, nicht auf einer Datums-Vermutung. Software aus
  anderen Quellen (Snap, Flatpak, pip, …) wird immer als `M` geführt.
- **Drei progressive Filteransichten:**
  - **Einfach** (Standard): Zeigt nur echte End-User-Software (z. B.
    `nginx`, `htop`, `gimp`). Blendet Bibliotheken, Firmware, Kernel-
    Pakete, Fonts, Build-Tools, Sprach-Ökosystem-Pakete und Entwickler-
    Paketmanager (pip/npm/cargo/go/nim/zig/mojo) aus. Systemkritische
    Pakete werden ebenfalls versteckt.
  - **Fortgeschritten**: Zeigt zusätzlich alle Quellen (pip, npm, cargo,
    go, nim, zig, mojo), Dev-Tools, Firmware, Fonts und systemkritische
    Pakete (mit `!RISK`-Markierung). Nur reine Bibliotheken und
    Debug-/Doku-Pakete bleiben verborgen.
  - **Alle**: Absolut alles, inklusive Auto-Dependencies und Bibliotheken.
- **Findet Altlasten** beim Deinstallieren: zugehörige Configs, Caches,
  systemd-Units, Cronjobs sowie Verweise in `.bashrc` / `.profile` /
  `.zshrc` (diese werden nicht gelöscht, sondern nur auskommentiert –
  Backup wird angelegt).
- **Dry-Run-Modus**, um alle geplanten Schritte vorab risikofrei anzuzeigen.
- **Baseline-Vergleich**: Mit einer Paketliste eines frischen Images
  (`--baseline`) werden nur wirklich nachträglich installierte Pakete
  angezeigt.
- Maus- und tastaturbedienbare Text-UI (`curses`), läuft auch remote per
  SSH.
- Alle Aktionen werden protokolliert unter `/tmp/pideclutter.log`.

## Unterstützte Paketquellen

| Quelle | Was wird gescannt | Entfernung |
|--------|-------------------|------------|
| **APT/dpkg** | Alle installierten Debian-Pakete mit Section, Größe, Datum, M/A-Flag | `apt-get purge` + `autoremove` |
| **Snap** | Installierte Snaps (Runtime-Snaps wie `core` werden als RISK markiert) | `snap remove --purge` |
| **Flatpak** | Installierte Flatpak-Apps (inkl. AppData-Cleanup) | `flatpak uninstall` + `--unused` |
| **Pip** | `dist-info`/`egg-info` in system- und user-site-packages (kein pip-Subprocess) | `pip uninstall` |
| **Pipx** | Isolierte venvs in `~/.local/pipx/venvs/` bzw. `~/.local/share/pipx/venvs/` | `pipx uninstall` |
| **Npm** | Global installierte Pakete (`npm root -g`) | `npm uninstall -g` |
| **Cargo** | `~/.cargo/.crates.toml` Manifest + Binaries in `~/.cargo/bin/` | `cargo uninstall` |
| **Go** | Binaries in `~/go/bin/`, `$GOPATH/bin/`, `$GOBIN` (Metadaten via `go version -m`) | Löscht Binary |
| **Nim** | Nimble-Pakete in `~/.nimble/pkgs2/` / `~/.nimble/pkgs/` + Binaries | `nimble uninstall` oder Dateilöschung |
| **Zig** | ZVM-Toolchains in `~/.zvm/versions/` + ZVM selbst | Löscht Versionsverzeichnis |
| **Mojo** | Modular-SDKs in `~/.modular/pkg/` + Magic-Environments in `~/.magic/envs/` | `modular uninstall` oder Dateilöschung |
| **Manual** | Unverwaltete Dateien in `/usr/local`, `/opt`, `~/.local/bin`, `~/bin`, `~/go/bin` | Löscht Datei/Verzeichnis |

## Installation

Das Skript kann direkt mit `python3` gestartet werden, lässt sich aber auch
systemweit als Befehl `piclean` einrichten:

```bash
sudo python3 piclean.py --install
```

Das kopiert das Skript nach `/usr/local/bin/piclean` und macht es
ausführbar. Danach steht es systemweit zur Verfügung:

```bash
sudo piclean
```

**Voraussetzung:** Python 3 (Standardbibliothek reicht aus – keine
zusätzlichen Pakete nötig).

## Benutzung

```bash
sudo piclean                       # interaktive Oberfläche, volle Funktionalität
piclean --list                     # reine Textausgabe, keine UI
piclean --list --sort size         # Textausgabe, sortiert nach Größe
piclean --list --type advanced     # Textausgabe, inkl. Dev-Tools, pip, npm, cargo, ...
piclean --list --type all          # Textausgabe, absolut alles
piclean --dry-run                  # alles simulieren, nichts verändern
piclean --baseline pakete.txt      # nur Pakete zeigen, die NICHT im frischen Image waren
piclean --no-mouse                 # nur Tastatursteuerung
piclean --version                  # Version anzeigen
```

Eine Baseline-Datei für `--baseline` erzeugt man auf einem frisch
geflashten System mit:

```bash
dpkg-query -W -f '${Package}\n' > pakete.txt
```

### Interaktive Oberfläche

| Taste       | Funktion                                   |
|-------------|---------------------------------------------|
| `↑` / `↓` / `j` / `k` | Auswahl bewegen                    |
| `Enter`     | Details zum ausgewählten Eintrag anzeigen   |
| `U`         | Ausgewählten Eintrag deinstallieren (inkl. Altlasten) |
| `R`         | Neu einscannen                              |
| `S`         | Sortierung umschalten (A-Z → Größe → Datum) |
| `F`         | Filter umschalten (Einfach → Fortgeschritten → Alle) |
| `D`         | Dry-Run an/aus                              |
| `Q` / `Esc` | Beenden                                     |

Alle Aktionen sind auch per Mausklick auf die Buttons am unteren Rand
verfügbar; das Mausrad scrollt die Liste bzw. Detail-Fenster.

Standardmäßig wird alphabetisch (A–Z) sortiert. Mit `S` bzw. Klick auf
„Sort" wechselt die Sortierung zyklisch zwischen alphabetisch, Größe
(groß → klein) und Installationsdatum (neu → alt) – jeweils innerhalb der
bestehenden Gruppierung nach Quelle (APT, Snap, Flatpak, Pip, …).

### Filteransichten

Die Filteransichten sind progressiv abgestuft. Mit `F` oder Klick auf
„Filter" wechselt man zyklisch:

| Modus | Zielgruppe | Was wird angezeigt |
|-------|------------|---------------------|
| **Einfach** (Standard) | Normaler Nutzer | Nur echte End-User-Software: Apps, Server, CLI-Tools. Keine Bibliotheken, Firmware, Kernel-Pakete, Fonts, Dev-Tools. Entwickler-Paketmanager (pip, npm, cargo, go, nim, zig, mojo) sind ausgeblendet. |
| **Fortgeschritten** | Entwickler / Power-User | Zusätzlich: alle Paketquellen (pip, npm, cargo, go, nim, zig, mojo), Dev-Tools (`build-essential`, `gcc`, …), Firmware, Fonts. Nur echte `lib*`-Pakete und Debug-/Doku-Pakete werden noch ausgeblendet. |
| **Alle** | Debugging / Vollansicht | Absolut alles, inklusive Auto-Dependencies (`A`-Pakete) und sämtliche Bibliotheken. |

Die Filterung basiert auf:
- **dpkg-Section-Metadaten** (z. B. `libs`, `devel`, `kernel`, `python`, `fonts`, …)
- **Namens-Patterns** für System-Infrastruktur (z. B. `firmware-*`, `linux-headers-*`, `gir1.2-*`, `gstreamer*`, `texlive-*`, …)
- **Quellen-Sichtbarkeit** (pip/npm/cargo/go/nim/zig/mojo nur ab „Fortgeschritten")
- **RISK-Markierung** (systemkritische Pakete nur ab „Fortgeschritten" sichtbar)

## Sicherheitshinweise

- Pakete, die als systemkritisch erkannt werden (z. B. `libc6`,
  `systemd`, `sudo`, Kernel-/Firmware-Pakete), werden in der
  „Einfach"-Ansicht komplett ausgeblendet und in „Fortgeschritten" /
  „Alle" deutlich als `!RISK` markiert.
- Vor jeder Deinstallation zeigt piclean eine Zusammenfassung aller
  geplanten Schritte (Befehle, zu löschende Pfade, auszukommentierende
  Zeilen) an und fragt explizit nach Bestätigung.
- Änderungen an `.bashrc` / `.profile` / `.zshrc` werden nie destruktiv
  vorgenommen: Vor dem Auskommentieren wird automatisch eine Backup-Datei
  (`.pideclutter.bak`) angelegt.
- Mit `--dry-run` lässt sich jede Aktion vorab risikofrei durchspielen.
- Root-Rechte (`sudo`) werden nur für Aktionen benötigt, die außerhalb des
  eigenen Home-Verzeichnisses greifen (APT, Snap, Systemdateien). Manche
  pip/pipx/npm/cargo/go/nim-Deinstallationen funktionieren auch ohne `sudo`.

## Log

Alle ausgeführten (und im Dry-Run simulierten) Schritte werden protokolliert
unter:

```
/tmp/pideclutter.log
```

## Deinstallation von piclean selbst

```bash
sudo rm /usr/local/bin/piclean
```
