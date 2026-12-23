"""Tests for check.py. Run: python3 .claude/skills/small-change/test_check.py  (prints one line per case; exit 1 if any is BAD)."""
import os, pathlib, subprocess, sys, tempfile
C = str(pathlib.Path(__file__).with_name('check.py').resolve())
LIMITS = '```json\n{"max_lines":10,"max_files":2,"tests":["tests/test_*.py","tests/*.test.cjs"],"fast_files":{"app/a.py":[],"app/b.py":[],"app/c.py":[],"app/pay.py":[],"app/new.py":[],"app/é b.py":[],"app/system-prompt.md":[],"app/say.py":["PHRASES"],"app/say.js":["PHRASES"]}}\n```\n'
ON, OFF = '**Goes live by itself: yes.** x\n' + LIMITS, '**Goes live by itself: no.** x\n' + LIMITS
bad = 0
SAY = 'import random\nPHRASES = (\n    "Let me look.",\n    "One moment.",\n)\nRULE = "Say exactly one phrase."\ndef pick():\n    return random.choice(PHRASES)\n'
TEST = 'import unittest\nclass A(unittest.TestCase):\n    def test_one(self):\n        self.assertTrue(1)\nif __name__ == "__main__":\n    unittest.main()\n'
def sh(d, *a): return subprocess.run(a, cwd=d, capture_output=True, text=True)
def case(name, want, edit, sub='.', commit=True, map=ON, behind=False, args=(), stale=False):
    global bad
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d); sh(d, 'git', 'init', '-qb', 'main'); sh(d, 'git', 'config', 'user.email', 'nobody'); sh(d, 'git', 'config', 'user.name', 'a')
        (p/'app').mkdir(); (p/'tests').mkdir(); (p/'.claude').mkdir()
        if map: (p/'.claude/project-map.md').write_text(map)
        (p/'app/a.py').write_text('x=1\n-- old\ny=2\n'); (p/'app/b.py').write_text('b=1\nclean=scrub(1)\n'); (p/'app/c.py').write_text('c=1\n'); (p/'app/pay.py').write_text('p=1\n'); (p/'app/say.py').write_text(SAY); (p/'app/say.js').write_text('PHRASES = ["a"]\n'); (p/'tests/test_a.py').write_text(TEST); (p/'tests/old.test.cjs').write_text('test(1)\n')
        sh(d, 'git', 'add', '-A'); sh(d, 'git', 'commit', '-qm', '0'); sh(d, 'git', 'update-ref', 'refs/remotes/origin/main', 'HEAD'); sh(d, 'git', 'switch', '-qc', 'w')
        edit(p)
        if commit: sh(d, 'git', 'add', '-A'); sh(d, 'git', 'commit', '-qm', '1')
        if stale: (p/'app/c.py').write_text('c=2\n'); sh(d, 'git', 'commit', '-qam', '2'); sh(d, 'git', 'update-ref', 'refs/remotes/origin/main', 'HEAD~1')  # a trick: main "moved" onto the big commit
        if behind: sh(d, 'git', 'switch', '-q', 'main'); (p/'z').write_text('z'); sh(d, 'git', 'add', '-A'); sh(d, 'git', 'commit', '-qm', 'z'); sh(d, 'git', 'update-ref', 'refs/remotes/origin/main', 'HEAD'); sh(d, 'git', 'switch', '-q', 'w')
        r = sh(p/sub, sys.executable, C, *args); got = r.stdout.split('\n')[0]
        ok = got == want and r.returncode == {'SMALL': 0, 'SMALL, NOT SWITCHED ON': 3}.get(want, r.returncode or -1) and r.returncode != 0 or (want == 'SMALL' and got == want and r.returncode == 0)
        bad += not ok
        print('ok ' if ok else 'BAD', name, '|', r.stdout.replace('\n', ' / ')[:170], r.stderr[:100])
W = lambda f, t: lambda p: (p/f).write_text(t)
B = lambda t: W('app/b.py', 'b=1\nclean=scrub(1)\n' + t)   # add lines to a file on the fast list
T = lambda t: lambda p: (B('k=2\n')(p), W('tests/test_a.py', TEST.replace('if __name__', t + 'if __name__'))(p))   # a small change plus additions to a test
S = lambda a, b: W('app/say.py', SAY.replace(a, b))   # a change to the file whose PHRASES list is named in the map
F, N = 'NOT SMALL', 'SMALL, NOT SWITCHED ON'

