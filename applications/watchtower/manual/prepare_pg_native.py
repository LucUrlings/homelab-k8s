#!/usr/bin/env python3
"""Aether only. Inspect with server dry runs, or prepare just the empty XFS destination."""
import argparse
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
PATCH = HERE.parents[2] / "talos/patches/watchtower-pg-aether-01.yaml"
STORAGE = HERE.parent / "storage.yaml"
CFG = Path.home() / ".talos/aether"
IP, NODE = "192.168.1.125", "aether-01"
NS, CL = "watchtower", "watchtower-postgres"
SRC, DEST, PV = CL + "-1", CL + "-2", CL + "-native-2"
SOURCE_VOLUME = "pvc-a035b3b8-4a57-46ac-9516-92b0c586baa9"
TARGET = "/var/mnt/watchtower-pg"
JOB = "watchtower-prepare-pg-xfs"
IMAGE = "docker.io/library/python:3.15-slim-bookworm@sha256:d774b04182cb28e408cc2857045ca7de23fcd4e813e901ea7c7038c0f43c8017"
K = ["kubectl", "--kubeconfig", str(CFG / "kubeconfig"), "--context=admin@aether", "--request-timeout=15s"]
T = ["talosctl", "--talosconfig", str(CFG / "talosconfig"), "-e", IP, "-n", IP]
GIB = 1 << 30


def check(ok, why):
    if not ok:
        raise SystemExit("STOP " + why)


def call(args, body=None):
    p = subprocess.run(args, text=True, capture_output=True, input=body, timeout=40)
    if p.returncode:
        # Never echo Talos configs, kubectl payloads, pod environments or database output.
        reason = next((w for w in ("forbidden", "not found", "timeout", "connection refused",
                                    "conflict", "denied", "invalid") if w in p.stderr.lower()), "failed")
        cmd = args[len(T):] if args[0] == T[0] else args[len(K):] if args[0] == K[0] else args
        check(False, " ".join(cmd[:2]) + " " + reason + ". Check the last step.")
    return p.stdout.strip()


def get(kind, name=None, ns=None):
    return json.loads(call(K + ["get", kind] + ([name] if name else [])
                           + (["-n", ns] if ns else []) + ["-o", "json"]))


def ready(obj):
    return any(c["type"] == "Ready" and c["status"] == "True"
               for c in obj.get("status", {}).get("conditions", [])) and not obj["metadata"].get("deletionTimestamp")


def healthy():
    check(call(K + ["get", "--raw=/readyz"]) == "ok", "API not ready")
    node = get("node", NODE)
    state = {c["type"]: c["status"] for c in node["status"]["conditions"]}
    check(ready(node) and not node["spec"].get("unschedulable")
          and node["metadata"]["labels"]["kubernetes.io/hostname"] == NODE
          and node["status"]["nodeInfo"]["architecture"] == "amd64"
          and IP in [a["address"] for a in node["status"]["addresses"] if a["type"] == "InternalIP"]
          and state.get("MemoryPressure") == state.get("DiskPressure") == "False",
          "Check the Ryzen identity and node conditions")
    app = get("applications.argoproj.io", NS, "argocd")
    check(app["spec"]["syncPolicy"]["automated"]["enabled"] is False
          and not app.get("operation") and app["status"].get("operationState", {}).get("phase")
          not in ("Running", "Terminating"), "Watchtower must be manual with no operation in progress")
    c = get("clusters.postgresql.cnpg.io", CL, NS)
    status, spec = c["status"], c["spec"]
    check(ready(c) and status["currentPrimary"] == SRC and status.get("targetPrimary", SRC) == SRC
          and status["readyInstances"] == status["instances"] == spec["instances"] == 1
          and spec["storage"]["storageClass"] == "longhorn-local" and spec["storage"]["size"] == "170Gi"
          and not spec.get("walStorage") and not spec.get("tablespaces")
          and not (spec.get("replica") or {}).get("enabled")
          and not (spec["storage"].get("pvcTemplate") or {}).get("volumeName"),
          "Expected one healthy original primary with a single 170Gi data volume")
    affinity = spec.get("affinity", {})
    check(affinity.get("nodeSelector", {}).get("kubernetes.io/hostname") == NODE
          and affinity.get("podAntiAffinityType", "preferred") != "required",
          "Review scheduling before placing both instances on the Ryzen")
    pod = get("pod", SRC, NS)
    check(ready(pod) and pod["spec"]["nodeName"] == NODE
          and any(v.get("persistentVolumeClaim", {}).get("claimName") == SRC for v in pod["spec"]["volumes"]),
          "Primary pod or mount changed")
    pvc = get("pvc", SRC, NS)
    check(pvc["status"]["phase"] == "Bound" and not pvc["metadata"].get("deletionTimestamp")
          and pvc["spec"]["volumeName"] == SOURCE_VOLUME and pvc["spec"]["storageClassName"] == "longhorn-local",
          "Source claim is not the expected retained Longhorn claim")
    source = get("pv", SOURCE_VOLUME)
    check(source["spec"]["persistentVolumeReclaimPolicy"] == "Retain"
          and source["spec"]["claimRef"]["uid"] == pvc["metadata"]["uid"]
          and source["spec"]["csi"]["driver"] == "driver.longhorn.io"
          and source["spec"]["csi"]["volumeHandle"] == SOURCE_VOLUME
          and not source["metadata"].get("deletionTimestamp"), "Source PV or Retain policy changed")
    lh = get("volumes.longhorn.io", SOURCE_VOLUME, "longhorn-system")
    check(lh["status"]["robustness"] == "healthy" and lh["status"]["state"] == "attached"
          and lh["status"]["currentNodeID"] == NODE, "Check the source Longhorn volume")
    return (c["metadata"]["uid"], c["metadata"]["generation"], pod["metadata"]["uid"],
            pvc["metadata"]["uid"], source["metadata"]["uid"])


