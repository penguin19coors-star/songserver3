## Facts, reviews and releases

### Facts

1. **Look before you say.** Before you state how a live system behaves, check it now, and say what you checked and when. Notes, exports, this repository and other chats show how it was. For another company's limits, read its current documentation.
2. **Label the rest.** Write "Not checked" beside anything you didn't check yourself, and don't ship a change that depends on it. If you can't check it, ask the owner.
3. **Show the result.** Say "fixed" or "working" only after the changed part ran live and gave the right result. Otherwise say "live, not proven" and name the missing test. "No errors" isn't proof, because some workflows save no runs.

### Every change, before it goes live

This covers merges that deploy, workflow publishes, function deploys, and changes to live databases or settings. It also covers tests, these rules, `CLAUDE.md`, everything in `.claude` and `.github`, and any text a live assistant loads as its instructions. Only documents that no live service or assistant loads and that give no steps for live systems are exempt. Even those can restart a live service when merged, so follow `.claude/project-map.md`.

4. **Independent review.** A new `change-reviewer` agent that has never seen the work must pass it on three checks: bugs, security, and anything slower or less reliable. Give it the change and one sentence on the purpose, never your reasons. The author can't overrule it, and can't ask another reviewer about the same content. A review that was skipped, unsure or cut short isn't a pass.
5. **Review what ships.** The pass covers that exact content. Any edit after it needs a new review by a new agent.
6. **Look again just before.** If the live part you're changing has moved on since you built the change, rebuild it and review it again.
7. **Write it down** in the pull request or a change record: the effect on customers, every reviewer's answer, what wasn't tested, and the exact steps to undo it. First save a private copy of what you're replacing. Never commit that copy, because it can hold keys.
8. **Watch it.** Compare what's live with what was reviewed, test it, and watch errors and speed. If either gets worse, undo it at once and tell the owner. Undoing your own change needs no review if no newer change is lost and nothing else depends on it. If you can't stay to watch, don't release.

### Who says yes

- **Small changes go live by themselves** once every step of the `small-change` skill passes, and only in a project whose `.claude/project-map.md` says "Goes live by itself: yes". If anything fails, is unsure or raises a question, ask the owner.
- **Everything else waits for the owner's yes after the review:** large changes, and anything touching payments, sign-in, permissions, customer data or database structure. So do workflow publishes and live database or settings changes.
- **A yes covers one change.** Ask the owner one plain question about it. A change to "Goes live by itself", to the fast-path limits, or to these rules, the reviewer or the check needs its own pull request that changes nothing else, and the owner's yes to exactly that.
- Split large work into small parts that each work alone, and release them one at a time.

### Urgent fixes

Only while customers can't use a service, are charged wrongly, or keep getting wrong answers from a fault you can show. Record the proof and tell the owner at once.

- First, undo the change that caused it, or switch the broken part off with a switch this project's documents name for that part. This needs no review if no newer change is lost and nothing else depends on it. A switch that is a live setting still needs the owner's yes. Never switch off a check, a limit, sign-in, or a guard on payments or on who may call or write in.
- Otherwise make the smallest fix, with a review of only that fix and its undo steps. It needs the owner's yes unless it passes as a small change.
