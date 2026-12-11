"""Offline checks for the static page: python3 -I -m unittest discover -s tests"""

import glob
import os
import re
import unittest
from html.parser import HTMLParser

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


class Collect(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.refs = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script":
            self.scripts.append(a)
        if tag in ("script", "img", "source") and a.get("src"):
            self.refs.append(a["src"])
        if tag in ("link", "a") and a.get("href"):
            self.refs.append(a["href"])


def local(ref):
    ref = ref.split("#")[0].split("?")[0]
    if not ref or re.match(r"^([a-z]+:)?//", ref) or ref.startswith(("mailto:", "data:")):
        return None
    return ref


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


class SiteTests(unittest.TestCase):
    def test_index_references_exist(self):
        p = Collect()
        p.feed(read("index.html"))
        self.assertTrue(p.refs)
        for ref in p.refs:
            path = local(ref)
            if path:
                self.assertTrue(os.path.exists(os.path.join(ROOT, path)), "missing: " + ref)

    def test_no_external_scripts(self):
        p = Collect()
        p.feed(read("index.html"))
        self.assertTrue(p.scripts)
        for s in p.scripts:
            src = s.get("src")
            self.assertTrue(src, "inline script not allowed")
            self.assertIsNone(re.match(r"^([a-z]+:)?//", src), "external script: " + src)
            self.assertTrue(os.path.exists(os.path.join(ROOT, src)), "missing: " + src)

    def test_js_data_paths_exist(self):
        files = glob.glob(os.path.join(ROOT, "site", "*.js"))
        self.assertTrue(files)
        for f in files:
            text = open(f, encoding="utf-8").read()
            for m in re.finditer(r"""["'`]((?:data|site)/[^"'`$+ \\]*)["'`]""", text):
                self.assertTrue(os.path.exists(os.path.join(ROOT, m.group(1))), "missing: " + m.group(1))
            # no network calls to other hosts and no dynamic imports
            self.assertNotRegex(text, r"fetch\(\s*[\"'`]https?:")
            self.assertNotIn("import(", text)
            self.assertNotIn("eval(", text)

    def test_every_place_has_data_files(self):
        import json
        places = json.loads(read("data/places.json"))["places"]
        for p in places:
            for d in ("scores", "observed"):
                self.assertTrue(os.path.exists(os.path.join(ROOT, "data", d, p["id"] + ".json")))

    def test_page_files_are_clean(self):
        files = ["index.html", "DESIGN.md", "README.md"] + [
            os.path.relpath(f, ROOT) for f in glob.glob(os.path.join(ROOT, "site", "*"))]
        for f in files:
            text = read(f)
            self.assertIsNone(re.search(r"[\uac00-\ud7a3]", text), "Korean text in " + f)
            self.assertIsNone(re.search(r"[A-Za-z]:\\\\?Users", text), "local path in " + f)
            self.assertIsNone(re.search(r"0x[0-9a-fA-F]{64}", text), "0x hash in " + f)
            self.assertNotRegex(text, r"\bKST\b")


if __name__ == "__main__":
    unittest.main()
