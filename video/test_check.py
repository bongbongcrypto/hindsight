"""Offline checks for the demo video's script checker (video/check.py): python3 -I -m unittest discover -s video

They live here, not in tests/, so that an edit to video/script.json never stops the jobs that run tests/ (the
hourly commitment witness among them); the video workflow runs them before it records. Still, none of them may
fail because the data refreshed: the rule tests read a small fixture instead of data/. The tests on the real data
recompute every expected value from the data files (no data value is typed here) and are skipped, not failed,
when a value the script reads is not available today. Whether the script's asserts and caption widths still hold on new data is checked by
video/check.py --plan in the video workflow, not here.
"""

import copy
import importlib.util
import json
import math
import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def load_check():
    spec = importlib.util.spec_from_file_location("video_check", os.path.join(ROOT, "video", "check.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


C = load_check()
MINUS, NBSP, DEG = "−", " ", "°C"


def read_json(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return json.load(f)


def walk(doc, path):
    for part in path.split("."):
        doc = doc[int(part)] if isinstance(doc, list) else doc[part]
    return doc


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def js_fixed(n, d):
    """site/app.js fmt(), written out again: Math.round((|n| + 1e-9) * 10^d) / 10^d, then toFixed(d)."""
    k = 10 ** d
    v = math.floor((abs(n) + 1e-9) * k + 0.5) / k
    s = f"{v:.{d}f}"
    return ("-" + s) if n < 0 and v != 0 else s


def raw_value(spec):
    """The value a placeholder reads, recomputed from the data file without video/check.py; None if unavailable."""
    try:
        doc = read_json(spec["file"])
        vals = [walk(doc, p) for p in (spec.get("paths") or [spec["path"]])]
    except (KeyError, IndexError, TypeError, ValueError, OSError):
        return None
    op = spec.get("op", "value")
    if op == "value":
        return vals[0]
    if op == "len":
        return len(vals[0]) if isinstance(vals[0], (list, dict)) else None
    if op == "count":
        f, want = spec["field"], spec.get("is", "notnull")
        if not isinstance(vals[0], list) or not all(isinstance(x, dict) and f in x for x in vals[0]):
            return None
        return len([x for x in vals[0] if (x[f] is not None if want == "notnull" else x[f] is want)])
    if spec.get("field") is not None:
        # min or max of one field over the items of one list, nulls left out; run ids compare as text
        f = spec["field"]
        if not isinstance(vals[0], list) or not all(isinstance(x, dict) and f in x for x in vals[0]):
            return None
        items = [x[f] for x in vals[0] if x[f] is not None]
        if not items or not (all(is_num(x) for x in items) or all(isinstance(x, str) for x in items)):
            return None
        return {"min": min, "max": max}[op](items) if op in ("min", "max") else None
    items = vals[0] if len(vals) == 1 and isinstance(vals[0], list) else vals
    if not items or not all(is_num(x) for x in items):
        return None
    return {"min": min, "max": max, "sum": sum}[op](items)


def usable(spec, v):
    if spec["format"] == "run_label":
        return isinstance(v, str) and re.fullmatch(r"\d{10}", v) is not None
    return is_num(v)


def expected(spec, v):
    form = spec["format"]
    if form == "int":
        out = str(int(v))
    elif form == "signed2":
        t = js_fixed(abs(v), 2)
        out = t if float(t) == 0 else ("+" if v > 0 else MINUS) + t
    elif form in ("abs2", "fixed2"):
        out = js_fixed(abs(v) if form == "abs2" else v, 2)
    elif form == "run_label":
        out = "%s-%s-%s %s:00 UTC" % (v[:4], v[4:6], v[6:8], v[8:10])
    else:
        raise AssertionError("format not covered by this test: " + form)
    return out + (NBSP + spec["unit"] if spec.get("unit") else "")


# Findings that a data refresh alone can cause (a number gains a digit and a line grows); the video workflow's
# check.py --plan reports them, and the tests leave them out so that they test the rules, not the data of the day.
DATA_FINDINGS = ("wider than one caption", "with a slow voice")


def stable_script():
    """video/script.json with its data-dependent parts made neutral: asserts dropped, and each abs2 placeholder's
    sign set to the sign its value has today. Raises SkipTest when a value the script reads is not available."""
    script = read_json("video/script.json")
    script["asserts"] = []
    missing = []
    for name, spec in script["placeholders"].items():
        v = raw_value(spec)
        if not usable(spec, v):
            missing.append(name)
        elif spec.get("format") == "abs2":
            if v == 0:
                spec["format"] = "fixed2"
                spec.pop("sign", None)
            else:
                spec["sign"] = "negative" if v < 0 else "positive"
    if missing:
        raise unittest.SkipTest("not available in data/ today: " + ", ".join(missing))
    return script


def stable_plan():
    plan, findings = C.build_plan(stable_script(), C.Data())
    return plan, [f for f in findings if not any(d in f for d in DATA_FINDINGS)]


# A small stand-in for data/overview.json, so the rule tests never depend on the data of the day.
FIXTURE = {
    "sets": {"recent": {"verdict": {"day1": {"raw_gap": 0.32, "deb_gap": 0.09, "zeus_mae": 0.69, "ifs_mae": 1.01},
                                    "lead_hour_0": {"raw_gap": 0.41, "deb_gap": 0.16}}}},
    "reproduction_summary": {"reproduced": 3, "checked_runs": 5, "first_not_reproduced_run": "2026101806",
                             "by_miner": [{"last_reproduced_run": "2026111506"}, {"last_reproduced_run": None},
                                          {"last_reproduced_run": "2026110406"}]},
    "reproduction": [{"header_equals_chain": True, "run": "2026101800"},
                     {"header_equals_chain": None, "run": "2026120418"},
                     {"header_equals_chain": False, "run": "2026111506"}],
    "ledger": {"miners": {"keys": 7, "never_reproduced": 3, "mixed": 1}},
}
OV = "data/overview.json"
FIX = {
    "d1_raw": {"file": OV, "path": "sets.recent.verdict.day1.raw_gap", "format": "signed2", "unit": "°C"},
    "l0_raw": {"file": OV, "path": "sets.recent.verdict.lead_hour_0.raw_gap", "format": "signed2", "unit": "°C"},
    "d1_deb": {"file": OV, "path": "sets.recent.verdict.day1.deb_gap", "format": "abs2", "sign": "positive",
               "unit": "°C"},
    "reproduced": {"file": OV, "path": "reproduction_summary.reproduced", "format": "int"},
    "checked": {"file": OV, "path": "reproduction_summary.checked_runs", "format": "int"},
    "first_fail": {"file": OV, "path": "reproduction_summary.first_not_reproduced_run", "format": "run_label"},
    "chain_read": {"file": OV, "path": "reproduction", "op": "count", "field": "header_equals_chain",
                   "is": "notnull", "format": "int"},
    "chain_equal": {"file": OV, "path": "reproduction", "op": "count", "field": "header_equals_chain",
                    "is": True, "format": "int"},
    "last_ok": {"file": OV, "path": "reproduction_summary.by_miner", "op": "max", "field": "last_reproduced_run",
                "format": "run_label"},
    "last_checked": {"file": OV, "path": "reproduction", "op": "max", "field": "run", "format": "run_label"},
    "never": {"file": OV, "path": "ledger.miners.never_reproduced", "format": "int"},
    "d1_zeus": {"file": OV, "path": "sets.recent.verdict.day1.zeus_mae", "format": "fixed2", "unit": "°C"},
    "d1_ifs": {"file": OV, "path": "sets.recent.verdict.day1.ifs_mae", "format": "fixed2", "unit": "°C"},
}


def fixture_data():
    d = C.Data()
    d.cache[OV] = copy.deepcopy(FIXTURE)
    return d


def tiny_script(lines, names=(), **shot):
    """A minimal script with one page shot and the end card, its placeholders taken from FIX."""
    s = {"id": "T1", "type": "still", "url": "{pageUrl}", "seconds": 5, "lines": lines}
    s.update(shot)
    return {
        "pageUrl": C.LIVE_PREFIX, "repoUrl": C.REPO_URL,
        "viewport": {"width": 1280, "height": 720, "scale": 1.5},
        "limits": {"minSeconds": 0, "aimSeconds": 999, "maxSeconds": 180},
        "voice": {"tag": "Voice: synthetic"},
        "placeholders": {n: dict(FIX[n]) for n in names},
        "asserts": [],
        "card": {"title": "t", "sentence": "s", "rows": [], "note": "n",
                 "footVoice": "Voice: synthetic", "footNoVoice": "Captions only"},
        "shots": [s, {"id": "END", "type": "card", "seconds": 3, "lines": ["The end."]}],
    }


def findings_of(lines, names=(), base_url=None, **shot):
    return C.build_plan(tiny_script(lines, names, **shot), fixture_data(), base_url)[1]


class FormatTests(unittest.TestCase):
    def test_rounding_and_signs_follow_the_page(self):
        self.assertEqual(C.fmt(0.125), "0.13")          # half up, as Math.round on the absolute value
        self.assertEqual(C.fmt(-0.125), "-0.13")
        self.assertEqual(C.fmt(0.004), "0.00")
        self.assertEqual(C.sgn(0.0912), "+0.09")
        self.assertEqual(C.sgn(-0.19), MINUS + "0.19")  # U+2212, as the page prints it
        self.assertEqual(C.sgn(-0.004), "0.00")         # no sign on a value that rounds to zero
        self.assertEqual(C.run_label("2026101806"), "2026-10-18 06:00 UTC")

    def test_page_text_is_compared_after_normalising(self):
        page = "gap " + MINUS + "0.19" + NBSP + DEG + " and 2026-10-18 06:00 UTC"
        self.assertTrue(C.has_token(page, "-0.19"))
        self.assertTrue(C.has_token(page, MINUS + "0.19"))
        self.assertTrue(C.has_token(page, "2026-10-18 06:00 UTC"))
        self.assertFalse(C.has_token("10.09 and 0.091", "0.09"))   # never inside a longer number
        self.assertTrue(C.has_token("by +0.09 " + DEG, "+0.09"))
        self.assertTrue(C.has_token("by +0.09 " + DEG, "0.09"))


class FixturePlaceholderTests(unittest.TestCase):
    def test_formats_and_ops(self):
        values, findings = C.resolve_all(FIX, fixture_data())
        self.assertEqual(findings, [])
        self.assertEqual(values["d1_raw"]["text"], "+0.32" + NBSP + "°C")
        self.assertEqual(values["d1_deb"]["match"], "0.09")
        self.assertEqual(values["first_fail"]["match"], "2026-10-18 06:00 UTC")
        self.assertEqual(values["chain_read"]["value"], 2)      # True and False rows: read against the chain
        self.assertEqual(values["chain_equal"]["value"], 1)     # only the True row
        self.assertEqual(values["chain_read"]["paths"], ["reproduction[].header_equals_chain"])
        self.assertEqual(values["last_ok"]["match"], "2026-11-15 06:00 UTC")   # max of a field, nulls left out
        self.assertEqual(values["last_ok"]["paths"], ["reproduction_summary.by_miner[].last_reproduced_run"])
        self.assertEqual(values["last_checked"]["value"], "2026120418")

    def test_max_of_a_field_needs_values(self):
        d = fixture_data()
        for m in d.cache[OV]["reproduction_summary"]["by_miner"]:
            m["last_reproduced_run"] = None
        values, findings = C.resolve_all({"last_ok": FIX["last_ok"]}, d)
        self.assertEqual(values, {})
        self.assertEqual(len(findings), 1, findings)
        spec = dict(FIX["last_ok"], op="sum")                  # run ids are not summed
        with self.assertRaises(ValueError):
            C.resolve_one("x", spec, fixture_data())

    def test_abs2_refuses_a_sign_the_words_do_not_say(self):
        spec = dict(FIX["d1_deb"], sign="negative")
        with self.assertRaises(ValueError):
            C.resolve_one("x", spec, fixture_data())
        spec.pop("sign")
        with self.assertRaises(ValueError):
            C.resolve_one("x", spec, fixture_data())

    def test_a_null_value_is_a_finding(self):
        d = fixture_data()
        d.cache[OV]["sets"]["recent"]["verdict"]["day1"]["raw_gap"] = None
        values, findings = C.resolve_all({"d1_raw": FIX["d1_raw"]}, d)
        self.assertEqual(values, {})
        self.assertEqual(len(findings), 1)

    def test_placeholders_read_only_data_files(self):
        with self.assertRaises(ValueError):
            C.Data().doc("video/script.json")
        with self.assertRaises(ValueError):
            C.Data().doc("data/../video/script.json")


class RealDataTests(unittest.TestCase):
    def setUp(self):
        self.script = stable_script()

    def test_every_placeholder_equals_an_independent_recomputation(self):
        values, findings = C.resolve_all(self.script["placeholders"], C.Data())
        self.assertEqual(findings, [])
        self.assertEqual(set(values), set(self.script["placeholders"]))
        for name, spec in self.script["placeholders"].items():
            with self.subTest(name=name):
                self.assertRegex(spec["file"], r"^data/[A-Za-z0-9_./-]+\.json$")
                self.assertEqual(values[name]["text"], expected(spec, raw_value(spec)))

    def test_every_line_uses_known_placeholders_and_no_typed_number(self):
        known = set(self.script["placeholders"]) | {"pageUrl", "liveUrl", "repoUrl"}
        for shot in self.script["shots"]:
            for i, line in enumerate(shot["lines"]):
                self.assertEqual(C.scan_template(f"{shot['id']} line {i + 1}", line, known), [])

    def test_the_real_script_keeps_the_structure_rules(self):
        """Structure only: the asserts, signs, caption widths and length depend on the data of the day."""
        plan, findings = stable_plan()
        self.assertEqual(findings, [])
        self.assertTrue(plan["shots"][0]["lines"][0].startswith(C.VOICE_CLAIM))
        self.assertTrue(any(s["numbers"] for s in plan["shots"]))
        for s in plan["shots"]:
            self.assertFalse(re.search(r"[{}]", " ".join(s["lines"])), s["id"])


class DigitBanTests(unittest.TestCase):
    def test_a_typed_number_fails(self):
        out = C.scan_template("x", "Zeus is closer by 0.09 " + DEG + ".", set())
        self.assertTrue(out and "0.09" in out[0])
        self.assertTrue(C.scan_template("x", "The seasonal set reaches lead day 15.", set()))
        self.assertTrue(C.scan_template("x", "In 32 of the checked runs.", set()))
        self.assertTrue(C.scan_template("x", "Track 3a", set()))        # the allow-list matches whole names only

    def test_allowed_names_pass(self):
        line = ("Voice: synthetic. SN18 and SN19 at lead hour 0 and lead day 1, against ERA5 2 m temperature, "
                "for the 2026 Bittensor Global Hackathon, Track 3.")
        self.assertEqual(C.scan_template("x", line, set()), [])
        for name, why in C.ALLOW:
            self.assertTrue(why, name)

    def test_placeholders_are_taken_out_before_the_scan(self):
        self.assertEqual(C.scan_template("x", "closer by {d1_deb} over {places} places", {"d1_deb", "places"}), [])
        self.assertTrue(C.scan_template("x", "closer by {nope}", {"d1_deb"}))

    def test_a_typed_number_fails_the_plan(self):
        out = findings_of(["Voice: synthetic. It has 42 places."])
        self.assertTrue(any("42" in f for f in out), out)


class WordingRuleTests(unittest.TestCase):
    def test_raw_lead_day_gap_needs_lead_hour_0_and_offset_removed_gaps(self):
        alone = findings_of(["Voice: synthetic. The raw gap is {d1_raw}."], ["d1_raw"])
        self.assertTrue(any("raw lead-day gap" in f for f in alone), alone)
        both = findings_of(["Voice: synthetic. Raw {d1_raw}, at lead hour 0 {l0_raw}.",
                            "With offsets removed, {d1_deb}."], ["d1_raw", "l0_raw", "d1_deb"])
        self.assertEqual(both, [])
        mae = findings_of(["Voice: synthetic. Zeus {d1_zeus}, IFS {d1_ifs}."], ["d1_zeus", "d1_ifs"])
        self.assertTrue(any("raw lead-day gap" in f for f in mae), mae)

    def test_recipe_numbers_need_confounded_and_not_established(self):
        bare = findings_of(["Voice: synthetic. It matches in {reproduced} of {checked} runs."],
                           ["reproduced", "checked"])
        self.assertTrue(any("confounded" in f for f in bare), bare)
        self.assertTrue(any("not established" in f for f in bare), bare)
        said = findings_of(["Voice: synthetic. It matches in {reproduced} of {checked} runs.",
                            "Key and date are confounded; the cause is not established."], ["reproduced", "checked"])
        self.assertEqual(said, [])
        dated = findings_of(["Voice: synthetic. From {first_fail}, some keys do not reproduce."], ["first_fail"])
        self.assertTrue(any("confounded" in f for f in dated), dated)
        last = findings_of(["Voice: synthetic. No checked run after {last_ok} reproduces."], ["last_ok"])
        self.assertTrue(any("confounded" in f for f in last), last)
        keys = findings_of(["Voice: synthetic. {never} keys never reproduce."], ["never"])
        self.assertTrue(any("confounded" in f for f in keys), keys)

    def test_chain_count_is_not_a_recipe_number(self):
        out = findings_of(["Voice: synthetic. For all {chain_read} runs read against the chain."], ["chain_read"])
        self.assertEqual(out, [])

    def test_banned_wording(self):
        drive = "C" + ":" + "\\" + "Users" + "\\" + "x"
        mail = "a" + "@" + "example.com"
        for text in ("A revolutionary page.", "It is a work in progress.", "It was the miner, not the date.",
                     "Miners cheated.", "Committed before the weather happened.", "Mail me at " + mail,
                     "Saved under " + drive, "Leverage the data.", "It is the key, not the date.",
                     "The hotkey decides it, rather than the date.", "It is not the date but the miner.",
                     "It follows the date, not the key.", "Zeus looks about thirty percent better on raw error.",
                     "It covers forty-two places.", "Zeus is closer at half the places.", "A gap of 30%."):
            with self.subTest(text=text):
                self.assertTrue(C.banned("x", text))
        self.assertEqual(C.banned("x", "Key and date are confounded; the cause is not established."), [])
        for text in ("Each miner commits a hash about half an hour after the model start.",
                     "The two sets are never pooled.", "One row per miner key.", "Live page · first screen",
                     "From the first failed run, some keys reproduce and others do not."):
            with self.subTest(text=text):
                self.assertEqual(C.banned("x", text), [])
        self.assertEqual(C.banned("x", "Bongbong, 1+bongbongcrypto" + "@" + "users.noreply.github.com"), [])

    def test_first_line_and_card_say_the_voice_is_synthetic(self):
        out = findings_of(["Hello."])
        self.assertTrue(any("first caption line" in f for f in out), out)
        s = tiny_script(["Voice: synthetic. Hello."])
        s["card"]["footVoice"] = "Built by Bongbong"
        self.assertTrue(any("footVoice" in f for f in C.build_plan(s, fixture_data())[1]))
        s = tiny_script(["Voice: synthetic. Hello."])
        s["card"]["footNoVoice"] = "Voice: synthetic"
        self.assertTrue(any("footNoVoice" in f for f in C.build_plan(s, fixture_data())[1]))

    def test_a_line_wider_than_one_caption_fails(self):
        out = findings_of(["Voice: synthetic. " + "word " * 30])
        self.assertTrue(any("wider than one caption" in f for f in out), out)

    def test_urls_stay_on_the_page_and_the_repository(self):
        out = findings_of(["Voice: synthetic. Hello."], url="https://example.com/")
        self.assertTrue(any("outside the page" in f for f in out), out)
        out = findings_of(["Voice: synthetic. Hello."], base_url="https://example.com/hindsight/")
        self.assertTrue(any("base URL" in f for f in out), out)
        for base in (C.LIVE_PREFIX + "../other/", C.LIVE_PREFIX + "x/..", C.LIVE_PREFIX + "./x/", C.LIVE_PREFIX + "x/."):
            with self.subTest(base=base):
                out = findings_of(["Voice: synthetic. Hello."], base_url=base)
                self.assertTrue(any("base URL" in f and "dot segment" in f for f in out), out)
        self.assertEqual(findings_of(["Voice: synthetic. Hello."], base_url=C.LIVE_PREFIX + "v2/x.y/"), [])
        for url in ("{pageUrl}../other/", "{pageUrl}%2e%2e/other/", "{pageUrl}%2E%2E/other/"):
            with self.subTest(url=url):
                out = findings_of(["Voice: synthetic. Hello."], url=url)
                self.assertTrue(any("dot segment" in f for f in out), out)
        out = findings_of(["Voice: synthetic. {d1_deb}."], ["d1_deb"], url=C.REPO_URL)
        self.assertTrue(any("github.com shot" in f for f in out), out)

    def test_zoom_fit_through_and_margin_are_checked(self):
        zoom = dict(type="zoom", target={"selector": "#a"})
        self.assertEqual(findings_of(["Voice: synthetic. Hello."], **zoom), [])
        self.assertEqual(findings_of(["Voice: synthetic. Hello."], through="#b", fit="tight", margin=24, **zoom), [])
        out = findings_of(["Voice: synthetic. Hello."], fit="wide", **zoom)
        self.assertTrue(any("fit is" in f for f in out), out)
        out = findings_of(["Voice: synthetic. Hello."], through="", **zoom)
        self.assertTrue(any("through is a CSS selector" in f for f in out), out)
        out = findings_of(["Voice: synthetic. Hello."], margin=-1, **zoom)
        self.assertTrue(any("margin is" in f for f in out), out)
        out = findings_of(["Voice: synthetic. Hello."], fit="tight")
        self.assertTrue(any("belong to zoom shots" in f for f in out), out)

    def test_a_jump_to_the_top_clears_the_shot_label(self):
        line = ["Voice: synthetic. Hello."]
        low = {"selector": "#h", "align": "top", "offset": 16}
        out = findings_of(line, label="Live page", target=low)
        self.assertTrue(any("under the shot label" in f for f in out), out)
        out = findings_of(line, label="Live page", type="scroll", to=low)
        self.assertTrue(any("to lands under the shot label" in f for f in out), out)
        out = findings_of(line, label="Live page", actions=[{"scrollTo": low}])
        self.assertTrue(any("action scrollTo lands under" in f for f in out), out)
        self.assertEqual(findings_of(line, label="Live page", target=dict(low, offset=72)), [])
        self.assertEqual(findings_of(line, label="Live page", target={"selector": "#h"}), [])  # default offset
        self.assertEqual(findings_of(line, label="Live page", target=dict(low, align="center")), [])
        self.assertEqual(findings_of(line, target=low), [])  # no label, nothing to clear


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.plan, findings = stable_plan()
        self.assertEqual(findings, [])

    @staticmethod
    def page(numbers, drop=None):
        # each number as the page prints it (a U+2212 minus where it has one), then a no-break space and the unit
        return "Hindsight " + " ; ".join(n["match"] + NBSP + DEG for n in numbers if n is not drop)

    def manifest(self, voice="edge"):
        shots = {s["id"]: {"status": "ok", "pageText": self.page(s["numbers"]), "files": ["still.png"]}
                 for s in self.plan["shots"]}
        return {"voice": voice, "shots": shots, "warnings": []}

    def test_all_numbers_on_their_pages_pass(self):
        out, findings = C.check_capture(self.plan, self.manifest())
        self.assertEqual(findings, [])
        self.assertTrue(all("pageText" not in s["capture"] for s in out["shots"]))
        self.assertTrue(out["shots"][0]["lines"][0].startswith(C.VOICE_CLAIM))

    def test_a_missing_number_fails_and_names_the_shot(self):
        # a spoken number left off its shot's page; one whose text no other number on that page also shows
        pick = [(s, n) for s in self.plan["shots"] for n in s["numbers"]
                if not C.has_token(self.page(s["numbers"], drop=n), n["match"])]
        if not pick:
            self.skipTest("every spoken number also stands inside another one today")
        s, n = pick[0]
        m = self.manifest()
        m["shots"][s["id"]]["pageText"] = self.page(s["numbers"], drop=n)
        findings = C.check_capture(self.plan, m)[1]
        self.assertEqual(len(findings), 1, findings)
        self.assertTrue(findings[0].startswith(s["id"] + ":"), findings)
        self.assertIn("{" + n["name"] + "}", findings[0])
        self.assertIn(n["match"], findings[0])

    def test_a_number_is_not_found_inside_a_longer_one(self):
        plan = {"shots": [{"id": "A", "type": "still", "lines": ["x"], "optional": False, "numbers": [
            {"name": "gap", "line": 1, "text": "+0.09" + NBSP + DEG, "match": "+0.09", "source": "t"},
            {"name": "n", "line": 1, "text": "42", "match": "42", "source": "t"}]}]}
        page = "1+0.09 10.09 +0.091 +0.09.5 142 420 4.2"
        findings = C.check_capture(plan, {"voice": "edge", "shots": {"A": {"status": "ok", "pageText": page}}})[1]
        self.assertEqual(len(findings), 2, findings)
        ok = "by " + MINUS + "0.5 and +0.09" + NBSP + DEG + " over 42 places"
        self.assertEqual(C.check_capture(plan, {"voice": "edge", "shots": {"A": {"status": "ok", "pageText": ok}}})[1], [])

    def test_failed_or_missing_shots_fail(self):
        m = self.manifest()
        first, last = self.plan["shots"][0]["id"], self.plan["shots"][-1]["id"]
        m["shots"][first] = {"status": "failed", "error": "timeout"}
        del m["shots"][last]
        findings = C.check_capture(self.plan, m)[1]
        self.assertTrue(any(f.startswith(first + ":") for f in findings), findings)
        self.assertTrue(any(f.startswith(last + ":") for f in findings), findings)

    def test_numbers_without_page_text_fail(self):
        m = self.manifest()
        s = next(s for s in self.plan["shots"] if s["numbers"])
        del m["shots"][s["id"]]["pageText"]
        findings = C.check_capture(self.plan, m)[1]
        self.assertTrue(any(f.startswith(s["id"] + ":") and "page text" in f for f in findings), findings)

    def test_no_voice_drops_the_synthetic_claim(self):
        out, findings = C.check_capture(self.plan, self.manifest(voice="none"))
        self.assertEqual(findings, [])
        first = out["shots"][0]["lines"][0]
        self.assertFalse(first.startswith(C.VOICE_CLAIM))
        self.assertEqual(first, self.plan["shots"][0]["lines"][0][len(C.VOICE_CLAIM):].lstrip(" .:;,"))

    def test_the_plan_is_not_changed(self):
        before = copy.deepcopy(self.plan)
        C.check_capture(self.plan, self.manifest(voice="none"))
        self.assertEqual(self.plan, before)


class ScriptSelectorsExistTests(unittest.TestCase):
    """Every page element the script points at is still named in index.html or site/app.js (record.mjs throws when a target is missing)."""

    @staticmethod
    def page_text():
        out = ""
        for rel in ("index.html", os.path.join("site", "app.js")):
            with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
                out += f.read()
        return out

    @staticmethod
    def names(selector):
        selector = re.sub(r"\[[^\]]*\]", "", selector)
        return re.findall(r"[#.]([A-Za-z][\w-]*)", selector)

    def test_selectors_and_ids_of_page_shots_exist(self):
        script = read_json("video/script.json")
        text = self.page_text()
        found = []
        for key in ("pageReady", "untilJs"):
            blobs = [script.get(key, "")] + [s.get(key, "") for s in script["shots"]]
            for b in blobs:
                found += [("id", m) for m in re.findall(r"getElementById\('([^']+)'\)", b)]
                found += [("sel", m) for m in re.findall(r"querySelector(?:All)?\('((?:[^'\\]|\\.)*)'\)", b)]
        for s in script["shots"]:
            if not str(s.get("url", "")).startswith("{pageUrl}"):
                continue
            for field in ("target", "from", "to"):
                if isinstance(s.get(field), dict) and s[field].get("selector"):
                    found.append(("sel", s[field]["selector"]))
            if s.get("through"):
                found.append(("sel", s["through"]))
            for t in s.get("timed") or []:
                if t.get("click"):
                    found.append(("sel", t["click"]))
        self.assertTrue(found)
        for kind, value in found:
            for name in ([value] if kind == "id" else self.names(value.replace('\\"', '"'))):
                self.assertRegex(text, r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", f"{kind} {value!r}: {name!r} is not in index.html or app.js")


if __name__ == "__main__":
    unittest.main()
