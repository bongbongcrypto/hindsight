#!/usr/bin/env python3
"""Checks the demo video script (video/script.json) against the data files. Standard library only.

    check.py --plan OUT [--base-url URL]
        Resolve every {placeholder} of the script from the JSON files in data/ and write the plan that
        video/record.mjs reads (and that the workflow uploads as the resolved script).
    check.py --capture MANIFEST --plan PLAN --resolve OUT
        After recording: every number a shot speaks must appear in the page text that shot captured.
        Writes the resolved script that video/make.py reads.

Plan checks (exit 1 on any finding):
  - Numbers in narration lines, labels and the end card come from placeholders only. A placeholder is a JSON
    path in a file under data/ plus a format; the script never types a number. The template is scanned with
    the placeholders taken out, and any digit left over fails, except the names in ALLOW below. Number words
    and "percent" fail too, except the phrases in NUMBER_WORDS_OK.
  - Content rules of this project: a shot that quotes a raw lead-day gap also quotes a lead-hour-0 gap and an
    offset-removed lead-day gap; a shot that quotes the recipe check says that key and date are confounded and
    that the cause is not established; no hype words, no claim of intent by any miner, no "the miner, not the
    date", no "before the weather happened", no "work in progress" (limits belong in the README and the form).
  - The script's asserts hold on the current data (they guard words such as "closer" or "already").
  - Every resolved caption line fits the caption width; the first line and the end card say the voice is
    synthetic; the estimated length stays under limits.maxSeconds.
"""

import argparse
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "video" / "script.json"
LIVE_PREFIX = "https://bongbongcrypto.github.io/hindsight/"
REPO_URL = "https://github.com/bongbongcrypto/hindsight"
BASE_URL_RE = re.compile(r"https://bongbongcrypto\.github\.io/hindsight/[A-Za-z0-9._~/-]*")
TYPES = {"still", "zoom", "scroll", "realtime", "card"}
ACTIONS = ("click", "open", "focus", "scrollTo", "pause")
MAX_LINE = 92                      # longest caption on screen at once (video/make.py CHUNK)
LEAD, GAP, TAIL = 0.35, 0.3, 0.6   # as in video/make.py: silence before, between and after the lines of a shot
WPS, WPS_SLOW = 2.6, 2.2           # spoken words per second: a typical en-US neural voice, and a slow one
MINUS, NBSP = "−", " "
VOICE_CLAIM = "Voice: synthetic"
# The shot label sits in the top 76 px of the 1920 x 1080 frame. An element jumped to with align "top" must start
# below LABEL_CLEAR_PX of the frame, or the label covers its heading (a first-time viewer could not read them).
LABEL_CLEAR_PX = 96
DEFAULT_OFFSET = 72                # CSS px above a located element when the script gives none (video/record.mjs)

# Digits that may stand in narration, labels and the end card without a placeholder: names, not measurements.
# None of them can drift with the data.
ALLOW = [
    ("2026 Bittensor Global Hackathon", "the event's proper name; the year is part of it"),
    ("lead hour 0", "the model start hour, the fixed name of the first measure the page shows"),
    ("lead day 1", "the lead day the headline is defined on, fixed in the pipeline, not read from data"),
    ("Track 3", "the hackathon track's proper name"),
    ("SN18", "subnet 18 (Zeus), a name"),
    ("SN19", "subnet 19 (the public RPC), a name"),
    ("ERA5", "the reanalysis dataset's name"),
    ("2 m", "the standard name of the variable, 2 m temperature"),
]
ALLOW_RE = re.compile("|".join(r"(?<![\w.])" + re.escape(a) + r"(?!\w)(?!\.\d)" for a, _ in ALLOW))
PH_RE = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*)\}")

