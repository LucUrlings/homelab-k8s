#!/bin/bash
set -euo pipefail

fail() {
  echo "Refusing to export storage: $*" >&2
  exit 1
}

# Talos also uses XFS on its system SSD. Verify the partition behind the
# container's actual bind mount before creating any directories.
device=
while read -r id parent dev root target fields; do
  if [[ "$target" == /export && "$root" == / && " $fields " == *" - xfs "* ]]; then
    device=$dev
  fi
done < /proc/self/mountinfo
[[ "$device" =~ ^[0-9]+:[0-9]+$ ]] || fail "expected an XFS filesystem root at /export"
# Linux can omit PARTNAME for a partition added while the node is running.
# Follow the mounted device to its parent disk and match the Talos selector.
part=$(cd -P "/sys/dev/block/$device" && pwd -P) || fail "cannot resolve $device"
[[ -r "$part/uevent" ]] || fail "cannot read partition details for $device"
number=
label=
while IFS='=' read -r key value; do
  case "$key" in
    PARTN) number=$value ;;
    PARTNAME) label=$value ;;
  esac
done < "$part/uevent"
[[ "$number" == 1 ]] || fail "expected partition 1 on the media disk"
[[ -z "$label" || "$label" == u-storage ]] || fail "unexpected partition label: $label"

# The USB bridge pads the WWID, so match the same substring as Talos.
id_file="${part%/*}/device/wwid"
[[ -r "$id_file" ]] || fail "cannot read parent WWID for $device"
IFS= read -r wwid < "$id_file" || [[ -n "$wwid" ]] || fail "empty disk WWID"
[[ "$wwid" == *000000004BA8* ]] || fail "wrong disk WWID for $device"
read -r blocks bytes < <(stat -f -c '%b %S' /export)
(( blocks * bytes >= 19 * 1024**4 )) || fail "volume smaller than 19 TiB"

cd /export
[[ ! -L .ganesha ]] || fail "recovery directory is a symlink"
mkdir -p -m 0700 .ganesha
# Create parents first. Leave existing ownership and contents alone.
for dir in library library/media library/media/{movies,tv,books,audiobooks} \
           library/usenet library/usenet/incomplete library/usenet/complete library/usenet/complete/{audio,books} \
           library/torrents library/torrents/complete; do
  [[ ! -L "$dir" ]] || fail "unexpected symlink at $dir"
  if [[ ! -d "$dir" ]]; then
    mkdir -m 0770 "$dir"
    chown 1000:1000 "$dir"
  fi
done

exec /usr/local/bin/ganesha.nfsd -F -L STDOUT -f /config/ganesha.conf -p /run/ganesha.pid
