from itertools import count
from pathlib import Path
from typing import Literal

import httpx2
from pydantic import AwareDatetime, BaseModel, Field, HttpUrl, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

MAX_SUMMARY_BYTES = 4096


class WorkflowSettings(BaseSettings):
    github_event_name: Literal["workflow_run"]
    github_event_path: Path
    input_workflow: str


class ReportSettings(BaseSettings):
    model_config = SettingsConfigDict(hide_input_in_errors=True)

    github_repository: str
    github_api_url: HttpUrl
    input_viewer_url: HttpUrl
    input_coverage_job: str
    input_token: SecretStr = Field(min_length=1)


class WorkflowRun(BaseModel):
    id: int
    run_attempt: int
    html_url: str
    head_sha: str
    path: str
    event: str


class WorkflowRunEvent(BaseModel):
    action: Literal["completed"]
    workflow_run: WorkflowRun


class CoverageJob(BaseModel):
    conclusion: Literal["success", "failure"]
    started_at: AwareDatetime
    completed_at: AwareDatetime


class Artifact(BaseModel):
    id: int
    name: str
    expired: bool
    created_at: AwareDatetime


class CoverageSummary(BaseModel):
    coverage: float = Field(strict=True, ge=0, le=100)


def list_items(*, api: httpx2.Client, path: str, collection: str):
    url = f"{path}/{collection}"
    for page in count(1):
        response = api.get(
            url, params={"per_page": 100, "page": page}
        ).raise_for_status()
        yield from response.json()[collection]
        if "next" not in response.links:
            return


def read_coverage(url: str) -> float:
    # This URL is public. Keep the GitHub token on the API client.
    with httpx2.stream("GET", url, timeout=45) as response:
        response.raise_for_status()
        data = next(response.iter_bytes(chunk_size=MAX_SUMMARY_BYTES + 1), b"")
    if len(data) > MAX_SUMMARY_BYTES:
        raise ValueError("Coverage summary is too large")
    return CoverageSummary.model_validate_json(data).coverage


def post_status(
    *, api: httpx2.Client, sha: str, state: str, description: str, target_url: str
) -> None:
    api.post(
        f"statuses/{sha}",
        json={
            "context": "coverage",
            "state": state,
            "description": description,
            "target_url": target_url,
        },
    ).raise_for_status()


def report(*, api: httpx2.Client, run: WorkflowRun, settings: ReportSettings) -> None:
    run_path = f"actions/runs/{run.id}"
    target = run.html_url
    try:
        jobs = list_items(
            api=api, path=f"{run_path}/attempts/{run.run_attempt}", collection="jobs"
        )
        matching = [job for job in jobs if job["name"] == settings.input_coverage_job]
        # A partial rerun can leave the original coverage job and status in place.
        if not matching and run.run_attempt > 1:
            return
        if len(matching) != 1:
            raise ValueError("Coverage job must appear exactly once")
        job = CoverageJob.model_validate(matching[0])
        artifacts = {}
        for item in list_items(api=api, path=run_path, collection="artifacts"):
            artifact = Artifact.model_validate(item)
            if (
                not artifact.expired
                and job.started_at <= artifact.created_at <= job.completed_at
            ):
                artifacts.setdefault(artifact.name, artifact.id)
        viewer = str(settings.input_viewer_url).rstrip("/")
        base = f"{viewer}/artifacts/{settings.github_repository}"
        target = f"{base}/{artifacts['coverage-html']}/"
        coverage = read_coverage(f"{base}/{artifacts['coverage-summary']}/summary.json")
    except Exception:
        post_status(
            api=api,
            sha=run.head_sha,
            state="error",
            description="Coverage report unavailable",
            target_url=target,
        )
        raise
    percentage = str(coverage).removesuffix(".0")
    post_status(
        api=api,
        sha=run.head_sha,
        state=job.conclusion,
        description=f"Coverage {percentage}%",
        target_url=target,
    )


def main() -> None:
    workflow = WorkflowSettings()
    event = WorkflowRunEvent.model_validate_json(
        workflow.github_event_path.read_bytes()
    )
    run = event.workflow_run
    if run.path != workflow.input_workflow or run.event not in ("pull_request", "push"):
        return
    settings = ReportSettings()
    api_url = str(settings.github_api_url).rstrip("/")
    with httpx2.Client(
        base_url=f"{api_url}/repos/{settings.github_repository}/",
        headers={"Authorization": f"Bearer {settings.input_token.get_secret_value()}"},
        timeout=30,
    ) as api:
        report(api=api, run=run, settings=settings)


if __name__ == "__main__":  # pragma: no cover
    main()