BANNED = [
    (r"\b(?:revolutionar\w*|seamless\w*|unlock\w*|leverag\w*|game[- ]?chang\w*|cutting[- ]edge|groundbreaking"
     r"|supercharg\w*|next[- ]gen\w*|world[- ]class)\b", "no hype words"),
    (r"\bwork[- ]in[- ]progress\b|\bWIP\b|\bunfinished\b|\bcoming soon\b|\bnot (?:yet )?(?:finished|complete)\b",
     "no unfinished wording in the video; limits belong in the README and the form"),
    (r"\b(?:miner|key|hotkey|account)s?\b[^.;:]{0,40}\b(?:not|rather than|instead of)\b[^.;:]{0,12}\bthe (?:run )?dates?\b"
     r"|\b(?:not|rather than|instead of)\b[^.;:]{0,12}\bthe (?:run )?dates?\b[^.;:]{0,40}\b(?:miner|key|hotkey|account)s?\b"
     r"|\bthe (?:run )?dates?\b[^.;:]{0,40}\b(?:not|rather than|instead of)\b[^.;:]{0,12}\b(?:miner|key|hotkey|account)s?\b",
     "never 'the miner, not the date' (or the key, or the reverse): key and date are confounded"),
    (r"\b(?:cheat\w*|tamper\w*|manipulat\w*|fraud\w*|dishonest\w*|deliberate\w*|intention\w*|on purpose"
     r"|malicious\w*|faked?|forged|forgery)\b", "never claim intent by any miner"),
    (r"before the weather", "commitments come about half an hour after the model start, not before the weather"),
    (r"\bguarantee\w*\b", "no guarantees"),
    (r"(?<![A-Za-z])[A-Za-z]:[\\/](?!/)|/home/|/Users/", "no local path"),
    (r"[\w.+-]+@(?!users\.noreply\.github\.com)[\w-]+\.[\w.-]+", "no e-mail address"),
]
# Numbers spelled out would get past the digit scan ("about thirty percent"), so number words and percent are
# banned too, except the fixed phrases below. "one" is left alone: it is mostly a pronoun ("the one its miner
# committed", "one row per miner key"). Ordinals such as "first" and "second" name positions and pass; "third" and
# "quarter" are banned with the number words because they are also fractions ("a third better").
NUMBER_WORDS = re.compile(
    r"\b(?:zero|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen"
    r"|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?|thousands?"
    r"|millions?|billions?|dozens?|half|halves|thirds?|quarters?|twice|double|triple|percent\w*|per cent)\b|%", re.I)
NUMBER_WORDS_OK = re.compile(r"\bhalf an hour\b|\btwo sets\b", re.I)

# Content rules, by the JSON path a placeholder reads (data/overview.json layout).
RAW_DAY = re.compile(r"(?:^|\.)(?:day1|days\.\d+)\.(?:raw_gap|zeus_mae|ifs_mae)$")
DEB_DAY = re.compile(r"(?:^|\.)(?:day1|days\.\d+)\.deb_gap$")
LEAD0 = re.compile(r"(?:^|\.)lead_hour_0\.\w*gap$")
REPRO = re.compile(r"^reproduction(?:_summary(?:\.|$)|$)|(?:^|\.)(?:recipe_|not_|never_)?reproduced$"
                   r"|^ledger\.miners\.|(?:^|\.)mixed$")
REPRO_PHRASES = ("confounded", "not established")


def note(msg):
    print("note " + msg)


# ---------- numbers, formatted the way site/app.js formats them ----------

def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def fmt(n, d=2):
    """app.js fmt(): half up on the absolute value, then toFixed(d)."""
    if not is_num(n):
        return "n/a"
    k = 10 ** d
    v = math.floor((abs(n) + 1e-9) * k + 0.5) / k
    return f"{-v if n < 0 and v != 0 else v:.{d}f}"


def sgn(n, d=2):
    """app.js sgn(): a plus or a minus sign (U+2212) unless the rounded value is zero."""
    if not is_num(n):
        return "n/a"
    t = fmt(abs(n), d)
    if float(t) == 0:
        return t
    return ("+" if n > 0 else MINUS) + t


def run_label(r):
    """app.js runLabel(): 2026101806 -> 2026-10-18 06:00 UTC."""
    if not (isinstance(r, str) and re.fullmatch(r"\d{10}", r)):
        raise ValueError(f"{r!r} is not a run id (YYYYMMDDHH)")
    return f"{r[:4]}-{r[4:6]}-{r[6:8]} {r[8:10]}:00 UTC"


