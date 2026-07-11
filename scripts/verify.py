#!/usr/bin/env python3
"""Grade the learner's CI/CD pipeline.

Reads the deliverable at ``pipeline/ci.yml`` (a GitHub Actions workflow the
learner authors) plus ``docs/SLO.md`` and runs a battery of structural
checks, then writes an RSpec-compatible ``test-results.json`` the ZeroCourse
grading pipeline understands.

The learner's workflow lives under ``pipeline/`` rather than
``.github/workflows/`` on purpose: GitHub must not try to *run* it, only lint
and inspect it. ``actionlint`` is happy to lint a workflow at any path.

Usage::

    python3 scripts/verify.py            # grade, write test-results.json, exit 1 on any failure

You never need to edit this file.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PIPELINE = ROOT / "pipeline" / "ci.yml"
SLO_DOC = ROOT / "docs" / "SLO.md"

# --- results plumbing --------------------------------------------------------
_results: list[dict] = []


def check(description: str):
    """Decorator turning a predicate function into a recorded example.

    The wrapped function returns ``(ok: bool, detail: str)``. Any exception is
    caught and recorded as a failure so one broken check never aborts grading.
    """

    def wrap(fn):
        try:
            ok, detail = fn()
        except Exception as exc:  # noqa: BLE001 - a check crashing is a failure
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        _results.append(
            {
                "description": description,
                "full_description": description,
                "status": "passed" if ok else "failed",
                "file_path": "./pipeline/ci.yml",
                "line_number": None,
                "run_time": 0,
                "exception": None if ok else detail,
            }
        )
        return fn

    return wrap


# --- workflow loading --------------------------------------------------------
def load_workflow() -> dict:
    if not PIPELINE.exists():
        raise FileNotFoundError("pipeline/ci.yml is missing — write your pipeline there")
    import yaml  # local import so a missing dep surfaces as a clean failure

    with PIPELINE.open() as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError("pipeline/ci.yml did not parse to a mapping")
    return data


def jobs(wf: dict) -> dict:
    return wf.get("jobs") or {}


def job_text(job: dict) -> str:
    """Flatten a job to a searchable string (steps' uses/run/with, etc.)."""
    return json.dumps(job, default=str).lower()


def find_job(js: dict, *, needle: str = None, pred=None) -> tuple[str, dict] | tuple[None, None]:
    for name, job in js.items():
        if not isinstance(job, dict):
            continue
        blob = (name + " " + job_text(job)).lower()
        if needle and needle in blob and pred is None:
            return name, job
        if pred and pred(name, job, blob):
            return name, job
    return None, None


# YAML parses the bare word ``on`` as boolean True — GitHub's ``on:`` key.
def triggers(wf: dict) -> dict:
    return wf.get("on") or wf.get(True) or {}


def main() -> int:
    wf = None
    load_error = None
    try:
        wf = load_workflow()
    except Exception as exc:  # noqa: BLE001
        load_error = f"{type(exc).__name__}: {exc}"

    @check("pipeline/ci.yml exists and is valid YAML")
    def _():
        if load_error:
            return False, load_error
        return True, ""

    # Everything below needs a parsed workflow; if it failed to load, each
    # check records the same load error (all red) rather than crashing.
    wf = wf or {}
    js = jobs(wf)

    @check("workflow defines at least four jobs (test, lint, build, deploy stages)")
    def _():
        return (len(js) >= 4, f"found {len(js)} jobs")

    @check("has an RSpec test job")
    def _():
        name, _job = find_job(
            js, pred=lambda n, j, b: "rspec" in b or "bundle exec rspec" in b
        )
        return (name is not None, "no job runs rspec")

    @check("the RSpec job runs in parallel via a matrix strategy")
    def _():
        name, job = find_job(
            js, pred=lambda n, j, b: "rspec" in b
        )
        if not job:
            return False, "no rspec job to inspect"
        strat = job.get("strategy") or {}
        matrix = strat.get("matrix")
        if not matrix:
            return False, "rspec job has no strategy.matrix"
        # a parallel split needs >1 value somewhere in the matrix
        vals = []
        for v in (matrix.values() if isinstance(matrix, dict) else []):
            if isinstance(v, list):
                vals.append(len(v))
        return (any(n > 1 for n in vals), f"matrix axes sizes={vals}")

    @check("has a Rubocop lint job")
    def _():
        name, _job = find_job(js, pred=lambda n, j, b: "rubocop" in b)
        return (name is not None, "no job runs rubocop")

    @check("has a Brakeman security-scan job")
    def _():
        name, _job = find_job(js, pred=lambda n, j, b: "brakeman" in b)
        return (name is not None, "no job runs brakeman")

    @check("has a Docker build-and-push job")
    def _():
        def pred(n, j, b):
            return ("docker/build-push-action" in b) or (
                "docker build" in b and "docker push" in b
            ) or ("buildx" in b and "push" in b)

        name, _job = find_job(js, pred=pred)
        return (name is not None, "no docker build+push job")

    @check("the build job references a container registry")
    def _():
        def pred(n, j, b):
            return "docker/build-push-action" in b or "docker build" in b

        _name, job = find_job(js, pred=pred)
        if not job:
            return False, "no build job"
        blob = job_text(job)
        registries = ["ghcr.io", "registry", "ecr", "docker.io", "dockerhub", "amazonaws.com"]
        return (any(r in blob for r in registries), "no registry reference in build job")

    @check("has a staging deploy job")
    def _():
        name, _job = find_job(js, pred=lambda n, j, b: "staging" in b or "deploy_staging" in n.lower())
        return (name is not None, "no staging deploy job")

    @check("staging deploys automatically on push to the main branch")
    def _():
        trig = triggers(wf)
        push = trig.get("push") if isinstance(trig, dict) else None
        branches = (push or {}).get("branches") if isinstance(push, dict) else None
        on_main = bool(branches) and any(
            b in ("main", "master") for b in branches
        )
        name, job = find_job(js, pred=lambda n, j, b: "staging" in b)
        # "Automatic" means it isn't behind an explicit manual trigger. An
        # environment: block is fine — its protection rules live in repo
        # settings, and staging environments normally have none.
        gated = bool(job) and "workflow_dispatch" in str(job.get("if", "")).lower()
        return (on_main and name is not None and not gated,
                f"push-to-main={on_main}, staging_job={name}, gated={gated}")

    @check("has a production deploy job")
    def _():
        name, _job = find_job(js, pred=lambda n, j, b: "production" in b or "prod" in n.lower())
        return (name is not None, "no production deploy job")

    @check("production deploy is gated by a manual approval (environment with reviewers or dispatch)")
    def _():
        name, job = find_job(js, pred=lambda n, j, b: "production" in b or "prod" in n.lower())
        if not job:
            return False, "no production job"
        env = job.get("environment")
        env_gated = isinstance(env, dict) and bool(env.get("name")) or isinstance(env, str)
        trig = triggers(wf)
        dispatch = "workflow_dispatch" in (trig if isinstance(trig, dict) else {})
        # environment protection OR an explicit manual gate
        return (env_gated or dispatch,
                "production job has neither an environment gate nor workflow_dispatch")

    @check("notifies Slack on failure")
    def _():
        # A slack step guarded by failure() — the guard may live on the step
        # or on the whole notify job (job-level `if: failure()` is idiomatic).
        for name, job in js.items():
            if not isinstance(job, dict):
                continue
            job_cond = str(job.get("if", "")).lower()
            job_fails = "failure()" in job_cond
            job_blob = job_text(job)
            has_slack = "slack" in job_blob
            if has_slack and job_fails:
                return True, ""
            for step in job.get("steps", []) or []:
                blob = json.dumps(step, default=str).lower()
                cond = str(step.get("if", "")).lower()
                if "slack" in blob and ("failure()" in cond or job_fails):
                    return True, ""
        return False, "no slack-on-failure step (needs a slack action guarded by failure())"

    @check("build job depends on the test/lint jobs (needs:)")
    def _():
        def pred(n, j, b):
            return "docker/build-push-action" in b or ("docker build" in b)

        _name, job = find_job(js, pred=pred)
        if not job:
            return False, "no build job"
        needs = job.get("needs")
        return (bool(needs), "build job has no needs: dependency on tests")

    @check("staging deploy depends on the build job (needs:)")
    def _():
        name, job = find_job(js, pred=lambda n, j, b: "staging" in b)
        if not job:
            return False, "no staging job"
        return (bool(job.get("needs")), "staging job has no needs:")

    @check("production deploy depends on staging (needs:)")
    def _():
        name, job = find_job(js, pred=lambda n, j, b: "production" in b or "prod" in n.lower())
        if not job:
            return False, "no production job"
        needs = job.get("needs") or []
        needs = [needs] if isinstance(needs, str) else needs
        blob = " ".join(needs).lower()
        return ("stag" in blob or bool(needs), "production job has no needs: dependency")

    @check("no unresolved TODO markers left in the pipeline")
    def _():
        text = PIPELINE.read_text() if PIPELINE.exists() else ""
        return ("todo" not in text.lower(), "pipeline/ci.yml still contains a TODO")

    # --- actionlint ----------------------------------------------------------
    @check("the pipeline passes actionlint (valid GitHub Actions syntax)")
    def _():
        if not PIPELINE.exists():
            return False, "no pipeline to lint"
        cmd = actionlint_cmd()
        if cmd is None:
            return False, "actionlint not available (install it or run via docker rhysd/actionlint)"
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode == 0:
            return True, ""
        return False, (proc.stdout + proc.stderr).strip()[:800]

    # --- SLO doc -------------------------------------------------------------
    # Content checks strip HTML comments first, so the guidance in the stub
    # template (all inside <!-- ... -->) never counts as learner content.
    slo_raw = SLO_DOC.read_text() if SLO_DOC.exists() else ""
    slo_text = re.sub(r"<!--.*?-->", "", slo_raw, flags=re.DOTALL)

    @check("docs/SLO.md exists")
    def _():
        return (SLO_DOC.exists(), "docs/SLO.md is missing")

    @check("SLO.md defines Service Level Indicators (SLIs)")
    def _():
        return (bool(re.search(r"\bSLI\b", slo_text)) and "## " in slo_text,
                "no SLI content (write your SLIs outside the guidance comments)")

    @check("SLO.md defines Service Level Objectives with numeric targets")
    def _():
        has_slo = bool(re.search(r"\bSLO\b", slo_text))
        has_target = bool(re.search(r"\d+(\.\d+)?\s*%", slo_text)) or bool(
            re.search(r"p\d{2}", slo_text, re.I)
        )
        return (has_slo and has_target, "SLO targets need a percentage or a pXX latency figure")

    @check("SLO.md discusses the error budget")
    def _():
        return ("error budget" in slo_text.lower(), "no error-budget discussion")

    @check("SLO.md has no unresolved TODO markers")
    def _():
        return ("todo" not in slo_raw.lower(),
                "SLO.md still contains a TODO")

    # --- write report --------------------------------------------------------
    failures = sum(1 for r in _results if r["status"] == "failed")
    report = {
        "version": "ZeroCourse CI/CD Verifier",
        "examples": _results,
        "summary": {
            "duration": 0,
            "example_count": len(_results),
            "failure_count": failures,
            "pending_count": 0,
        },
        "summary_line": f"{len(_results)} examples, {failures} failures",
    }
    (ROOT / "test-results.json").write_text(json.dumps(report, indent=2))
    for r in _results:
        mark = "ok" if r["status"] == "passed" else "FAIL"
        print(f"[{mark}] {r['description']}" + ("" if r["status"] == "passed" else f"  -> {r['exception']}"))
    print(report["summary_line"])
    return 1 if failures else 0


def actionlint_cmd() -> list[str] | None:
    """Return a runnable actionlint command, preferring a native binary."""
    if shutil.which("actionlint"):
        return ["actionlint", str(PIPELINE)]
    if shutil.which("docker"):
        # lint the single file via the official image
        return [
            "docker", "run", "--rm",
            "-v", f"{ROOT}:{ROOT}", "-w", str(ROOT),
            "rhysd/actionlint:latest", "-color", str(PIPELINE.relative_to(ROOT)),
        ]
    return None


if __name__ == "__main__":
    sys.exit(main())
