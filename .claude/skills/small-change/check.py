#!/usr/bin/env python3
"""A tripwire that says whether a change is small enough for the fast path.

It catches honest mistakes. It can't prove a change is safe, so the independent review still decides.

Usage (always the copy on main, so a change can't rewrite the check that judges it):
    d=$(mktemp -d) && git fetch origin \
        && git show refs/remotes/origin/main:.claude/skills/small-change/check.py > "$d/check.py" \
        && python3 -I "$d/check.py" [COMMIT]

It compares one commit (HEAD unless you name another) with origin/main and nothing else, and prints which two
it compared. The first line it prints is the answer:
    SMALL                    exit 0  small, and this project lets small changes go live by themselves
    SMALL, NOT SWITCHED ON   exit 3  small, but this project's map says no: the owner's yes is needed
    NOT SMALL                exit 1  every reason follows; the owner's yes is needed
Anything else, including no output, is a failure and means NOT SMALL (exit 2).

The limits and the switch come from .claude/project-map.md as it is on origin/main, so a change can't loosen
them. In the map's json block, "fast_files" maps each exact file to the names of the lists in it whose phrases
may change, for example {"app/openers.py": ["OPENERS"]}. With names, only the text of phrases already in those
lists may change, and nothing else that runs (Python files only; comments and layout may change). A new phrase
must be one short line of ordinary characters. With no names ([]), the whole file is allowed and only the word
list below guards it, which is much weaker. "tests" lists patterns for test files. A Python test file may only
gain imports, new test classes and new plain test methods; any other test file can only be added, not edited.
The check doesn't read what a new test does or what a new phrase says: the reviewer does. Use one json block
in the map, with each key once.

test_check.py beside this file isn't run by GitHub. Run it by hand after any change here.
"""
import ast
import fnmatch
import json
import os
import re
import subprocess
import sys
import unicodedata

MAP = ".claude/project-map.md"
BASE = "refs/remotes/origin/main"
# Never small, in any project, whatever its map says: this path's own rules, automation, settings, packages,
# database files and anything about money or access.
ALWAYS = [".claude/*", "*AGENTS.md", "*CLAUDE.md", ".github/*", "*Dockerfile*", "*render.yaml", "*railway.toml",
          "*requirements*.txt", "*constraints*.txt", "*package.json", "*package-lock.json", "*.sql", "*supabase/*",
          "*.env*", "*.pem", "*.key", "*migration*", "*schema*",
          "*pyproject.toml", "*.lock", "*lock.yaml", "*procfile*", "*vercel.json", "*netlify.toml", "*railway.json",
          "*docker-compose*", "*.config.*", "*middleware*", "*pay*", "*billing*", "*wallet*", "*credit*", "*auth*",
          "*secur*", "*login*", "*permission*", "*admin*", "*session*", "*webhook*", "*cron*", "*.sh", "*.yml",
          "*.yaml", "*.toml", "*.gitattributes", "*.gitmodules", "*prompt*", "*.pth", "*conftest*", "*sitecustomize*"]
WORDS = (r"stripe|pay|paid|payouts?|payments?|refunds?|refunded|charg(?:e|es|ed|ing)|credits?|billing|wallets?|"
         r"invoices?|top_?ups?|purchases?|pricing|rates?|card_?numbers?|cvv|"
         r"passwords?|passwd|secrets?|tokens?|cookies?|cors|(?:is_)?admins?|pin|prices?|amounts?|balances?|"
         r"api_?keys?|(?!authors?(?![a-z]))auth\w*|log_?in|sign_?in|otp|permissions?|roles?|grants?|"
         r"twilio|telegram|sms|emails?|dial|redirect|send\w*|"
         r"delete|drop|truncate|remove\w*|unlink|rmtree|eval|exec|pickle|subprocess|popen|shutil|system|"
         r"import|importlib|require|getattr|setattr|environ|getenv|env|open|https?|httpx|urllib|fetch|socket|"
         r"verify|scrub\w*")
# Letters only on each side, so SECRET_KEY and stripe_id count and "discard" doesn't.
RISKY = re.compile(rf"(?<![a-z])(?:{WORDS})(?![a-z])", re.I)
SKIPS = re.compile(r"\bskip(?:If|Unless|Test|if)?\b|\bxfail\b|\.only\(|\btodo\(|\bexit\b|_exit\b|SystemExit|"
                   r"load_tests|TestSuite|TestCase\s*\.|unittest\s*\.\s*\w+\s*=|sys\s*\.\s*modules|\bmain\s*=", re.I)


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, check=True).stdout.decode("utf-8")


def always(path):
    return next((p for p in ALWAYS if fnmatch.fnmatchcase(path.lower(), p.lower())), None)


def is_test(path, globs):
    """Exact letters, and * never crosses a folder, so tests/x/hidden.py isn't a test under tests/test_*.py."""
    return any(re.fullmatch("".join("[^/]*" if c == "*" else re.escape(c) for c in g), path) for g in globs)