def norm(text):
    """Page text and spoken numbers compared alike: minus signs, no-break and thin spaces, runs of space."""
    t = str(text).replace(MINUS, "-").replace(NBSP, " ").replace(" ", " ").replace(" ", " ")
    return re.sub(r"\s+", " ", t)


def has_token(page, match):
    """match (a formatted number, a date) stands in page as a whole token: 0.09 is not found inside 10.09."""
    m = norm(match).strip()
    return re.search(r"(?<![\w.])" + re.escape(m) + r"(?!\w)(?!\.\d)", norm(page)) is not None


# ---------- placeholders ----------

class Data:
    """The JSON files placeholders may read: files under data/ only, read once."""

    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.cache = {}

    def doc(self, rel):
        if not re.fullmatch(r"data/[A-Za-z0-9_./-]+\.json", rel or "") or ".." in rel.split("/"):
            raise ValueError(f"{rel}: placeholders read JSON files under data/ only")
        if rel not in self.cache:
            self.cache[rel] = json.loads((self.root / rel).read_text(encoding="utf-8"))
        return self.cache[rel]

    def ref(self, ref):
        """data/<file>.json#dotted.path"""
        rel, _, path = ref.partition("#")
        return dig(self.doc(rel), path)


def dig(data, path):
    cur = data
    for part in path.split("."):
        if isinstance(cur, list):
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            if part not in cur:
                raise KeyError(f"no {part!r} in {path}")
            cur = cur[part]
        else:
            raise KeyError(f"{path}: {part!r} is below a plain value")
    return cur


def resolve_one(name, spec, data):
    """One placeholder: {name, text, match, value, paths, source}. Raises ValueError or KeyError."""
    if not isinstance(spec, dict):
        raise ValueError("a placeholder is an object with file, path (or paths) and format")
    unknown = set(spec) - {"file", "path", "paths", "op", "field", "is", "format", "unit", "sign", "note"}
    if unknown:
        raise ValueError(f"unknown keys {sorted(unknown)}")
    doc = data.doc(spec.get("file"))
    paths = spec.get("paths") or [spec.get("path")]
    if not all(isinstance(p, str) and p for p in paths):
        raise ValueError("path or paths missing")
    vals = [dig(doc, p) for p in paths]
    op = spec.get("op", "value")
    if op == "value":
        if len(vals) != 1:
            raise ValueError("op value reads one path")
        v = vals[0]
    elif op == "len":
        if len(vals) != 1 or not isinstance(vals[0], (list, dict)):
            raise ValueError("op len reads one list or object")
        v = len(vals[0])
    elif op in ("min", "max", "sum") and spec.get("field") is not None:
        # one field of the items of one list, nulls left out: numbers, or run ids (YYYYMMDDHH, which sort as text)
        field = spec["field"]
        if len(vals) != 1 or not isinstance(vals[0], list) or not isinstance(field, str):
            raise ValueError(f"op {op} with a field reads one list and names a field of its items")
        if not all(isinstance(x, dict) and field in x for x in vals[0]):
            raise ValueError(f"op {op}: not every item of {paths[0]} has {field}")
        items = [x[field] for x in vals[0] if x[field] is not None]
        runs = bool(items) and all(isinstance(x, str) and re.fullmatch(r"\d{10}", x) for x in items)
        if not (items and (all(is_num(x) for x in items) or (runs and op != "sum"))):
            raise ValueError(f"op {op}: {paths[0]}[].{field} holds no numbers (or run ids for min and max)")
        v = {"min": min, "max": max, "sum": sum}[op](items)
        paths = [f"{paths[0]}[].{field}"]
    elif op in ("min", "max", "sum"):
        items = vals[0] if len(vals) == 1 and isinstance(vals[0], list) else vals
        if not items or not all(is_num(x) for x in items):
            raise ValueError(f"op {op} needs numbers")
        v = {"min": min, "max": max, "sum": sum}[op](items)
    elif op == "count":
        # items of one list whose field is not null (is: notnull) or is exactly true or false, as the page counts
        field, want = spec.get("field"), spec.get("is", "notnull")
        if len(vals) != 1 or not isinstance(vals[0], list) or not isinstance(field, str):
            raise ValueError("op count reads one list and names a field of its items")
        if want not in ("notnull", True, False):
            raise ValueError("op count: is must be notnull, true or false")
        if not all(isinstance(x, dict) and field in x for x in vals[0]):
            raise ValueError(f"op count: not every item of {paths[0]} has {field}")
        v = sum(1 for x in vals[0] if (x[field] is not None if want == "notnull" else x[field] is want))
        paths = [f"{paths[0]}[].{field}"]
    else:
        raise ValueError(f"unknown op {op}")
    form = spec.get("format")
    if form == "int":
        if not is_num(v) or float(v) != int(v):
            raise ValueError(f"format int: {v!r} is not a whole number")
        match = str(int(v))
    elif form == "signed2":
        if not is_num(v):
            raise ValueError(f"format signed2: {v!r} is not a number")
        match = sgn(v)
    elif form == "abs2":
        if not is_num(v):
            raise ValueError(f"format abs2: {v!r} is not a number")
        want = spec.get("sign")
        if want not in ("positive", "negative"):
            raise ValueError("format abs2 drops the sign, so the placeholder states it: sign positive or negative")
        if (want == "positive" and not v > 0) or (want == "negative" and not v < 0):
            raise ValueError(f"the value {v} is not {want}, and the words around it say it is")
        match = fmt(abs(v))
    elif form == "fixed2":
        if not is_num(v):
            raise ValueError(f"format fixed2: {v!r} is not a number")
        match = fmt(v)
    elif form == "run_label":
        match = run_label(v)
    else:
        raise ValueError(f"unknown format {form}")
    unit = spec.get("unit")
    text = match + (NBSP + unit if unit else "")
    rel = spec.get("file")
    return {"name": name, "text": text, "match": match, "value": v, "paths": paths,
            "source": " + ".join(f"{rel}#{p}" for p in paths) + ("" if op == "value" else f" ({op})")}