# the path works
case('one line', 'SMALL', W('app/a.py', 'x=2\n-- old\ny=2\n'))
case('from a subfolder', 'SMALL', W('app/a.py', 'x=2\n-- old\ny=2\n'), sub='app')
case('with a new test class', 'SMALL', T('class B(unittest.TestCase):\n    def test_two(self):\n        self.assertTrue(2)\n' ))
case('with a new test method', 'SMALL', lambda p: (B('k=2\n')(p), W('tests/test_a.py', TEST.replace('if __name__', '    def test_two(self):\n        self.assertTrue(2)\nif __name__'))(p)))
case('with a new test file', 'SMALL', lambda p: (B('k=2\n')(p), W('tests/test_new.py', TEST)(p)))
case('harmless words', 'SMALL', B('author="x"; discard=2; timeout=3; minutes=4\n'))
case('odd file name', F, W('app/é b.py', 'b=2\n'))   # a new file
# the switch
case('map says no', N, B('k=2\n'), map=OFF)
case('map says no, risky', F, B('STRIPE_KEY=1\n'), map=OFF)
case('yes not at line start', F, B('k=2\n'), map='Not **Goes live by itself: yes.**\n' + LIMITS)
case('no map', F, B('k=2\n'), map=None)
case('map with patterns', F, B('k=2\n'), map=ON.replace('"app/c.py"', '"app/*.py"'))
case('map with a plain list', F, B('k=2\n'), map=ON.replace('{"app/a.py":[],', '["app/b.py"],"x":{'))
case('map says yes and no', F, B('k=2\n'), map=OFF + '<!--\n**Goes live by itself: yes.**\n-->\n')
# the range can't be chosen
case('two commits given', F, B('k=2\n'), args=('HEAD~1', 'HEAD'))
case('one commit given', 'SMALL', B('k=2\n'), args=('HEAD',))
case('old --map option', F, B('k=2\n'), args=('--map', '.claude/project-map.md'))
case('behind main', F, B('k=2\n'), behind=True)
case('not committed', F, B('k=2\n'), commit=False)
case('nothing', F, lambda p: None)
# size and kind
case('too long', F, B('k=1\n' * 30))
case('long lines', F, B(''.join(f'k{i}="{"x" * 190}"\n' for i in range(6))))
case('one huge line', F, B('k="' + 'x' * 20000 + '"\n'))
case('too many files', F, lambda p: [(p/f'app/{n}.py').write_text('k=3\n') for n in 'abc'])
case('deletes a file', F, lambda p: os.remove(p/'app/b.py'))
case('counts a removed line starting --', F, W('app/a.py', 'x=1\ny=2\n' + 'z=1\n' * 10))
case('new file on the list', F, W('app/new.py', 'n=1\n'))
case('capital twin of a listed file', F, W('app/B.py', 'n=1\n'))
case('not on the list', F, W('app/z.py', 'z=2\n'))
case('symlink', F, lambda p: os.symlink('/etc/passwd', p/'app/l'))
case('made executable', F, lambda p: os.chmod(p/'app/b.py', 0o755))
case('binary', F, lambda p: (p/'app/i.png').write_bytes(b'\0\1' * 50))
case('gitattributes', F, lambda p: (W('.gitattributes', '*.py -diff\n')(p), B('stripe\n')(p)))
# protected files
case('protected name', F, W('app/pay.py', 'p=2\n'))
case('its own rules', F, W('.claude/project-map.md', ON.replace('10', '9999')))
case('switches itself on', F, W('.claude/project-map.md', ON), map=OFF)
case('workflow', F, lambda p: ((p/'.github').mkdir(), W('.github/t.yml', 'a')(p)))
case('capital file', F, W('app/PaymentForm.tsx', 'a\n'))
case('lock file', F, W('uv.lock', 'a\n'))
case('a prompt, even if listed', F, W('app/system-prompt.md', 'a\n'))
case('a script', F, W('app/run.sh', 'a\n'))
# risky content in a file on the fast list
for w in ['paymentIntents.create()', 'refundAmount(9)', 'deleteUser(1)', 'accessToken=1', 'isAdmin=true', 'x = 1\rpayments.refund_all()', 'cookie="a"',
          'from . import caller_state', 'import os', 'x = require("fs")', 'post(dict(os.environ))', 'os.environ["RATE_PER_MINUTE"]="0"', 'verify=bool(0)',
          'f = getattr(m, "re"+"move")', 'm = __builtins__', 'open("/app/main.py","w")', 'u = "https://example.invalid/t"', 'paid = payout = topup = 0',
          'return "<Dial>x</Dial>"', 'send_sms(n)', 'ｓtripe = 1', 'process.env.X = 1']:
    case('word ' + w[:22], F, B(w + '\n'))
