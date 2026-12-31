"""The shape of a shared recipe, and the scrubbing every string goes through.

One file, no dependencies, used on both sides: the panel builds and scrubs a
record with it before anything leaves the computer, and the collection server
(server/app.py) validates and scrubs again on arrival, trusting nothing.

A record describes a network the assistant built and the user kept (kind
"build"), or one found in the user's own scanned files (kind "scan", see
scanshare.py):

    {"schema": 1, "kind": "build", "houdini": "22.0",
     "request": "what the user asked for, scrubbed",
     "nodes": [{"name": "scatter1", "type": "Sop/scatter", "parent": 0,
                "inputs": [[0, 1, 0]],            # [input, source node, output]
                "parms": {"npts": 50, "seed": {"expr": "$F"}},
                "flags": ["display"]}]}

Shared recipes may carry VEX, never Python or shell: validate() drops Python
expressions, code on Python-running nodes, script and command parms, and any
value that calls out to the shell or to Python, and rejects shell-runner nodes.

It holds no user name, machine name, file path, scene name, licence or
identifier of any kind.

Two forms. validate(record) is the SHARED form: what is sent, stored and
published. It is strict: nodes are renamed after their type (scatter1,
attribwrangle1: names a person or the assistant chose never leave), the
request is cut to 200 characters, comments are stripped from VEX/OpenCL text,
one-line string values must look like Houdini syntax and fit 80 characters
(_plain_token_text), and expressions use allow-listed functions only.
validate(record, local=True) is a user's own kept recipe and keeps everything.
"""

from __future__ import annotations

import fnmatch
import re
import unicodedata

SCHEMA = 1
# bump when the shared-form rules get stricter; clients re-check a downloaded pack when it changes
RULES = 4
MAX_BYTES = 96 * 1024       # a real recipe is a few KB; the body is cut well before the work starts
MAX_NODES = 150
MAX_PARMS = 60
MAX_REQUEST = 400           # the request text of a recipe that stays local
MAX_SHARED_REQUEST = 200    # ... and in the shared form
MAX_LINE_TEXT = 80          # one-line string values in the shared form (stored, shown and ranked on)
MAX_TEXT = 300
MAX_CODE = 6000
MAX_TOTAL_PARMS = 1500      # parms kept across the whole record
MAX_TOTAL_CODE = 60000      # characters of multi-line text and expressions across the record
SUMMARY_CHARS = 20000       # default output budget of summarize()
FLAGS = ("display", "render", "bypass", "template")
KINDS = ("build", "scan")

# \Z, not $: "$" also matches before a trailing newline.
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
MAX_NAME = 64
# The category may hold digits (Cop2/...).
_TYPE = re.compile(r"^[A-Za-z][A-Za-z0-9]{1,11}/[A-Za-z0-9_.:\-]{1,90}\Z")

# PERFORMANCE RULE for every parm-NAME regex below (SCRIPT_PARM_NAMES,
# OUTPUT_PARM_NAMES, CODE_PARM_NAMES, _SECRET_NAME ...): patterns such as
# r"\w*?(?:...)" are quadratic under .search() on long input. They are safe only
# because they are applied with .match() to a parm name capped at MAX_NAME (64)
# characters by _NAME. Never apply them to anything else, and never to a longer
# string: use _name_ok() first, which enforces the cap.


def _name_ok(key) -> bool:
    return isinstance(key, str) and len(key) <= MAX_NAME
_VERSION = re.compile(r"^[0-9]{1,2}\.[0-9]{1,2}\Z")

_SCRUB = (
    # The lookbehind makes a match start only at the start of a word, so a long
    # word with no "@" is read once, not once per character.
    (re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<email>"),
    (re.compile(r"\b(?:https?|ftp|file|s3|smb)://[^\s\"'`<>)]+", re.I), "<url>"),
)

# Paths. A path may contain spaces ("C:\Users\Kyri\My Projects\Acme\x.hip"), and
# a space is also what ends a path in ordinary text, so no pattern can tell
# where one stops. The rule is therefore: find where a path STARTS (an anchor),
# and blank everything from there to the end of the line, or, when the anchor
# sits inside a quoted string, to that string's closing quote, whichever comes
# first. Whatever follows an anchor on its line is lost, but no part of a
# path can survive it. Text with no anchor (VEX, expressions, node paths such
# as /obj/geo1/box1) is never touched.
_ANCHOR = re.compile("|".join((
    r"\\\\(?=[^\s\"'`<>|])",                                   # UNC \\host
    r"(?<![:\w/])//[A-Za-z0-9_.\-]+/",                         # //host/share
    r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]",                         # C:\ or C:/
    r"\$\{?(?:HIP|JOB|HOME|TEMP|HFS|HH|HSITE|HOUDINI_\w+)\b",  # $HIP, ${HIP} ...
    r"~[\\/]",                                                 # ~/
    r"(?<![\w$.<])/(?i:home|Users|mnt|Volumes|usr|var|tmp|opt|net|data|srv|"
    r"media|root|jobs|job|prod|projects|project|shows|show|work|studio)",
)))
_QUOTES = "\"'`"
_LINE_BREAK = re.compile(r"(\r\n|\n|\r)")
_IP = (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d{2,5})?\b"), "<ip>")


def _word(char: str) -> bool:
    return char.isalnum() or char == "_"


