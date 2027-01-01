"""Prepare only the empty PostgreSQL destination on the Ryzen.

Uses the same on-disk XFS quota ABI as the Devstation preparation job.
The parent must already be a Talos directory volume. Never edit a populated tree.
"""
import ctypes
import fcntl
import os
import stat
import struct
import sys
import time

# Linux amd64 UAPI, linux/dqblk_xfs.h and linux/fs.h. Quota blocks are 512 B.
QUOTACTL_FD = 443
XGETQUOTA, XSETQLIM, XGETQSTATV = 0x580302, 0x580402, 0x580802
GETXATTR, SETXATTR, PROJINHERIT = 0x801C581F, 0x401C5820, 0x200
GIB = 1 << 30
VOLUMES = {"data": (510170, 170, 26)}
OPEN_DIR = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


def require(ok, why):
    if not ok:
        raise SystemExit("STOP " + why)


def quota(fd, op, project=0, size=0):
    buf = ctypes.create_string_buffer(256)
    if op == XGETQSTATV:
        buf[0] = b"\x01"
    if op == XSETQLIM:
        # Version 1, project quota, change only FS_DQ_BHARD.
        struct.pack_into("<bbHIQ", buf, 0, 1, 2, 8, project, size // 512)
    syscall = ctypes.CDLL(None, use_errno=True).syscall
    syscall.restype = ctypes.c_long
    if syscall(QUOTACTL_FD, fd, op, project, ctypes.byref(buf)) < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), f"quotactl_fd({op:#x}, {project})")
    return buf


def project_info(fd, project):
    try:
        data = quota(fd, XGETQUOTA, project)
    except FileNotFoundError:
        return None
    version, flags, _, key, hard, soft, ihard, isoft, _, inodes = struct.unpack_from(
        "<bbHI6Q", data)
    require((version, flags, key) == (1, 2, project), "Unexpected quota record")
    return hard * 512, soft, ihard, isoft, inodes


def attributes(fd):
    data = bytearray(28)
    fcntl.ioctl(fd, GETXATTR, data, True)
    flags, _, _, project = struct.unpack_from("<4I", data)
    return data, flags, project


def metadata(fd):
    s = os.fstat(fd)
    return s.st_uid, s.st_gid, stat.S_IMODE(s.st_mode)


def mount_check(rows, device, verify_only=False):
    roots = [r for r in rows if r[4] == "/target"]
    require(len(roots) == 1 and not any(r[4].startswith("/target/") for r in rows),
            "Unexpected nested or missing mount")
    r = roots[0]
    options = r[5].split(",")
    require(r[2] == device and r[3] == "/mnt/watchtower-pg" and r[-3] == "xfs"
            and "prjquota" in r[-1].split(","),
            "Expected Ryzen XFS directory with project quotas")
    require(set(options) & {"ro", "rw"} == ({"ro"} if verify_only else {"rw"}),
            "Unexpected mount access mode")


def initialize(root, name, project, gib, uid):
    os.mkdir(name, 0o700, dir_fd=root)
    fd = os.open(name, OPEN_DIR, dir_fd=root)
    data, flags, previous = attributes(fd)
    require(previous == 0 and not os.listdir(fd), "Unexpected project or files")
    struct.pack_into("<I", data, 0, flags | PROJINHERIT)
    struct.pack_into("<I", data, 12, project)
    fcntl.ioctl(fd, SETXATTR, data, True)
    require(project_info(root, project) == (0, 0, 0, 0, 1), "Project in use or default limits set")
    quota(root, XSETQLIM, project, gib * GIB)
    # Check inheritance using a new, empty child before enabling user access.
    os.mkdir(".project-test", 0o700, dir_fd=fd)
    child = os.open(".project-test", OPEN_DIR, dir_fd=fd)
    require(attributes(child)[2] == project, "Project inheritance failed")
    os.close(child)
    os.rmdir(".project-test", dir_fd=fd)
    os.fchmod(fd, 0o700)
    os.fchown(fd, uid, 26)
    os.close(fd)


