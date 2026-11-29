"""README screenshots: the Launch screen and a finished Run page, desktop and phone, from demo data.

Not part of a normal test run: it carries the ``screenshots`` marker, which the default ``addopts``
deselect, and it skips when Playwright isn't installed. ``mise run screenshots`` builds the frontend,
installs Chromium and runs it with ``-m screenshots``; it overwrites the PNGs in ``docs/screenshots/``.

The data is the real app behind the usual harness (stub toolchain, local bare remote, injected clock),
seeded with a demo repo. Git dates, the app clock and the browser clock are pinned, so a rerun with no
code changes gives the same images.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from conftest import DEFAULT_TREE, IDENTITY_HEADER, Remote, wait_for_run, wait_until

pytestmark = pytest.mark.screenshots
sync_api = pytest.importorskip("playwright.sync_api", reason="needs the screenshots dependency group")

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "frontend" / "dist"
OUT = ROOT / "docs" / "screenshots"

OPERATOR = "operator@example.com"
EPOCH = datetime(2026, 11, 25, 9, 0, 0, tzinfo=UTC)
GIT_DATE = "2026-11-24T16:20:00+00:00"
VIEWPORTS = {"desktop": (1440, 900), "phone": (390, 844)}

HOSTS = ["web-01.example.com", "web-02.example.com", "db-01.example.com"]
WEB = HOSTS[:2]
DB = HOSTS[2:]

INVENTORY = """\
[webservers]
web-01.example.com
web-02.example.com