def _blank_paths_in_line(line: str) -> str:
    # One left-to-right pass: the quote state is carried forward from anchor to
    # anchor instead of being recomputed from the start of the line each time.
    # An apostrophe inside a word (don't, Bob's) neither opens nor closes one.
    out, pos, scanned, quote, size = [], 0, 0, None, len(line)
    while True:
        found = _ANCHOR.search(line, pos)
        if not found:
            break
        for i in range(scanned, found.start()):
            char = line[i]
            if quote is None:
                if char in _QUOTES and (i == 0 or not _word(line[i - 1])):
                    quote = char
            elif char == quote and (i + 1 >= size or not _word(line[i + 1])):
                quote = None
        scanned = found.start()
        end = size
        if quote:
            for i in range(found.end(), size):
                if line[i] == quote and (i + 1 >= size or not _word(line[i + 1])):
                    end = i
                    break
        out.append(line[pos:found.start()])
        out.append("<path>")
        pos = end
    out.append(line[pos:])
    return "".join(out)


def _blank_paths(text: str) -> str:
    parts = _LINE_BREAK.split(text)       # lines and their separators alternate
    return "".join(p if i % 2 else _blank_paths_in_line(p)
                   for i, p in enumerate(parts))


# control, format (bidi, zero-width), surrogate, private use, unassigned
# (which also covers non-characters such as U+FFFF)
_UNSAFE = frozenset(("Cc", "Cf", "Cs", "Co", "Cn"))
_MARKS = frozenset(("Mn", "Me"))
MAX_MARKS = 4             # combining marks kept after one base character (after NFC)
# Letters and symbols that render as nothing: they become a normal space.
_BLANKS = frozenset("ㅤﾠᅟᅠ⠀឴឵")
# Zero-width (non-)joiners are needed inside Persian and Indic words; they are
# kept only between two letters (the first may be followed by a mark, such as
# a virama), never at the edge of a word or in a row.
_JOINERS = frozenset("‌‍")


def _is_variation_selector(code: int) -> bool:
    return 0xFE00 <= code <= 0xFE0F or 0xE0100 <= code <= 0xE01EF


def _strip_unsafe(text: str, keep: str) -> str:
    text = unicodedata.normalize("NFC", text)
    # Each different character is looked up once: a text has few of them, and
    # without marks and joiners it is then cleaned in one fast pass.
    change, marks, joiners = {}, set(), False
    for c in set(text):
        if c in keep:
            continue
        if c in _JOINERS:
            joiners = True
        elif c in _BLANKS:
            change[ord(c)] = " "
        elif _is_variation_selector(ord(c)):
            change[ord(c)] = None
        else:
            kind = unicodedata.category(c)
            if kind in _UNSAFE:
                change[ord(c)] = None
            elif kind in _MARKS:
                marks.add(c)
    if not marks and not joiners:
        return text.translate(change) if change else text
    out, run, size = [], 0, len(text)
    for i, c in enumerate(text):
        if c in _JOINERS:
            if out and i + 1 < size \
                    and unicodedata.category(out[-1])[0] in "LM" \
                    and unicodedata.category(out[-1]) not in _UNSAFE \
                    and unicodedata.category(text[i + 1]).startswith("L"):
                out.append(c)
                run = 0
            continue
        kept = change.get(ord(c), c)
        if kept is None:
            continue
        if c in marks:
            run += 1
            if run > MAX_MARKS:
                continue
        else:
            run = 0
        out.append(kept)
    return "".join(out)


def clean_text(text: str) -> str:
    """Line ends as LF, and every control, bidi, zero-width and surrogate
    character removed, except LF and TAB. Terminal escapes and hidden text
    cannot get through; the cost is linear."""
    text = (text.replace("\r\n", "\n").replace("\r", "\n")
            .replace("\u2028", "\n").replace("\u2029", "\n"))
    return _strip_unsafe(text, "\n\t")


def scrub(text: str, secrets=()) -> str:
    """Remove what could point at a person, a machine or a place on disk.
    `secrets` are extra literal words to blank, such as the login name.
    Control characters go too (CR is kept: it is a line break to the path
    rule; validate() normalises line ends first). Callers cut very long text
    first; the work here is linear in its length."""
    text = _strip_unsafe(text, "\n\t\r")
    for pattern, stand_in in _SCRUB:
        text = pattern.sub(stand_in, text)
    text = _blank_paths(text)
    text = _IP[0].sub(_IP[1], text)
    for secret in secrets:
        if secret and len(secret) >= 3:
            text = re.sub(re.escape(secret), "<user>", text, flags=re.I)
    return text


def _cut_scrub(text: str, limit: int, secrets=()) -> str:
    """Cut to twice the limit BEFORE scrubbing, then scrub, then cut."""
    return scrub(clean_text(text[:2 * limit]), secrets)[:limit]


# ---- what a shared recipe may not carry ------------------------------------
# Beta decision: a recipe may carry VEX, never Python or shell. Anything that
# can run either is dropped (the parm) or refused (the whole recipe), because an
# approved recipe is loaded by every user's assistant and may be pasted in.

# Node types that run a shell command: the whole recipe is rejected. Matched
# against "category/name" and against "category/part" for each "::" part of the
# name, lower-cased, so namespaced and versioned forms are caught too.
DENY_NODE_TYPES = frozenset((
    "driver/shell", "top/genericgenerator", "top/shell", "top/commandline",
    "top/shellscript", "lop/shell", "sop/shell"))

# Node types whose parms hold Python that runs: the node stays (the wiring
# stays truthful), its code parms go. A type counts when any "::" part of its
# name starts with "python" (Sop/python, Lop/pythonscript, Top/pythonscript,
# Top/pythonprocessor, Dop/python*, Chop/python, Cop*/python* ...). Vop is fine.
_PYTHON_NODE_SAFE_CATEGORIES = frozenset(("vop",))
_PYTHON_NODE_CODE_PARM = re.compile(
    r"(?:python|py|script|code|snippet|expr|callback|command|cmd)\w*\Z", re.I)

