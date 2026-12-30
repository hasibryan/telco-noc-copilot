# Part 7: CI/CD with GitHub Actions

"It works on my laptop" is a claim. A clean machine that builds the project from the commit and runs the tests is evidence. That is all CI is.

## 1. The terms

- **CI, continuous integration:** every change is built and tested automatically, before or right after it reaches `main`.
- **Continuous delivery:** every change that passes is packaged and *ready* to release. A person presses the button.
- **Continuous deployment:** the same, without the button.

This project has CI only. Nothing here runs on a server, so there is nothing to deploy.

## 2. The mechanism

```
git push -> event -> workflow -> job (a fresh VM) -> steps -> exit codes -> check on the commit
```

| Piece | What it is | In [tests.yml](../.github/workflows/tests.yml) |
|---|---|---|
| Event | what starts it | push to `main`, any pull request, a manual button |
| Workflow | one YAML file in `.github/workflows/` | `tests` |
| Job | steps that share one machine. Jobs run in parallel unless one `needs` another | `test` |
| Runner | the machine. GitHub's are new for each job and thrown away after it | `ubuntu-latest` |
| Step | a shell command (`run`) or a packaged action (`uses`) | install, generate, test |

Two rules explain most behaviour:

1. **A step fails when its exit code is not 0.** Later steps are skipped and the commit gets a red cross. GitHub does not understand pytest. It only sees the exit code.
2. **Nothing survives the job.** To keep a file, upload it as an *artifact* (an output, such as a report) or a *cache* (a copy that only saves time and may be missing).

## 3. Our pipeline, line by line

- `branches: [main]` on push: with a bare `on: [push, pull_request]`, a commit on a pull request branch runs everything twice.
- `permissions: contents: read`: the job gets a temporary `GITHUB_TOKEN`. If a dependency is malicious, a read-only token cannot push to the repository.
- `timeout-minutes: 20`: the default limit is 6 hours. A hung test should not take that long to fail.
- `checkout@v7`: the VM starts empty, without even your code.
- `cache: pip`: keeps downloaded packages between runs, keyed on `requirements.txt`.
- `generate.py`: `data/` is not in git. The data is rebuilt from a fixed seed, so the repository stays small and anyone can reproduce it.
- `evaluate.py`: prints the rules' score. It exits with 0 even if the score drops, so **it can never fail the build**. The pass mark is a test in `test_aiops.py` that replays the hard data.

**What CI does not check:** the language model. A run takes over an hour on a laptop CPU and its answers can vary. CI tests everything around the model. The model is evaluated by hand, and the answers are committed in `evidence/`.

## 4. Common problems, and how to avoid them

| Problem | Cause | Avoid it by |
|---|---|---|
| Works locally, fails in CI | a file that git ignores, a package you installed by hand, Windows paths, upper/lower case in file names (Linux cares) | build from a clean clone. Use `pathlib` |
| Passed yesterday, fails today, same commit | dependency versions moved | limits in `requirements.txt`, or a lock file |
| Green, but broken | the step cannot fail: `cmd \|\| true`, a script that catches every error, `pytest \| tee log` without `pipefail` | break it on purpose once and watch it turn red |
| Flaky test | real time, random numbers, network, test order | fixed seed, a clock you control (`tools.NOW`), no network. Fix it. Retrying hides it |
| Leaked secret | a key in the code or printed in a log | GitHub Secrets. If it leaks, **revoke it first**. Deleting the commit is not enough, because git history and clones keep it |
| Hacked through an action | `uses: someone/thing@v1` runs their code, and a tag can be moved | few actions, read-only token, pin third-party ones to a full commit SHA |
| Hacked through a pull request | `pull_request_target` has access to secrets, and the job then runs a stranger's code | use `pull_request`. Pass titles and branch names through `env:`, never straight into `run:` |
| Slow, so people ignore it | everything in one long job | cache, quick checks first, parallel jobs |
| Red `main` | nothing blocks the merge | branch protection: require the check |

The second row happened here. `tokenizers` 1.0 removed a function that `chromadb` 1.5.9 still calls, so a fresh install broke with none of our code changed. That is why `requirements.txt` has `tokenizers<1`.

It is still a compromise: ranges such as `mcp>=2,<3` allow small changes. A lock file with exact versions is the strict solution. An application should have one. A learning project can live without it.

## 5. What CD would add

If the MCP server ran centrally, the pipeline would continue after the tests:

1. **Build once.** Make one container image, tagged with the commit SHA. Every environment gets that same image, never a rebuild.
2. **Deploy to staging**, then run a *smoke test*: one real request.
3. **Approve.** A GitHub *environment* can require a named person. This is the same idea as `actions.py`: code prepares, a person approves.
4. **Release gradually.** A *canary* gets a little traffic first. *Blue-green* keeps the old version running, ready to switch back.
5. **Roll back** by deploying the previous SHA. Practise this before you need it.

For cloud access, prefer **OIDC** (a login that lasts minutes) to a stored key.

**For AI systems, version more than code.** A prompt, a model tag, a runbook or an embedding model can each change behaviour without a code change. Treat each as a release: run the evaluation, compare with the last result, then ship.

## 6. Working with it

```
git switch -c fix-interference-limit     # a branch for each change
git push -u origin fix-interference-limit
gh pr create --fill                      # the checks start
gh pr checks --watch
gh run view --log-failed                 # only the failing step's log
gh pr merge --squash
```

When CI is red: read the **first** error, not the last. Reproduce it locally with the same command. Fix the cause. Only then push.

## Interview questions this part answers

- **Cache or artifact?** A cache only saves time, and the job must work without it. An artifact is an output you keep.
- **How do you test an LLM application in CI?** Test the code around the model on every push. Run the model evaluation separately on a fixed question set, and compare the scores.
- **The build is green but production is broken. Why?** The tests did not cover it, or the pipeline deployed something other than what it tested.
- **A key was pushed to a public repository. First step?** Revoke it. Cleaning the history comes second.

Sources: GitHub's documentation on [events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows), [limits](https://docs.github.com/en/actions/reference/limits), [caching](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching) and [secure use](https://docs.github.com/en/actions/reference/security/secure-use).
