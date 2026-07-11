# CI/CD Pipeline

Build a complete GitHub Actions CI/CD pipeline for the sample Rails app in
`app/`: parallel RSpec, Rubocop, Brakeman, a Docker build-and-push, an
automatic staging deploy, a manually-approved production deploy, and Slack
notifications on failure — plus SLIs/SLOs for the service.

**The pipeline *is* the deliverable.** You write it, and CI grades it.

## The meta-repo trick

Your pipeline lives at **`pipeline/ci.yml`**, *not* under
`.github/workflows/`. That's deliberate: if it lived in `.github/workflows/`
GitHub would try to actually run it (and fail — there's no real registry or
Slack webhook here). Instead, this repo's own workflow
(`.github/workflows/tests.yml`) runs `scripts/verify.py`, which lints your
`pipeline/ci.yml` with `actionlint` and checks that every required stage is
present and correctly wired.

## Getting started

```bash
pip install -r requirements.txt
python3 scripts/verify.py    # grade your pipeline; writes test-results.json
```

Everything starts red. Build `pipeline/ci.yml` out until it's green.

## What the grader checks

`scripts/verify.py` (you never edit it) asserts your `pipeline/ci.yml`:

- has an **RSpec** job that runs in **parallel** (a `strategy.matrix` with
  more than one shard)
- has a **Rubocop** job and a **Brakeman** job
- has a **Docker build-and-push** job that references a container registry
- deploys to **staging automatically** on push to `main`
- deploys to **production behind a manual approval** — an `environment:` with
  required reviewers (or an explicit `workflow_dispatch` gate)
- **notifies Slack on failure** (a step with `if: failure()`)
- wires the stages with **`needs:`** so they run test → build → staging →
  production
- passes **`actionlint`** (valid Actions syntax)

And that `docs/SLO.md` defines real **SLIs**, **SLOs** with numeric targets,
and an **error budget**.

## Tips

- GitHub's [environments with required reviewers](https://docs.github.com/en/actions/deployment/targeting-different-environments/using-environments-for-deployment)
  are the idiomatic manual-approval gate for production.
- Split RSpec across shards with a matrix (`shard: [1, 2, 3, 4]`) and pass the
  shard index to your test runner — that's the "parallel" the grader looks for.
- `actionlint` runs locally too:
  `docker run --rm -v "$PWD:$PWD" -w "$PWD" rhysd/actionlint pipeline/ci.yml`.
- Cache gems (`ruby/setup-ruby` with `bundler-cache: true`) and Docker layers
  (`cache-from`/`cache-to`) — the rubric rewards it.

## The written half

`docs/SLO.md` is graded for completeness by CI, but the AI review reads it for
substance: pick SLIs that actually reflect user pain, set honest SLO targets,
and explain what happens when the error budget is spent.