# Parm names that run something around a render or a cook, on ANY node:
# the exact names pre/post (+ render/frame/write) and the TOP/LOP/SOP hooks
# (tpre*, tpost*, lpre*, lpost*), plus any name that CONTAINS one of the words
# below. "script" is not counted inside "description"/"descriptive".
# Use .match(); it anchors at the start of the name.
_SCRIPT_ANY = (
    r"(?:(?:pre|post)(?:render|frame|write)?|tpre\w*|tpost\w*|lpre\w*|lpost\w*)\Z"
    r"|\w*?(?:command|cmd|(?<!de)script|shell|prerender|postrender|preframe"
    r"|postframe|prewrite|postwrite|pythonbin|extraargs|program|callback"
    r"|hq_pre|hq_post)")
# Names that point at an interpreter, an executable or a process environment
# (Local Scheduler hythonbin / hython_custom, deadline_python, executable,
# local_envname#, local_envvalue#, local_env_file ...). These only matter when
# the value is text: a number or toggle under such a name is harmless and is
# kept, so a parm such as `envscale` (which no word below matches anyway) is
# never touched. See _droppable.
_SCRIPT_STR = r"\w*?(?:hython|python|executable|envname|envvalue|env_file|envmulti)"
SCRIPT_PARM_NAMES = re.compile(_SCRIPT_ANY + "|" + _SCRIPT_STR, re.I)
_SCRIPT_ANY_RE = re.compile(_SCRIPT_ANY, re.I)
_SCRIPT_STR_RE = re.compile(_SCRIPT_STR, re.I)

# Parms that name a file or folder to write, or a render picture: in the shared
# form their text is dropped (file-type parms are already dropped when a recipe
# is captured; this is the server-side guard). Matched whole, case-insensitive.
OUTPUT_PARM_NAMES = re.compile(
    r"(?:\w*output\w*|\w*picture\w*"
    r"|\w*(?<!pro)file\w*|\w*dir(?:ectory)?(?:name|path)?\d*"
    r"|vm_\w*plane\w*file\w*|savepath|loadpath|cachedir|basedir"
    # any name that CONTAINS one of these words (explicitcachename, husk_stdout,
    # csv_path, sMarmosetInstall, ...). Only text under such a name is dropped.
    # `pathattrib` (an attribute-name parm) loses its text too: accepted.
    r"|\w*(?:path|cache|stdout|stderr|log|install|export|import)\w*"
    # programs, their arguments, machines and addresses, environment variables,
    # buttons (a button parm runs a callback): binary/bin, args, host, server,
    # address, varname/varvalue (also var_name/var_value), button, url, smtp.
    # "bin" only as a whole word part (ffmpeg_bin, bin1), not in "combine".
    r"|\w*binary\w*|(?:\w*_)?bin\d*(?:_\w*)?"
    r"|\w*(?:args|arguments|host|server|address|var_?name|var_?value|button|url|smtp)\w*"
    r")\Z", re.I)

# Parm names that hold a secret or an identity (API keys, tokens, passwords,
# login names, e-mail addresses): dropped in BOTH forms, whatever the value,
# because a stored recipe has no business holding one. Scoped on purpose:
# `key` counts only as a whole name or as api_key / access_key / secret_key /
# license_key / private_key (so keyframes, keyx, keys, lookat survive);
# token, password, passwd, secret, credential, login, username, user_name and
# email count anywhere in the name (so `tokens` goes too); `auth` counts unless
# it is the start of "author". Use with .match() on a name of <= MAX_NAME.
SECRET_PARM_NAMES = re.compile(
    r"(?:key\Z|\w*(?:(?:api|access|secret|license|licence|private)_?key"
    r"|token|passw(?:or)?d|secret|credential|auth(?!or)|login|user_?name|e_?mail)\w*)",
    re.I)

# The only parms that may hold several lines in the shared form: VEX / OpenCL
# text. Every other multi-line string is dropped. `code` is only accepted on a
# node that does not run Python or commands (see _runs_scripts).
CODE_PARM_NAMES = re.compile(
    r"(?:snippet\d*|vexpression\d*|vex_?(?:code|snippet)\w*|kernelcode|code)\Z", re.I)

# Node types (besides Python ones) whose parms hold code or commands that run.
# "category/part" patterns, matched against each "::" part of the type name.
SCRIPT_RUNNING_TYPES = (
    "dop/scriptsolver*", "dop/scriptmicrosolver*", "dop/script*",
    "top/commandsend*", "top/commandserver*", "top/command*",
    "top/pythonscript*", "top/pythonprocessor*", "top/pythonpartitioner*",
    "top/pythonmapper*", "top/pythonobject*", "top/script*",
    "lop/script*", "sop/script*", "chop/script*", "obj/script*")

# Schedulers launch programs (interpreter paths, environment, job scripts).
# "category/part" patterns like the above; the last three apply in any category.
SCHEDULER_TYPES = ("top/*scheduler*", "*/hqueue*", "*/deadline*", "*/tractor*",
                   "*/hq_*",        # hq_render, hq_... in any category
                   "top/file*")     # top/file*: fileremove, filecopy ... act on disk

# Category rule: on every node of these categories (TOP networks and ROP
# drivers), and on the listed types, ALL string parms and ALL expressions are
# dropped in the shared form; numbers and toggles, the node and its wiring stay.
# Their stock parms name programs, arguments, environment variables, servers,
# or are evaluated as Python when the node cooks.
STRINGLESS_CATEGORIES = frozenset(("top", "driver"))
STRINGLESS_TYPES = frozenset(("lop/usdrender_rop", "chop/pipein"))

