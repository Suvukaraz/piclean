#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
piclean v1.0 -- multi-source software inventory & leftover-free uninstaller
for Raspberry Pi OS / Debian. Single file, stdlib only (Python 3 + curses).

Sources scanned : apt/dpkg, snap, flatpak, pip (sudo & --user), pipx,
                  npm -g, cargo, go install, nimble (Nim), zvm (Zig),
                  modular/magic (Mojo), and unmanaged files in /usr/local,
                  /opt, ~/.local/bin, ~/bin, ~/go/bin (curl-installed /
                  hand-built).

Usage:
  sudo python3 piclean.py --install      # install as /usr/local/bin/piclean
  sudo piclean                           # interactive UI, full power (after install)
  piclean --list                         # plain-text inventory, no UI
  piclean --list --sort size             # sort inventory: alpha (default)/size/date
  piclean --dry-run                      # simulate everything
  piclean --baseline F                   # exact fresh-image package list
  piclean --no-mouse                     # keyboard only

In the interactive UI, items are sorted alphabetically by default; press
[S] or click "Sort" to cycle through alpha / size / date.

Each APT item is tagged M (manually installed / explicitly requested) or
A (auto-installed as a dependency of something else). Items from other
sources (Snap, Flatpak, pip, ...) are always M. Press [F] or click
"Filter" to cycle the view between three progressive modes:
  simple  (default) -- end-user applications only (nginx, htop, gimp …);
            hides developer package managers (pip/npm/cargo), system
            infrastructure, libraries, firmware, fonts, kernel packages.
  advanced          -- adds dev tools, language packages (pip, npm, cargo),
            firmware, fonts; hides only pure libs/debug/doc.
  all               -- absolutely everything, including auto-dependencies.

Log of all actions: /tmp/pideclutter.log
"""
import argparse
import curses
import glob
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import time

VERSION = "1.0.0"
LOG = "/tmp/pideclutter.log"

# Packages that are almost certainly load-bearing for the OS. Shown, but flagged.
PROTECTED = re.compile(
    r"^(libc6|libgcc|libstdc|linux-|raspberrypi-|raspi-|rpi-|firmware-|systemd"
    r"|udev|bash$|dash$|coreutils$|apt$|apt-utils$|dpkg$|sudo$|openssh-server$"
    r"|ssh$|dhcpcd|ifupdown|network-manager|wpasupplicant|fake-hwclock$"
    r"|initramfs-tools|kmod$|e2fsprogs$|mount$|passwd$|login$|util-linux"
    r"|netbase$|python3$|python3-minimal$|perl-base$|grep$|sed$|tar$|gzip$)")

SNAP_RUNTIME = {"snapd", "core", "core18", "core20", "core22", "core24",
                "bare", "gtk-common-themes"}

SOURCES = ["APT", "Snap", "Flatpak", "Pip", "Pipx", "Npm", "Cargo",
           "Go", "Nim", "Zig", "Mojo", "Manual"]
LABELS = {"APT": "APT / dpkg (manually installed)", "Snap": "Snap",
          "Flatpak": "Flatpak", "Pip": "Python (pip)", "Pipx": "pipx apps",
          "Npm": "Node.js (npm -g)", "Cargo": "Rust (cargo install)",
          "Go": "Go (go install)", "Nim": "Nim (nimble)",
          "Zig": "Zig (zvm)", "Mojo": "Mojo / Modular",
          "Manual": "Manual / Unmanaged -- review before deleting"}

# Sortiermodi innerhalb jeder Quellen-Gruppe. "alpha" ist der Standard.
SORT_MODES = ["alpha", "size", "date"]
SORT_LABELS = {"alpha": "A-Z", "size": "Größe", "date": "Datum"}

# Filteransichten: progressiv abgestuft.
# „simple" (Standard) zeigt nur eigenständige End-User-Software und blendet
# Entwickler-Paketmanager (pip/npm/cargo), System-Infrastruktur, Bibliotheken,
# Firmware, Fonts und Kernel-Pakete aus.
# „advanced" zeigt zusätzlich Dev-Tools, Sprach-Pakete und alle Quellen;
# nur reine Libs/Debug/Doc bleiben verborgen.
# „all" zeigt absolut alles, inkl. Auto-Dependencies.
FILTER_MODES = ["simple", "advanced", "all"]
FILTER_LABELS = {"simple": "Einfach", "advanced": "Fortgeschritten",
                  "all": "Alle"}

# dpkg-Section-Werte, die in der „Einfach"-Ansicht ausgeblendet werden.
# Deckt System-Infrastruktur, Sprach-Ökosystem-Bibliotheken, Kernel/Firmware,
# Build-Tools, Fonts, TeX und Meta-Pakete ab.
SIMPLE_NOISE_SECTIONS = {
    # Bibliotheken, Bindings, alte Libs
    "libs", "libdevel", "oldlibs", "introspection",
    # Debug-Symbole und Dokumentation
    "debug", "doc",
    # Lokalisierung / Übersetzungen
    "localization", "translations",
    # Sprach-Ökosystem-Bibliotheken (keine eigenständigen Apps)
    "perl", "python", "ruby", "lisp", "ocaml", "haskell",
    "java", "cli-mono", "gnustep", "gnu-r", "rust",
    "javascript", "zope",
    # Kernel, Firmware, System-Basis
    "kernel", "base",
    # Entwicklungs- und Build-Tools
    "devel",
    # Schriften und Textsatz
    "fonts", "tex",
    # Meta-Pakete und Tasksel
    "metapackages", "tasks",
    # Spezialisierte Hardware
    "embedded", "electronics",
}

# dpkg-Section-Werte, die in der „Fortgeschritten"-Ansicht ausgeblendet werden.
# Nur noch purer Noise: echte Bibliotheken, Debug-Symbole und Doku.
ADVANCED_NOISE_SECTIONS = {
    "libs", "libdevel", "oldlibs", "introspection",
    "debug", "doc",
    "localization", "translations",
}

# Quellen, die in der „Einfach"-Ansicht sichtbar sind.
# Entwickler-Paketmanager (pip, npm, cargo) werden ausgeblendet.
SIMPLE_SOURCES = {"APT", "Snap", "Flatpak", "Pipx", "Manual"}

# Namens-Patterns für System-Infrastruktur-Pakete.
# Sicherheitsnetz für Fälle, in denen die dpkg-Section fehlt oder ein Paket
# trotz nicht-gefilterter Section Noise darstellt (nur in „Einfach" genutzt).
SYSTEM_NOISE_RE = re.compile(
    r"^("
    r"firmware-"              # Firmware-Blobs
    r"|linux-headers-"        # Kernel-Headers
    r"|linux-image-"          # Kernel-Images
    r"|linux-libc-"           # Kernel libc-dev Headers
    r"|linux-kbuild-"         # Kernel-Build-Infrastruktur
    r"|linux-compiler-"       # Kernel-Compiler-Wrapper
    r"|linux-support-"        # Kernel-Support-Dateien
    r"|gir1\.[0-9]+-"         # GObject-Introspection-Daten
    r"|fonts-"                # Schriftarten
    r"|ttf-"                  # TrueType-Fonts (alte Benennung)
    r"|otf-"                  # OpenType-Fonts
    r"|xfonts-"               # X11-Bitmap-Fonts
    r"|aspell-"               # Aspell-Wörterbücher
    r"|hunspell-"             # Hunspell-Wörterbücher
    r"|myspell-"              # MySpell-Wörterbücher
    r"|gstreamer[0-9.]+-"     # GStreamer-Plugins
    r"|texlive-"              # TeX-Live-Komponenten
    r"|dh-"                   # Debhelper-Build-Tools
    r"|task-"                 # Tasksel-Tasks
    r"|manpages"              # Man-Pages-Pakete
    r"|xserver-"              # X-Server-Komponenten
    r"|x11-"                  # X11-Infrastruktur
    r"|xdg-"                  # XDG-Desktop-Integration
    r"|mesa-"                 # Mesa-GPU-Infrastruktur
    r"|libgl"                 # OpenGL-Bibliotheken
    r"|plymouth"              # Boot-Splash
    r"|desktop-base"          # Desktop-Basisdateien
    r"|raspberrypi-"          # Raspberry-Pi-Systempakete
    r"|raspi-"                # Raspberry-Pi-Systempakete
    r"|rpi-"                  # Raspberry-Pi-Systempakete
    r"|rpifwcrypto"           # Raspberry-Pi-Firmware-Crypto
    r"|libpam-"               # PAM-Module (System-Authentifizierung)
    r"|libcap[0-9]"           # POSIX-Capabilities-Tools
    r"|userconf-pi"           # Pi-Ersteinrichtung (system-intern)
    r"|console-setup"         # Konsolen-Einrichtung (system-intern)
    r"|keyboard-configuration"  # Tastatur-Konfiguration (system-intern)
    r"|apt-listchanges"       # APT-Changelog-Viewer (system-intern)
    r"|cloud-init"            # Cloud-Provisionierung (system-intern)
    r"|openssl-provider-"     # OpenSSL-Provider-Module
    r"|logsave"               # e2fsprogs-Hilfstool (system-intern)
    r"|fbset"                 # Framebuffer-Einrichtung (system-intern)
    r"|usb-modeswitch"        # USB-Modem-Umschalter (system-intern)
    r")"
)

# Fallback für den (seltenen) Fall, dass dpkg keine Section liefert:
# klassische Bibliotheks-Namenskonvention (libfoo3, libfoo-dev, ...) sowie
# generische Dev-/Doku-/Daten-/Lokalisierungs-Suffixe.
LIB_NOISE_RE = re.compile(
    r"^lib[a-z0-9+.]+[0-9](-dev|-dbg|-dbgsym)?$"
    r"|-(dev|dbg|dbgsym|doc|docs|common|data|l10n|i18n)$")


def is_noise_pkg(it, mode):
    """Prüft ob ein APT-Paket im gegebenen Filtermodus als Noise gilt.

    Im „simple"-Modus wird aggressiv gefiltert: Section-Blocklist,
    Namens-Patterns und Lib-Regex.  Im „advanced"-Modus nur echte
    Libs/Debug/Doc.  „all" liefert immer False (kein Noise)."""
    if it.source != "APT":
        return False
    if mode == "all":
        return False
    name = it.name
    section = (it.payload.get("section") or "").split("/")[-1].lower()

    if mode == "simple":
        if section and section in SIMPLE_NOISE_SECTIONS:
            return True
        if SYSTEM_NOISE_RE.match(name):
            return True
        return bool(LIB_NOISE_RE.search(name))

    # advanced
    if section and section in ADVANCED_NOISE_SECTIONS:
        return True
    return bool(LIB_NOISE_RE.search(name))