def inspect(root, name, project, gib, uid):
    fd = os.open(name, OPEN_DIR, dir_fd=root)
    try:
        require(not os.listdir(fd) and metadata(fd) == (uid, 26, 0o700),
                name + " is populated or has unexpected metadata")
        _, flags, key = attributes(fd)
        require(key == project and flags & PROJINHERIT, name + " project mismatch")
        expected = gib * GIB
        limits = (expected, 0, 0, 0)
        # XFS can still charge the removed inheritance probe until inodegc runs.
        # Retry only that specific extra inode. Never modify limits on a retry.
        for attempt in range(21):
            fs = os.fstatvfs(fd)
            size = fs.f_blocks * fs.f_frsize
            record = project_info(root, project)
            if attempt == 0:
                print(f"{name} project={key} expectedBytes={expected} statfsBytes={size} "
                      f"blocks={fs.f_blocks} fragmentBytes={fs.f_frsize} "
                      f"(hardBytes,softBlocks,inodeHard,inodeSoft,inodes)={record}", flush=True)
            if size != expected or record != (*limits, 2) or attempt == 20:
                break
            time.sleep(0.5)
            require(not os.listdir(fd), name + " contents changed")
        print(f"{name} final capacity={size} quota={record} retries={attempt}", flush=True)
        if record is None:
            return [name + " missing project quota"]
        labels = ("statfs bytes", "hard bytes", "soft blocks", "inode hard limit",
                  "inode soft limit", "charged inodes")
        return [f"{name} {label} expected {want}, saw {got}"
                for label, want, got in zip(labels, (expected, *limits, 1), (size, *record))
                if want != got]
    finally:
        os.close(fd)


def prepare(root, verify_only=False, required=0):
    require(metadata(root) == (0, 0, 0o755), "Unexpected directory permissions")
    lock = fcntl.LOCK_SH if verify_only else fcntl.LOCK_EX
    fcntl.flock(root, lock | fcntl.LOCK_NB)
    _, flags, parent_id = attributes(root)
    require(parent_id == 0 and not flags & PROJINHERIT, "Parent belongs to a project")
    status = quota(root, XGETQSTATV)
    require(struct.unpack_from("<H", status, 2)[0] & 0x30 == 0x30,
            "Project accounting and enforcement must both be enabled")
    fs = os.fstatvfs(root)
    # Check the controller estimate again on the actual XFS filesystem.
    available = fs.f_bavail * fs.f_frsize
    print("Available on /var", available // GIB, "GiB", flush=True)
    require(available >= max(required, fs.f_blocks * fs.f_frsize // 4), "Insufficient headroom")
    entries = set(os.listdir(root))
    require(not entries or entries == set(VOLUMES), "Partial or unexpected directory contents")
    if verify_only:
        require(entries == set(VOLUMES), "Expected the prepared directory")
    elif not entries:
        for project, _, _ in VOLUMES.values():
            require(project_info(root, project) is None, f"Project {project} already exists")
        for name, spec in VOLUMES.items():
            initialize(root, name, *spec)
    mismatches = []
    for name, spec in VOLUMES.items():
        mismatches.extend(inspect(root, name, *spec))
    require(not mismatches, " / ".join(mismatches))
    print("Verified empty data directory, permissions, project inheritance and quota.")


if __name__ == "__main__":
    require(sys.platform == "linux" and os.uname().machine == "x86_64", "Expected Linux amd64")
    require(len(sys.argv) == 4 and sys.argv[2] in ("prepare", "verify") and sys.argv[3].isdigit(), "Specify prepare or verify")
    verify = sys.argv[2] == "verify"
    with open("/proc/self/mountinfo") as info:
        mount_check([line.split() for line in info], sys.argv[1], verify)
    prepare(os.open("/target", OPEN_DIR), verify, int(sys.argv[3]))