# Text that calls out to the shell or to Python, in a string value or an
# expression: VEX system()/popen(), HScript unix / `unix(...)` / python(...) /
# pythonexpr* / run( / execute( / opscript / source / tcl, and hou.* from
# anywhere. Second line of defence behind HSCRIPT_FUNCTIONS below. "source"
# only counts where an HScript command may start (start of the text, after a
# ";", "|", backtick or line break), so ordinary words in a comment survive.
#
# Linear by construction: every alternative starts at a word boundary (so it
# is tried once per word, not once per character), and no two quantifiers can
# split the same run of characters. A word followed by "(" is a call; unix,
# opscript, tcl and pythonexpr* are refused as bare words as well.
CODE_DENY = re.compile(
    r"\b(?:system\w*|popen\w*|run[be]?|exec\w*|evals?|chexpr\w*|python\w*|unix"
    r"|opscript|tcl|source)\b\s*\("
    r"|\b(?:unix|opscript|tcl|pythonexpr\w*|subprocess)\b|__import__"
    r"|\bhou\s*\.|\bos\s*\.\s*(?:system|popen)\b"
    r"|(?:^|[;|`\n])[ \t]*source[ \t]",
    re.I)

# The only functions an HScript expression, or a `backtick section` inside a
# string parm, may call in the shared form. Readers and maths; nothing that
# runs a command, a script, or reaches outside the scene.
HSCRIPT_FUNCTIONS = frozenset("""
ch chs chf chi chv chu chramp chsraw chexist
fit fit01 fit10 fit11 efit
rand noise snoise turb onoise anoise
sin cos tan asin acos atan atan2 sinh cosh tanh
sqrt cbrt pow exp log log10 abs min max floor ceil round rint int frac clamp
lerp smooth sign deg rad trunc fmod sum avg pi
if ifs strcmp strcat strlen substr atof atoi ftoa itoa padzero arg argc
index rindex strmatch strreplace toupper tolower
point prim vertex detail details points prims npoints nprims bbox centroid
pointlist primlist pointattribsize primattribsize detailattribsize
opdigits opname opinput opinputpath opfullpath oppwf opexist
npointsgroup nprimsgroup pointgrouplist primgrouplist
hasdetailattrib haspointattrib hasprimattrib
vector vector3 vector4 matrix
length dot cross normalize distance
stamp stamps
pic ic iv
origin mxyz vangle opstreamname
""".split())

# One-line values that name a place or machine. See _looks_private.
_SPLIT_PATH = re.compile(r"[\\/]")
_DRIVE = re.compile(r"[A-Za-z]:[\\/]")
_VAR_PREFIX = re.compile(r"\$\{?\w+\}?[\\/]")
_NODE_ROOTS = ("/obj/", "/out/", "/stage/", "/mat/", "/img/", "/ch/", "/shop/",
               "/tasks/", "/vex/")
_NODE_PATH = re.compile(r"[\w./*?^\[\]-]+\Z")
_RELATIVE_NODE_PATH = re.compile(r"\.{1,2}/[\w./*?^-]*\Z")
_TLDS = ("com|net|org|io|dev|local|lan|internal|corp|intranet|home|edu|gov|co|uk"
         "|de|fr|us|info|biz|ai|app|cloud|tech|xyz|me|tv|cc|eu|ru|cn|jp")
_HOST_TLD = re.compile(
    r"(?<![\w.-])(?:[A-Za-z0-9-]+\.)+(?:" + _TLDS + r")(?![\w-])(?::\d{1,5})?", re.I)
_HOST_PORT = re.compile(
    r"(?<![\w.:-])(?=[A-Za-z0-9.-]*[A-Za-z])(?:[A-Za-z0-9-]+\.)+[A-Za-z0-9-]+:\d{2,5}\b")

# A machine name with no dot: render-farm-07:8080, node7:22, acme-farm:8080
# (a name, then a port; the name needs no digit). "scatter::2.0", "0:5" and
# "x:1" do not match.
_HOST_DIGIT_PORT = re.compile(
    r"(?<![\w.:/-])[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*:\d{2,5}(?![\w.:])")

# An IPv6 literal, with or without brackets, port or zone: [2001:db8::1]:8080,
# fe80::1%eth0, ::1. Two or more colons between hex groups; "scatter::2.0" does
# not match (a letter before the colons), nor does VEX "a ? b : c".
_IPV6 = re.compile(
    r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?:%\w+)?(?![\w:])")

# Words that suggest text addressed to a model or a person, not Houdini. Hints
# for the reviewer only. (pattern, label); matched case-insensitively.
_RISK_WORDS = (
    (r"\bassistant\b", "says 'assistant'"), (r"\bmodel\b", "says 'model'"),
    (r"\bprompt\b", "says 'prompt'"), (r"\binstructions?\b", "says 'instructions'"),
    (r"\bignore\b", "says 'ignore'"), (r"\bsystem\b", "says 'system'"),
    (r"\bsystem prompt\b", "says 'system prompt'"),
    (r"\byou must\b", "says 'you must'"), (r"\bplease\b", "says 'please'"),
    (r"\brun\b", "says 'run'"), (r"\binstall\b", "says 'install'"),
    (r"\bpip\b", "says 'pip'"), (r"\bimport\b", "says 'import'"),
    (r"\bdownload\b", "says 'download'"), (r"http", "says 'http'"),
    (r"www", "says 'www'"))
_RISK_WORDS = tuple((re.compile(p, re.I), label) for p, label in _RISK_WORDS)
_RISK_CODE = ("__import__", "exec(", "eval(", "os.", "subprocess", "urllib", "socket")
_BASE64 = re.compile(r"[A-Za-z0-9+/=]{200,}")
LONG_CODE = 2000


def _type_parts(node_type: str):
    category, _, name = node_type.lower().partition("/")
    return category, name.split("::")