def empty_target():
    sc = get("storageclass", "local-nvme")
    check(sc["provisioner"] == "kubernetes.io/no-provisioner" and sc["reclaimPolicy"] == "Retain"
          and sc["volumeBindingMode"] == "WaitForFirstConsumer" and not sc["metadata"].get("deletionTimestamp"),
          "Check local-nvme storage class")
    for pv in get("pv")["items"]:
        spec = pv["spec"]
        ref = spec.get("claimRef", {})
        check(pv["metadata"]["name"] != PV and (ref.get("namespace"), ref.get("name")) != (NS, DEST),
              "Native PV or reservation already present. Inspect before continuing.")
        path = (spec.get("local") or spec.get("hostPath") or {}).get("path")
        if path:
            check(Path(TARGET) not in (Path(path), *Path(path).parents) and Path(path) not in Path(TARGET).parents,
                  "A PV overlaps the proposed path")
    for kind in ("pvc", "pods", "jobs"):
        for item in get(kind, ns=NS)["items"]:
            name = item["metadata"]["name"]
            check(not re.match(r"watchtower-postgres-(?!1(?:-|$))\d+(?:-|$)", name),
                  "Another PostgreSQL instance or job exists. Confirm the next instance number.")
            if kind == "jobs" and name.startswith(SRC + "-") and item.get("status", {}).get("active"):
                check(False, "Check active PostgreSQL maintenance jobs")


def disk():
    rows = [line.split() for line in call(T + ["read", "/proc/1/mountinfo"]).splitlines() if line.strip()]
    roots = [r for r in rows if r[4] == "/var"]
    check(len(roots) == 1 and roots[0][3] == "/" and roots[0][-3:-1] == ["xfs", "/dev/nvme0n1p4"]
          and "prjquota" in roots[0][-1].split(",") and "rw" in roots[0][5].split(",")
          and re.fullmatch(r"\d+:\d+", roots[0][2]), "Check Ryzen /var XFS mount and project quotas")
    device = roots[0][2]
    targets = [r for r in rows if r[4] == TARGET]
    check(not any(r[4] == "/var/mnt" or r[4].startswith(TARGET + "/") for r in rows), "Unexpected nested mount")
    if targets:
        flags = [r[5] for r in targets]
        check(len(targets) == 1 and targets[0][2:4] == [device, "/mnt/watchtower-pg"]
              and targets[0][-3] == "xfs" and {"rw", "nodev", "nosuid", "noexec"} <= set(targets[0][5].split(",")),
              f"Unexpected PostgreSQL mount. Flags {flags}")
    return device, bool(targets)


def validate_parent(mounted):
    volumes = call(T + ["get", "volumestatus"])
    check("u-storage" not in volumes and "EPHEMERAL" in volumes
          and ("u-watchtower-pg" in volumes) == mounted, "Unexpected Talos volume status")
    if not mounted:
        entries = [line.split(maxsplit=9) for line in call(T + ["ls", "-l", "/var/mnt"]).splitlines()
                   if line.strip() and not line.startswith("NODE")]
        names = {row[-1] for row in entries}
        check(all(len(row) == 10 and row[0] == IP and row[1].startswith("d") for row in entries)
              and {".", "longhorn", "devstation"} <= names and "watchtower-pg" not in names,
              "Inspect /var/mnt before creating the directory")