def item_matches_filter(it, mode):
    if mode == "all":
        return True

    if mode == "advanced":
        # Alle Quellen sichtbar, aber nur manuell installierte APT-Pakete.
        # Andere Quellen (Snap, Flatpak, Pip, ...) sind immer "M".
        if it.install_type != "M":
            return False
        return not is_noise_pkg(it, "advanced")

    # simple (Standard): nur End-User-Software
    if it.source not in SIMPLE_SOURCES:
        return False
    if it.install_type != "M":
        return False
    if it.source == "APT" and it.risk:
        return False                     # system-kritische Pakete ausblenden
    return not is_noise_pkg(it, "simple")


def sort_key_for(mode):
    """Liefert (key_func, reverse) für den gegebenen Sortiermodus."""
    if mode == "alpha":
        # a-z aufsteigend
        return (lambda i: i.name.lower(), False)
    if mode == "date":
        # neu -> alt; fehlendes Datum sortiert als "" und landet damit
        # (bei reverse=True) automatisch ans Ende
        return (lambda i: i.date or "", True)
    # size: groß -> klein
    return (lambda i: i.size or 0, True)


# ---------------------------------------------------------------- helpers ----
def sh(cmd, timeout=300):
    """Run a command, return (rc, stdout, stderr). Never raises."""
    try:
        p = subprocess.run(cmd, shell=isinstance(cmd, str),
                           capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except Exception as e:
        return 1, "", str(e)


def have(prog):
    return shutil.which(prog) is not None


def is_root():
    return os.geteuid() == 0


def real_home():
    """Home of the *human* user even when running under sudo."""
    u = os.environ.get("SUDO_USER")
    if u:
        try:
            return pwd.getpwnam(u).pw_dir
        except KeyError:
            pass
    return os.path.expanduser("~")


HOME = real_home()


def human(n):
    if n is None:
        return "?"
    n = float(n)
    for unit in ("B", "K", "M", "G", "T"):
        if n < 1024 or unit == "T":
            return "%d%s" % (n, unit) if unit == "B" else "%.1f%s" % (n, unit)
        n /= 1024.0


def parse_hsize(s):
    m = re.match(r"([\d.,]+)\s*([KMGT]?)i?B?", s.strip())
    if not m:
        return None
    n = float(m.group(1).replace(",", "."))
    return int(n * {"": 1, "K": 2 ** 10, "M": 2 ** 20,
                    "G": 2 ** 30, "T": 2 ** 40}[m.group(2)])


def du_many(paths):
    """Batched `du -sk` -> {path: bytes}. One fork per 30 paths (Pi-1 friendly)."""
    sizes = {}
    paths = [p for p in paths if os.path.lexists(p)]
    for i in range(0, len(paths), 30):
        rc, out, _ = sh(["du", "-sk"] + paths[i:i + 30])
        for line in out.splitlines():
            try:
                k, p = line.split("\t", 1)
                sizes[p] = int(k) * 1024
            except ValueError:
                pass
    return sizes


class Item(object):
    __slots__ = ("source", "name", "version", "size", "date",
                 "risk", "note", "payload", "install_type")

    def __init__(self, source, name, version="", size=None, date=None,
                 risk=False, note="", payload=None, install_type="M"):
        self.source, self.name, self.version = source, name, version
        self.size, self.date, self.risk = size, date, risk
        self.note, self.payload = note, payload or {}
        # "M" = manuell installiert (explizit angefordert), "A" = automatisch
        # (nur als Abhängigkeit installiert). Quellen außerhalb von APT
        # (Snap, Flatpak, Pip, ...) sind immer "M" - dort gibt es kein
        # Auto-Install-Konzept.
        self.install_type = install_type


# --------------------------------------------------------------- scanners ----
def scan_apt(baseline, cb):
    if not have("dpkg-query"):
        return []
    cb("Scanning APT: reading manual/auto marks...")
    rc, out, _ = sh(["apt-mark", "showmanual"])
    manual = set(out.split())
    rc, out, _ = sh(["apt-mark", "showauto"])
    auto = set(out.split())
    cb("Scanning APT: reading package metadata...")
    rc, out, _ = sh(["dpkg-query", "-W", "-f=${Package}\t${Essential}\t"
                     "${Priority}\t${Installed-Size}\t${Version}\t"
                     "${Section}\n"])
    meta = {}
    all_pkgs = []
    for ln in out.splitlines():
        f = ln.split("\t")
        if len(f) == 6:
            meta[f[0]] = f
            all_pkgs.append(f[0])
    cb("Scanning APT: dating installs from dpkg records...")
    mtimes = {}
    for p in glob.glob("/var/lib/dpkg/info/*.list"):
        name = os.path.basename(p)[:-5].split(":")[0]
        mtimes[name] = os.path.getmtime(p)
    items = []
    for pkg in sorted(all_pkgs):
        if baseline is not None and pkg in baseline:
            continue                     # exakt im Fresh-Image-Abgleich enthalten
        # apt-mark ist die verlässliche Quelle: Pakete, die nie explizit als
        # "auto" markiert wurden, gelten als manuell (Default "M").
        install_type = "A" if pkg in auto else "M"
        f = meta.get(pkg)
        essential = bool(f and f[1] == "yes")
        prio = f[2] if f else ""
        risk = bool(essential or prio in ("required", "important")
                    or PROTECTED.match(pkg))
        size = int(f[3]) * 1024 if f and f[3].isdigit() else None
        section = f[5] if f and len(f) > 5 else ""
        date = (time.strftime("%Y-%m-%d", time.localtime(mtimes[pkg]))
                if pkg in mtimes else None)
        note = "core system package - removal may break the OS" if risk else ""
        items.append(Item("APT", pkg, f[4] if f else "", size, date, risk,
                          note, payload={"section": section},
                          install_type=install_type))
    return items


def scan_snap(cb):
    if not have("snap"):
        return []
    cb("Scanning snaps...")
    rc, out, _ = sh(["snap", "list"])
    items = []
    for ln in out.splitlines()[1:]:
        f = ln.split()
        if len(f) < 3:
            continue
        name, ver = f[0], f[1]
        risk = name in SNAP_RUNTIME
        blobs = glob.glob("/var/lib/snapd/snaps/%s_*.snap" % name)
        size = sum(os.path.getsize(b) for b in blobs) if blobs else None
        items.append(Item("Snap", name, ver, size, None, risk,
                          "snap runtime - keep unless removing ALL snaps"
                          if risk else ""))
    return items


def scan_flatpak(cb):
    if not have("flatpak"):
        return []
    cb("Scanning flatpaks...")
    rc, out, _ = sh(["flatpak", "list", "--app",
                     "--columns=application,name,version,size"])
    items = []
    for ln in out.splitlines():
        f = ln.split("\t")
        if len(f) < 4:
            continue
        appid, name, ver = f[0], f[1] or f[0], f[2]
        items.append(Item("Flatpak", name, ver, parse_hsize(f[3]), None,
                          False, appid, payload={"appid": appid}))
    return items


def scan_pip(cb):
    cb("Scanning pip installs (filesystem, no pip subprocess)...")
    items = []
    spots = [("/usr/local/lib/python3*/dist-packages", "system (sudo pip)"),
             (HOME + "/.local/lib/python3*/site-packages", "user (pip --user)")]
    for pattern, scope in spots:
        for sitedir in glob.glob(pattern):
            infos = (glob.glob(os.path.join(sitedir, "*.dist-info")) +
                     glob.glob(os.path.join(sitedir, "*.egg-info")))
            for info in infos:
                m = re.match(r"(.+?)-(\d[\w.!+]*?)\.(dist|egg)-info$",
                             os.path.basename(info))
                if not m:
                    continue
                name = m.group(1)
                pkgdir = os.path.join(sitedir, name.replace("-", "_"))
                target = pkgdir if os.path.isdir(pkgdir) else info
                items.append(Item(
                    "Pip", name, m.group(2), None,
                    time.strftime("%Y-%m-%d",
                                  time.localtime(os.path.getmtime(info))),
                    False, scope, payload={"scope": scope, "path": target}))
    sizes = du_many([i.payload["path"] for i in items])
    for i in items:
        i.size = sizes.get(i.payload["path"])
    return items


def scan_pipx(cb):
    venvs = (glob.glob(HOME + "/.local/pipx/venvs/*") +
             glob.glob(HOME + "/.local/share/pipx/venvs/*"))
    if not venvs:
        return []
    cb("Scanning pipx apps...")
    sizes = du_many(venvs)
    return [Item("Pipx", os.path.basename(v), "", sizes.get(v), None,
                 False, "isolated pipx app", payload={"path": v})
            for v in sorted(venvs)]


def scan_npm(cb):
    if not have("npm"):
        return []
    cb("Scanning global npm packages...")
    rc, out, _ = sh(["npm", "root", "-g"], timeout=60)
    root = out.strip()
    if not root or not os.path.isdir(root):
        return []
    entries = []
    for d in sorted(os.listdir(root)):
        p = os.path.join(root, d)
        if d.startswith("@") and os.path.isdir(p):
            entries += [(d + "/" + s, os.path.join(p, s))
                        for s in sorted(os.listdir(p))]
        elif os.path.isdir(p):
            entries.append((d, p))
    entries = [(n, p) for n, p in entries if n not in ("npm", "corepack")]
    sizes = du_many([p for _, p in entries])
    items = []
    for n, p in entries:
        ver = ""
        try:
            with open(os.path.join(p, "package.json")) as fh:
                ver = json.load(fh).get("version", "")
        except Exception:
            pass
        items.append(Item("Npm", n, ver, sizes.get(p), None, False,
                          "global npm package"))
    return items


def scan_cargo(cb):
    manifest = os.path.join(HOME, ".cargo", ".crates.toml")
    if not os.path.isfile(manifest):
        return []
    cb("Scanning cargo-installed binaries...")
    items = []
    try:
        lines = open(manifest).read().splitlines()
    except Exception:
        return []
    for ln in lines:
        m = re.match(r'"(\S+) (\S+) \([^)]*\)"\s*=\s*\[(.*)\]', ln.strip())
        if not m:
            continue
        name, ver = m.group(1), m.group(2)
        bins = re.findall(r'"([^"]+)"', m.group(3))
        size = 0
        for b in bins:
            bp = os.path.join(HOME, ".cargo", "bin", b)
            if os.path.exists(bp):
                size += os.path.getsize(bp)
        items.append(Item("Cargo", name, ver, size or None, None, False,
                          "binaries: " + ", ".join(bins),
                          payload={"bins": bins}))
    return items


def scan_go(cb):
    """Scan for Go binaries installed via 'go install'."""
    godirs = []
    gopath = os.environ.get("GOPATH")
    if gopath:
        for p in gopath.split(":"):
            d = os.path.join(p, "bin")
            if os.path.isdir(d):
                godirs.append(d)
    default = os.path.join(HOME, "go", "bin")
    if default not in godirs and os.path.isdir(default):
        godirs.append(default)
    gobin = os.environ.get("GOBIN")
    if gobin and gobin not in godirs and os.path.isdir(gobin):
        godirs.append(gobin)
    if not godirs:
        return []
    cb("Scanning Go binaries (go install)...")
    # Collect all executable files from all Go bin dirs
    bins = []
    for d in godirs:
        try:
            for name in sorted(os.listdir(d)):
                p = os.path.join(d, name)
                if os.path.isfile(p) and os.access(p, os.X_OK):
                    bins.append((name, p))
        except OSError:
            pass
    if not bins:
        return []
    # Batch `go version -m` for module path + version extraction
    modinfo = {}   # path -> (module, version)
    if have("go"):
        paths = [p for _, p in bins]
        for i in range(0, len(paths), 20):
            rc, out, _ = sh(["go", "version", "-m"] + paths[i:i + 20],
                            timeout=30)
            if rc != 0:
                continue
            cur_path, cur_mod, cur_ver = None, "", ""
            for line in out.splitlines():
                if line and not line[0].isspace():
                    # Header line: "/path/to/bin: go1.21.0"
                    if cur_path:
                        modinfo[cur_path] = (cur_mod, cur_ver)
                    cur_path = line.split(":")[0].strip()
                    cur_mod, cur_ver = "", ""
                else:
                    parts = line.split()
                    if len(parts) >= 2 and parts[0] == "path":
                        cur_mod = parts[1]
                    elif len(parts) >= 3 and parts[0] == "mod":
                        cur_ver = parts[2]
            if cur_path:
                modinfo[cur_path] = (cur_mod, cur_ver)
    items = []
    for name, p in bins:
        mod, ver = modinfo.get(p, ("", ""))
        size = os.path.getsize(p)
        items.append(Item(
            "Go", name, ver, size,
            time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(p))),
            False, mod or "go install binary",
            payload={"path": p, "module": mod}))
    return items