def words(line):
    """Risky words in a line, with paymentIntent read as payment_Intent."""
    return {m.group(0).lower() for m in RISKY.finditer(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", line))}


def show(commit, path):
    try:
        return git("show", f"{commit}:{path}")
    except subprocess.CalledProcessError:
        return ""


def wording_only(old, new, names):
    """True if the two versions are the same program once the phrases in the named lists are blanked."""
    def blanked(source):
        tree = ast.parse(source)
        for node in tree.body:
            target = node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None
            if isinstance(target, ast.Name) and target.id in names and isinstance(node.value, (ast.Tuple, ast.List)):
                for item in node.value.elts:
                    if isinstance(item, ast.Constant) and isinstance(item.value, str):
                        phrases.append(item.value)
                        item.value = ""
        return ast.dump(tree)
    phrases = []
    for source in (old, new):  # Python reads the file through its coding line; ast.parse of text ignores it
        cookie = re.search(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)", "\n".join(source.split("\n")[:2]), re.M)
        if source.startswith("\ufeff") or cookie and cookie.group(1).lower().replace("_", "-") != "utf-8":
            return False
    was = blanked(old)
    before = set(phrases)
    del phrases[:]
    if was != blanked(new):
        return False
    # a new phrase is one short spoken line: no quote marks, line breaks or characters nobody can see
    return all(0 < len(p) <= 120 and '"' not in p and p.isprintable() and p == p.strip()
               and not any(unicodedata.category(c) in ("Cf", "Co", "Cn", "Zl", "Zp") for c in p)
               for p in phrases if p not in before)


def only_new_tests(old, new):
    """None if a Python test file only gained imports, new test classes and new test methods. Otherwise why not."""
    def quiet(fn):  # nothing that runs when the file is loaded: no decorators, annotations or computed defaults
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return False
        a = fn.args
        every = a.posonlyargs + a.args + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]
        return (not fn.decorator_list and fn.returns is None
                and not getattr(fn, "type_params", None) and not any(x.annotation for x in every)
                and all(d is None or isinstance(d, ast.Constant) for d in a.defaults + a.kw_defaults))

    def plain(body):  # a new class may hold only functions, a docstring and pass
        return all(isinstance(n, ast.Pass) or quiet(n)
                   or isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) for n in body)

    def bound(body):  # every name the top of the file already gives a meaning to
        out = set()
        for n in body:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                out |= {(a.asname or a.name).split(".")[0] for a in n.names}
            elif hasattr(n, "name"):
                out.add(n.name)
            else:
                out |= {t.id for t in ast.walk(n) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)}
        return out
    runs = [ast.dump(ast.parse(t).body[0]) for t in (
        'if __name__ == "__main__":\n unittest.main()', 'if __name__ == "__main__":\n unittest.main(verbosity=2)')]
    old_body, new_body = ast.parse(old).body, ast.parse(new).body
    taken = bound(old_body) | {"unittest"}
    i = 0
    for node in new_body:
        same = i < len(old_body) and ast.dump(old_body[i]) == ast.dump(node)
        if same:
            i += 1
        elif i < len(old_body) and isinstance(node, ast.ClassDef) and isinstance(old_body[i], ast.ClassDef) \
                and node.name == old_body[i].name:
            was, j = old_body[i], 0
            if ast.dump(ast.ClassDef(**{**vars(node), "body": []})) != ast.dump(ast.ClassDef(**{**vars(was), "body": []})):
                return f"changes the class {node.name}"
            names = {n.name for n in was.body if hasattr(n, "name")}
            for part in node.body:
                if j < len(was.body) and ast.dump(was.body[j]) == ast.dump(part):
                    j += 1
                elif quiet(part) and part.name.startswith("test_") and part.name not in names:
                    names.add(part.name)
                else:
                    return f"changes {node.name} in a way other than adding a test"
            if j < len(was.body):
                return f"removes or reorders part of {node.name}"
            i += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)) and all(a.name != "*" for a in node.names) \
                and not bound([node]) & (taken - ({"unittest"} if not old_body else set())):
            taken |= bound([node])  # an import may not give a new meaning to a name the file already uses
        elif isinstance(node, ast.ClassDef) and node.name not in taken and not node.decorator_list \
                and not node.keywords and plain(node.body):
            taken.add(node.name)
        elif not old_body and (ast.dump(node) in runs or isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
            pass
        else:
            return f"adds something other than an import or a new test class at line {node.lineno}"
    return None if i == len(old_body) else "removes or reorders part of the file"


def judge(base, head, limits):
    why = []
    fast, tests = limits["fast_files"], limits["tests"]
    if not (isinstance(fast, dict) and all(isinstance(v, list) and all(isinstance(n, str) for n in v) for v in fast.values())
            and isinstance(tests, list) and all(isinstance(t, str) for t in tests)):
        raise ValueError("the map's fast_files must be {file: [names]} and its tests a list of patterns")
    if not all(type(limits[k]) is int and limits[k] > 0 for k in ("max_lines", "max_files")):
        raise ValueError("the map's max_lines and max_files must be whole numbers above 0")
    if subprocess.run(["git", "merge-base", "--is-ancestor", base, head], capture_output=True).returncode:
        why.append("the branch isn't up to date with main (or this copy of the repository is too shallow to tell)")
    bad = [f for f in fast if re.search(r"[*?\[]", f)]
    if bad:
        why.append(f"the map's fast list must be exact file names, not patterns: {', '.join(bad)}")
    lines = files = 0
    raw = git("diff", "--raw", "--no-renames", "--abbrev=40", "-z", base, head).split("\0")
    for info, path in zip(raw[0::2], raw[1::2]):
        old, new, _, _, status = info.lstrip(":").split()
        if status == "D":
            why.append(f"deletes {path}")
        elif new not in ("100644", "100755") or (status == "M" and old != new):
            why.append(f"changes the type or permissions of {path}")
        test = is_test(path, tests)
        rule = None if test else always(path)
        if rule:
            why.append(f"{path} always needs the owner's yes ({rule})")
        elif not test and path not in fast:
            why.append(f"{path} isn't on the project map's list for the fast path")
        elif not test and status == "A":
            why.append(f"{path} is a new file")
        body = git("diff", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color", "--unified=0", base, head, "--", path)
        if re.search(r"^Binary files ", body, re.M):
            why.append(f"{path} isn't text")
        changed = [line for line in body.partition("\n@@")[2].split("\n") if line[:1] in ("+", "-")]
        if not changed:
            why.append(f"no readable changes in {path}")
        if any(line[0] == "+" and re.search(r"[\x00-\x08\x0b-\x1f\x7f]", line) for line in changed):
            why.append(f"{path} adds hidden control characters")
        if test:  # not counted, but the reviewer still reads these
            if any(line[0] == "+" and SKIPS.search(line) for line in changed):
                why.append(f"{path} may skip or switch off a test")
            if any(line[0] == "-" and line[1:].strip() for line in changed):
                why.append(f"{path} removes or rewrites part of a test")
            elif not path.endswith(".py") and status == "M":
                why.append(f"{path}: only Python test files can be extended here; put the new test in a new file")
            elif path.endswith(".py") and status != "D":
                problem = only_new_tests(show(base, path), show(head, path))
                if problem:
                    why.append(f"{path} {problem}")
            continue
        files += 1
        lines += sum(1 + len(line) // 100 for line in changed)
        names = fast.get(path)
        if names and status == "M":  # wording only: the strongest rule, so the word list isn't needed
            if not path.endswith(".py"):
                why.append(f"{path}: named lists are only understood in Python files")
            elif not wording_only(show(base, path), show(head, path), names):
                why.append(f"{path} changes more than the wording of phrases already in {', '.join(names)}, or a new phrase isn't one short plain line")
            continue
        found = sorted(set().union(*map(words, changed)))
        if found:
            why.append(f"{path} has sensitive words in the changed lines: {', '.join(found)}")
        if any("__" in line for line in changed):
            why.append(f"{path} uses a double-underscore name in the changed lines")
        if any(line[0] == "+" and not line.isascii() for line in changed):
            why.append(f"{path} adds characters outside plain English letters, which can hide a word")
    if not files:
        why.append("nothing but tests changed, or nothing at all: no fast path needed")
    if lines > limits["max_lines"]:
        why.append(f"{lines} changed lines, limit {limits['max_lines']}")
    if files > limits["max_files"]:
        why.append(f"{files} files, limit {limits['max_files']}")
    return why, lines, files


def main(argv):
    if len(argv) > 1 or any(a.startswith("-") for a in argv):
        raise ValueError("takes at most one commit: it always compares with origin/main")
    head = git("rev-parse", "--verify", (argv[0] if argv else "HEAD") + "^{commit}").strip()
    os.chdir(git("rev-parse", "--show-toplevel").strip())
    if not argv and git("status", "--porcelain", "--untracked-files=no").strip():
        print("NOT SMALL\n- there are changes that aren't committed")
        return 1
    text = git("show", f"{BASE}:{MAP}")
    limits = json.loads(re.search(r"```json\n(.*?)\n```", text, re.S).group(1))
    switch = re.findall(r"^\*\*Goes live by itself: (\w+)\.\*\*", text, re.M)
    if len(switch) != 1 or "Goes live by itself: yes" in text.replace(f"**Goes live by itself: {switch[0]}.**", "", 1):
        raise ValueError("the map must say \"**Goes live by itself: yes.**\" or \"...no.**\" once, at the start of a line")
    on = switch[0] == "yes"
    why, lines, files = judge(BASE, head, limits)
    print("NOT SMALL" if why else "SMALL" if on else "SMALL, NOT SWITCHED ON")
    for reason in why:
        print("-", reason)
    print(f"{lines} changed lines in {files} files, tests not counted")
    print(f"Checked: {git('rev-parse', BASE).strip()}..{head}")
    if not why and not on:
        print("This project's map doesn't say \"Goes live by itself: yes\", so ask the owner before merging.")
    return 1 if why else 0 if on else 3


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as error:  # any doubt means the owner's yes
        print(f"NOT SMALL\n- the check itself failed: {type(error).__name__}: {error}")
        sys.exit(2)