def capacity():
    mounts = [r.split() for r in call(T + ["mounts"]).splitlines() if r.split()[-1:] == ["/var"]]
    check(len(mounts) == 1 and "/dev/nvme0n1p4" in mounts[0], "Cannot identify Ryzen /var capacity")
    # talosctl mounts reports decimal GB. The preparation Job rechecks using statvfs.
    size, _, free = [int(float(s) * 1_000_000_000) for s in mounts[0][-5:-2]]
    check(460*GIB < size < 490*GIB and 0 < free <= size, "Unexpected /var size or units")
    pg = K + ["-n", NS, "exec", SRC, "-c", "postgres", "--"]
    raw = call(pg + ["sh", "-ec", 'id -u; id -g; df -Pk /var/lib/postgresql/data'])
    lines = raw.splitlines()
    check(lines[:2] == ["26", "26"], "Postgres UID or GID differs from 26")
    row = lines[-1].split()
    check(row[0].endswith("/" + SOURCE_VOLUME) and row[-1] == "/var/lib/postgresql/data",
          "Check PostgreSQL source device")
    used = int(row[2])*1024
    check(0 < used < 170*GIB, "Unexpected PG filesystem usage")
    reserve = size//4
    required = used + 24*GIB + reserve
    print(f"Ryzen /var free {free/GIB:.1f} GiB of {size/GIB:.1f}. PG filesystem used {used/GIB:.1f} GiB.")
    print(f"Estimate for overlap {required/GIB:.1f} GiB free including 24 GiB growth and 25% host headroom.")
    print(f"If new storage fills to quota, /var would have {(free-170*GIB)/GIB:.1f} GiB left at current usage.")
    return required, (free >= required and used+24*GIB <= 170*GIB)


def diagnostics():
    # Report active work separately. Only the empty directory is ever staged here.
    operator = get("deploy", "cloudnative-pg", "cnpg-system")
    print("CloudNativePG", operator["spec"]["template"]["spec"]["containers"][0]["image"].split("@")[0])
    check(operator.get("status", {}).get("availableReplicas", 0) > 0, "CloudNativePG operator unavailable")
    backup = get("cronjob", CL + "-backup", NS)
    status = backup.get("status", {})
    print("Nightly backup schedule", backup["spec"]["schedule"], backup["spec"].get("timeZone", ""),
          "last successful UTC", status.get("lastSuccessfulTime", "none recorded"))
    for j in get("jobs", ns=NS)["items"]:
        name = j["metadata"]["name"]
        if name.startswith((CL + "-backup", "watchtower-migrator", "watchtower-pg-restore")):
            state = j.get("status", {})
            print(name, state.get("completionTime") or ("active" if state.get("active") else "check status"))
            if state.get("active"):
                print("Wait for this Job before copying database data.")
    mem = call(T + ["read", "/proc/meminfo"])
    available = int(re.search(r"MemAvailable:\s+(\d+)", mem)[1]) / 1048576
    print(f"Ryzen available RAM {available:.2f} GiB. Additional standby request 1Gi, 250m.")
    for name in ("memory", "io"):
        print(name, next(line for line in call(T + ["read", "/proc/pressure/" + name]).splitlines()
                         if line.startswith("full ")).split(" total=")[0])
    sql = """BEGIN READ ONLY; SET LOCAL statement_timeout = '4s';
    SELECT pg_is_in_recovery(),current_setting('fsync'),current_setting('full_page_writes'),
      current_setting('wal_level'),current_setting('max_wal_senders')::int-(SELECT count(*) FROM pg_stat_replication),
      current_setting('max_replication_slots')::int-(SELECT count(*) FROM pg_replication_slots),
      pg_size_pretty(pg_database_size(current_database()));
    ROLLBACK;"""
    line = call(K + ["-n", NS, "exec", SRC, "-c", "postgres", "--", "psql", "-X", "-qAtw", "-v",
                     "ON_ERROR_STOP=1", "-d", NS, "-c", sql]).split("|")
    check(len(line) == 7 and line[:3] == ["f", "on", "on"] and line[3] in ("logical", "replica"),
          "Check primary role, durability and WAL settings")
    print("Database", line[6], "| WAL level", line[3], "| spare senders", line[4], "| spare slots", line[5])
    check(int(line[4]) >= 2 and int(line[5]) >= 1, "Check replication capacity")


