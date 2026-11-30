# Packs the add-on into dist/screenReaderMirror-<version>.nvda-addon (a zip of the addon folder).
# Copyright (C) 2026 James Lanzon. GNU General Public License, version 2 or later.
import os
import re
import zipfile

here = os.path.dirname(os.path.abspath(__file__))
addon = os.path.join(here, "addon")
with open(os.path.join(addon, "manifest.ini"), encoding="utf-8") as manifest:
	version = re.search(r"^version\s*=\s*(\S+)", manifest.read(), re.M).group(1)
os.makedirs(os.path.join(here, "dist"), exist_ok=True)
target = os.path.join(here, "dist", "screenReaderMirror-%s.nvda-addon" % version)
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:
	for folder, _folders, files in os.walk(addon):
		if "__pycache__" in folder:
			continue
		for name in sorted(files):
			path = os.path.join(folder, name)
			package.write(path, os.path.relpath(path, addon).replace(os.sep, "/"))
	package.write(os.path.join(here, "COPYING"), "COPYING.txt")
print(target)