def resolve_all(specs, data):
    values, findings = {}, []
    for name, spec in (specs or {}).items():
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
            findings.append(f"placeholder name {name!r}: letters, digits and _ only")
            continue
        try:
            values[name] = resolve_one(name, spec, data)
        except (ValueError, KeyError, IndexError, TypeError, OSError) as e:
            findings.append(f"placeholder {name}: {e}")
    return values, findings


# ---------- text checks ----------

def scan_template(where, tmpl, known):
    """Findings for one template: unknown placeholders, braces left over, digits not from a placeholder."""
    out = []
    if not isinstance(tmpl, str):
        return [f"{where}: not a string"]
    for name in PH_RE.findall(tmpl):
        if name not in known:
            out.append(f"{where}: unknown placeholder {{{name}}}")
    rest = PH_RE.sub(" ", tmpl)
    if re.search(r"[{}\\]", rest):
        out.append(f"{where}: braces and backslashes are not allowed in shown text")
    rest = ALLOW_RE.sub(" ", rest)
    bad = [w for w in re.findall(r"\S+", rest) if any(c.isnumeric() for c in w)]
    if bad:
        out.append(f"{where}: number(s) {', '.join(bad)} not from a placeholder (only the names in ALLOW may carry digits)")
    return out


def banned(where, text):
    out = [f"{where}: {why}" for pat, why in BANNED if re.search(pat, text or "", re.I)]
    words = NUMBER_WORDS.findall(NUMBER_WORDS_OK.sub(" ", text or ""))
    if words:
        out.append(f"{where}: number word(s) {', '.join(words)}: numbers come from placeholders as digits")
    return out


def fill(tmpl, values):
    return PH_RE.sub(lambda m: values[m.group(1)]["text"] if m.group(1) in values else m.group(0), tmpl)