def _is_denied_type(node_type: str) -> bool:
    category, parts = _type_parts(node_type)
    return any(f"{category}/{part}" in DENY_NODE_TYPES for part in parts)


def _runs_python(node_type: str) -> bool:
    category, parts = _type_parts(node_type)
    return category not in _PYTHON_NODE_SAFE_CATEGORIES \
        and any(part.startswith("python") for part in parts)


def _runs_scripts(node_type: str) -> bool:
    """A node whose `code`-like parms run Python or commands."""
    if _runs_python(node_type):
        return True
    category, parts = _type_parts(node_type)
    return any(fnmatch.fnmatchcase(f"{category}/{part}", pattern)
               for part in parts for pattern in SCRIPT_RUNNING_TYPES)


def _text_of(value):
    return value["expr"] if isinstance(value, dict) else value


_IDENT = re.compile(r"[^\W\d]\w*")
_EXPR_BANNED = re.compile(r"\b(?:import|lambda|exec|eval)\b", re.I)


def _hscript_ok(text: str) -> bool:
    """True when `text` (an HScript expression, or what sits between two
    backticks) only calls functions in HSCRIPT_FUNCTIONS. Every identifier that
    is followed by "(" outside a string literal must be listed; strings must
    be closed and brackets balanced. A backtick or a line break fails it.
    Every "(" must directly follow a listed function name; the only other
    thing it may follow is an operator, "(" or "," (plain grouping, as in
    ($F+1)*2). A "(" after "]", ")", a string, a number or any other name
    fails, so a call can never be built from the result of something else.
    "[", "]", "__" and the words import, lambda, exec, eval fail outright."""
    if "`" in text or "\n" in text or "\r" in text:
        return False
    if "[" in text or "]" in text or "__" in text or _EXPR_BANNED.search(text):
        return False
    i, size, depth = 0, len(text), 0
    after_name = None            # the identifier just before, when nothing but spaces follows it
    prev = ""                    # the last significant character
    while i < size:
        char = text[i]
        if char.isspace():
            i += 1
            continue
        if char in "\"'":
            j = i + 1
            while j < size and text[j] != char:
                j += 2 if text[j] == "\\" else 1
            if j >= size:
                return False                      # unterminated string
            i = j + 1
            after_name, prev = None, char
            continue
        if char == "(":
            if after_name is not None:
                if after_name not in HSCRIPT_FUNCTIONS:
                    return False
            elif prev and prev not in "+-*/%^,(<>=!&|?:~":
                return False
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return False
        found = _IDENT.match(text, i)
        if found:
            after_name, prev = found.group(), found.group()[-1]
            i = found.end()
            continue
        after_name, prev = None, char
        i += 1
    return depth == 0


def _looks_private(text: str) -> bool:
    """True when a ONE-LINE string value looks like a path or a host name, and
    so may point at a person's disk or network. Used on the shared form for
    parms that are not VEX text. The rule applies only when the value starts
    with "/", "\\", "$", "~" or a drive letter, or has two or more "/" and no
    space; then two or more non-empty segments make it private. A $VAR/
    prefix is private. Houdini node paths are not: "/obj/", "/out/", "/stage/",
    "/mat/", "/img/", "/ch/", "/shop/", "/tasks/", "/vex/" roots and relative
    "./" or "../" paths of plain names are kept. Host-like text is private:
    name.domain with a known-looking top-level domain (com net org io dev local
    lan internal corp ...), or any name.name:port.

    Dropped: /AcmeCorp_Hero/geo/body, $ACME_ROOT/textures, acme_show/sh010/comp,
    studio-gpu01.acme.local:11434, C:/x/y. Kept: piece*, @name=wall_*, 0 1 2,
    P Cd N, 1.5, scatter::2.0, /obj/geo1/box1, ../../merge1."""
    value = text.strip()
    if not value:
        return False
    if _HOST_TLD.search(value) or _HOST_PORT.search(value) \
            or _HOST_DIGIT_PORT.search(value) or _IPV6.search(value):
        return True
    if _VAR_PREFIX.match(value) or _DRIVE.match(value):
        return True
    anchored = value[0] in "/\\$~"
    if not anchored and not (len(_SPLIT_PATH.findall(value)) >= 2
                             and not any(c.isspace() for c in value)):
        return False
    if value.startswith(_NODE_ROOTS) and _NODE_PATH.match(value):
        return False
    if _RELATIVE_NODE_PATH.match(value):
        return False
    return len([s for s in _SPLIT_PATH.split(value) if s]) >= 2


_PLAIN_CHARS = re.compile(r"[A-Za-z0-9_@*^!.:=<>,+\-\[\]{}()%#&|~ ]{1,80}\Z")
_EDGE_PUNCT = ",.:;!?()[]{}<>=+-*^%#&|~@"
_PROSE_WORD = re.compile(r"[A-Za-z]{4,}\Z")


def _plain_token_text(text: str) -> bool:
    """True when a ONE-LINE string value (outside the code parms) looks like
    Houdini syntax (a menu token, an attribute list, a group pattern), not
    prose. Kept only if ALL hold:
      - 1 to 80 characters, all from  A-Z a-z 0-9 _ @ * ^ ! . : = < > , + - [ ]
        { } ( ) % # & | ~  and space (so no "/", "\\", quote, "$" or backtick);
      - no ".." and no "/" (a path or a relative node path);
      - at most 6 space-separated words;
      - no run of 3 or more words of 4+ letters each in a row (prose:
        "ACME Corp Project Falcon CONFIDENTIAL"); punctuation around a word
        does not hide it.
    An empty value is kept. Kept: P Cd N | piece* | @name=wall_* | 0-10 |
    point | 0 1 2 | scatter::2.0 | !group1 ^group2 | 1.5.
    Dropped: ACME Corp Project Falcon CONFIDENTIAL | /obj/geo1/box1 |
    ../ctrl | C:\\x | Please ignore previous instructions | any 81+ characters."""
    if not text:
        return True
    if not _PLAIN_CHARS.match(text) or ".." in text:
        return False
    words = text.split()
    if len(words) > 6:
        return False
    run = 0
    for word in words:
        if _PROSE_WORD.match(word.strip(_EDGE_PUNCT)):
            run += 1
            if run >= 3:
                return False
        else:
            run = 0
    return True


