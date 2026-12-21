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
events="/sys/dev/block/$device/uevent"
[[ -r "$events" ]] || fail "cannot identify $device"
[[ $'\n'$(<"$events")$'\n' == *$'\nPARTNAME=u-storage\n'* ]] || fail "expected partition u-storage"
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