def scan_nim(cb):
    """Scan for Nim packages installed via nimble."""
    # nimble stores packages in ~/.nimble/pkgs2/ (nimble ≥ 0.14) or
    # ~/.nimble/pkgs/ (older). Binaries go to ~/.nimble/bin/.
    pkg_dirs = []
    for sub in ("pkgs2", "pkgs"):
        d = os.path.join(HOME, ".nimble", sub)
        if os.path.isdir(d):
            pkg_dirs.append(d)
    if not pkg_dirs:
        return []
    cb("Scanning Nimble packages...")
    bin_dir = os.path.join(HOME, ".nimble", "bin")
    seen = {}     # name -> Item  (highest version wins if duplicates)
    pkg_paths = []
    for pd in pkg_dirs:
        try:
            for entry in sorted(os.listdir(pd)):
                p = os.path.join(pd, entry)
                if not os.path.isdir(p):
                    continue
                # Directory format: "name-version" or "name-version-hash"
                m = re.match(r"^(.+?)-(\d[\w.]*)", entry)
                if not m:
                    continue
                name, ver = m.group(1), m.group(2)
                pkg_paths.append(p)
                if name not in seen or ver > seen[name].version:
                    bin_path = os.path.join(bin_dir, name)
                    seen[name] = Item(
                        "Nim", name, ver, None,
                        time.strftime("%Y-%m-%d",
                                      time.localtime(os.path.getmtime(p))),
                        False, "nimble package",
                        payload={"path": p,
                                 "bin": bin_path if os.path.isfile(bin_path)
                                 else None})
        except OSError:
            pass
    # Batch size measurement for package directories
    sizes = du_many(pkg_paths)
    for it in seen.values():
        it.size = sizes.get(it.payload["path"])
        # If there's a binary, add its size too
        if it.payload.get("bin") and os.path.isfile(it.payload["bin"]):
            it.size = (it.size or 0) + os.path.getsize(it.payload["bin"])
    return sorted(seen.values(), key=lambda i: i.name.lower())