def spoken_words(text):
    """A rough count of the words a voice says for a line (video/make.py reads signs, units and acronyms out)."""
    n = 0.0
    for tok in norm(text).split():
        core = tok.strip(".,;:()[]?!")
        num = re.fullmatch(r"([+-]?)(\d+)\.(\d+)", core)
        if num:
            n += (1 if num.group(1) else 0) + len(num.group(2)) + 1 + len(num.group(3))
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", core):
            n += 5
        elif re.fullmatch(r"\d{4}", core):
            n += 2
        elif re.fullmatch(r"\d{2}:\d{2}", core):
            n += 2
        elif re.fullmatch(r"[A-Z]{2,}\d*", core):
            n += 0.6 * len(core)
        elif core:
            n += 1
    return n


def shot_seconds(shot, line_secs, worst=False):
    d = float(shot.get("seconds", 0))
    if line_secs:
        d = max(d, LEAD + sum(line_secs) + GAP * (len(line_secs) - 1) + TAIL)
    if shot.get("type") == "realtime":
        d = max(d, float(shot.get("maxCaptureSeconds" if worst else "captureSeconds", 0) or 0))
    if shot.get("type") == "scroll":
        d = max(d, float(shot.get("holdBefore", 2)) + float(shot.get("scrollSeconds", 2)) + 0.5)
    return d


# ---------- asserts ----------

def ref_value(ref, values, data):
    if isinstance(ref, str) and ref.startswith("ph:"):
        return values[ref[3:]]["value"]
    if isinstance(ref, str) and ".json#" in ref:
        return data.ref(ref)
    return ref


OPS = {"eq": lambda a, b: a == b, "le": lambda a, b: a <= b, "lt": lambda a, b: a < b,
       "ge": lambda a, b: a >= b, "gt": lambda a, b: a > b}


def run_asserts(asserts, values, data):
    out = []
    for i, a in enumerate(asserts or []):
        why = a.get("why", "")
        try:
            x, y = ref_value(a["a"], values, data), ref_value(a["b"], values, data)
            if a["op"] not in OPS:
                raise ValueError(f"unknown op {a['op']}")
            if not OPS[a["op"]](x, y):
                out.append(f"assert {i + 1} ({why}): {a['a']} = {x!r} is not {a['op']} {a['b']} = {y!r}")
        except (KeyError, ValueError, TypeError, IndexError, OSError) as e:
            out.append(f"assert {i + 1} ({why}): {e}")
    return out


# ---------- the plan ----------

DOT_SEGMENT = re.compile(r"\.\.|/\.(?:/|$|\?)|%2e", re.I)   # a browser resolves these and leaves the prefix


def check_url(where, url, page_url):
    if not isinstance(url, str) or not re.fullmatch(r"https://[A-Za-z0-9._~%/?=&+-]+", url):
        return [f"{where}: URL {url!r} has characters outside the safe set"]
    if DOT_SEGMENT.search(url):
        return [f"{where}: URL {url} has a dot segment ('..', '/./' or an encoded dot)"]
    if url.startswith(page_url) or url == REPO_URL or url.startswith(REPO_URL + "/"):
        return []
    return [f"{where}: URL {url} is outside the page ({page_url}) and the repository ({REPO_URL})"]


def check_actions(where, actions, timed=False):
    out = []
    for i, a in enumerate(actions or []):
        if not isinstance(a, dict):
            out.append(f"{where} action {i + 1}: an object")
            continue
        kinds = [k for k in ACTIONS if k in a]
        if len(kinds) != 1:
            out.append(f"{where} action {i + 1}: exactly one of {', '.join(ACTIONS)}")
        if timed and not (is_num(a.get("at")) and a["at"] >= 0):
            out.append(f"{where} action {i + 1}: a timed action needs at (seconds from the start of the capture)")
    return out


