"""acapilot doctor --live: read one real app and compare the shape of Azure's answers with the mock."""
import json

from acapilot import doctor, shapes
from acapilot.config import Config
from acapilot.mock import MockAzure

READ_ONLY = {"graph", "app", "revisions", "replicas", "diagnostic_detectors", "metrics", "activity", "subscriptions"}


class LiveClient(MockAzure):
    """A mock that answers like Azure (nulls) and remembers every call it received."""

    def __init__(self, **kw):
        super().__init__(azure_nulls=True)
        self.called = []
        self.fail_on = kw.get("fail_on", "")
        for name in ("graph", "app", "revisions", "replicas", "diagnostic_detectors", "metrics", "activity",
                     "restart_revision", "start_app", "stop_app", "set_env", "list_secrets"):
            setattr(self, name, self._spy(name, getattr(self, name)))

    def _spy(self, name, fn):
        def call(*args, **kwargs):
            self.called.append(name)
            if name == self.fail_on:
                raise RuntimeError("403 Forbidden for a name only a test knows")
            return fn(*args, **kwargs)
        return call

    def graph(self, query, subscription_ids):          # replaced by the spy above; kept for readability
        return [{"id": self.rows[0]["id"]}]


def live_doctor(client, **kw):
    d = doctor.Doctor(Config(), live=True, **kw)
    d.client, d.subscriptions = client, [{"subscriptionId": "0000-mock", "displayName": "DEMO-NONPROD (mock)"}]
    return d


def test_signature_records_types_and_nulls_but_no_values():
    doc = {"name": "billing-api", "properties": {"template": {"containers": [{"image": "acr.io/x:1", "n": 3},
                                                                              {"image": "acr.io/y:2", "n": None}],
                                                              "initContainers": None},
                                                 "tags": {"owner": "secret-team"}}}
    sig = shapes.signature(doc)
    assert sig["properties.template.containers[].image"] == ["str"]
    assert sig["properties.template.containers[].n"] == ["int", "null"]
    assert sig["properties.template.initContainers"] == ["null"]
    assert sig["properties.tags.{key}"] == ["str"]                    # tag names are data: not kept
    assert shapes.nulls(sig) == ["properties.template.containers[].n", "properties.template.initContainers"]
    text = json.dumps(sig)
    for value in ("billing-api", "acr.io", "secret-team", "owner"):
        assert value not in text


def test_gaps_report_fields_and_types_the_mock_lacks():
    real = {"a": ["str"], "b": ["list", "null"], "c": ["str"]}
    mock = {"a": ["str"], "b": ["list"]}
    found = {gap.path: str(gap) for gap in shapes.gaps(real, mock)}
    assert set(found) == {"b", "c"}
    assert "mock only list" in found["b"] and "no such field" in found["c"]


def test_live_check_does_nothing_without_the_flag():
    assert doctor.Doctor(Config()).check_live() is None


def test_live_check_reads_one_app_and_reports_nulls_and_differences(tmp_path):
    client = LiveClient()
    target = tmp_path / "shapes.json"
    results = live_doctor(client, shapes_file=str(target)).check_live()
    by_name = {c.name: c for c in results}
    assert by_name["Live target"].status == doctor.INFO
    for name in ("app", "revisions", "replicas", "detectors", "metrics", "activity"):
        assert by_name[f"Live {name}"].status == doctor.PASS, by_name[f"Live {name}"]
    assert "sent as null" in by_name["Live revisions"].detail
    assert by_name["Mock vs Azure"].status == doctor.INFO and "difference" in by_name["Mock vs Azure"].detail
    written = json.loads(target.read_text(encoding="utf-8"))
    assert "revisions" in written["shapes"]
    assert written["shapes"]["revisions"]["[].properties.template.initContainers"] == ["null"]
    text = target.read_text(encoding="utf-8")
    for value in ("demo-web", "example.invalid", "192.0.2.0", "db-password", "demo-aca"):
        assert value not in text, value        # field names and types only


def test_live_check_only_reads():
    client = LiveClient()
    live_doctor(client).check_live()
    assert client.called and set(client.called) <= READ_ONLY, set(client.called) - READ_ONLY


def test_a_probe_that_fails_is_a_warning_and_the_rest_still_run():
    client = LiveClient(fail_on="metrics")
    by_name = {c.name: c for c in live_doctor(client).check_live()}
    assert by_name["Live metrics"].status == doctor.WARN
    assert "a name only a test knows" in by_name["Live metrics"].detail      # the reason is shown
    assert by_name["Live activity"].status == doctor.PASS


def test_live_check_needs_a_sign_in():
    d = doctor.Doctor(Config(), live=True)
    assert [c.status for c in d.check_live()] == [doctor.SKIP]


def test_an_empty_answer_is_reported_as_nothing_to_compare_not_as_a_passed_check():
    client = LiveClient()
    client.activity = lambda *args, **kwargs: []
    by_name = {c.name: c for c in live_doctor(client).check_live()}
    assert by_name["Live activity"].status == doctor.INFO
    assert "nothing to compare" in by_name["Live activity"].detail
