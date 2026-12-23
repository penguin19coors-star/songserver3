---
name: small-change
description: Take a small fix or update from an idea to live, with tests, an independent review, a watch afterwards and an undo if the watch shows harm. Use for any small change to this project. Anything bigger or riskier stops for the owner.
argument-hint: [what to change]
---

The owner's rule: a small change that passes every step goes live by itself. If any step fails, is unsure or raises a question, stop and ask the owner. Never argue a change into this path.

Read `.claude/project-map.md` first. Unless it says "Goes live by itself: yes", do steps 1 to 6, then ask the owner. After the owner's yes, go on from step 7.

1. **One thing.** Start a new branch from the newest main. Make one change with one purpose. Unless it changes only comments, add a test that fails without it, in a file GitHub runs. For a reworded phrase in a list the map names, the existing test of that list is enough. Commit.
2. **Size check.** Run `d=$(mktemp -d) && git fetch origin && git show refs/remotes/origin/main:.claude/skills/small-change/check.py > "$d/check.py" && python3 -I "$d/check.py"`. Always use the copy on main. The first line printed must be exactly `SMALL`. Anything else, including an error or no output, means the owner's yes is needed after the review. The check only catches mistakes: a `SMALL` change that you know reaches payments, sign-in, customer data or what an assistant is told to do still goes to the owner. Never reword a change to get past the check. Split big work into parts that each work alone. Never split only to get under the limit.
3. **Tests.** Push the branch. If this project's tests only start on a pull request, open it now as a draft. Wait until every GitHub check on that exact commit has passed. A skipped, cancelled or missing test run isn't a pass.
4. **Review, at the same time as the tests.** Start a new `change-reviewer` agent with only this: `Review <full id of the head commit>. Purpose: <one sentence>.` Add no reasons, test results or reassurance. If that agent isn't available, start a new general agent and give it the text of `.claude/agents/change-reviewer.md` from `origin/main` with that line.
5. **Act on it.** Only `Verdict: PASS` goes on. If the reviewer's size check line for that same commit isn't exactly `SMALL`, do step 6, then ask the owner, and go on from step 7 only after the owner's yes. A STOP stands until the problem it named is fixed: never ask another reviewer about the same content. After any edit, go back to step 2 with a new reviewer. After a second STOP for the same purpose, on any branch, ask the owner.
6. **Record.** Put in the pull request what changes for customers, every reviewer's full answer including each STOP, the tests, the id of the reviewed commit, and how to undo it.
7. **Right before going live:**
   - If main has moved, bring the branch up to date and go back to step 2, with a new reviewer.
   - Confirm that what's live is the newest main, not counting merges the map says don't deploy. Confirm that no open pull request, and none merged in the last 3 hours, says `Watch: started` without `finished` or `undone`. If either fails, someone else's change is waiting or being watched: stop and ask the owner, unless the last paragraph below applies.
   - Note the normal level, measured as the map says.
   - Wait for the quiet moment the map describes. If none comes within an hour, or you can't check it, ask the owner.
   - Stay for the whole watch, and set a reminder that brings you back if this session stops. If you can't do both, or you can't read the live measurements, don't merge. Ask the owner.
   - Write `Watch: started`, the time and the reviewed commit's id in the pull request.
8. **Go live.** Merge only the reviewed commit: give the merge that commit's id, so it fails if the branch has changed. The merge message must not contain the words the map gives for skipping a deploy. Then confirm that the live version is that merge.
9. **Watch** as the map says, for as long as it says. Undo at once on anything in the map's "Undo if" list. If main moves or someone else's change goes live during your watch, tell the owner.
10. **Undo** as the map says, without waiting for a quiet moment. No review is needed to undo your own change if nothing newer depends on it. Confirm that the old version is back, and say what the change left behind that the undo didn't remove.
11. **Finish.** Write `Watch: finished`, `Watch: finished, not proven` or `Watch: undone` in the pull request. Tell the owner in two or three lines: what changed, what the reviewer said, and what the watch showed. If you undid it, or the changed part was never seen working, say that first.

Only one small change goes live at a time in each project. If you find a pull request that has said `Watch: started` for longer than the map's watch, nobody is watching it: check the map's "Undo if" list for the whole time since, undo if needed, and tell the owner.

`.claude/skills/small-change/test_check.py` isn't run by GitHub. After any change to `check.py`, run it by hand and put the result in the pull request.