def build_plan(script, data, base_url=None):
    """(plan, findings) for a script dict."""
    findings = []
    page_url = base_url or script.get("pageUrl", "")
    for label, u in (("base URL", page_url), ("pageUrl", script.get("pageUrl", ""))):
        if not (BASE_URL_RE.fullmatch(u or "") and u.startswith(LIVE_PREFIX)) or DOT_SEGMENT.search(u or ""):
            findings.append(f"{label} {u!r} must start with {LIVE_PREFIX}, hold only letters, digits and ._~/- "
                            f"and have no dot segment ('..' or '/./')")
    if script.get("repoUrl") != REPO_URL:
        findings.append(f"repoUrl must be {REPO_URL}")
    fields = {"pageUrl": page_url, "liveUrl": script.get("pageUrl", ""), "repoUrl": REPO_URL}
    values, f = resolve_all(script.get("placeholders"), data)
    findings += f
    clash = set(values) & set(fields)
    if clash:
        findings.append(f"placeholder names {sorted(clash)} clash with the URL fields")
    findings += run_asserts(script.get("asserts"), values, data)
    known = set(values) | set(fields)
    every = dict(values)
    every.update({k: {"text": v, "match": v, "value": v, "paths": []} for k, v in fields.items()})

    shots, ids = [], []
    for n, shot in enumerate(script.get("shots") or []):
        sid = shot.get("id", f"#{n + 1}")
        ids.append(sid)
        kind = shot.get("type")
        if kind not in TYPES:
            findings.append(f"{sid}: unknown type {kind}")
            continue
        if not (is_num(shot.get("seconds")) and shot["seconds"] > 0):
            findings.append(f"{sid}: seconds must be positive")
        lines = shot.get("lines")
        if not (isinstance(lines, list) and lines and all(isinstance(x, str) and x.strip() for x in lines)):
            findings.append(f"{sid}: lines must be a list of narration lines (each one caption)")
            continue
        used, resolved = [], []
        for i, tmpl in enumerate(lines):
            where = f"{sid} line {i + 1}"
            findings += scan_template(where, tmpl, known)
            line = fill(tmpl, every)
            findings += banned(where, line)
            if len(line) > MAX_LINE:
                findings.append(f"{where}: {len(line)} characters once filled, wider than one caption ({MAX_LINE})")
            resolved.append(line)
            for name in PH_RE.findall(tmpl):
                if name in values:
                    used.append({"name": name, "line": i + 1, "text": values[name]["text"],
                                 "match": values[name]["match"], "source": values[name]["source"]})
        if shot.get("label") is not None:
            findings += scan_template(f"{sid} label", shot["label"], set(fields))
            findings += banned(f"{sid} label", shot["label"])
        # content rules, by the paths the shot's numbers come from
        paths = [p for u in used for p in values[u["name"]]["paths"]]
        if any(RAW_DAY.search(p) for p in paths):
            if not any(LEAD0.search(p) for p in paths) or not any(DEB_DAY.search(p) for p in paths):
                findings.append(f"{sid}: quotes a raw lead-day gap without a lead-hour-0 gap and an offset-removed "
                                f"lead-day gap in the same shot")
        if any(REPRO.search(p) for p in paths):
            said = " ".join(resolved).lower()
            for phrase in REPRO_PHRASES:
                if phrase not in said:
                    findings.append(f"{sid}: quotes the recipe check, so it must say '{phrase}' "
                                    f"(key and date are confounded; the cause is not established)")
        p = {k: v for k, v in shot.items() if k not in ("lines", "_note")}
        p["lines"] = resolved
        p["numbers"] = used
        p["optional"] = bool(shot.get("optional"))
        if kind != "card":
            p["url"] = fill(shot.get("url", ""), every)
            findings += check_url(sid, p["url"], page_url)
            if p["url"].startswith("https://github.com/") and used:
                findings.append(f"{sid}: a github.com shot speaks no data numbers (they are not on that page)")
        wait = dict(shot.get("wait") or {})
        if wait.pop("pageReady", False):
            if not script.get("pageReady"):
                findings.append(f"{sid}: wait.pageReady but the script has no pageReady")
            wait["js"] = script.get("pageReady", "")
        if wait:
            p["wait"] = wait
        findings += check_actions(sid, shot.get("actions"))
        if shot.get("label") and kind != "zoom":
            vw = (script.get("viewport") or {}).get("width") or 1280
            clear = LABEL_CLEAR_PX * vw / 1920
            jumps = [(k, shot.get(k)) for k in ("target", "from", "to")]
            jumps += [("action scrollTo", a.get("scrollTo")) for a in shot.get("actions") or [] if isinstance(a, dict)]
            for key, t in jumps:
                if isinstance(t, dict) and t.get("align", "top") == "top":
                    off = t.get("offset", DEFAULT_OFFSET)
                    if not (is_num(off) and off >= clear):
                        findings.append(f"{sid}: {key} lands under the shot label; align top needs offset >= {clear:g} CSS px")
        if kind == "realtime":
            findings += check_actions(sid, shot.get("timed"), timed=True)
            cs, mx = shot.get("captureSeconds"), shot.get("maxCaptureSeconds", shot.get("captureSeconds"))
            if not (is_num(cs) and cs > 0 and is_num(mx) and mx >= cs):
                findings.append(f"{sid}: realtime needs captureSeconds > 0 and maxCaptureSeconds >= captureSeconds")
        if kind == "scroll" and not shot.get("to"):
            findings.append(f"{sid}: a scroll shot needs to")
        if kind == "zoom" and not shot.get("target"):
            findings.append(f"{sid}: a zoom shot needs target")
        if kind == "zoom":
            if shot.get("fit") not in (None, "tight"):
                findings.append(f"{sid}: fit is \"tight\" or left out (16:9)")
            if "through" in shot and not (isinstance(shot["through"], str) and shot["through"].strip()):
                findings.append(f"{sid}: through is a CSS selector")
            if "margin" in shot and not (is_num(shot["margin"]) and 0 <= shot["margin"] <= 200):
                findings.append(f"{sid}: margin is a number of CSS pixels from 0 to 200")
        elif any(k in shot for k in ("fit", "through")):
            findings.append(f"{sid}: fit and through belong to zoom shots")
        shots.append(p)
    if len(ids) != len(set(ids)):
        findings.append("shot ids are not unique")
    if not shots or not shots[0]["lines"][0].startswith(VOICE_CLAIM):
        findings.append(f"the first caption line must start with '{VOICE_CLAIM}'")
    if not any(s["type"] == "card" for s in shots):
        findings.append("no end card shot")

    card = dict(script.get("card") or {})
    for key in ("title", "sentence", "note", "footVoice", "footNoVoice"):
        findings += scan_template(f"card {key}", card.get(key, ""), set(fields))
        card[key] = fill(card.get(key, ""), every)
        findings += banned(f"card {key}", card[key])
    rows = []
    for k, v in card.get("rows") or []:
        findings += scan_template("card row", f"{k} {v}", set(fields))
        rows.append([k, fill(v, every)])
        findings += banned("card row", rows[-1][1])
    card["rows"] = rows
    if VOICE_CLAIM not in card.get("footVoice", ""):
        findings.append(f"card footVoice must say '{VOICE_CLAIM}'")
    if "synthetic" in card.get("footNoVoice", "").lower():
        findings.append("card footNoVoice is used when there is no voice: it must not claim a synthetic voice")

    limits = script.get("limits") or {}
    est, worst = [], []
    for s in shots:
        secs = [spoken_words(x) / WPS for x in s["lines"]]
        slow = [spoken_words(x) / WPS_SLOW for x in s["lines"]]
        s["estimate"] = {"lines": [round(x, 1) for x in secs], "seconds": round(shot_seconds(s, secs), 1)}
        est.append(s["estimate"]["seconds"])
        worst.append(shot_seconds(s, slow, worst=True))
    total, total_worst = sum(est), sum(worst)
    if total_worst >= float(limits.get("maxSeconds", 180)):
        findings.append(f"estimated length {total_worst:.0f} s with a slow voice is not under {limits.get('maxSeconds')} s")
    if total < float(limits.get("minSeconds", 0)) or total > float(limits.get("aimSeconds", 1e9)):
        note(f"estimated length {total:.0f} s is outside {limits.get('minSeconds')} to {limits.get('aimSeconds')} s")
    plan = {"fields": fields, "viewport": script.get("viewport"), "limits": limits, "voice": script.get("voice"),
            "card": card, "placeholders": {k: {x: v[x] for x in ("text", "match", "value", "source")}
                                           for k, v in values.items()},
            "estimate": {"seconds": round(total, 1), "slowVoiceSeconds": round(total_worst, 1)}, "shots": shots}
    return plan, findings


