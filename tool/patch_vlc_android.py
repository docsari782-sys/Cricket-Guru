#!/usr/bin/env python3
"""Patch flutter_vlc_player 7.4.3 to use the 16 KB-page-size-compatible LibVLC binary."""
from pathlib import Path
import os
import re
import sys

version = "7.4.3"
cache_root = Path(os.environ.get("PUB_CACHE", Path.home() / ".pub-cache"))
package_dirs = list((cache_root / "hosted").glob(f"*/flutter_vlc_player-{version}"))
if not package_dirs:
    raise SystemExit(
        f"flutter_vlc_player {version} was not found under {cache_root / 'hosted'}. "
        "Run flutter pub get before this patch."
    )
if len(package_dirs) != 1:
    raise SystemExit(f"Expected one flutter_vlc_player {version} package, found {len(package_dirs)}")

gradle_file = package_dirs[0] / "android" / "build.gradle"
if not gradle_file.is_file():
    raise SystemExit(f"LibVLC Android Gradle file not found: {gradle_file}")

source = gradle_file.read_text()
old = "org.videolan.android:libvlc-all:3.6.0-eap14"
new = "org.videolan.android:libvlc-all:3.6.3"
if old in source:
    source = source.replace(old, new)
    gradle_file.write_text(source)
elif new not in source:
    raise SystemExit("Unexpected flutter_vlc_player LibVLC dependency; refusing an unsafe patch.")

if new not in gradle_file.read_text():
    raise SystemExit("LibVLC 3.6.3 16 KB page-size patch verification failed.")
print(f"Patched {gradle_file}: LibVLC 3.6.3 (16 KB page-size compatible).")
