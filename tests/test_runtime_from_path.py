"""A checkout without a mise.toml runs with the Ansible on the Controller's PATH.

Whether a checkout has a ``mise.toml`` at its root decides, each time its Runtime is prepared, whether
Ansible comes from mise or from PATH. ``path_tools`` puts only the named stub executables (plus git)
on PATH, so nothing on the machine running the tests can stand in for a missing one.
"""

from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import wait_for_run

ANSIBLE_TOOLS = ("ansible", "ansible-runner", "ansible-galaxy")


@pytest.fixture
def path_tools(tmp_path: Path, stubs, monkeypatch) -> Callable[..., None]:
    """``path_tools(*names)``: PATH holds just these stubs (default: all three Ansible tools) and git."""
    import shutil

    git = shutil.which("git")
    assert git is not None

    def put(*names: str) -> None:
        bin_dir = tmp_path / "path-bin"
        shutil.rmtree(bin_dir, ignore_errors=True)
        bin_dir.mkdir()
        (bin_dir / "git").symlink_to(git)
        for name in names:
            (bin_dir / name).symlink_to(stubs.bin / name)
        monkeypatch.setenv("PATH", str(bin_dir))

    put(*ANSIBLE_TOOLS)
    return put


@pytest.fixture
def no_mise(remote):
    remote.commit({"mise.toml": None}, message="drop mise")


def start_run(client, playbook: str = "servers.yml", **body) -> dict:
    resp = client.post("/api/runs", json={"playbook": playbook, **body})
    assert resp.status_code == 201, resp.text
    return wait_for_run(client, resp.json()["id"])


def mise_installs(stubs) -> int:
    return len([c for c in stubs.calls("mise") if c["argv"][:1] == ["install"]])


def mise_execs(stubs) -> int:
    return len([c for c in stubs.calls("mise") if c["argv"][:1] == ["exec"]])


def run_log(client, run_id: int) -> str:
    return client.get(f"/api/runs/{run_id}/log").text


def test_a_run_without_mise_toml_uses_ansible_from_path(client, no_mise, path_tools, stubs):
    stubs.script(ansible_core_version="2.21.3")

    run = start_run(client)

    assert run["status"] == "succeeded", run["failure_reason"]
    assert run["ansible_core_version"] == "2.21.3"
    assert stubs.calls("mise") == []
    [runner] = stubs.calls("ansible-runner")
    assert runner["playbook"] == "playbooks/servers.yml"


def test_collections_come_from_path_ansible_galaxy_and_are_cached_by_hash(client, no_mise, path_tools, stubs):
    first = start_run(client)
    second = start_run(client, "docker.yml")

    assert first["status"] == second["status"] == "succeeded", first["failure_reason"]
    assert first["requirements_hash"] == second["requirements_hash"] is not None
    [galaxy] = stubs.calls("ansible-galaxy")
    assert galaxy["argv"][:4] == ["collection", "install", "-r", "collections/requirements.yml"]
    runner_paths = [c["env"]["ANSIBLE_COLLECTIONS_PATH"] for c in stubs.calls("ansible-runner")]
    assert runner_paths[0] == runner_paths[1]
    assert runner_paths[0].endswith(first["requirements_hash"])
    assert stubs.calls("mise") == []


@pytest.mark.parametrize("missing", ANSIBLE_TOOLS)
def test_a_tool_missing_from_path_fails_the_run_naming_it(client, no_mise, path_tools, stubs, missing):
    path_tools(*(tool for tool in ANSIBLE_TOOLS if tool != missing))

    run = start_run(client)

    assert run["status"] == "failed"
    assert run["failure_reason"] == f"No mise.toml in the checkout, and {missing} was not found on PATH"
    assert stubs.calls() == []


def test_every_missing_tool_is_named(client, no_mise, path_tools):
    path_tools("ansible")

    run = start_run(client)

    assert run["failure_reason"] == (
        "No mise.toml in the checkout, and ansible-runner and ansible-galaxy were not found on PATH"
    )


