#!/usr/bin/env python3
"""Check an offline copy, or restore it once to fresh Aether media claims. No downloads or public routes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess as sp
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET

APPS = ("sabnzbd", "prowlarr", "sonarr", "radarr")
PORTS = dict(prowlarr=9696, sonarr=8989, radarr=7878, sabnzbd=8080)
COPY_IMAGE = "docker.io/library/python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7"


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def verify_sqlite(file):
    check(file.is_file(), f"Missing {file.name}")
    with tempfile.TemporaryDirectory() as work:
        for ext in ("", "-wal", "-journal"):
            src = Path(str(file) + ext)
            if src.is_file():
                shutil.copyfile(src, Path(work) / src.name)
        db = sqlite3.connect(str(Path(work) / file.name))
        try:
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("PRAGMA query_only = ON")
            check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], f"Invalid {file.name}")
            app = file.stem
            if app == "history1":
                return {}
            def settings(table, implementation):
                return [json.loads(row[0]) for row in db.execute(
                    "SELECT Settings FROM " + table + " WHERE Implementation=?", (implementation,))]
            result = {"sab": settings("DownloadClients", "Sabnzbd")}
            if app == "prowlarr":
                for peer in ("Sonarr", "Radarr"):
                    result[peer.lower()] = settings("Applications", peer)
                if settings("Applications", "Readarr"):
                    print("Readarr entry still present. Review its sync level privately in Prowlarr.")
            else:
                result["indexers"] = settings("Indexers", "Newznab")
                folder = "/data/media/" + ("tv" if app == "sonarr" else "movies")
                check([r[0].rstrip("/") for r in db.execute("SELECT Path FROM RootFolders")] == [folder],
                      app + " root folder differs")
                if app == "sonarr":
                    notifications = settings("Notifications", "MediaBrowser")
                    check(any(o.get("host") == "jellyfin" and o.get("port") == 8096 for o in notifications),
                          "Check the Sonarr Jellyfin notification")
            return result
        finally:
            db.close()


def prepare(source, target):
    keys, settings = {}, {}
    for app in APPS:
        src, dst = source / app, target / app
        check(src.is_dir() and not src.is_symlink(), "Missing or linked " + app)
        for file in src.rglob("*"):
            st = file.lstat()
            check(stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode), "Unexpected link or device in " + app)
            check(not (getattr(st, "st_flags", 0) & 0x40000000 or file.name.endswith(".icloud")),
                  "Download the complete " + app + " folder first")
        shutil.copytree(src, dst, copy_function=shutil.copyfile, symlinks=True,
                        ignore=shutil.ignore_patterns(".DS_Store", "._*", app + ".pid"))
        check(not any(p.is_symlink() for p in dst.rglob("*")), "Unexpected link in " + app)
        if app == "sabnzbd":
            verify_sqlite(dst / "admin/history1.db")
            cfg = dst / "sabnzbd.ini"
            ini = cfg.read_text()
            def option(name):
                rows = re.findall(r"^" + name + r" = (.*)$", ini.split("[servers]")[0], re.M)
                check(len(rows) == 1, "Check SABnzbd " + name)
                return rows[0]
            keys[app] = option("api_key")
            check(option("download_dir") == "/data/usenet/incomplete" and
                  option("complete_dir") == "/data/usenet/complete" and option("port") == "8080",
                  "Unexpected SABnzbd port or download directories")
            check(all("[[" + category + "]]" in ini for category in ("tv", "movies", "prowlarr")),
                  "Missing SABnzbd category")
            allowed = option("host_whitelist")
            hosts = [v.strip() for v in allowed.split(",") if v.strip()]
            check("sabnzbd" in hosts, "SABnzbd does not allow the internal service name")
            if "sabnzbd.lucurlings.nl" not in hosts:
                hosts.append("sabnzbd.lucurlings.nl")
                cfg.write_text(ini.replace("host_whitelist = " + allowed, "host_whitelist = " + ", ".join(hosts), 1))
        else:
            xml = ET.parse(dst / "config.xml")
            keys[app] = xml.findtext("ApiKey")
            check(xml.findtext("Port") == str(PORTS[app]) and xml.findtext("AuthenticationMethod") == "External"
                  and not xml.findtext("UrlBase"), "Check " + app + " port, base or authentication")
            settings[app] = verify_sqlite(dst / (app + ".db"))
        print(app, "database integrity OK")
    check(all(keys.values()), "Missing API key")
    for app, field, category in (("sonarr", "tvCategory", "tv"), ("radarr", "movieCategory", "movies"),
                                  ("prowlarr", "category", "prowlarr")):
        [client] = settings[app]["sab"]
        check(client.get("apiKey") == keys["sabnzbd"] and client.get("host") == "sabnzbd" and
              client.get("port") == 8080 and not client.get("useSsl") and client.get(field) == category,
              "Check " + app + " download client")
    for app in ("sonarr", "radarr"):
        [link] = settings["prowlarr"][app]
        check(link.get("apiKey") == keys[app] and link.get("baseUrl") == f"http://{app}:{PORTS[app]}"
              and link.get("prowlarrUrl") == "http://prowlarr:9696", "Check Prowlarr link to " + app)
        check(any(o.get("apiKey") == keys["prowlarr"] and o.get("baseUrl", "").startswith("http://prowlarr:9696/")
                  for o in settings[app]["indexers"]), "Check " + app + " indexer")
    print("Saved API keys, names, categories and root paths match. No key values printed.")


def kubectl(*args, data=None, stdin=None):
    return sp.run(["kubectl", "--context", CONTEXT, *args], input=data, stdin=stdin,
                  stdout=sp.PIPE, check=True).stdout


def get(ns, *args):
    return json.loads(kubectl("-n", ns, "get", *args, "-o", "json"))


def helper(app, name):
    return dict(apiVersion="v1", kind="Pod", metadata=dict(namespace=app, name=name),
                spec=dict(restartPolicy="Never", activeDeadlineSeconds=1800, automountServiceAccountToken=False,
                          securityContext=dict(runAsNonRoot=True, runAsUser=1000, runAsGroup=1000,
                                               fsGroup=1000, seccompProfile=dict(type="RuntimeDefault")),
                          containers=[dict(name="copy", image=COPY_IMAGE, command=["sleep", "1800"],
                                           securityContext=dict(readOnlyRootFilesystem=True,
                                                                allowPrivilegeEscalation=False,
                                                                capabilities=dict(drop=["ALL"])),
                                           volumeMounts=[dict(name="config", mountPath="/config")])],
                          volumes=[dict(name="config", persistentVolumeClaim=dict(claimName=app + "-config"))]))


# Copy only into an empty PVC. Publish the verified tree after comparing every file.
RECEIVE = r'''
import hashlib, json, os, sys, tarfile
from pathlib import Path
os.umask(0o077)
root = Path("/config")
stage = root / ".media-restore"
if any(p.name != "lost+found" for p in root.iterdir()):
    sys.exit("Claim contains files. Stopping without overwriting.")
stage.mkdir()
with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
    for m in archive:
        if not (m.isfile() or m.isdir()) or Path(m.name).is_absolute() or ".." in Path(m.name).parts:
            sys.exit("Unsupported archive member")
        archive.extract(m, path=stage, filter="data")
manifest = stage / ".transfer-checks"
expected = json.loads(manifest.read_text())
manifest.unlink()
actual = {}
for path in stage.rglob("*"):
    if path.is_file():
        with path.open("rb") as f:
            actual[str(path.relative_to(stage))] = hashlib.file_digest(f, "sha256").hexdigest()
if not actual or actual != expected:
    sys.exit("File verification failed. Leave the app stopped.")
for p in stage.iterdir():
    if (root / p.name).exists():
        sys.exit("Destination changed during the restore.")
    p.rename(root / p.name)
stage.rmdir()
print("Verified", len(actual), "files")
'''


def restore(app, folder):
    name = "restore-" + secrets.token_hex(5)
    claim = app + "-config"
    def safe_to_copy():
        pvc = get(app, "pvc", claim)
        check(pvc["status"]["phase"] == "Bound" and pvc["spec"]["storageClassName"] == "longhorn"
              and not pvc["metadata"].get("deletionTimestamp"), "Check " + claim)
        check(not get(app, "deployments")["items"], "Deployment exists in " + app)
        check(all(p["metadata"]["name"] == name for p in get(app, "pods")["items"]),
              "Another pod is present in " + app)
        return pvc["metadata"]["uid"]
    uid = safe_to_copy()
    hashes = {}
    for f in folder.rglob("*"):
        if f.is_file():
            h = hashlib.sha256()
            with f.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    h.update(block)
            hashes[str(f.relative_to(folder))] = h.hexdigest()
    with (folder / ".transfer-checks").open("x") as f:
        json.dump(hashes, f)
    print("Copying", app, "to", claim, flush=True)
    kubectl("create", "-f", "-", data=json.dumps(helper(app, name)).encode())
    try:
        kubectl("-n", app, "wait", "pod/" + name, "--for=condition=Ready", "--timeout=4m")
        check(uid == safe_to_copy(), "Claim changed")
        with tempfile.TemporaryFile() as stream:
            with tarfile.open(fileobj=stream, mode="w") as archive:
                for f in sorted(folder.iterdir()):
                    archive.add(f, arcname=f.name)
            stream.seek(0)
            print(kubectl("-n", app, "exec", "-i", name, "--", "python", "-IB", "-c", RECEIVE,
                          stdin=stream).decode().strip())
    finally:
        kubectl("-n", app, "delete", "pod", name, "--ignore-not-found", "--timeout=90s")


def main():
    global CONTEXT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("appdata", type=Path)
    parser.add_argument("--restore", nargs="+", choices=APPS)
    args = parser.parse_args()
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp)
        prepare(args.appdata, target)
        if not args.restore:
            print("Local check complete. No cluster access.")
            return
        CONTEXT = sp.check_output(["kubectl", "config", "current-context"], text=True).strip()
        cfg = json.loads(kubectl("config", "view", "--minify", "-o", "json"))
        check(cfg["clusters"][0]["cluster"]["server"] == "https://api.aether.lucurlings.nl:6443",
              "Select Aether before restoring")
        for app in args.restore:
            restore(app, target / app)
    print("Restore verified. The apps are still stopped.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, sp.CalledProcessError, OSError, sqlite3.Error) as e:
        sys.exit("Stopped. " + (str(e) if isinstance(e, RuntimeError) else type(e).__name__))
    except Exception as e:
        sys.exit("Stopped. Check the backup layout. " + type(e).__name__)
