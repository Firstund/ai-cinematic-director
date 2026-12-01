from cinematic_director.jobs.demo import DemoJob
from cinematic_director.db import new_id
from tests.conftest import wait_job


def test_demo_job_reaches_succeeded_and_sse_closes(client):
    project = client.post("/api/projects", json={"name": "데모"}).json()
    started = client.post(
        f"/api/projects/{project['id']}/jobs",
        json={"type": "demo", "payload": {"step_delay_ms": 0}},
    )
    assert started.status_code == 202
    job = wait_job(client, started.json()["id"])
    assert job["status"] == "succeeded"
    assert [item["step_name"] for item in job["checkpoints"]] == ["prepare", "mark", "finish"]
    with client.stream("GET", f"/api/jobs/{job['id']}/events") as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())
    assert "event: snapshot" in body
    assert "event: done" in body
    assert "heartbeat" not in body


def test_failed_step_resumes_without_repeating_the_finished_step(client, tmp_path):
    trace = tmp_path / "trace.txt"
    allow = tmp_path / "allow"
    project = client.post("/api/projects", json={"name": "재개"}).json()
    started = client.post(
        f"/api/projects/{project['id']}/jobs",
        json={
            "type": "demo",
            "payload": {
                "step_delay_ms": 0,
                "fail_step": "mark",
                "trace_file": str(trace),
                "allow_file": str(allow),
            },
        },
    )
    failed = wait_job(client, started.json()["id"])
    assert failed["status"] == "failed"
    assert trace.read_text(encoding="utf-8").splitlines() == ["prepare", "mark"]
    assert [item["step_name"] for item in failed["checkpoints"]] == ["prepare"]

    allow.write_text("go", encoding="utf-8")
    resumed = client.post(f"/api/jobs/{failed['id']}/resume")
    assert resumed.status_code == 200
    finished = wait_job(client, failed["id"])
    assert finished["status"] == "succeeded", finished
    assert trace.read_text(encoding="utf-8").splitlines() == ["prepare", "mark", "mark", "finish"]
    assert [item["step_name"] for item in finished["checkpoints"]] == ["prepare", "mark", "finish"]


def test_retry_runs_every_step_again(client, tmp_path):
    trace = tmp_path / "trace.txt"
    project = client.post("/api/projects", json={"name": "다시"}).json()
    started = client.post(
        f"/api/projects/{project['id']}/jobs",
        json={"type": "demo", "payload": {"step_delay_ms": 0, "trace_file": str(trace)}},
    )
    job = wait_job(client, started.json()["id"])
    assert job["status"] == "succeeded"
    trace.write_text("", encoding="utf-8")
    client.post(f"/api/jobs/{job['id']}/retry")
    again = wait_job(client, job["id"])
    assert again["status"] == "succeeded"
    assert trace.read_text(encoding="utf-8").splitlines() == ["prepare", "mark", "finish"]


def test_cancel_stops_before_later_steps(client, tmp_path):
    trace = tmp_path / "trace.txt"
    project = client.post("/api/projects", json={"name": "취소"}).json()
    started = client.post(
        f"/api/projects/{project['id']}/jobs",
        json={"type": "demo", "payload": {"step_delay_ms": 400, "trace_file": str(trace)}},
    )
    job_id = started.json()["id"]
    cancelled = client.post(f"/api/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200
    job = wait_job(client, job_id)
    assert job["status"] == "cancelled"
    written = trace.read_text(encoding="utf-8") if trace.exists() else ""
    assert "finish" not in written.splitlines()


def test_startup_marks_a_running_job_interrupted(app, client):
    project = client.post("/api/projects", json={"name": "중단"}).json()
    definition = DemoJob()
    steps = [{"name": step.name, "label": step.label} for step in definition.steps({})]
    job_id = new_id()
    app.state.db.job_insert(job_id, project["id"], "demo", {"step_delay_ms": 0}, steps)
    assert app.state.db.job_claim(job_id)
    app.state.runner.recover_on_startup()
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "interrupted"
    assert "이어서 실행" in job["error"]
    client.post(f"/api/jobs/{job_id}/resume")
    finished = wait_job(client, job_id)
    assert finished["status"] == "succeeded", finished