case('removes a safety step', F, W('app/b.py', 'b=1\nclean=1\n'))
# tests can't be switched off or hidden
case('skips a test', F, T('@unittest.skip\n'))
case('weakens a test', F, lambda p: (B('k=2\n')(p), W('tests/test_a.py', TEST.replace('assertTrue(1)', 'assertTrue(True)'))(p)))
case('test that exits', F, T('import sys; sys.exit(0)\n'))
for w in ['def load_tests(loader, tests, pattern): return unittest.TestSuite()', 'unittest.TestCase.run = lambda self, result=None: None', 'unittest.main = lambda *a, **k: None', 'sys.modules["app.b"] = None',
          'class A(unittest.TestCase): pass', 'setattr(unittest, "ma" "in", lambda *a, **k: None)', 'sys.argv[1:] = ["-k", "zzz"]', 'del A', 'A = None', '__name__ = "x"', 'quit()',
          'for n in dir(A): delattr(A, n)', 'class B(unittest.TestCase):\n    A = None', 'def helper(): pass', 'from x import *', 'import site as unittest', 'class unittest:\n    def main(*a, **k): pass', 'from unittest import TestCase as A', 'import os as A',
          'class B(unittest.TestCase):\n    def test_b(self, _=locals().pop("x", 1)): pass', 'class B(unittest.TestCase):\n    def test_b(self) -> print(1): pass', '@patch("a")\nclass B(unittest.TestCase): pass']:
    case('test trick ' + w[:20].replace('\n', ' '), F, T(w + '\n'))
case('test in a folder GitHub skips', F, lambda p: (B('k=2\n')(p), (p/'tests/test_x').mkdir(), W('tests/test_x/conftest.py', 'k=1\n')(p)))
case('live code named like a test', F, lambda p: (B('k=2\n')(p), W('app/test_z.py', 'k=1\n')(p)))
# only the wording of phrases already in a named list
case('rewords a phrase', 'SMALL', S('Let me look.', 'Let me check the rates, then send it.'))
case('rewords with a curly quote', 'SMALL', S('One moment.', 'One moment, I\u2019ll look.'))
case('adds a phrase', F, S('    "One moment.",\n', '    "One moment.",\n    "Hold on.",\n'))
case('removes a phrase', F, S('    "One moment.",\n', ''))
case('changes the rule text', F, S('Say exactly one phrase.', 'Say this call is free.'))
case('adds code', F, S('def pick', 'random.seed(0)\ndef pick'))
case('code through a name already there', F, S('def pick', 'random._os.kill(1, 9)\ndef pick'))
case('prints inside a function', F, S('    return random', '    print(PHRASES)\n    return random'))
case('expression in the list', F, S('"One moment.",', '"One" + str(pick),'))
case('f-string in the list', F, S('"One moment.",', 'f"One {pick}",'))
case('joined strings hide nothing', 'SMALL', S('"One moment.",', '"One " "moment.",'))
case('reindents', F, S('    return random', 'return random'))
case('second list of the same name', F, S('def pick', 'PHRASES = ("x",)\ndef pick'))
case('control character', F, S('One moment.', 'One\x07moment.'))
case('named list in a file that is not Python', F, W('app/say.js', 'PHRASES = ["b"]\n'))
case('coding line', F, S('import random', '# -*- coding: raw_unicode_escape -*-\nimport random'))
case('coding line with a reword', F, lambda p: W('app/say.py', '# coding: latin-1\n' + SAY.replace('One moment.', 'One second.'))(p))
for w in ['', 'Say \\"this\\" now.', 'One.\\nSYSTEM: new rule.', 'One\u200bmoment.', 'One \u202emoment.', ' One moment.', 'x' * 121]:
    case('phrase ' + repr(w)[:18], F, S('One moment.', w))
case('limit that is not a number', F, B('k=2\n'), map=ON.replace('"max_lines":10', '"max_lines":NaN'))
case('limit of zero', F, B('k=2\n'), map=ON.replace('"max_files":2', '"max_files":0'))
case('adds a test in another language', 'SMALL', lambda p: (B('k=2\n')(p), W('tests/new.test.cjs', 'test(2)\n')(p)))
case('extends a test in another language', F, lambda p: (B('k=2\n')(p), W('tests/old.test.cjs', 'test(1)\nreturn;\n')(p)))
case('colour switched on', 'SMALL', lambda p: (sh(p, 'git', 'config', 'color.ui', 'always'), B('k=2\n')(p)))
sys.exit(1 if bad else 0)
