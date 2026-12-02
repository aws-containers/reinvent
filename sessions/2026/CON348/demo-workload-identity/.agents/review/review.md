# Review — RUNBOOK.md one-command-per-block reformat

Scope: verify the mechanical reformat of `demo-workload-identity/RUNBOOK.md` (working-tree change vs HEAD `4dbba3a`). Verification was by inspection only; no runbook command was executed.

## Method
- Read the entire resulting file top to bottom.
- Extracted the contents of every fenced block from both HEAD and the working tree and compared the multisets of lines to prove command text was preserved.
- Enumerated all 124 shell fences to check for multi-command blocks and comment lines.
- Reviewed `git diff` for the file.

## Checks and results

**No comments inside shell fences.** No `#` comment line and no inline comment remains in any `bash` fence. The only `#` lines remaining inside any fence are two YAML comments inside the illustrative `yaml` manifest fragment in the confidential appendix (Beat 3, ~line 941): the `# confidential-app.yaml ...` file header and an inline `# plain Pod Identity ...` on `serviceAccountName`. That block is a non-runnable manifest excerpt with `<...>` / `[ ... ]` placeholders (not a copy-pasteable command), and it is unchanged from HEAD. It is outside the scope of the "one command per block" rule, which targets the shell commands the presenter copy-pastes. Not a blocker.

**No two distinct logical commands share a block.** Every block holding more than one statement is an allowed single-logical case:
- banner+command (`echo "== ... =="; kubectl ... -- sh -c "$PROBE"/"$CREDS"`), blocks 57–65;
- heredoc-style variable assignments spanning lines (`PROBE='...'`, `CREDS='...'`), blocks 56, 61;
- pipelines (`envsubst ... | kubectl apply -f -`, `... | grep ...`), several;
- a single `&&` chain (block 69, `envsubst ... > /tmp/... && aws ecr put-signing-configuration ...`);
- a `for ... do ... done` loop (block 89);
- multi-line `\` continuations and multi-line `python -c`/JSON payloads kept whole (blocks 22, 23, 35, 43, 47, 71, 79, 95, 110, 111, 115, 116, 117, 124).
- One `;`-joined pair kept as-is from HEAD: `kubectl create ns workloads 2>/dev/null; kubectl label ns workloads ...` (block 17). This is a pre-existing, idempotent create-then-label namespace-setup pair the coder left joined (an ambiguous join preserved, not newly introduced). Acceptable.

**No command altered, truncated, split mid-command, or lost.** Multiset comparison of in-fence lines shows the only HEAD-only lines are comment lines, blank lines, and whitespace-alignment variants of commands; every corresponding command reappears in the working tree. The only command-text changes are:
- Collapse of internal alignment padding (multiple spaces → single space) on commands whose padding existed to line up with now-removed comments (e.g. `aws iam delete-role   --role-name ...` → `aws iam delete-role --role-name ...`). Shell-semantically identical.
- `eksctl delete cluster -f infra/cluster.yaml`, which in HEAD was a commented-out command (`#   eksctl delete cluster ...`) under "Full teardown", promoted to a runnable fenced block with the instruction moved above as prose. Command text preserved verbatim; correct interpretation of intent.
- `export AWS_REGION=us-west-2 # creds via isengardcli ...` → command with the inline comment moved to the prose line above the block.

No flags, quoting, variables (`$PROBE`, `$CREDS`, `${ACCOUNT_ID}`, `$AWS_REGION`), profiles, or redirections were changed. Multi-line commands remain intact.

**Relocated comments landed on the correct side.** Spot-checks across Session env, one-time IAM setup, Act 0, Act 1, Act 2, Act 3, wrap-up, reset, and the appendices confirm instructions sit above blocks as prose/numbered items and conclusions sit below as Markdown bullet lists (the former `#  -> ...` conclusion lines became `- ...` bullets below their block). Meaning preserved verbatim.

## Verdict
APPROVED. The reformat moves comments out of blocks and splits grouped commands into one-command-per-block without changing command semantics or losing any command.
