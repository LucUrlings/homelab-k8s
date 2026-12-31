#!/usr/bin/env python3
"""Stage empty Ryzen directories. Default to read-only checks and server dry runs."""
import argparse
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
PATCH = HERE.parents[2] / "talos/patches/devstation-aether-01.yaml"
STORAGE = HERE.parent / "native-storage.yaml"
CFG = Path.home() / ".talos/aether"
IP, NODE = "192.168.1.125", "aether-01"
APP = "agent-devstation"
TARGET = "/var/mnt/devstation"
OLD = {f"{APP}-{name}-local" for name in ("home", "workspaces")}
IMAGE = "docker.io/library/python:3.15-slim-bookworm@sha256:d774b04182cb28e408cc2857045ca7de23fcd4e813e901ea7c7038c0f43c8017"
K = ["kubectl", "--kubeconfig", str(CFG / "kubeconfig"), "--context", "admin@aether",
     "--request-timeout=15s"]
T = ["talosctl", "--talosconfig", str(CFG / "talosconfig"), "-e", IP, "-n", IP]
JOB = "devstation-prepare-xfs"


def check(ok, why):
    if not ok:
        raise SystemExit("STOP " + why)


def call(args, body=None):
    p = subprocess.run(args, text=True, capture_output=True, input=body, timeout=40)
    if p.returncode:
        # Keep machine config and command payloads out of logs.
        if args[:len(T)] == T and "machineconfig" in args:
            raise SystemExit("STOP Talos rejected the directory patch. Check its dry run locally.")
        raise RuntimeError(p.stderr.strip()[:400] or "Command failed")
    return p.stdout.strip()


def get(*args):
    return json.loads(call(K + ["get", *args, "-o", "json"]))


def healthy():
    check(call(K + ["get", "--raw=/readyz"]) == "ok", "API not ready")
    node = get("node", NODE)
    state = {c["type"]: c["status"] for c in node["status"]["conditions"]}
    check(node["metadata"]["labels"]["kubernetes.io/hostname"] == NODE
          and node["status"]["nodeInfo"]["architecture"] == "amd64"
          and IP in [a["address"] for a in node["status"]["addresses"] if a["type"] == "InternalIP"]
          and state.get("Ready") == "True" and state.get("MemoryPressure") == "False"
          and state.get("DiskPressure") == "False", "Check Ryzen identity, memory and disk")
    app = get("applications.argoproj.io", APP, "-n", "argocd")
    check(app["spec"]["syncPolicy"]["automated"]["enabled"] is False
          and not app.get("operation"), "Devstation must stay manual with no sync in progress")
    pods = [p for p in get("pods", "-n", APP)["items"]
            if p["metadata"]["name"].startswith(APP + "-")
            and p["status"]["phase"] not in ("Succeeded", "Failed")]
    check(len(pods) == 1, "Expected one Devstation pod")
    pod = pods[0]
    claims = {v["persistentVolumeClaim"]["claimName"] for v in pod["spec"]["volumes"]
              if "persistentVolumeClaim" in v}
    check(claims == OLD and pod["spec"]["nodeName"] == NODE and not pod["metadata"].get("deletionTimestamp")
          and any(c["type"] == "Ready" and c["status"] == "True" for c in pod["status"]["conditions"]),
          "Expected a ready editor on the original claims")
    return pod["metadata"]["uid"], sorted((c["name"], c["containerID"], c["restartCount"])
                                         for c in pod["status"]["containerStatuses"])


def disk():
    rows = [line.split() for line in call(T + ["read", "/proc/1/mountinfo"]).splitlines()]
    roots = [r for r in rows if r[4] == "/var"]
    check(len(roots) == 1 and roots[0][3] == "/" and roots[0][-3:-1] == ["xfs", "/dev/nvme0n1p4"]
          and "prjquota" in roots[0][-1].split(",") and "rw" in roots[0][5].split(",")
          and re.fullmatch(r"\d+:\d+", roots[0][2]), "Check Ryzen /var XFS mount and project quotas")
    device = roots[0][2]
    targets = [r for r in rows if r[4] == TARGET]
    check(not any(r[4] == "/var/mnt" or r[4].startswith(TARGET + "/") for r in rows),
          "Unexpected parent or child mount")
    if targets:
        check(len(targets) == 1 and targets[0][2:4] == [device, "/mnt/devstation"]
              and targets[0][-3] == "xfs" and "rw" in targets[0][5].split(",")
              and "noexec" not in targets[0][5].split(","), "Unexpected Devstation mount")
    return device, bool(targets)


