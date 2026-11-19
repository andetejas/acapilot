"""Environment comparison: pairing, snapshots, masking and the compare screen."""
import asyncio

from test_ui import wait_until
from textual.widgets import DataTable, OptionList

from acapilot import compare
from acapilot.config import Config
from acapilot.mock import MockAzure
from acapilot.models import AppInfo
from acapilot.ui.app import Acapilot
from acapilot.ui.compare import CompareScreen


def app_info(name, env):
    return AppInfo(id=f"/subscriptions/s/resourceGroups/rg-{env}/providers/Microsoft.App/containerApps/{name}",
                   name=name, env=env, rg=f"rg-{env}", sub="s", location="westeurope", prov="Succeeded",
                   running="Running", latest=f"{name}--1", ready=f"{name}--1", fqdn="", event_stream="")


def app_json(env="dev", memory="1Gi", image_tag="1.0.1", extra_env=(), min_replicas=1, kv="vault-demo-dev"):
    return {"identity": {"type": "UserAssigned", "userAssignedIdentities": {"/subs/x/id-demo": {}}},
            "properties": {
                "workloadProfileName": "Consumption",
                "configuration": {
                    "activeRevisionsMode": "Single",
                    "ingress": {"external": False, "targetPort": 8080, "transport": "Auto",
                                "traffic": [{"latestRevision": True, "weight": 100}]},
                    "secrets": [{"name": "db-password"},
                                {"name": "sb", "keyVaultUrl": f"https://{kv}.vault.azure.net/secrets/sb/abc123",
                                 "identity": "/subs/x/id-demo"}],
                    "registries": [{"server": "registry.example.invalid", "identity": "/subs/x/id-demo"}]},
                "template": {
                    "containers": [{
                        "name": "api", "image": f"registry.example.invalid/api:{image_tag}",
                        "resources": {"cpu": 0.5, "memory": memory},
                        "env": [{"name": "PROFILE", "value": env},
                                {"name": "PRICING_URL", "value": f"https://pricing-{env}.example.com"},
                                {"name": "DB_PASSWORD", "secretRef": "db-password"},
                                {"name": "STORAGE_CONN", "value": f"AccountKey=abc{env}=="},
                                *extra_env],
                        "probes": [{"type": "Readiness", "httpGet": {"path": "/ready", "port": 8080}}]}],
                    "scale": {"minReplicas": min_replicas, "maxReplicas": 5}}}}


def rows_by_item(rows):
    return {(r.area, r.item): r for r in rows}


def test_pairs_the_same_app_across_environments():
    apps = [app_info("orders-api", "cae-dev"), app_info("orders-api", "cae-uat"), app_info("billing", "cae-uat"),
            app_info("orders-api-dev", "shared"), app_info("orders-api", "cae-dev-2")]
    source = apps[0]
    names = [(a.name, a.env) for a in compare.counterparts(source, apps)]
    assert ("orders-api", "cae-uat") in names and ("orders-api-dev", "shared") in names
    assert ("billing", "cae-uat") not in names
    assert compare.env_word("demo-aca-uat") == "uat" and compare.base_name("orders-api-prd") == "orders-api"


def test_differences_expected_differences_and_one_sided_items():
    left = compare.snapshot(app_json("dev"))
    right = compare.snapshot(app_json("uat", memory="2Gi", image_tag="1.0.2", min_replicas=0, kv="vault-demo-uat",
                                      extra_env=[{"name": "NEW_FLAG", "value": "on"}]))
    rows = rows_by_item(compare.diff(left, right, "cae-dev", "cae-uat"))
    assert rows[("image", "image")].status == compare.CHANGED
    assert rows[("resources", "memory")].status == compare.CHANGED
    assert rows[("scale", "min replicas")].status == compare.CHANGED
    assert rows[("env", "PROFILE")].status == compare.EXPECTED          # dev vs uat only
    assert rows[("env", "PRICING_URL")].status == compare.EXPECTED
    assert rows[("secrets", "sb")].status == compare.EXPECTED           # vault-demo-dev vs vault-demo-uat
    assert rows[("env", "NEW_FLAG")].status == compare.ONLY_RIGHT
    assert rows[("env", "DB_PASSWORD")].status == compare.SAME
    assert rows[("probes", "Readiness")].status == compare.SAME


def test_secret_values_are_never_shown_but_still_compared():
    left = compare.snapshot(app_json("dev"))
    right = compare.snapshot(app_json("uat"))
    row = rows_by_item(compare.diff(left, right, "dev", "uat"))[("env", "STORAGE_CONN")]
    assert row.status == compare.CHANGED
    assert "abc" not in row.left and "abc" not in row.right and row.left.startswith("•")
    assert "sb/abc123" not in left["secrets"]["sb"]            # the Key Vault secret version is dropped
    report = compare.report_text(app_info("api", "dev"), app_info("api", "uat"),
                                 compare.diff(left, right, "dev", "uat"))
    assert "AccountKey" not in report


def test_identical_apps_report_no_differences():
    snap = compare.snapshot(app_json("dev"))
    rows = compare.diff(snap, snap, "dev", "dev")
    assert not any(r.differs for r in rows)
    assert "No differences" in compare.report_text(app_info("a", "dev"), app_info("a", "dev"), rows)


def test_c_compares_the_selected_app_with_another_environment():
    async def scenario():
        app = Acapilot(MockAzure(), "", [], 30, 8, "sh", True, "auto", config=Config())
        async with app.run_test(size=(160, 40)) as pilot:
            def billing_dev():
                return next((a for a in app.screen._visible()
                             if a.name == "billing-api" and a.env.endswith("dev")), None)
            assert await wait_until(pilot, lambda: billing_dev() is not None), "apps never loaded"
            screen = app.screen
            table = screen.query_one("#apps", DataTable)
            billing = next(a for a in screen._visible()
                           if a.name == "billing-api" and a.env.endswith("dev"))
            table.move_cursor(row=table.get_row_index(billing.id))
            await pilot.press("c")
            assert await wait_until(pilot, lambda: app.screen.query("#pick")), "no app picker"
            picker = app.screen.query_one("#pick", OptionList)      # qa and uat both match: ask which
            uat = next(i for i, o in enumerate(picker._options) if o.id and o.id.endswith("billing-api")
                       and "uat" in o.id)
            picker.highlighted = uat
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, CompareScreen) and app.screen.rows), \
                "compare never loaded"
            assert isinstance(app.screen, CompareScreen)
            shown = [str(app.screen.query_one("#diff", DataTable).get_row_at(i)[1])
                     for i in range(app.screen.query_one("#diff", DataTable).row_count)]
            assert "memory" in shown and "HTTP_TIMEOUT_MS" in shown
            assert "SERVER_PORT" not in shown                       # same on both sides: hidden by default
            await pilot.press("a")

            def all_items():
                table = app.screen.query_one("#diff", DataTable)
                return [str(table.get_row_at(i)[1]) for i in range(table.row_count)]
            assert await wait_until(pilot, lambda: "SERVER_PORT" in all_items())
            table = app.screen.query_one("#diff", DataTable)
            assert "SERVER_PORT" in [str(table.get_row_at(i)[1]) for i in range(table.row_count)]
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, CompareScreen))
    asyncio.run(scenario())