def preview():
    pv = json.loads(call(["yq", "eval", "-o=json", 'select(.kind == "PersistentVolume")', str(STORAGE)]))
    spec = pv["spec"]
    check(pv["metadata"]["name"] == PV and spec["claimRef"] == {"namespace": NS, "name": DEST}
          and spec["local"]["path"] == TARGET + "/data" and spec["capacity"]["storage"] == "170Gi"
          and spec["persistentVolumeReclaimPolicy"] == "Retain" and spec["storageClassName"] == "local-nvme",
          "Unexpected storage manifest")
    print("Testing the PV and the future standby with server dry runs only.", flush=True)
    print(call(K + ["create", "--dry-run=server", "-f", "-", "-o", "name"], json.dumps(pv)))
    # Always dry-run. No live CNPG update or PVC creation in this program.
    proposed = {"spec": {"instances": 2, "storage": {"storageClass": "local-nvme",
                                                      "resizeInUseVolumes": False}}}
    candidate = json.loads(call(K + ["-n", NS, "patch", "clusters.postgresql.cnpg.io", CL,
                                     "--dry-run=server", "--type=merge", "-p", json.dumps(proposed), "-o", "json"]))
    c = candidate["spec"]
    check(c["instances"] == 2 and c["storage"]["storageClass"] == "local-nvme"
          and c["storage"]["size"] == "170Gi" and c["storage"]["resizeInUseVolumes"] is False,
          "Standby proposal was altered during admission")


def job(device, name, verify, required):
    caps = ["SYS_ADMIN", "DAC_OVERRIDE"]
    if not verify:
        caps += ["CHOWN", "FOWNER"]
    container = dict(
        name="verify" if verify else "prepare", image=IMAGE, imagePullPolicy="IfNotPresent",
        command=["python3", "-I", "-B", "-S", "-c", (HERE / "prepare_pg_xfs.py").read_text(),
                 device, "verify" if verify else "prepare", str(required)],
        resources=dict(requests=dict(cpu="10m", memory="16Mi"), limits=dict(cpu="150m", memory="64Mi")),
        securityContext=dict(runAsUser=0, runAsGroup=0, readOnlyRootFilesystem=True,
                             capabilities=dict(drop=["ALL"], add=caps)),
        volumeMounts=[dict(name="target", mountPath="/target", readOnly=verify)])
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
            state = get("job", name, "kube-system").get("status", {})
        except (SystemExit, subprocess.TimeoutExpired):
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
    mode.add_argument("--prepare", action="store_true", help="Create only the empty directory and quota")
    mode.add_argument("--verify-only", action="store_true", help="Run a separate Job with a read-only mount")
    args = parser.parse_args()
    print("Checking admin@aether, Watchtower, original primary, and Ryzen XFS.", flush=True)
    original = healthy()
    print("Primary healthy on original retained Longhorn claim. Argo CD manual and idle.")
    empty_target()
    device, mounted = disk()
    validate_parent(mounted)
    print("Native parent already mounted", mounted)
    required, fits = capacity()
    diagnostics()
    preview()
    check(mounted or not args.verify_only, "Verification requires the existing Talos mount")
    name = "watchtower-verify-pg-" + secrets.token_hex(4) if args.verify_only else JOB
    patch = T + ["patch", "machineconfig", "--mode=no-reboot", "--patch", "@" + str(PATCH)]
    if not mounted:
        print("Checking no-reboot Talos directory patch with a dry run.", flush=True)
        call(patch + ["--dry-run"])
    create = K + ["-n", "kube-system", "create", "-f", "-", "-o", "name"]
    body = job(device, name, args.verify_only, required)
    print(call(create + ["--dry-run=server"], body))
    check(fits, "Review capacity for two coexisting copies. Leave the source intact.")
    if not (args.prepare or args.verify_only):
        print("PASS Preflight only. No storage created. No standby, copy, promotion or sync.")
        return
    check(healthy() == original and disk() == (device, mounted), "Primary or disk changed")
    empty_target()
    validate_parent(mounted)
    if not mounted:
        print("Adding only the Talos watchtower-pg directory on the Ryzen. No reboot.", flush=True)
        call(patch)
        for _ in range(30):
            if disk() == (device, True):
                break
            time.sleep(2)
    check(disk() == (device, True) and healthy() == original, "Check Talos mount and primary")
    empty_target()
    print("Submitting kube-system/job/" + name, flush=True)
    print(call(create, body), flush=True)
    observe(name)
    check(disk() == (device, True) and healthy() == original, "Recheck mount and primary")
    print("PASS Empty native destination verified. Original primary unchanged. No PV, sync, standby or data copy.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, TypeError, IndexError, ValueError, StopIteration, subprocess.TimeoutExpired) as exc:
        sys.exit(f"STOP {type(exc).__name__}. Check the last step and inspect any submitted Job before retrying.")
