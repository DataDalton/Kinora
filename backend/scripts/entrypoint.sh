#!/bin/sh
# Runs the container command as the app user with access to the GPU device nodes.
#
# Started as root (the GPU compose add-on does this), it adds the groups that own
# /dev/dri/renderD* and /dev/dri/card* to the user picked by PUID and PGID, then drops
# root before starting the command. Started as any other user, it runs the command as is
# and warns when a GPU device is present that the user cannot open.
set -e

if [ "$(id -u)" != "0" ]; then
    for device in /dev/dri/renderD*; do
        [ -e "$device" ] || continue
        if [ ! -r "$device" ] || [ ! -w "$device" ]; then
            echo "kinora-entrypoint: $device belongs to group $(stat -c %g "$device"), which user $(id -u) is not in. Add docker-compose.gpu-intel-amd.yml to use the GPU." >&2
        fi
    done
    exec "$@"
fi

appUid="${PUID:-1000}"
appGid="${PGID:-1000}"
groupList="$appGid"

addGroup() {
    case ",$groupList," in
    *",$1,"*) ;;
    *) groupList="$groupList,$1" ;;
    esac
}

# Groups given to the container with group_add, without root's own group.
for groupId in $(id -G); do
    [ "$groupId" = "0" ] || addGroup "$groupId"
done

for device in /dev/dri/renderD* /dev/dri/card*; do
    [ -e "$device" ] || continue
    addGroup "$(stat -c %g "$device")"
done

exec setpriv --reuid="$appUid" --regid="$appGid" --groups="$groupList" --inh-caps=-all -- "$@"
