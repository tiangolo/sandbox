import json
import os
from pathlib import Path

import httpx2

MAX_SUMMARY_BYTES = 4096


def list_items(api: httpx2.Client, path: str, key: str):
    page = 1
    while True:
        response = api.get(
            path, params={"per_page": 100, "page": page}
        ).raise_for_status()
        yield from response.json()[key]
        if "next" not in response.links:
            return
        page += 1


def read_coverage(url: str) -> int | float:
    # This URL is public. Keep the GitHub token on the API client.
    with httpx2.stream("GET", url, timeout=45) as response:
        response.raise_for_status()
        data = next(response.iter_bytes(chunk_size=MAX_SUMMARY_BYTES + 1), b"")
    if len(data) > MAX_SUMMARY_BYTES:
        raise ValueError("Coverage summary is too large")
    coverage = json.loads(data)["coverage"]
    if type(coverage) not in (int, float) or not 0 <= coverage <= 100:
        raise ValueError("Expected a coverage percentage between 0 and 100")
    return coverage


def report(api: httpx2.Client, run: dict, repository: str) -> None:
    run_path = f"actions/runs/{run['id']}"
    attempt = run["run_attempt"]
    target = run["html_url"]

    def post_status(state: str, description: str) -> None:
        api.post(
            f"statuses/{run['head_sha']}",
            json={
                "context": "coverage",
                "state": state,
                "description": description,
                "target_url": target,
            },
        ).raise_for_status()

    try:
        jobs = list_items(api, f"{run_path}/attempts/{attempt}/jobs", "jobs")
        matching = [
            job for job in jobs if job["name"] == os.environ["INPUT_COVERAGE-JOB"]
        ]
        # A partial rerun can leave the original coverage job and status in place.
        if not matching and attempt > 1:
            return
        if len(matching) != 1 or matching[0]["conclusion"] not in (
            "success",
            "failure",
        ):
            raise ValueError("Coverage job did not finish with a result")
        job = matching[0]
        artifacts = {}
        for artifact in list_items(api, f"{run_path}/artifacts", "artifacts"):
            if (
                not artifact["expired"]
                and job["started_at"] <= artifact["created_at"] <= job["completed_at"]
            ):
                artifacts.setdefault(artifact["name"], artifact["id"])
        base = f"{os.environ['INPUT_VIEWER-URL'].rstrip('/')}/artifacts/{repository}"
        target = f"{base}/{artifacts['coverage-html']}/"
        coverage = read_coverage(f"{base}/{artifacts['coverage-summary']}/summary.json")
    except Exception:
        post_status("error", "Coverage report unavailable")
        raise
    percentage = str(coverage).removesuffix(".0")
    post_status(job["conclusion"], f"Coverage {percentage}%")


def main() -> None:
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    if (
        os.environ["GITHUB_EVENT_NAME"] != "workflow_run"
        or event.get("action") != "completed"
    ):
        raise ValueError("Use this action in a completed workflow_run workflow")
    run = event["workflow_run"]
    if run["path"] != os.environ["INPUT_WORKFLOW"] or run["event"] not in (
        "pull_request",
        "push",
    ):
        return
    repository = os.environ["GITHUB_REPOSITORY"]
    with httpx2.Client(
        base_url=f"{os.environ['GITHUB_API_URL']}/repos/{repository}/",
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}"},
        timeout=30,
    ) as api:
        report(api, run, repository)


if __name__ == "__main__":  # pragma: no cover
    main()
