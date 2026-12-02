"""Platform status journey.

Journey:   An operator checks that a freshly started backend is healthy: the api, cascade and the plugin subsystem
           report up, the test plugin is installed without errors, the scheduler and the maintenance thread are
           running, an admin triggers a maintenance cleanup which completes, a regular user is refused that trigger,
           and a notification emitted by the backend reaches a websocket client.
Actors:    user, admin
Class:     shared
Covers:    status.get, status.threads, plugin.list, admin.maintenance.trigger, admin.refuse-non-admin, notification.websocket
Not here:  plugin enable, disable and settings changes (plugin_administration), gateway kill and restart (gateway_resilience)
"""

from tests.runner.context import ScenarioContext
from tests.runner.notifications import connect_notifications, wait_notification
from tests.runner.spec import ScenarioSpec

SPEC = ScenarioSpec(name="platform_status", timeout_s=120, roles=frozenset({"user", "admin"}), tags=frozenset({"smoke"}))

TEST_PLUGIN_KEY = "store='localTest' local='single'"
COLLECTOR_THREAD = "database-garbage-collector"


def run(ctx: ScenarioContext) -> None:
    admin = ctx.admin
    user = ctx.user

    with ctx.step("status reports api, cascade and plugins up"):
        status = ctx.wait_until(
            lambda: user.get("/status", timeout=10),
            lambda r: r.json() if r.status_code == 200 and r.json().get("plugins") == "ok" else None,
            deadline_s=30,
            what="plugins did not report ok",
        )
        assert status["api"] == "up", status
        assert status["cascade"] == "up", status

    with ctx.step("test plugin is installed without errors"):
        response = user.get("/plugin/list", timeout=10)
        assert response.is_success, response.text
        plugins = response.json()["plugins"]
        assert TEST_PLUGIN_KEY in plugins, f"test plugin not among {sorted(plugins)}"
        install_data = plugins[TEST_PLUGIN_KEY].get("install_data")
        assert install_data is not None, "test plugin has no install_data"
        severities = {e.get("severity") for e in install_data.get("install_errors", [])}
        assert not severities & {"error", "critical"}, f"install errors: {install_data['install_errors']}"

    with ctx.step("scheduler and maintenance threads are running"):
        threads = status["concurrency"]["threads"]
        collector = threads[COLLECTOR_THREAD]
        assert collector["alive"] is True, collector
        assert collector["stage"] == 2, collector
        assert collector["component_status"]["state"] in ("idle", "querying"), collector
        assert status["scheduler"] == "up", status

    with ctx.step("admin triggers maintenance and it completes"):

        def collector_status() -> dict:
            response = admin.get("/status", timeout=10)
            response.raise_for_status()
            return response.json()["concurrency"]["threads"][COLLECTOR_THREAD]["component_status"]

        before = collector_status()["last_success_at"]
        admin.post("/admin/triggerCleanup", timeout=10).raise_for_status()

        def finished(component: dict) -> dict | None:
            success = component["last_success_at"]
            return component if success is not None and (before is None or success > before) else None

        done = ctx.wait_until(collector_status, finished, deadline_s=20, what="maintenance did not complete")
        assert done["last_result"]["total_rows"] >= 0, done

    with ctx.step("regular user is refused the maintenance trigger"):
        assert user.post("/admin/triggerCleanup", timeout=10).status_code == 403

    with ctx.step("test notification reaches the websocket client"):
        identifier = ctx.user_email
        with connect_notifications(user) as websocket:
            response = user.post("/notification/testNotification", json={"identifier": identifier}, timeout=10)
            assert response.is_success, response.text
            notification = wait_notification(
                websocket, "notification", "testNotification", deadline_s=15, context_match={"identifier": identifier}
            )
        assert identifier in notification["text"], notification
