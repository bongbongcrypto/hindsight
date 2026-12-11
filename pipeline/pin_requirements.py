#!/usr/bin/env python3
"""Write requirements.txt with exact versions and SHA-256 hashes.

Reads only the public PyPI JSON API (standard library). For every package
named in PINS it picks the wheel for CPython 3.12 on x86-64 Linux
(manylinux) or a pure-Python wheel, and writes one line per package with
its hash. Install with:

    pip install --require-hashes --only-binary :all: --no-deps -r requirements.txt

Usage:
    python3 -I pipeline/pin_requirements.py > pipeline/requirements.txt
"""

import json
import sys
import urllib.request

# Top-level pins; the rest are the transitive dependencies of blosc2 4.0.0
# (the version the Zeus tutorial notebook pins) and h5py, resolved by hand
# from each package's requires_dist. A missing one fails pip loudly.
PINS = {
    "blosc2": "4.0.0",
    "h5py": None,
    "numpy": None,
    "ndindex": None,
    "msgpack": None,
    "numexpr": None,
    "requests": None,
    "urllib3": None,
    "idna": None,
    "certifi": None,
    "charset-normalizer": None,
}


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "pin-requirements/1"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def good(name):
    if not name.endswith(".whl"):
        return False
    if "-cp312-cp312-" in name:
        return "manylinux" in name and "x86_64" in name
    return "-py3-none-any" in name or "-py2.py3-none-any" in name


def main():
    for pkg, version in PINS.items():
        if version is None:
            version = get("https://pypi.org/pypi/%s/json" % pkg)["info"]["version"]
        doc = get("https://pypi.org/pypi/%s/%s/json" % (pkg, version))
        files = [f for f in doc["urls"] if good(f["filename"]) and not f.get("yanked")]
        if not files:
            sys.exit("no suitable wheel for %s==%s" % (pkg, version))
        hashes = sorted({f["digests"]["sha256"] for f in files})
        line = "%s==%s" % (pkg, version)
        for h in hashes:
            line += " \\\n    --hash=sha256:%s" % h
        print(line)


if __name__ == "__main__":
    main()