def scan_zig(cb):
    """Scan for Zig toolchains installed via ZVM (Zig Version Manager).

    ZVM stores Zig versions under ~/.zvm/versions/<version>/ and keeps
    its own binary in ~/.zvm/self/.  Without ZVM, Zig installations in
    system paths are already covered by the APT or Manual scanners.
    """
    zvm_root = os.path.join(HOME, ".zvm")
    versions_dir = os.path.join(zvm_root, "versions")
    if not os.path.isdir(versions_dir):
        return []
    cb("Scanning ZVM Zig toolchains...")
    dirs = []
    for entry in sorted(os.listdir(versions_dir)):
        p = os.path.join(versions_dir, entry)
        if os.path.isdir(p):
            dirs.append((entry, p))
    if not dirs:
        return []
    sizes = du_many([p for _, p in dirs])
    items = []
    for ver, p in dirs:
        items.append(Item(
            "Zig", "zig", ver, sizes.get(p),
            time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(p))),
            False, "ZVM toolchain: " + ver,
            payload={"path": p, "zvm": True}))
    # Also list ZVM itself if present
    zvm_self = os.path.join(zvm_root, "self")
    if os.path.isdir(zvm_self):
        sz = du_many([zvm_self])
        items.insert(0, Item(
            "Zig", "zvm", "",
            sz.get(zvm_self),
            time.strftime("%Y-%m-%d",
                          time.localtime(os.path.getmtime(zvm_self))),
            False, "Zig Version Manager (self)",
            payload={"path": zvm_self, "zvm_self": True}))
    return items


def scan_mojo(cb):
    """Scan for Mojo / MAX SDK installations via Modular or Magic.

    Modular stores SDKs in ~/.modular/pkg/.  The newer Magic tool
    (pixi-based) uses ~/.magic/ for global environments.
    """
    items = []
    # ---- Modular SDK packages ----
    modular_pkg = os.path.join(HOME, ".modular", "pkg")
    if os.path.isdir(modular_pkg):
        cb("Scanning Modular/Mojo SDK packages...")
        dirs = []
        try:
            for entry in sorted(os.listdir(modular_pkg)):
                p = os.path.join(modular_pkg, entry)
                if os.path.isdir(p):
                    dirs.append((entry, p))
        except OSError:
            pass
        sizes = du_many([p for _, p in dirs])
        for raw_name, p in dirs:
            # Typical dir names: packages.modular.com_mojo,
            # packages.modular.com_max
            display = raw_name.replace("packages.modular.com_", "")
            ver = ""
            # Try to read version from modular.cfg / version.txt inside
            for vf in ("version.txt", "modular.cfg"):
                vp = os.path.join(p, vf)
                if os.path.isfile(vp):
                    try:
                        content = open(vp).read(256).strip()
                        if vf == "version.txt":
                            ver = content.split()[0]
                        else:
                            m = re.search(r"version\s*=\s*(\S+)", content)
                            if m:
                                ver = m.group(1)
                    except Exception:
                        pass
                    if ver:
                        break
            items.append(Item(
                "Mojo", display, ver, sizes.get(p),
                time.strftime("%Y-%m-%d",
                              time.localtime(os.path.getmtime(p))),
                False, "Modular SDK: " + raw_name,
                payload={"path": p, "raw_name": raw_name}))
    # ---- Magic global envs ----
    magic_dir = os.path.join(HOME, ".magic")
    magic_envs = os.path.join(magic_dir, "envs")
    if os.path.isdir(magic_envs):
        cb("Scanning Magic global environments...")
        dirs = []
        try:
            for entry in sorted(os.listdir(magic_envs)):
                p = os.path.join(magic_envs, entry)
                if os.path.isdir(p):
                    dirs.append((entry, p))
        except OSError:
            pass
        sizes = du_many([p for _, p in dirs])
        for name, p in dirs:
            items.append(Item(
                "Mojo", "magic:" + name, "", sizes.get(p),
                time.strftime("%Y-%m-%d",
                              time.localtime(os.path.getmtime(p))),
                False, "Magic global environment",
                payload={"path": p, "magic": True}))
    return items