[databases]
db-01.example.com
"""

DEMO_TREE = {
    "ansible.cfg": "[defaults]\ninventory=hosts/inventory\n",
    "mise.toml": '[tools]\n"pipx:ansible-core" = "2.22.0"\n',
    "collections/requirements.yml": "---\ncollections:\n  - name: community.general\n",
    "hosts/inventory": INVENTORY,
    "locomotive.yml": (
        "tags:\n"
        "  base: Packages, users and time sync every host needs\n"
        "  hardening: SSH, firewall and sysctl lockdown\n"
        "  nginx: Install nginx and deploy the site configs\n"
        "  postgres: Install PostgreSQL and tune it for the host\n"
        "  backups: Nightly dumps shipped to object storage\n"
    ),
    "playbooks/site.yml": (
        "# The whole fleet: base setup and hardening everywhere, then web and database roles.\n"
        "#\n"
        "# Safe to rerun; every task is idempotent.\n"
        "- import_playbook: webservers.yml\n"
        "- import_playbook: database.yml\n"
    ),
    "playbooks/webservers.yml": (
        "# Web tier: nginx, TLS certificates and the site configs.\n"
        "- hosts: webservers\n  tasks: []\n"
    ),
    "playbooks/database.yml": (
        "# PostgreSQL primary with nightly backups.\n"
        "- hosts: databases\n  tasks: []\n"
    ),
}


def _preview_task(name: str, tags: list[str], action: str, role: str | None = None) -> dict:
    return {"name": name, "role": role, "action": action, "tags": tags, "selected": True, "include": None}


SITE_PREVIEW = {
    "ok": True,
    "plays": [
        {
            "name": "Web tier", "pattern": "webservers", "hosts": WEB, "all_hosts": HOSTS,
            "tags": ["base", "hardening", "nginx"],
            "tasks": [
                _preview_task("Install base packages", ["base"], "ansible.builtin.apt", "base"),
                _preview_task("Harden sshd_config", ["hardening"], "ansible.builtin.template", "hardening"),
                _preview_task("Install nginx", ["nginx"], "ansible.builtin.apt", "nginx"),
                _preview_task("Deploy site configs", ["nginx"], "ansible.builtin.template", "nginx"),
            ],
        },
        {
            "name": "Databases", "pattern": "databases", "hosts": DB, "all_hosts": HOSTS,
            "tags": ["base", "postgres", "backups"],
            "tasks": [
                _preview_task("Install base packages", ["base"], "ansible.builtin.apt", "base"),
                _preview_task("Install PostgreSQL", ["postgres"], "ansible.builtin.apt", "postgres"),
                _preview_task("Schedule nightly backups", ["backups"], "ansible.builtin.cron", "backups"),
            ],
        },
    ],
    "hosts": HOSTS,
    "all_hosts": HOSTS,
    "unmatched": [],
    "tags": ["backups", "base", "hardening", "nginx", "postgres"],
    "groups": [
        {"name": "all", "children": ["ungrouped", "webservers", "databases"], "hosts": HOSTS},
        {"name": "webservers", "children": [], "hosts": WEB},
        {"name": "databases", "children": [], "hosts": DB},
    ],
}


# --------------------------------------------------------------------------- the demo Run's events


def _banner(kind: str, name: str) -> str:
    return f"\n{kind} [{name}] " + "*" * (70 - len(name))


def _play(name: str) -> dict:
    return {
        "event": "playbook_on_play_start",
        "stdout": _banner("PLAY", name),
        "event_data": {"play": name},
    }


def _task_start(name: str, uuid: str, play: str) -> dict:
    return {
        "event": "playbook_on_task_start",
        "stdout": _banner("TASK", name),
        "event_data": {"task": name, "task_uuid": uuid, "task_path": "playbooks/site.yml:4", "play": play},
    }


def _result(host: str, uuid: str, changed: bool = False, skipped: bool = False) -> dict:
    if skipped:
        return {"event": "runner_on_skipped", "stdout": f"skipping: [{host}]",
                "event_data": {"host": host, "task_uuid": uuid}}
    return {
        "event": "runner_on_ok",
        "stdout": f"{'changed' if changed else 'ok'}: [{host}]",
        "event_data": {"host": host, "task_uuid": uuid, "res": {"changed": changed}},
    }


def _recap(per_host: dict[str, tuple[int, int, int]]) -> dict:
    """per_host: host -> (ok, changed, skipped)."""
    lines = [
        f"{h:<24}: ok={ok:<4} changed={ch:<4} unreachable=0    failed=0    skipped={sk:<4} rescued=0    ignored=0"
        for h, (ok, ch, sk) in per_host.items()
    ]
    return {
        "event": "playbook_on_stats",
        "stdout": "\nPLAY RECAP " + "*" * 62 + "\n" + "\n".join(lines),
        "event_data": {
            "ok": {h: v[0] for h, v in per_host.items()},
            "changed": {h: v[1] for h, v in per_host.items() if v[1]},
            "skipped": {h: v[2] for h, v in per_host.items() if v[2]},
            "failures": {},
            "dark": {},
        },
    }


def _site_events() -> list[dict]:
    """site.yml on every host: (task name, hosts that changed, hosts that skipped) per play."""
    plays = {
        "Web tier": (WEB, [
            ("Gathering Facts", [], []),
            ("base : Install base packages", [], []),
            ("base : Set the time zone", [], []),
            ("hardening : Harden sshd_config", ["web-02.example.com"], []),
            ("hardening : Allow HTTP and HTTPS through the firewall", [], []),
            ("nginx : Install nginx", [], []),
            ("nginx : Deploy site configs", WEB, []),
            ("nginx : Renew TLS certificates", [], ["web-01.example.com"]),
        ]),
        "Databases": (DB, [
            ("Gathering Facts", [], []),
            ("base : Install base packages", [], []),
            ("base : Set the time zone", [], []),
            ("postgres : Install PostgreSQL", [], []),
            ("postgres : Tune postgresql.conf", DB, []),
            ("backups : Schedule nightly backups", [], []),
        ]),
    }
    events: list[dict] = [{"event": "playbook_on_start", "stdout": ""}]
    counts = {h: [0, 0, 0] for h in HOSTS}
    n = 0
    for play, (hosts, tasks) in plays.items():
        events.append(_play(play))
        for name, changed, skipped in tasks:
            n += 1
            uuid = f"t{n}"
            events.append(_task_start(name, uuid, play))
            for host in hosts:
                is_skipped = host in skipped
                is_changed = host in changed
                events.append(_result(host, uuid, changed=is_changed, skipped=is_skipped))
                if is_skipped:
                    counts[host][2] += 1
                else:
                    counts[host][0] += 1
                    counts[host][1] += is_changed
    events.append(_recap({h: tuple(c) for h, c in counts.items()}))
    return events


def _short_events(play: str, hosts: list[str], tasks: list[str]) -> list[dict]:
    events: list[dict] = [{"event": "playbook_on_start", "stdout": ""}, _play(play)]
    for i, name in enumerate(tasks, start=1):
        events.append(_task_start(name, f"s{i}", play))
        events += [_result(h, f"s{i}") for h in hosts]
    events.append(_recap({h: (len(tasks), 0, 0) for h in hosts}))
    return events


# --------------------------------------------------------------------------- fixtures


@pytest.fixture(autouse=True)
def pinned_git_dates(monkeypatch: pytest.MonkeyPatch) -> None:
    """Autouse, so it applies before the harness ``remote`` makes its first commit: fixed SHAs."""
    monkeypatch.setenv("GIT_AUTHOR_DATE", GIT_DATE)
    monkeypatch.setenv("GIT_COMMITTER_DATE", GIT_DATE)


@pytest.fixture
def remote(remote: Remote) -> Remote:
    """The harness remote, rewritten as the demo repo."""
    gone = {path: None for path in DEFAULT_TREE if path not in DEMO_TREE}
    remote.commit({**gone, **DEMO_TREE}, message="Demo fleet")
    return remote


def _seed_run(client, clock, stubs, playbook: str, events: list[dict], seconds: float, **body) -> int:
    """A finished Run of ``playbook`` (each seeded once) that took ``seconds`` on the injected clock."""
    gate = f"gate-{playbook}"
    stubs.script(runner={"events": events, "rc": 0, "gate_after": 1, "gate": gate})
    run_id = client.post("/api/runs", json={"playbook": playbook, **body}).raise_for_status().json()["id"]
    wait_until(lambda: client.get(f"/api/runs/{run_id}").json()["status"] == "running")
    clock.advance(seconds=seconds)
    stubs.release_gate(gate)
    assert wait_for_run(client, run_id)["status"] == "succeeded"
    return run_id


# --------------------------------------------------------------------------- the capture


def test_capture_readme_screenshots(start_app, clock, stubs):
    assert (DIST / "index.html").is_file(), "build the frontend first (mise run screenshots does)"
    clock.set(EPOCH)
    stubs.script(preview=SITE_PREVIEW)
    client = start_app(
        static_dir=DIST,
        hidden_playbooks=[],
        allowlist=[OPERATOR],
        mcp_tokens=[],
        public_hostname=None,
    )
    client.headers[IDENTITY_HEADER] = OPERATOR

    _seed_run(client, clock, stubs, "database.yml",
              _short_events("Databases", DB, ["Gathering Facts", "postgres : Install PostgreSQL"]), 38, check=False)
    clock.advance(hours=2, minutes=11)
    _seed_run(client, clock, stubs, "webservers.yml",
              _short_events("Web tier", WEB, ["Gathering Facts", "nginx : Install nginx"]), 52, check=True)
    clock.advance(hours=3, minutes=4)
    run_id = _seed_run(client, clock, stubs, "site.yml", _site_events(), 154, check=False)
    clock.advance(minutes=6)

    OUT.mkdir(parents=True, exist_ok=True)
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            for size, (width, height) in VIEWPORTS.items():
                context = browser.new_context(
                    viewport={"width": width, "height": height},
                    device_scale_factor=2,
                    locale="en-US",
                    timezone_id="UTC",
                    extra_http_headers={IDENTITY_HEADER: OPERATOR},
                )
                page = context.new_page()
                page.clock.set_fixed_time(clock.now())

                page.goto(f"{client.base_url}/")
                page.get_by_role("button", name="site.yml").click()
                page.get_by_text("Nightly dumps shipped to object storage").wait_for()
                page.get_by_text("Schedule nightly backups").first.wait_for()
                if size == "phone":  # the Tags card is below the fold: bring the Description and Tags up
                    page.get_by_text("Safe to rerun; every task is idempotent.").last.evaluate(
                        "el => el.parentElement.scrollIntoView({block: 'start'})"
                    )
                _settle(page)
                _assert_host_names_fit(page, size)
                page.screenshot(path=OUT / f"launch-{size}.png")

                page.goto(f"{client.base_url}/runs/{run_id}")
                page.get_by_text("PLAY RECAP").first.wait_for()
                if size == "phone":  # the phone layout starts the task grid collapsed to a summary line
                    page.get_by_role("button", name="tasks").click()
                page.get_by_text("Tune postgresql.conf").first.wait_for()
                _settle(page)
                page.screenshot(path=OUT / f"run-{size}.png")
                context.close()
        finally:
            browser.close()

    for size in VIEWPORTS:
        for screen in ("launch", "run"):
            assert (OUT / f"{screen}-{size}.png").stat().st_size > 0


def _assert_host_names_fit(page, size: str) -> None:
    """Each host name in the Hosts card sits on one line, inside its checkbox box."""
    for host in HOSTS:
        fit = page.locator(f'label span[title="{host}"]').evaluate(
            """span => {
                const box = span.closest('label');
                const lineHeight = parseFloat(getComputedStyle(span).lineHeight);
                return {
                    // a wrapped name is two lines tall; 1.5 lines leaves room for rounding
                    oneLine: span.offsetHeight <= lineHeight * 1.5,
                    inside: box.scrollWidth <= box.clientWidth,
                };
            }"""
        )
        assert fit == {"oneLine": True, "inside": True}, f"{host} at {size}: {fit}"


def _settle(page) -> None:
    """Let fonts load and transitions finish before the shot."""
    page.evaluate("document.fonts.ready")
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(300)
