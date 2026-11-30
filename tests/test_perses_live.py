#!/usr/bin/env python3
"""Integration test against a RUNNING Perses - a throwaway one, never yours.

  tests/perses-live.sh           starts persesdev/perses on 127.0.0.1, runs this, removes it

Skipped unless PERSES_URL is set. `percli lint` (CI) only checks syntax and
references offline; the plugin fields (StatChart, TimeSeriesChart, the
Prometheus query spec) are only validated by a server that has the plugins
loaded. This test makes that server accept the bundled project and dashboard,
reads them back, and checks that a broken panel IS refused - otherwise "accepted"
would prove nothing.
"""

import copy
import json
import os
import pathlib
import unittest
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
URL = os.environ.get("PERSES_URL", "").rstrip("/")


def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(URL + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.read().decode(errors="replace")


@unittest.skipUnless(URL, "PERSES_URL not set - run tests/perses-live.sh")
class PersesLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        host = urllib.request.urlparse(URL).hostname
        # A safety catch: this test writes. Only a local throwaway instance.
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise unittest.SkipTest(f"refusing to write to {host} - local instances only")
        cls.project = json.loads((ROOT / "perses" / "project.json").read_text(encoding="utf-8"))
        cls.dashboard = json.loads((ROOT / "perses" / "atmotube-dashboard.json").read_text(encoding="utf-8"))
        status, body = call("POST", "/api/v1/projects", cls.project)
        if status not in (200, 409):
            raise AssertionError(f"project refused: {status} {body}")

    def test_1_dashboard_is_accepted_and_reads_back_unchanged(self):
        name = self.dashboard["metadata"]["name"]
        project = self.dashboard["metadata"]["project"]
        call("DELETE", f"/api/v1/projects/{project}/dashboards/{name}")
        status, body = call("POST", f"/api/v1/projects/{project}/dashboards", self.dashboard)
        self.assertEqual(status, 200, body)
        status, got = call("GET", f"/api/v1/projects/{project}/dashboards/{name}")
        self.assertEqual(status, 200, got)
        self.assertEqual(set(got["spec"]["panels"]), set(self.dashboard["spec"]["panels"]))
        queries = lambda d: sorted(q["spec"]["plugin"]["spec"]["query"]  # noqa: E731
                                   for p in d["spec"]["panels"].values()
                                   for q in p["spec"].get("queries", []))
        self.assertEqual(queries(got), queries(self.dashboard))

    def test_2_a_broken_panel_is_refused(self):
        broken = copy.deepcopy(self.dashboard)
        broken["metadata"]["name"] = "atmotube-broken"
        panel = next(iter(broken["spec"]["panels"].values()))
        panel["spec"]["plugin"]["spec"]["noSuchField"] = 1
        status, body = call("POST", f"/api/v1/projects/{broken['metadata']['project']}/dashboards", broken)
        call("DELETE", f"/api/v1/projects/{broken['metadata']['project']}/dashboards/atmotube-broken")
        self.assertGreaterEqual(status, 400, "Perses accepted an invalid panel - plugin "
                                "validation is off, so test_1 proves nothing")


if __name__ == "__main__":
    unittest.main(verbosity=2)