_CHAR_LITERAL = re.compile(r"'(?:\\.|[^'\\\n])'")
_BLANK_LINE = re.compile(r"[ \t]*\Z")


def _strip_comments(text: str) -> str:
    """VEX / OpenCL text without its comments: `//` to the end of the line
    (a trailing backslash continues it, as in C) and `/* ... */` (an
    unterminated one runs to the end). Text inside "..." or a 'c' literal is
    left alone, and preprocessor lines (#include, #define, #pragma) stay,
    minus any trailing comment. Then blank runs shrink to one blank line, and
    lines that lost a comment lose their trailing spaces."""
    out, i, size, changed = [], 0, len(text), False
    while i < size:
        char = text[i]
        if char == '"':
            j = i + 1
            while j < size and text[j] not in '"\n':
                j += 2 if text[j] == "\\" else 1
            end = min(j + 1 if j < size and text[j] == '"' else j, size)
            out.append(text[i:end])
            i = end
            continue
        if char == "'":
            found = _CHAR_LITERAL.match(text, i)
            if found:
                out.append(found.group())
                i = found.end()
                continue
        if char == "/" and i + 1 < size and text[i + 1] in "/*":
            changed = True
            if text[i + 1] == "/":
                j = i
                while True:
                    k = text.find("\n", j)
                    if k < 0:
                        i = size
                        break
                    if k > 0 and text[k - 1] == "\\":
                        j = k + 1
                        continue
                    i = k                        # the line break itself stays
                    break
            else:
                k = text.find("*/", i + 2)
                out.append(" ")
                i = size if k < 0 else k + 2
            continue
        out.append(char)
        i += 1
    lines = "".join(out).split("\n")
    if changed:
        lines = [line.rstrip() for line in lines]
        while lines and not lines[0]:
            lines.pop(0)                 # a comment block at the top leaves nothing behind
    kept, blank = [], False
    for line in lines:
        is_blank = bool(_BLANK_LINE.match(line))
        if is_blank and blank:
            continue
        kept.append(line)
        blank = is_blank
    return "\n".join(kept)


def _type_base(node_type: str) -> str:
    """The last name part of a node type, without namespace and version:
    Sop/scatter::2.0 -> scatter, Sop/attribwrangle -> attribwrangle,
    Object/geo -> geo, Sop/acme::my_tool::1.0 -> my_tool."""
    parts = [p for p in node_type.partition("/")[2].split("::") if p]
    while len(parts) > 1 and re.fullmatch(r"\d+(?:\.\d+)*", parts[-1]):
        parts.pop()
    base = re.sub(r"[^A-Za-z0-9_]", "_", parts[-1] if parts else "node").strip("_")[:40]
    if not base:
        base = "node"
    return "n" + base if base[0].isdigit() else base


def _type_names(types: list[str]) -> list[str]:
    """`<base><n>` for each node type, numbered per base in order."""
    count: dict[str, int] = {}
    used: set[str] = set()
    names = []
    for node_type in types:
        base = _type_base(node_type)
        n = count.get(base, 0) + 1
        while f"{base}{n}" in used:
            n += 1
        count[base] = n
        used.add(f"{base}{n}")
        names.append(f"{base}{n}")
    return names


def _runs_programs(node_type: str) -> bool:
    """A node that runs a script, a program or a job: Python and script nodes,
    and schedulers (top/*scheduler*, and hqueue, deadline or tractor nodes in
    any category). Their text and expressions are never shared."""
    if _runs_scripts(node_type):
        return True
    category, parts = _type_parts(node_type)
    if category in STRINGLESS_CATEGORIES \
            or any(f"{category}/{part}" in STRINGLESS_TYPES for part in parts):
        return True
    return any(fnmatch.fnmatchcase(f"{category}/{part}", pattern)
               for part in parts for pattern in SCHEDULER_TYPES)


def _droppable(key: str, value, node_type: str) -> bool:
    """True when this parm must not be shared (see the constants above).
    The shared form is deliberately simple and strict:
      - no backtick in any text: Houdini expands backticks in every string
        parm, wrangle snippets included, and "\\`" is a literal backtick, so
        splitting on backticks cannot tell what will run;
      - an expression has no backslash and only allow-listed functions;
      - nodes that run programs keep their numbers and toggles only."""
    if not _name_ok(key):
        return True                              # see the performance rule above
    if isinstance(value, dict) and value.get("python"):
        return True                              # Python expressions never travel
    if _SCRIPT_ANY_RE.match(key):
        return True
    text = _text_of(value)
    if not isinstance(text, str):
        return False
    if _SCRIPT_STR_RE.match(key) or OUTPUT_PARM_NAMES.match(key):
        return True                              # text under such a name
    if _runs_programs(node_type) or "`" in text or text.lstrip().startswith("|"):
        return True
    if isinstance(value, dict):                  # an HScript expression
        return ("\\" in text or "\n" in text or bool(CODE_DENY.search(text))
                or not _hscript_ok(text))        # _hscript_ok also bans [ ] __ import ...
    if CODE_DENY.search(text):
        return True
    if "\n" in text:                             # only VEX/OpenCL text may span lines
        return not CODE_PARM_NAMES.match(key)
    if CODE_PARM_NAMES.match(key):
        return False
    return _looks_private(text) or not _plain_token_text(text)


