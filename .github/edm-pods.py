"""Exercise the pinned Digestwerk reconciler against isolated local EDM pods."""
import json
import os
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from delivery.cluster import RolloutFailure
from delivery.publish import reconcile
from delivery.tools import Registry, run
from tests.registry_acceptance import FixedDatabase, MemoryIssues, PodCluster, REGISTRY

READY = "/app/edm-validator/"


class EdmPods(PodCluster):
    def wait_ready(self, value):
        assert self.running() == {value}
        local = build_opener(ProxyHandler({})).open
        for _ in range(65):
            try:
                with local("http://" + self.address + READY, timeout=2) as response:
                    assert response.status == 200 and b"explorer" in response.read().lower()
                    return
            except OSError:
                time.sleep(1)
        raise RolloutFailure("EDM readiness failed")


def main():
    if not __debug__:
        raise RuntimeError("Run without -O so that all assertions are checked")
    with tempfile.TemporaryDirectory() as work, ExitStack() as cleanup:
        temp = Path(work)
        cid = run("podman", "run", "-d", "-p", "127.0.0.1::5000", REGISTRY)
        cleanup.callback(run, "podman", "rm", "-f", "-v", cid)
        host = run("podman", "port", cid, "5000/tcp").splitlines()[0]
        assert host.startswith("127.0.0.1:")
        os.environ["REGCTL_CONFIG"] = str(temp / "regctl.json")
        run("regctl", "registry", "set", host, "--tls", "disabled")
        registry = Registry(host + "/acceptance/edm-validator")
        cluster = EdmPods(registry)
        cleanup.callback(cluster.stop)
        feed, issues = FixedDatabase(), MemoryIssues()

        def build(tag, broken=False):
            # Use the actual runtime stage with the locally verified JAR.
            stage = "FROM " + Path("Dockerfile").read_text().rsplit("FROM ", 1)[1]
            stage = stage.replace("--from=build /workspace/target/", "")
            if broken:
                stage += "\nENV APP_BASE_PATH=/deliberately-broken\n"
            path = temp / "Containerfile"
            path.write_text(stage)
            ref = registry.image + ":" + tag
            run("podman", "build", "--platform=linux/amd64", "--format=oci",
                "-f", str(path), "-t", ref, "target")
            cleanup.callback(run, "podman", "untag", ref)
            run("podman", "push", "--tls-verify=false", ref)
            value = registry.lookup(tag)
            print(tag, value, flush=True)
            return value

        def deliver(value):
            # Fixed advisory feed and local-only approvals. No GHCR writes.
            problems = reconcile(value, registry, cluster, feed, lambda _: None, lambda: True)
            issues.sync(problems, "http://localhost/acceptance")
            return problems

        good = build("good")
        assert not deliver(good)
        bad = build("bad", True)
        feed.blocked = bad
        for _ in range(3):
            assert deliver(bad) and registry.lookup("rolling") == good
        assert issues.writes == ["POST"]
        print("3 blocks, 1 POST, rolling", good, flush=True)
        feed.blocked = None
        assert deliver(bad)
        assert cluster.attempts == [good, bad, good]
        assert registry.lookup("withdrawn-" + bad[7:]) == bad
        assert deliver(bad) and cluster.attempts == [good, bad, good]
        assert registry.lookup("rolling") == good and cluster.running() == {good}
        image_id = json.loads(run("podman", "inspect", cluster.container))[0]["Image"]
        print(json.dumps(dict(rolling=good, withdrawn=bad, imageID=image_id,
                              manifest_config=registry.config_digest(good), http=200)))


if __name__ == "__main__":
    main()