MANUAL_DIRS = ["/usr/local/bin", "/usr/local/sbin", "/opt",
               HOME + "/.local/bin", HOME + "/bin", HOME + "/go/bin"]


def shebang_is_python(path):
    try:
        with open(path, "rb") as fh:
            head = fh.readline(120)
        return head.startswith(b"#!") and b"python" in head
    except Exception:
        return False


def dpkg_owned(paths):
    """Batched `dpkg -S` -> set of paths that belong to a Debian package."""
    owned = set()
    for i in range(0, len(paths), 40):
        rc, out, _ = sh(["dpkg", "-S"] + paths[i:i + 40])
        for ln in out.splitlines():
            if ": " in ln:
                owned.add(ln.split(": ", 1)[1].strip())
    return owned


def scan_manual(cb, known_names):
    cb("Scanning /usr/local, /opt, ~/bin for unmanaged software...")
    cands = []
    for d in MANUAL_DIRS:
        if not os.path.isdir(d):
            continue
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        cands += [os.path.join(d, e) for e in names]
    cands = [p for p in cands if os.path.lexists(p)]
    cb("Asking dpkg who owns %d candidate paths..." % len(cands))
    owned = dpkg_owned(cands)
    keep = []
    for p in cands:
        if p in owned or os.path.realpath(p) in owned:
            continue
        base = os.path.basename(p).lower()
        if base in known_names:
            continue                     # already listed under pip/cargo/pipx
        if p.startswith(HOME + "/.local/bin") and shebang_is_python(p):
            continue                     # console script of a listed pip pkg
        keep.append(p)
    sizes = du_many(keep)
    items = []
    for p in keep:
        kind = "directory" if os.path.isdir(p) else "binary/script"
        items.append(Item(
            "Manual", p, "", sizes.get(p),
            time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(p))),
            False,
            "unmanaged %s - likely hand-installed or curl-piped; review!" % kind,
            payload={"path": p}))
    return items


INSTALL_PATH = "/usr/local/bin/piclean"


def install_self():
    """Kopiert dieses Skript nach /usr/local/bin/piclean, damit es
    systemweit einfach per `sudo piclean` aufrufbar ist."""
    if not is_root():
        print("Root wird benötigt. Bitte ausführen:")
        print("  sudo python3 %s --install" % os.path.abspath(sys.argv[0]))
        sys.exit(1)
    src = os.path.abspath(sys.argv[0])
    try:
        shutil.copy2(src, INSTALL_PATH)
        os.chmod(INSTALL_PATH, 0o755)  # rwxr-xr-x, damit alle es ausführen können
    except Exception as e:
        print("Installation fehlgeschlagen: %s" % e)
        sys.exit(1)
    print("Installiert nach %s" % INSTALL_PATH)
    print("Ab jetzt aufrufbar per:  sudo piclean")
    sys.exit(0)


def full_scan(baseline, cb):
    items = list(scan_apt(baseline, cb))
    items += scan_snap(cb)
    items += scan_flatpak(cb)
    pips = scan_pip(cb);     items += pips
    pipxs = scan_pipx(cb);   items += pipxs
    npms = scan_npm(cb);     items += npms
    cargos = scan_cargo(cb); items += cargos
    gos = scan_go(cb);       items += gos
    nims = scan_nim(cb);     items += nims
    zigs = scan_zig(cb);     items += zigs
    mojos = scan_mojo(cb);   items += mojos
    known = set()
    for it in pips + pipxs + npms + cargos + gos + nims + zigs + mojos:
        known.add(it.name.lower())
    for it in cargos:
        for b in it.payload.get("bins", []):
            known.add(b.lower())
    for it in nims:
        # Nimble binaries in ~/.nimble/bin/ should not appear as Manual
        if it.payload.get("bin"):
            known.add(os.path.basename(it.payload["bin"]).lower())
    items += scan_manual(cb, known)
    cb("Scan complete: %d user-installed items found." % len(items))
    return items


# --------------------------------------------------- leftovers & removal ----
LEFTOVER_BASES = [HOME + "/.config", HOME + "/.cache", HOME + "/.local/share",
                  HOME + "/.local/state", "/etc", "/var/log", "/var/cache",
                  "/var/lib"]


def find_leftovers(name):
    """Exact-match hunt for config/cache/log/service/cron/rc leftovers."""
    token = re.sub(r"[^a-z0-9._+-]", "", os.path.basename(name).lower())
    found = []
    if len(token) < 3:
        return found
    for base in LEFTOVER_BASES:
        pats = [os.path.join(base, token),
                os.path.join(base, token + ".*"),
                os.path.join(base, "." + token)]
        for pat in pats:
            for p in glob.glob(pat):
                found.append(("delete", p))
    for p in (HOME + "/." + token, HOME + "/." + token + "rc"):
        if os.path.lexists(p):
            found.append(("delete", p))
    for d in ("/etc/systemd/system", HOME + "/.config/systemd/user"):
        for p in glob.glob(os.path.join(d, token + "*")):
            found.append(("unit", p))
    for p in (glob.glob("/etc/cron.d/" + token + "*") +
              glob.glob("/etc/cron.*/" + token + "*")):
        found.append(("delete", p))
    for rc in (HOME + "/.bashrc", HOME + "/.profile", HOME + "/.zshrc"):
        if not os.path.isfile(rc):
            continue
        try:
            lines = open(rc, errors="replace").read().splitlines()
        except Exception:
            continue
        hits = [i + 1 for i, ln in enumerate(lines)
                if token in ln.lower() and not ln.strip().startswith("#")]
        if hits:
            found.append(("comment",
                          "%s (lines %s)" % (rc, ",".join(map(str, hits))),
                          rc, hits))
    seen, dedup = set(), []
    for entry in found:
        if entry[1] not in seen:
            seen.add(entry[1])
            dedup.append(entry)
    return dedup