def test_a_checkout_with_mise_toml_fails_when_mise_is_not_installed(start_app, path_tools, stubs, tmp_path):
    client = start_app(mise_bin=str(tmp_path / "no-such-mise"))

    run = start_run(client)

    assert run["status"] == "failed"
    assert "mise.toml found but mise is not installed" in run["failure_reason"]
    assert stubs.calls() == []  # no fallback to the Ansible on PATH


def test_the_run_log_says_which_path_was_taken(client, remote, path_tools):
    with_mise = start_run(client)
    remote.commit({"mise.toml": None})
    from_path = start_run(client)

    assert "$ mise install" in run_log(client, with_mise["id"])
    assert "using Ansible from PATH" not in run_log(client, with_mise["id"])
    assert "No mise.toml; using Ansible from PATH" in run_log(client, from_path["id"])
    assert "$ mise install" not in run_log(client, from_path["id"])


def test_a_preview_without_mise_toml_runs_the_helper_from_path(client, no_mise, path_tools, stubs):
    resp = client.post("/api/preview", json={"playbook": "servers.yml"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["hosts"]["hosts"] == ["alpha", "beta"]
    [helper] = stubs.calls("ansible-python")
    assert helper["env"]["ANSIBLE_COLLECTIONS_PATH"] is not None
    assert stubs.calls("mise") == []


def test_a_preview_without_mise_toml_shows_a_missing_tool(client, no_mise, path_tools, stubs):
    path_tools("ansible", "ansible-galaxy")

    resp = client.post("/api/preview", json={"playbook": "servers.yml"})

    assert resp.status_code == 502
    assert "No mise.toml in the checkout, and ansible-runner was not found on PATH" in resp.json()["detail"]
    assert stubs.calls("ansible-python") == []


@pytest.fixture
def wc_client(start_app, working_copy):
    return start_app(working_copy_path=working_copy.path)


def test_a_working_copy_run_follows_mise_toml_going_away_and_coming_back(wc_client, working_copy, path_tools, stubs):
    original = (working_copy.path / "mise.toml").read_text()

    working_copy.write({"mise.toml": None})
    from_path = start_run(wc_client, checkout="working_copy")
    assert from_path["status"] == "succeeded", from_path["failure_reason"]
    assert mise_installs(stubs) == 0

    working_copy.write({"mise.toml": original})
    with_mise = start_run(wc_client, checkout="working_copy")
    assert with_mise["status"] == "succeeded", with_mise["failure_reason"]
    assert mise_installs(stubs) == 1


def test_a_working_copy_preview_follows_mise_toml_going_away_and_coming_back(
    wc_client, working_copy, path_tools, stubs
):
    request = {"playbook": "servers.yml", "checkout": "working_copy"}
    original = (working_copy.path / "mise.toml").read_text()

    wc_client.post("/api/preview", json=request).raise_for_status()
    before = mise_execs(stubs)
    assert before > 0

    working_copy.write({"mise.toml": None})
    wc_client.post("/api/preview", json=request).raise_for_status()
    assert mise_execs(stubs) == before  # the cached mise runtime was not reused
    assert len(stubs.calls("ansible-python")) == 2  # the helper ran straight from PATH

    working_copy.write({"mise.toml": original})
    wc_client.post("/api/preview", json=request).raise_for_status()
    assert mise_execs(stubs) > before


def test_an_empty_mise_toml_is_not_the_same_as_none(wc_client, working_copy, path_tools, stubs):
    request = {"playbook": "servers.yml", "checkout": "working_copy"}

    working_copy.write({"mise.toml": None})
    wc_client.post("/api/preview", json=request).raise_for_status()
    working_copy.write({"mise.toml": ""})
    wc_client.post("/api/preview", json=request).raise_for_status()

    assert mise_installs(stubs) == 1
