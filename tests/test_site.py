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

    def test_page_loads_overview_json(self):
        js = read("site/app.js")
        self.assertIn('"data/overview.json"', js)
        # the per-place score files are read one place at a time, never in a loop over all places
        self.assertNotRegex(js, r"D\.places\.forEach\([^)]*\{[^}]*scores")

    def test_first_section_has_the_place_picker(self):
        html = read("index.html")
        first = html.index('<section id="hero"')
        end = html.index("</section>", first)
        hero = html[first:end]
        self.assertIn('<select id="place-select"', hero)
        self.assertIn('for="place-select"', hero)
        self.assertIn('id="hero-chart"', hero)
        self.assertIn('id="hero-verdict"', hero)
        self.assertIn('id="hero-figs"', hero)
        # the check section follows the place panel
        self.assertLess(html.index('id="panel"'), html.index('id="check"'))
        self.assertIn("Can anyone check these files?", html)

    def test_check_section_wording(self):
        text = read("index.html") + read("site/app.js")
        for banned in ("most likely multi-threaded", "tampered", "altered", "fake"):
            self.assertNotIn(banned, text.lower().replace("faker", ""), banned)
        everything = (text + read("README.md") + read("data/README.md")).lower()
        for banned in ("multi-thread", "none since", "likely reason", "likely reasons"):
            self.assertNotIn(banned, everything, banned)
        for link in ("https://github.com/Orpheus-AI/Zeus", "trustless_verification_tutorial.ipynb",
                     "https://huggingface.co/datasets/orpheus-zeus/Zeus-API-forecasts"):
            self.assertIn(link, text)

    def test_hero_table_shows_the_offset_removed_gap(self):
        js = read("site/app.js")
        self.assertIn("Offset-removed gap", js)
        self.assertIn("Raw gap (", js)
        self.assertIn("hero-place", read("index.html"))

    def test_page_files_are_clean(self):
        files = ["index.html", "DESIGN.md", "README.md"] + [
            os.path.relpath(f, ROOT) for f in glob.glob(os.path.join(ROOT, "site", "*"))]
        for f in files:
            text = read(f)
            self.assertIsNone(re.search(r"[\uac00-\ud7a3]", text), "Korean text in " + f)
            self.assertIsNone(re.search(r"[A-Za-z]:\\\\?Users", text), "local path in " + f)
            self.assertIsNone(re.search(r"0x[0-9a-fA-F]{64}", text), "0x hash in " + f)
            self.assertNotRegex(text, r"\bKST\b")


class NoHardCodedCountsTests(unittest.TestCase):
    """Reproduction counts live in data/overview.json, not in the READMEs."""

    PATTERNS = (r"Over the\s+\d+\s+checked\s+runs", r"\b\d+\s+spot\s+checks\b",
                r"goes\s+with\s+the\s+miner\s+key", r"\b\d+\s+of\s+\d+\b(?!\s+places)")

    def test_readmes_have_no_reproduction_counts(self):
        for rel in ("README.md", "data/README.md"):
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                text = re.sub(r"\s+", " ", fh.read())
            for pat in self.PATTERNS:
                self.assertIsNone(re.search(pat, text, re.I), "%s matches %s" % (rel, pat))


class NoDateBoundaryFramingTests(unittest.TestCase):
    """Reproduction is not framed as a single date boundary."""

    BANNED = ("up to 2026-10-22", "from 2026-10-29", "after about 2026-10-22", "brk-mark",
              "last_reproduced_run", "first_not_reproduced_after", "older seasonal runs",
              "reproduction boundary")

    def test_files_do_not_frame_the_result_by_date(self):
        for rel in ("README.md", "data/README.md", "site/app.js", "site/style.css",
                    ".github/workflows/hash-batch.yml"):
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                text = fh.read()
            for bad in self.BANNED:
                if rel == "data/README.md" and bad == "last_reproduced_run":
                    continue  # documented there as a per-key field of by_miner
                self.assertNotIn(bad, text, "%s contains %r" % (rel, bad))


class StartDateAndReproducedTextTests(unittest.TestCase):
    NEW_FILES = ("README.md", "data/README.md", "index.html", "site/app.js")

    def test_app_js_builds_the_new_sentences_from_data(self):
        js = read("site/app.js")
        for needle in ("start dates instead of runs", "a sensitivity check", "reproduced_only", "by_start_date"):
            self.assertIn(needle, js)
        self.assertIn("start dates", read("index.html"))
        i = js.index("function reproducedSentence")
        body = js[i:js.index("function renderHero", i)]
        # the offset-removed value is built before the raw one, and lead hour 0 is always named
        self.assertLess(body.index("with the same offset removed"), body.index('" raw"'))
        self.assertIn("lead hour 0", body)
        self.assertIn("reproduces none of", body)
        # a proper subset is not a random draw: the sentence says so, without naming a date boundary
        self.assertIn("goes together with their dates and miner keys", body)
        self.assertIn("not a test of the hash alone", body)
        # only for a proper subset
        self.assertRegex(body, r'runs_reproduced < ro\.runs_checked \? " Which runs reproduce')
        for bad in ("earliest", "latest", "span of dates"):
            self.assertNotIn(bad, body)
        # the method list states both ways of counting the start-date interval
        self.assertIn("with up to 8 dates every draw is counted exactly", read("index.html"))

    def test_new_text_makes_no_intent_claims(self):
        for rel in self.NEW_FILES:
            text = read(rel).lower()
            if rel == "data/README.md":
                # older text there is not part of this change: check the new passage only
                text = text[text.index("as a sensitivity check"):text.index("12. **commitment.**")]
            for bad in ("cheat", "fraud", "tamper", "manipulat", "the miner, not the date"):
                self.assertNotIn(bad, text, "%s contains %r" % (rel, bad))


if __name__ == "__main__":
    unittest.main()