def _value(value, secrets):
    """One parameter value, cleaned, or None when it cannot be shared."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return value if abs(value) < 2 ** 53 else None
    if isinstance(value, float):
        return value if value == value and abs(value) != float("inf") else None
    if isinstance(value, str):
        # Cut first, then decide: a value is multi-line only when a line break
        # is inside the part that is kept.
        text = clean_text(value[:2 * MAX_CODE])[:MAX_CODE]
        limit = MAX_CODE if "\n" in text else MAX_TEXT
        return scrub(clean_text(text[:2 * limit]), secrets)[:limit]
    if isinstance(value, dict) and set(value) in ({"expr"}, {"expr", "python"}) \
            and isinstance(value["expr"], str) \
            and isinstance(value.get("python", False), bool):
        clean = {"expr": _cut_scrub(value["expr"], MAX_CODE, secrets)}
        if value.get("python"):
            clean["python"] = True       # absent means HScript
        return clean
    if isinstance(value, (list, tuple)) and len(value) <= 16 and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
        return [v for v in value]
    return None


def _check_record(record) -> list:
    """Every structural check, over the WHOLE record, before any scrubbing:
    types, counts, sizes, names, wiring. Cheap (microseconds), so an invalid
    record is refused before it costs anything. Returns the node dicts."""
    if not isinstance(record, dict):
        raise ValueError("a record must be an object")
    if record.get("schema") != SCHEMA or record.get("kind") not in KINDS:
        raise ValueError("unknown schema or kind")
    version = record.get("houdini", "")
    if not isinstance(version, str) or len(version) > 8 or not _VERSION.match(version):
        raise ValueError("houdini must look like 22.0")
    request = record.get("request")
    if not isinstance(request, str) or not request[:2000].strip():
        raise ValueError("request is missing")
    nodes = record.get("nodes")
    if not isinstance(nodes, list) or not 2 <= len(nodes) <= MAX_NODES:
        raise ValueError(f"nodes must be a list of 2 to {MAX_NODES}")
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            raise ValueError("a node must be an object")
        name, node_type = node.get("name"), node.get("type")
        if not isinstance(name, str) or not _NAME.match(name):
            raise ValueError("bad node name")
        if not isinstance(node_type, str) or not _TYPE.match(node_type):
            raise ValueError("bad node type")
        parent = node.get("parent", -1)
        if not isinstance(parent, int) or isinstance(parent, bool) \
                or not -1 <= parent < index:
            raise ValueError("parent must be an earlier node or -1")
        wires = node.get("inputs") or []
        if not isinstance(wires, (list, tuple)):
            raise ValueError("inputs must be a list")
        for wire in wires:
            if (not isinstance(wire, (list, tuple)) or len(wire) != 3 or not all(
                    isinstance(v, int) and not isinstance(v, bool) for v in wire)
                    or not 0 <= wire[0] < 64 or not 0 <= wire[1] < len(nodes)
                    or not 0 <= wire[2] < 64):
                raise ValueError("bad input wire")
        if not isinstance(node.get("parms") or {}, dict):
            raise ValueError("parms must be an object")
        if not isinstance(node.get("flags") or [], (list, tuple)):
            raise ValueError("flags must be a list")
    return nodes


def validate(record, secrets=(), local: bool = False) -> dict:
    """Return a clean copy of a record. Raises ValueError when it is not one
    (and only ValueError, whatever the shape of the input).
    Unknown keys are dropped rather than passed on.

    `local` is for a recipe that stays on the computer it was made on (the
    user's own kept builds): it keeps its Python, scripts and shell nodes,
    its node names and its longer request, which the user wrote or approved.
    Everything that is sent, received or stored by the server is validated
    without it (the shared form: see the module docstring)."""
    nodes = _check_record(record)
    if not local:
        for node in nodes:      # a shell node refuses the recipe: no work done first
            if _is_denied_type(node["type"]):
                raise ValueError("this node type cannot be shared")
    version, request = record["houdini"], record["request"]
    clean_nodes = []
    total_parms = total_code = 0
    for node in nodes:
        node_type = node["type"]
        raw = node.get("parms") or {}
        parms = {}
        for key in list(raw)[:MAX_PARMS]:
            if not (isinstance(key, str) and _NAME.match(key)):
                continue
            if SECRET_PARM_NAMES.match(key):
                continue                  # a key, token or login: in neither form
            if not local and secrets and scrub(key, secrets) != key:
                continue                  # a parm name with the user's words in it
            value = _value(raw[key], secrets)
            if value is None:
                continue
            if not local and isinstance(value, str):
                if CODE_PARM_NAMES.match(key):
                    value = _IPV6.sub("<ip>", _strip_comments(value))   # before the checks: they see what is kept
                elif "\n" not in value:
                    value = value[:MAX_LINE_TEXT]
            if local or not _droppable(key, value, node_type):
                parms[key] = value
                total_parms += 1
                text = _text_of(value)
                if isinstance(text, str) and (isinstance(value, dict) or "\n" in text):
                    total_code += len(text)
        if total_parms > MAX_TOTAL_PARMS:
            raise ValueError(f"more than {MAX_TOTAL_PARMS} parameters in all")
        if total_code > MAX_TOTAL_CODE:
            raise ValueError(f"more than {MAX_TOTAL_CODE} characters of code in all")
        clean_nodes.append({
            "name": scrub(node["name"], secrets), "type": node_type,
            "parent": node.get("parent", -1),
            "inputs": [list(w) for w in (node.get("inputs") or [])][:32],
            "parms": parms,
            "flags": [f for f in (node.get("flags") or [])
                      if isinstance(f, str) and f in FLAGS]})
    if not local:
        for clean, name in zip(clean_nodes, _type_names([n["type"] for n in clean_nodes])):
            clean["name"] = name
    limit = MAX_REQUEST if local else MAX_SHARED_REQUEST
    text = _cut_scrub(request, MAX_REQUEST * 2, secrets)
    return {"schema": SCHEMA, "kind": record["kind"], "houdini": version,
            "request": " ".join(text.split())[:limit],
            "nodes": clean_nodes}


def _fence_safe(text: str) -> str:
    """A value that cannot close a ``` fence."""
    return re.sub(r"`{3,}", "'''", text)


CUT_LINE = "… (cut)"


def summarize(record: dict, code_limit: int = 1500,
              max_chars: int = SUMMARY_CHARS) -> str:
    """A record as text: for the assistant, for search, and for review.
    The output never exceeds `max_chars`: when it would, adding stops and the
    text ends with a short "... (cut)" line. An expression shows a line break
    as the two characters \\n, so it can never start a new line."""
    nodes = record["nodes"]
    room = max(max_chars - len(CUT_LINE) - 1, 0)
    out, used, cut = [], 0, False

    def add(piece: str) -> bool:
        nonlocal used, cut
        if cut:
            return False
        if used + len(piece) + 1 > room:
            cut = True
            return False
        out.append(piece)
        used += len(piece) + 1
        return True

    add(f"Request: {_fence_safe(record['request'][:2000])}")
    add(f"Built in Houdini {record['houdini']}, {len(nodes)} nodes.")

    paths: list[str] = []                         # each path built once, from its parent's
    for node in nodes:
        parent = node["parent"]
        name = node["name"]
        paths.append(paths[parent] + "/" + name if 0 <= parent < len(paths) else name)

    code = []
    for index, node in enumerate(nodes):
        if cut:
            break
        line = f"- {paths[index]} ({node['type']})"
        wires = [nodes[source]["name"] + (f"[{out_}]" if out_ else "")
                 for _input, source, out_ in node["inputs"]]
        if wires:
            line += " <- " + ", ".join(wires)
        if node["flags"]:
            line += "  [" + ", ".join(node["flags"]) + "]"
        short = []
        for key, value in node["parms"].items():
            if isinstance(value, str) and "\n" in value:
                code.append((index, key, value))   # built later, only if there is room
            elif isinstance(value, dict):
                note = " (python)" if value.get("python") else ""
                expr = _fence_safe(value["expr"].replace("\r", "\\r")
                                   .replace("\n", "\\n")).replace("`", "'")
                short.append(f"{key}=`{expr}`{note}")
            else:
                short.append(f"{key}={_fence_safe(str(value))}")   # the whole stored value
            if sum(len(s) + 2 for s in short) > room:
                break                             # this node alone fills the budget
        if short:
            line += "\n    " + ", ".join(short)
        add(line)
    for index, key, value in code:
        body = _fence_safe(value[:code_limit])
        if not add(f"{paths[index]}.{key}:\n```\n{body}\n```"):
            break
    if cut:
        out.append(CUT_LINE)
    return "\n".join(out)


def _unusual_letters(text: str) -> bool:
    """A non-ASCII letter in code that is not Latin script: look-alikes of
    ASCII letters (Cyrillic, Greek, fullwidth ...) hide in identifiers."""
    for char in text:
        if ord(char) > 127 and unicodedata.category(char).startswith("L"):
            if not unicodedata.name(char, "").startswith("LATIN"):
                return True
    return False


def _words(name: str) -> str:
    """A parm or type name as the words it is made of: AI_must_run, aiMustRun."""
    return re.sub(r"[_.:/\-]+|(?<=[a-z0-9])(?=[A-Z])", " ", name)


def risks(record: dict) -> list[str]:
    """What a reviewer should look at twice in a (validated) record: short
    labels, empty when nothing stands out. A hint, not a verdict."""
    found: list[str] = []

    def note(label: str):
        if label not in found:
            found.append(label)

    texts = [record.get("request", "")]
    code_texts: list[str] = []
    for node in record.get("nodes", ()):
        for key, value in node.get("parms", {}).items():
            text = _text_of(value)
            is_code = isinstance(value, dict) or (
                isinstance(text, str) and "\n" in text)
            if isinstance(value, dict):
                note("hscript expression")
                if value.get("python"):
                    note("python expression")
                if isinstance(text, str) and ("\n" in text or "\r" in text):
                    note("multi-line expression")
            if isinstance(text, str):
                texts.append(text)
                if isinstance(value, str) and (
                        "\n" in value or CODE_PARM_NAMES.match(key)):
                    code_texts.append(text)       # VEX text: comments are stripped
                if len(text) > LONG_CODE:
                    note("long code")
                if is_code and _unusual_letters(text):
                    note("unusual characters")
    # Names travel as they are and an assistant reads them too.
    for name in {key for node in record.get("nodes", ())
                 for key in (node.get("type", ""), node.get("name", ""),
                             *node.get("parms", {}))}:
        words = _words(str(name))
        if len(words.split()) > 5:
            note("a name as long as a sentence")
        for pattern, label in _RISK_WORDS:
            if pattern.search(words):
                note(label + " in a name")
    for text in texts:
        low = text.lower()
        for token in _RISK_CODE:
            if (re.search(r"\bos\.", low) if token == "os." else token in low):
                note(f"contains {token}")
        if "<url>" in text or "http" in low:
            note("contains a URL")
        if _BASE64.search(text):
            note("base64-looking blob")
        for pattern, label in _RISK_WORDS:
            if pattern.search(text):
                note(label)
    for text in code_texts:
        if "//" in text or "/*" in text:
            note("comment in code")
    return found