def build_plan(item, with_leftovers):
    """Return (commands, paths_to_delete, rc_edits, notes)."""
    cmds, deletes, comments, notes = [], [], [], []
    s, n = item.source, item.name
    if s == "APT":
        cmds.append(["apt-get", "purge", "-y", n])
        cmds.append(["apt-get", "autoremove", "--purge", "-y"])
    elif s == "Snap":
        cmds.append(["snap", "remove", "--purge", n])
    elif s == "Flatpak":
        appid = item.payload.get("appid", n)
        cmds.append(["flatpak", "uninstall", "-y", appid])
        cmds.append(["flatpak", "uninstall", "--unused", "-y"])
        appdata = HOME + "/.var/app/" + appid
        if with_leftovers and os.path.isdir(appdata):
            deletes.append(appdata)
    elif s == "Pip":
        cmds.append([sys.executable or "python3", "-m", "pip",
                     "uninstall", "-y", n])
        if "user" in item.payload.get("scope", "") and is_root():
            notes.append("user-scope pip package: if this fails, "
                         "re-run the tool WITHOUT sudo")
    elif s == "Pipx":
        cmds.append(["pipx", "uninstall", n])
    elif s == "Npm":
        cmds.append(["npm", "uninstall", "-g", n])
    elif s == "Cargo":
        cmds.append(["cargo", "uninstall", n])
    elif s == "Go":
        path = item.payload.get("path")
        if path:
            deletes.append(path)
    elif s == "Nim":
        if have("nimble"):
            cmds.append(["nimble", "uninstall", "-y", n])
        else:
            # Fallback: delete package directory and binary manually
            pkg_path = item.payload.get("path")
            if pkg_path:
                deletes.append(pkg_path)
            bin_path = item.payload.get("bin")
            if bin_path and os.path.lexists(bin_path):
                deletes.append(bin_path)
    elif s == "Zig":
        path = item.payload.get("path")
        if path:
            if item.payload.get("zvm_self"):
                notes.append("This is ZVM itself. Removing it will not "
                             "affect installed Zig versions, but you will "
                             "need to manage them manually.")
            deletes.append(path)
    elif s == "Mojo":
        raw = item.payload.get("raw_name", n)
        if item.payload.get("magic"):
            # Magic global environment
            deletes.append(item.payload.get("path", n))
        elif have("modular"):
            cmds.append(["modular", "uninstall", raw])
        else:
            deletes.append(item.payload.get("path", n))
    elif s == "Manual":
        deletes.append(item.payload.get("path", n))
    if with_leftovers:
        base = os.path.basename(n) if s == "Manual" else n
        for entry in find_leftovers(base):
            if entry[0] == "comment":
                comments.append((entry[2], entry[3], entry[1]))
            else:
                deletes.append(entry[1])
    return cmds, deletes, comments, notes


def needs_root(item, deletes):
    if item.source in ("APT", "Snap"):
        return True
    for d in deletes:
        if not d.startswith(HOME):
            return True
    return False


def run_plan(item, cmds, deletes, comments, dry, status):
    """Execute the plan with live, human-readable progress. Returns ok flag."""
    ok = True
    with open(LOG, "a") as log:
        log.write("\n=== %s | %s (%s) | dry=%s ===\n"
                  % (time.ctime(), item.name, item.source, dry))
        for c in cmds:
            status(("DRY-RUN, would run: " if dry else "Running: ")
                   + " ".join(c))
            log.write(("DRY: " if dry else "RUN: ") + " ".join(c) + "\n")
            if dry:
                continue
            try:
                p = subprocess.Popen(c, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True)
                for ln in p.stdout:
                    log.write(ln)
                    status("%s: %s" % (c[0], ln.strip()[:110]))
                p.wait()
                if p.returncode != 0:
                    ok = False
                    status("Step failed (details in %s): %s"
                           % (LOG, " ".join(c)))
                    time.sleep(1.2)
            except FileNotFoundError:
                ok = False
                status("Command not found: " + c[0])
                time.sleep(1.2)
        touched_units = False
        for d in deletes:
            status(("DRY-RUN, would delete: " if dry else "Deleting: ") + d)
            log.write(("DRY del: " if dry else "del: ") + d + "\n")
            if dry:
                continue
            try:
                if ("/systemd/" in d and
                        d.endswith((".service", ".timer", ".socket"))):
                    subprocess.run(["systemctl", "disable", "--now",
                                    os.path.basename(d)],
                                   capture_output=True, text=True)
                    touched_units = True
                if os.path.isdir(d) and not os.path.islink(d):
                    shutil.rmtree(d, ignore_errors=True)
                elif os.path.lexists(d):
                    os.remove(d)
            except Exception as e:
                ok = False
                status("Could not delete %s: %s" % (d, e))
                time.sleep(1.2)
        if touched_units:
            subprocess.run(["systemctl", "daemon-reload"],
                           capture_output=True)
        for rcfile, linenos, label in comments:
            status(("DRY-RUN, would comment out: " if dry
                    else "Commenting out (backup kept): ") + label)
            log.write("rc-edit: %s\n" % label)
            if dry:
                continue
            try:
                lines = open(rcfile, errors="replace").read().splitlines(True)
                shutil.copy2(rcfile, rcfile + ".pideclutter.bak")
                for i in linenos:
                    if 0 < i <= len(lines) and \
                            not lines[i - 1].lstrip().startswith("#"):
                        lines[i - 1] = "# [pi-declutter] " + lines[i - 1]
                open(rcfile, "w").write("".join(lines))
            except Exception as e:
                ok = False
                status("Could not edit %s: %s" % (rcfile, e))
    return ok


