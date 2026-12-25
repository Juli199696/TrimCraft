"""Redacted diagnostics collection for TrimCraft.

Writes a plain-text report (default: ``diagnostics.txt`` next to the game
dir) containing platform/Python info, free disk space, Java runtimes found,
the TrimCraft mapping summary, and the tail of the most recent game log --
with secrets redacted first. Redaction covers AccessToken / access_token /
refresh_token assignments, Bearer tokens, XBL3.0 identity tokens, device
codes, and long JWT-shaped blobs.

Callable from the UI Diagnostics screen and from CLI:

    python3 -m launcher.diagnostics [--out PATH] [--log PATH ...]

Pure stdlib. Never raises for a missing probe: missing things are reported
as "not found" lines, because diagnostics are most needed when things break.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time

_TOKEN_PATTERNS = [
    (re.compile(r"(?i)(access_?token\s*[:=]\s*)[^\s\"',]+"), r"\1<redacted>"),
    (re.compile(r"(?i)(refresh_?token\s*[:=]\s*)[^\s\"',]+"), r"\1<redacted>"),
    (re.compile(r"(?i)(accesstoken\s*[:=]\s*)[^\s\"',]+"), r"\1<redacted>"),
    (re.compile(r"(?i)(device_code\s*[:=]\s*)[^\s\"',]+"), r"\1<redacted>"),
    (re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s\"',]+"), r"\1<redacted>"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1<redacted>"),
    (re.compile(r"XBL3\.0 x=[^;\s\"']+;[^\"'\s]+"), "XBL3.0 x=<redacted>;<redacted>"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}\.[A-Za-z0-9_\-]{4,}\b"),
     "<redacted-jwt>"),
    (re.compile(r"(?i)(client_secret\s*[:=]\s*)[^\s\"',]+"), r"\1<redacted>"),
]


def redact_text(text: str) -> str:
    for pattern, repl in _TOKEN_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def _free_space(path: str) -> str:
    try:
        usage = shutil.disk_usage(path if os.path.isdir(path) else
                                  os.path.dirname(path) or ".")
        return (f"{usage.used / 1e9:.2f} GB used / {usage.total / 1e9:.2f} GB total "
                f"({usage.free / 1e9:.2f} GB free) at {path}")
    except OSError as exc:
        return f"unavailable ({exc})"


def _java_version(java_exe: str) -> str:
    try:
        proc = subprocess.run([java_exe, "-version"], capture_output=True,
                              text=True, timeout=8)
        first = (proc.stderr or proc.stdout).strip().splitlines()
        return first[0] if first else "(no version output)"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"probe failed ({type(exc).__name__})"


def find_java_runtimes(candidate_dirs=None, java_home=None) -> list[dict]:
    """Locate java binaries under standard spots; report dicts, never raise."""
    dirs: list[str] = []
    if java_home or os.environ.get("JAVA_HOME"):
        dirs.append(os.path.join(java_home or os.environ["JAVA_HOME"], "bin"))
    dirs += list(candidate_dirs or [])
    dirs += ["/usr/lib/jvm", "/opt/java", "/opt/python"]  # /opt/python: device note
    found, seen = [], set()
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        for root, _sub, files in os.walk(d):
            if "java" in files:
                exe = os.path.join(root, "java")
                if exe not in seen:
                    seen.add(exe)
                    found.append({"path": exe, "version": _java_version(exe)})
            if len(found) >= 8:  # cap probe time on device
                return found
    # Squashfs PortMaster runtimes (names only; not directly executable here)
    return found


def _tail(path: str, lines: int = 60) -> list[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read().splitlines()[-lines:]
    except OSError:
        return []


def collect(out_path: str = "diagnostics.txt", *, log_paths=None,
            java_dirs=None, base_dir: str = ".", extra_info=None) -> str:
    """Collect the report, write it (0600), and return the path."""
    lines = [
        "TrimCraft diagnostics",
        f"generated: {time.strftime('%Y-%m-%d %H:%M:%S %z')}",
        f"platform: {platform.platform()}",
        f"python: {sys.version.splitlines()[0]}",
        f"machine: {platform.machine()}  cpu_count: {os.cpu_count()}",
        f"free space ({base_dir}): {_free_space(base_dir)}",
        f"SDL/GL note: device uses custom 'mali' SDL2 build; host probe only",
        "",
        "Java runtimes found:",
    ]
    javas = find_java_runtimes(candidate_dirs=java_dirs)
    if javas:
        lines += [f"  - {redact_text(j['version'])}  ({j['path']})" for j in javas]
    else:
        lines.append("  - (none found in standard locations; PortMaster "
                     "squashfs runtimes zulu8/zulu17 are mounted by the "
                     "launcher script at play time, see runtimes.txt)")

    lines += ["", "Recent log tail (redacted):"]
    candidates = list(log_paths or []) + [
        os.path.join(base_dir, "latest.log"),
        os.path.join(base_dir, "logs", "latest.log"),
        os.path.join(base_dir, "minecraft.log"),
        os.path.join(base_dir, "crash.log"),
    ]
    shown = False
    for cand in candidates:
        if cand and os.path.isfile(cand):
            lines.append(f"--- {cand} (last 60 lines) ---")
            lines += ["  " + redact_text(line) for line in _tail(cand)]
            shown = True
            break
    if not shown:
        lines.append("  - (no log file found in candidate paths)")

    if extra_info:
        lines += ["", "Extra:"] + [f"  - {redact_text(str(extra_info))}"]
    text = "\n".join(lines) + "\n"

    parent = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(parent, exist_ok=True)
    fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8", "replace"))
    finally:
        os.close(fd)
    try:
        os.chmod(out_path, 0o600)
    except OSError:
        pass
    return out_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="TrimCraft diagnostics (redacted)")
    parser.add_argument("--out", default="diagnostics.txt")
    parser.add_argument("--log", action="append", default=None,
                        help="log/crash file to tail (repeatable)")
    parser.add_argument("--java-dir", action="append", default=None)
    parser.add_argument("--base-dir", default=".")
    args = parser.parse_args(argv)
    out = collect(args.out, log_paths=args.log, java_dirs=args.java_dir,
                  base_dir=args.base_dir)
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