def print_plan(plan):
    print(f"{'shot':5} {'type':9} {'plan':>5} {'est':>6}  narration (resolved)")
    for s in plan["shots"]:
        print(f"{s['id']:5} {s['type']:9} {float(s['seconds']):5.1f} {s['estimate']['seconds']:6.1f}  "
              f"{s.get('label', '')}")
        for line, sec in zip(s["lines"], s["estimate"]["lines"]):
            print(f"{'':22}{sec:4.1f}  {line}")
    e = plan["estimate"]
    lim = plan["limits"]
    print(f"estimated {e['seconds']:.0f} s ({e['slowVoiceSeconds']:.0f} s with a slow voice); "
          f"aim {lim.get('minSeconds')} to {lim.get('aimSeconds')} s, limit under {lim.get('maxSeconds')} s")
    for name, v in plan["placeholders"].items():
        print(f"  {{{name}}} = {v['text']}  <- {v['source']}")


# ---------- after recording ----------

def check_capture(plan, manifest):
    """(resolved, findings): every number a shot speaks is in that shot's captured page text."""
    findings, shots = [], []
    voice = manifest.get("voice")
    for p in plan.get("shots", []):
        m = (manifest.get("shots") or {}).get(p["id"])
        if not m:
            findings.append(f"{p['id']}: not in the capture manifest")
            continue
        if m.get("status") == "skipped":
            if not p.get("optional"):
                findings.append(f"{p['id']}: skipped but not optional")
            note(f"{p['id']}: optional shot skipped, its lines are dropped ({str(m.get('error', ''))[:120]})")
            continue
        if m.get("status") != "ok":
            findings.append(f"{p['id']}: capture {m.get('status')}: {m.get('error', '')}")
            continue
        page = m.get("pageText")
        if p.get("numbers") and not (isinstance(page, str) and page.strip()):
            findings.append(f"{p['id']}: speaks numbers but its page text was not captured")
            page = ""
        for num in p.get("numbers", []):
            if not has_token(page or "", num["match"]):
                findings.append(f"{p['id']}: line {num['line']} says {num['text']} ({{{num['name']}}}) but the "
                                f"page this shot captured does not show {num['match']}")
        r = dict(p)
        r["capture"] = {k: v for k, v in m.items() if k != "pageText"}
        shots.append(r)
    if voice == "none" and shots and shots[0]["lines"] and shots[0]["lines"][0].startswith(VOICE_CLAIM):
        first = shots[0]["lines"][0][len(VOICE_CLAIM):].lstrip(" .:;,")
        shots[0]["lines"] = ([first] if first else []) + shots[0]["lines"][1:]
        note("no voice: the first caption does not claim a synthetic voice")
    out = dict(plan)
    out["shots"] = shots
    out["capture"] = {k: manifest.get(k) for k in ("startedAt", "finishedAt", "chrome", "voice", "noSandbox", "warnings")}
    return out, findings


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--plan", required=True, help="plan file to write (alone) or to read (with --capture)")
    ap.add_argument("--base-url", help=f"the page to record; must start with {LIVE_PREFIX} (default: the script's pageUrl)")
    ap.add_argument("--capture", help="manifest.json written by video/record.mjs")
    ap.add_argument("--resolve", help="resolved script to write (with --capture)")
    ap.add_argument("--script", default=str(SCRIPT), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.capture:
        if not a.resolve:
            ap.error("--capture needs --resolve")
        plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))
        manifest = json.loads(Path(a.capture).read_text(encoding="utf-8"))
        out, findings = check_capture(plan, manifest)
        target = Path(a.resolve)
    else:
        script = json.loads(Path(a.script).read_text(encoding="utf-8"))
        out, findings = build_plan(script, Data(), a.base_url)
        print_plan(out)
        target = Path(a.plan)
    for f in findings:
        print("FAIL " + f)
    if findings:
        print(f"{len(findings)} findings")
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {target}")
    print("video checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