def preflight():
    original = healthy()
    claims = get("pvc", "-n", APP)["items"]
    check({c["metadata"]["name"] for c in claims} == OLD and
          all(c["spec"]["storageClassName"] == "longhorn-local" and c["status"]["phase"] == "Bound"
              and not c["metadata"].get("deletionTimestamp") for c in claims),
          "Expected only the two bound Longhorn claims")
    for pv in get("pv")["items"]:
        spec = pv["spec"]
        source = (spec.get("local") or spec.get("hostPath") or {}).get("path")
        if source:
            path = Path(source)
            check(Path(TARGET) not in (path, *path.parents) and path not in Path(TARGET).parents,
                  "A PV overlaps the proposed path")
    device, mounted = disk()
    volumes = call(T + ["get", "volumestatus"])
    check("u-storage" not in volumes and "EPHEMERAL" in volumes, "Check Ryzen volume inventory")
    if mounted:
        check("u-devstation" in volumes, "Unrecognized directory mount")
    else:
        entries = [line.split(maxsplit=9) for line in call(T + ["ls", "-l", "/var/mnt"]).splitlines()
                   if line.strip() and not line.startswith("NODE")]
        check(all(len(row) == 10 and row[0] == IP and row[1].startswith("d") for row in entries)
              and {row[-1] for row in entries} == {".", "longhorn"} and "u-devstation" not in volumes,
              "Inspect /var/mnt and u-devstation before preparing storage")
    print(call(K + ["create", "--dry-run=server", "-f", str(STORAGE), "-o", "name"]))
    return original, device, mounted


def job(device, name=JOB, verify_only=False):
    caps = ["SYS_ADMIN"] if verify_only else ["SYS_ADMIN", "FOWNER", "CHOWN", "FSETID"]
    container = dict(
        name="verify" if verify_only else "prepare", image=IMAGE, imagePullPolicy="IfNotPresent",
        command=["python3", "-I", "-B", "-S", "-c", (HERE / "prepare_xfs.py").read_text(), device,
                 "verify" if verify_only else "prepare"],
        resources=dict(requests=dict(cpu="10m", memory="16Mi"), limits=dict(cpu="150m", memory="64Mi")),
        # XFS project quota administration requires SYS_ADMIN for this one Job.
        securityContext=dict(runAsUser=0, runAsGroup=0, readOnlyRootFilesystem=True,
                             capabilities=dict(drop=["ALL"], add=caps)),
        volumeMounts=[dict(name="target", mountPath="/target", readOnly=verify_only)])
    pod = dict(nodeSelector={"kubernetes.io/hostname": NODE}, restartPolicy="Never",
               automountServiceAccountToken=False, enableServiceLinks=False,
               securityContext=dict(seccompProfile=dict(type="RuntimeDefault")),
               containers=[container], volumes=[dict(name="target", hostPath=dict(path=TARGET, type="Directory"))])
    return json.dumps(dict(apiVersion="batch/v1", kind="Job", metadata=dict(namespace="kube-system", name=name),
                           spec=dict(backoffLimit=0, activeDeadlineSeconds=600, ttlSecondsAfterFinished=900,
                                     template=dict(spec=pod))))


def observe(name):
    end = time.monotonic() + 660
    while time.monotonic() < end:
        try:
            state = get("job", name, "-n", "kube-system").get("status", {})
        except (RuntimeError, subprocess.TimeoutExpired):
            print("Waiting for API connectivity. No second Job will be submitted.", flush=True)
            time.sleep(10)
            continue
        terminal = {c["type"] for c in state.get("conditions", []) if c["status"] == "True"}
        if terminal & {"Complete", "Failed"}:
            print(call(K + ["-n", "kube-system", "logs", "job/" + name, "--pod-running-timeout=5s"]))
            check("Complete" in terminal and "Failed" not in terminal, "Inspect preparation Job")
            return
        time.sleep(4)
    raise SystemExit("STOP Check the Job and its logs before retrying")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--verify-only", action="store_true", help="Mount existing directories read-only")
    args = parser.parse_args()
    print("Checking API, Ryzen, current editor, storage and server dry runs.", flush=True)
    original, device, mounted = preflight()
    check(mounted or not args.verify_only, "Verification requires the existing Talos mount")
    name = "devstation-verify-xfs-" + secrets.token_hex(4) if args.verify_only else JOB
    patch = T + ["patch", "machineconfig", "--mode=no-reboot", "--patch", "@" + str(PATCH)]
    if not mounted:
        call(patch + ["--dry-run"])
    create = K + ["-n", "kube-system", "create", "-f", "-", "-o", "name"]
    body = job(device, name, args.verify_only)
    print(call(create + ["--dry-run=server"], body))
    if not (args.prepare or args.verify_only):
        print("PASS Preflight only. No changes.")
        return
    check(healthy() == original and disk() == (device, mounted), "Editor or disk changed")
    if not mounted:
        print("Adding only the Talos directory volume on aether-01. No reboot.", flush=True)
        call(patch)
        for _ in range(30):
            if disk() == (device, True):
                break
            time.sleep(2)
    check(disk() == (device, True) and healthy() == original, "Check Talos mount and editor")
    print("Submitting kube-system/job/" + name, flush=True)
    print(call(create, body), flush=True)
    observe(name)
    check(disk() == (device, True) and healthy() == original, "Recheck the mount and running editor")
    print("PASS Empty native storage verified. Same editor containers on the original claims. No sync.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, KeyError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"STOP {str(exc)[:400]}. Inspect any submitted Job before retrying.")