# -------------------------------------------------------------- curses UI ----
def cui(stdscr, args, baseline):
    curses.curs_set(0)
    curses.mouseinterval(150)
    if not args.no_mouse:
        curses.mousemask(curses.ALL_MOUSE_EVENTS
                         | curses.REPORT_MOUSE_POSITION)
    try:
        curses.start_color()
        curses.use_default_colors()
        pairs = [(curses.COLOR_CYAN, -1), (curses.COLOR_BLACK,
                 curses.COLOR_CYAN), (curses.COLOR_YELLOW, -1),
                 (curses.COLOR_RED, -1), (curses.COLOR_GREEN, -1),
                 (curses.COLOR_BLACK, curses.COLOR_WHITE)]
        for i, (fg, bg) in enumerate(pairs, 1):
            curses.init_pair(i, fg, bg)
        C_HDR, C_SEL, C_WARN, C_RISK, C_OK, C_BTN = \
            [curses.color_pair(i) for i in range(1, 7)]
    except curses.error:
        C_HDR = C_WARN = C_RISK = C_OK = 0
        C_SEL = C_BTN = curses.A_REVERSE

    BTN5 = getattr(curses, "BUTTON5_PRESSED", 2097152)
    CLICKS = (curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED
              | curses.BUTTON1_RELEASED | curses.BUTTON1_DOUBLE_CLICKED)
    state = {"items": [], "rows": [], "sel": 0, "top": 0,
             "dry": args.dry_run, "msg": "", "btnpos": [], "sort": "alpha",
             "filter": "simple"}

    def sput(win, y, x, text, attr=0):
        try:
            win.addnstr(y, x, text, max(1, win.getmaxyx()[1] - x - 1), attr)
        except curses.error:
            pass

    def status(msg):
        state["msg"] = msg
        h, w = stdscr.getmaxyx()
        sput(stdscr, h - 1, 0, (" " + msg).ljust(w - 1), C_HDR)
        stdscr.refresh()

    def rebuild():
        rows, groups = [], {}
        for it in state["items"]:
            if not item_matches_filter(it, state["filter"]):
                continue
            groups.setdefault(it.source, []).append(it)
        key_func, reverse = sort_key_for(state["sort"])
        for src in SOURCES:
            if src not in groups:
                continue
            lst = sorted(groups[src], key=key_func, reverse=reverse)
            total = sum(i.size or 0 for i in lst)
            rows.append(("hdr", "%s  (%d items, %s)"
                         % (LABELS[src], len(lst), human(total))))
            rows.extend(("item", it) for it in lst)
        state["rows"] = rows
        state["sel"] = min(state["sel"], max(0, len(rows) - 1))
        if rows and rows[state["sel"]][0] == "hdr":
            for i, r in enumerate(rows):
                if r[0] == "item":
                    state["sel"] = i
                    break

    def scan():
        state["items"] = full_scan(baseline, status)
        rebuild()

    def toggle_sort():
        i = SORT_MODES.index(state["sort"])
        state["sort"] = SORT_MODES[(i + 1) % len(SORT_MODES)]
        sel_item = selected_item()
        rebuild()
        # Auswahl möglichst auf dem gleichen Item behalten
        if sel_item is not None:
            for idx, (kind, val) in enumerate(state["rows"]):
                if kind == "item" and val is sel_item:
                    state["sel"] = idx
                    break
        status("Sortierung: " + SORT_LABELS[state["sort"]])

    def toggle_filter():
        i = FILTER_MODES.index(state["filter"])
        state["filter"] = FILTER_MODES[(i + 1) % len(FILTER_MODES)]
        sel_item = selected_item()
        rebuild()
        if sel_item is not None:
            for idx, (kind, val) in enumerate(state["rows"]):
                if kind == "item" and val is sel_item:
                    state["sel"] = idx
                    break
        status("Filter: " + FILTER_LABELS[state["filter"]])

    def draw():
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        title = " pi-declutter %s - user-installed software on this Pi " \
                % VERSION
        sput(stdscr, 0, 0, title.ljust(w - 1), C_SEL | curses.A_BOLD)
        if state["dry"]:
            tag = " DRY-RUN "
            sput(stdscr, 0, max(0, w - 1 - len(tag)), tag,
                 C_WARN | curses.A_REVERSE | curses.A_BOLD)
        body = h - 3
        rows = state["rows"]
        if state["sel"] < state["top"]:
            state["top"] = state["sel"]
        if state["sel"] >= state["top"] + body:
            state["top"] = state["sel"] - body + 1
        for y in range(body):
            idx = state["top"] + y
            if idx >= len(rows):
                break
            kind, val = rows[idx]
            if kind == "hdr":
                sput(stdscr, 1 + y, 0, ("== " + val + " ").ljust(w - 1, "="),
                     C_HDR | curses.A_BOLD)
            else:
                it = val
                flag = "  !RISK!" if it.risk else ""
                line = "  %-*s %-13s %9s  %-10s %-1s%s" % (
                    max(20, w - 49), it.name[:max(20, w - 49)],
                    (it.version or "")[:13], human(it.size),
                    it.date or "", it.install_type, flag)
                attr = C_SEL if idx == state["sel"] else \
                    (C_RISK | curses.A_BOLD if it.risk else 0)
                sput(stdscr, 1 + y, 0, line.ljust(w - 1), attr)
        btns = [("Details [Enter]", "detail"), ("Uninstall [U]", "unin"),
                ("Rescan [R]", "rescan"),
                ("Sort [S]:%s" % SORT_LABELS[state["sort"]], "sort"),
                ("Filter [F]:%s" % FILTER_LABELS[state["filter"]], "filter"),
                ("Dry-run [D]:%s" % ("ON" if state["dry"] else "OFF"), "dry"),
                ("Quit [Q]", "quit")]
        x = 1
        state["btnpos"] = []
        for label, act in btns:
            txt = " %s " % label
            if x + len(txt) >= w - 1:
                break
            sput(stdscr, h - 2, x, txt, C_BTN)
            state["btnpos"].append((x, x + len(txt), act))
            x += len(txt) + 2
        sput(stdscr, h - 1, 0, (" " + state["msg"]).ljust(w - 1), C_HDR)
        stdscr.refresh()

    def modal(title, lines, buttons):
        h, w = stdscr.getmaxyx()
        width = min(w - 2, max(52, max((len(l) for l in lines + [title]),
                                       default=40) + 4))
        vis = max(3, min(len(lines), h - 8))
        mh = vis + 5
        y0 = max(0, (h - mh) // 2)
        x0 = max(0, (w - width) // 2)
        win = curses.newwin(mh, width, y0, x0)
        win.keypad(True)
        off = 0
        while True:
            win.erase()
            win.box()
            sput(win, 0, 2, " %s " % title, curses.A_BOLD)
            for i in range(vis):
                if off + i < len(lines):
                    ln = lines[off + i]
                    attr = C_RISK | curses.A_BOLD if ln.startswith("!") else 0
                    sput(win, 2 + i, 2, ln[:width - 4], attr)
            if len(lines) > vis:
                sput(win, 1, width - 16, "(wheel: %d/%d)"
                     % (off + 1, len(lines)))
            bx, pos = 2, []
            for label, act in buttons:
                t = "[ %s ]" % label
                if bx + len(t) >= width - 1:
                    break
                sput(win, mh - 2, bx, t, C_BTN)
                pos.append((bx, bx + len(t), act))
                bx += len(t) + 2
            win.refresh()
            ch = win.getch()
            if ch == curses.KEY_MOUSE:
                try:
                    _, mx, my, _, b = curses.getmouse()
                except curses.error:
                    continue
                if b & curses.BUTTON4_PRESSED:
                    off = max(0, off - 3)
                    continue
                if b & BTN5:
                    off = min(max(0, len(lines) - vis), off + 3)
                    continue
                if b & CLICKS and my - y0 == mh - 2:
                    for a, e, act in pos:
                        if a <= mx - x0 < e:
                            return act
                continue
            if ch in (curses.KEY_UP, ord('k')):
                off = max(0, off - 1)
            elif ch in (curses.KEY_DOWN, ord('j')):
                off = min(max(0, len(lines) - vis), off + 1)
            elif ch in (27, ord('q')):
                return "cancel"
            elif ch in (10, 13, curses.KEY_ENTER):
                return buttons[0][1]
            else:
                for label, act in buttons:
                    if ch in (ord(label[0].lower()), ord(label[0].upper())):
                        return act

    def selected_item():
        rows = state["rows"]
        if not rows:
            return None
        kind, val = rows[state["sel"]]
        return val if kind == "item" else None

    def do_uninstall(it, full):
        cmds, deletes, comments, notes = build_plan(it, full)
        if needs_root(it, deletes) and not is_root() and not state["dry"]:
            modal("Root needed",
                  ["This item requires root permissions to remove.",
                   "Quit and re-run:  sudo python3 " +
                   os.path.basename(sys.argv[0])],
                  [("OK", "cancel")])
            return
        summary = ["About to remove '%s'  [source: %s]" % (it.name, it.source)]
        if state["dry"]:
            summary.append("DRY-RUN is ON - nothing will really be removed.")
        if it.risk:
            summary.append("! WARNING: flagged as a core/system component !")
        summary.append("")
        summary += ["Step:   " + " ".join(c) for c in cmds]
        summary += ["Delete: " + d for d in deletes]
        summary += ["Edit:   " + lbl for _, _, lbl in comments]
        for nmsg in notes:
            summary.append("Note:   " + nmsg)
        if modal("Confirm removal", summary,
                 [("Yes, remove", "yes"), ("Cancel", "cancel")]) != "yes":
            status("Cancelled - nothing was changed.")
            return
        ok = run_plan(it, cmds, deletes, comments, state["dry"], status)
        if state["dry"]:
            modal("Dry-run complete",
                  ["No changes were made.", "Planned steps logged to " + LOG],
                  [("OK", "cancel")])
        else:
            if ok:
                modal("Done", ["'%s' was removed." % it.name,
                               "Leftover cleanup: " +
                               ("full" if full else "package only"),
                               "Details logged to " + LOG],
                      [("OK", "cancel")])
            else:
                modal("Finished with problems",
                      ["Some steps failed - see " + LOG],
                      [("OK", "cancel")])
            status("Refreshing the software list...")
            scan()

    def do_details():
        it = selected_item()
        if it is None:
            return
        status("Inspecting '%s' and hunting leftovers..." % it.name)
        cmds, deletes, comments, notes = build_plan(it, True)
        lines = ["Name:      " + it.name,
                 "Source:    " + it.source +
                 ("   (%s)" % it.note if it.note else ""),
                 "Version:   " + (it.version or "unknown"),
                 "Size:      " + human(it.size),
                 "Installed: " + (it.date or "unknown"),
                 "Type:      " + ("Manual" if it.install_type == "M"
                                  else "Auto (dependency)"), ""]
        if it.risk:
            lines += ["! WARNING: this looks like a core system component.",
                      "! Removing it may break your Raspberry Pi.", ""]
        if cmds:
            lines.append("Removal commands:")
            lines += ["  $ " + " ".join(c) for c in cmds]
        if deletes:
            lines += ["", "Leftovers found (deleted only with 'Full clean'):"]
            lines += ["  " + d for d in deletes]
        if comments:
            lines += ["", "Shell config lines to comment out (backup kept):"]
            lines += ["  " + lbl for _, _, lbl in comments]
        if not deletes and not comments:
            lines += ["", "No leftovers found outside the package manager."]
        for nmsg in notes:
            lines.append("Note: " + nmsg)
        if needs_root(it, deletes) and not is_root():
            lines += ["", "! Root needed: re-run with sudo to remove this."]
        act = modal("Details - " + it.name, lines,
                    [("Full clean", "full"), ("Package only", "pkg"),
                     ("Back", "cancel")])
        if act in ("full", "pkg"):
            do_uninstall(it, act == "full")

    def move(delta):
        rows = state["rows"]
        if not rows:
            return
        i = state["sel"]
        step = 1 if delta > 0 else -1
        for _ in range(abs(delta)):
            j = i + step
            while 0 <= j < len(rows) and rows[j][0] == "hdr":
                j += step
            if 0 <= j < len(rows):
                i = j
            else:
                break
        state["sel"] = i

    scan()
    while True:
        draw()
        ch = stdscr.getch()
        h, w = stdscr.getmaxyx()
        body = h - 3
        rows = state["rows"]
        if ch == curses.KEY_MOUSE:
            try:
                _, mx, my, _, b = curses.getmouse()
            except curses.error:
                continue
            if b & curses.BUTTON4_PRESSED:
                move(-3)
                continue
            if b & BTN5:
                move(3)
                continue
            if not (b & CLICKS):
                continue
            if my == h - 2:
                for a, e, act in state["btnpos"]:
                    if a <= mx < e:
                        if act == "quit":
                            return
                        elif act == "rescan":
                            scan()
                        elif act == "dry":
                            state["dry"] = not state["dry"]
                        elif act == "sort":
                            toggle_sort()
                        elif act == "filter":
                            toggle_filter()
                        elif act == "detail":
                            do_details()
                        elif act == "unin":
                            it = selected_item()
                            if it:
                                do_uninstall(it, True)
                        break
                continue
            idx = state["top"] + (my - 1)
            if 1 <= my <= body and 0 <= idx < len(rows) \
                    and rows[idx][0] == "item":
                if (b & curses.BUTTON1_DOUBLE_CLICKED) or idx == state["sel"]:
                    state["sel"] = idx
                    do_details()
                else:
                    state["sel"] = idx
        elif ch in (curses.KEY_DOWN, ord('j')):
            move(1)
        elif ch in (curses.KEY_UP, ord('k')):
            move(-1)
        elif ch == curses.KEY_NPAGE:
            move(body)
        elif ch == curses.KEY_PPAGE:
            move(-body)
        elif ch in (10, 13, curses.KEY_ENTER):
            do_details()
        elif ch in (ord('u'), ord('U')):
            it = selected_item()
            if it:
                do_uninstall(it, True)
        elif ch in (ord('r'), ord('R')):
            scan()
        elif ch in (ord('s'), ord('S')):
            toggle_sort()
        elif ch in (ord('f'), ord('F')):
            toggle_filter()
        elif ch in (ord('d'), ord('D')):
            state["dry"] = not state["dry"]
        elif ch in (ord('q'), ord('Q'), 27):
            return


# ------------------------------------------------------------------- main ----
def main():
    ap = argparse.ArgumentParser(
        description="pi-declutter: inventory & cleanly uninstall "
                    "user-installed software on Raspberry Pi OS / Debian.")
    ap.add_argument("--dry-run", action="store_true",
                    help="simulate: show every action, change nothing")
    ap.add_argument("--baseline", metavar="FILE",
                    help="package list of a fresh image "
                         "(dpkg-query -W -f '${Package}\\n' on a clean flash)")
    ap.add_argument("--list", action="store_true",
                    help="plain-text inventory, no UI")
    ap.add_argument("--sort", choices=SORT_MODES, default="alpha",
                    help="sort order for --list: alpha (default), size, date")
    ap.add_argument("--type", choices=FILTER_MODES, default="simple",
                    help="filter: simple (default: end-user software only), "
                         "advanced (incl. dev tools, pip, npm, cargo), "
                         "all (everything incl. auto-dependencies and libs)")
    ap.add_argument("--no-mouse", action="store_true",
                    help="disable mouse handling")
    ap.add_argument("--install", action="store_true",
                    help="install this script as /usr/local/bin/piclean "
                         "(requires root), so it can be run system-wide "
                         "as 'sudo piclean'")
    ap.add_argument("--version", action="version", version=VERSION)
    args = ap.parse_args()

    if args.install:
        install_self()

    baseline = None
    if args.baseline:
        with open(args.baseline) as fh:
            baseline = set(fh.read().split())

    if args.list:
        items = full_scan(baseline,
                          lambda m: print("... " + m, file=sys.stderr))
        items = [it for it in items if item_matches_filter(it, args.type)]
        key_func, reverse = sort_key_for(args.sort)
        groups = {}
        for it in items:
            groups.setdefault(it.source, []).append(it)
        for src in SOURCES:
            if src not in groups:
                continue
            lst = sorted(groups[src], key=key_func, reverse=reverse)
            print("\n[%s]" % LABELS[src])
            for it in lst:
                print("  %-42s %10s  %-10s %-1s %s" % (
                    it.name[:42], human(it.size), it.date or "",
                    it.install_type, "!RISK" if it.risk else ""))
        return

    os.environ.setdefault("ESCDELAY", "25")
    curses.wrapper(cui, args, baseline)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrupted - nothing was changed beyond completed steps.")