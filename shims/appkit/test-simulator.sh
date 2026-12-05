#!/bin/bash
# One disposable iPad simulator shared by test-thumb.sh and test-display.sh.
#
# Each fixture used to create and boot its own device. run 47462740649 lost the second one (display) to
# "SimError code=405 ... Shutting Down" at 01:50:40Z, 10m18s into the job, while it waited on Data
# Migration; the earlier run 47460151223 never reached it because the job's 10-minute timeout cut it off.
# The leading hypothesis is the image's runtime re-registration, reported to shut down a simulator that
# is booting when it lands about every ten minutes on the hosted xcode-27 image
# (actions/runner-images#14946, cirruslabs/macos-image-templates#391); it was not confirmed on our
# runner. Sharing one boot keeps the second fixture off that ten-minute mark, and the retry below
# covers a shutdown during the one boot that remains.
#
# Boot one device per job with `start` and hand its UDID to both fixtures. A boot that ends shut down
# is waited out and retried once; any other boot failure, and a second shutdown, fail with the state
# named. The retry only boots the simulator again: every test and its PASS criteria still run and still
# decide the job.
#
# Sourced:  source shims/appkit/test-simulator.sh
#           sim_test_prepare "Slashplayed thumb input tests"
#           trap sim_test_cleanup EXIT
# Executed: test-simulator.sh start [name]  prints the booted UDID
#           test-simulator.sh stop [udid]   shuts it down and deletes it
set -euo pipefail

SIMULATOR=${SIMULATOR:-}
CREATED=0
# One more boot covers a shutdown during boot; a second one is a real failure, not a flake.
BOOT_ATTEMPTS=2

sim_test_state() {
    xcrun simctl list devices -j | python3 -c '
import json, sys
for devices in json.load(sys.stdin)["devices"].values():
    for device in devices:
        if device["udid"] == sys.argv[1]:
            print(device["state"])
            raise SystemExit(0)
raise SystemExit("simulator %s is not registered" % sys.argv[1])
' "$1"
}

sim_test_booted() {
    xcrun simctl list devices booted -j | python3 -c '
import json, sys
sys.exit(0 if any(d["udid"] == sys.argv[1] for ds in json.load(sys.stdin)["devices"].values() for d in ds) else 1)
' "$SIMULATOR"
}

# A boot asked while the device is still shutting down is refused, so wait for Shutdown first. Asking
# simctl to shut down counts as a wait: success or "current state: Shutdown" both mean it is down.
sim_test_wait_for_shutdown() {
    local state
    for ((i = 0; i < 60; i++)); do
        if ! state=$(sim_test_state "$SIMULATOR" 2>/dev/null); then
            echo "simulator $SIMULATOR disappeared before reaching Shutdown" >&2
            return 1
        fi
        if [[ $state == Shutdown ]]; then
            return 0
        fi
        xcrun simctl shutdown "$SIMULATOR" >/dev/null 2>&1 || true
        sleep 2
    done
    echo "simulator $SIMULATOR did not reach Shutdown (last state: $state)" >&2
    return 1
}

sim_test_shutdown_state() {
    [[ $1 == Shutdown || $1 == Shutting\ Down ]]
}

# 0: Booted. 2: shut down while booting, so a second boot may help. 1: any other failure.
# bootstatus still runs for its readiness wait, and it can return success with the device already
# shutting down (the observed failure), so the device state is checked after it either way.
sim_test_boot_once() {
    local state
    if ! sim_test_booted; then
        if ! xcrun simctl boot "$SIMULATOR" >&2; then
            if ! state=$(sim_test_state "$SIMULATOR" 2>/dev/null); then
                echo "simulator $SIMULATOR: boot failed and its state is unknown" >&2
                return 1
            fi
            echo "simulator $SIMULATOR: boot failed in state $state" >&2
            if sim_test_shutdown_state "$state"; then
                return 2
            fi
            return 1
        fi
    fi
    if ! xcrun simctl bootstatus "$SIMULATOR" -b >&2; then
        if ! state=$(sim_test_state "$SIMULATOR" 2>/dev/null); then
            echo "simulator $SIMULATOR: bootstatus failed and its state is unknown" >&2
            return 1
        fi
        echo "simulator $SIMULATOR: bootstatus failed in state $state" >&2
        if sim_test_shutdown_state "$state"; then
            return 2
        fi
        return 1
    fi
    if sim_test_booted; then
        return 0
    fi
    if ! state=$(sim_test_state "$SIMULATOR" 2>/dev/null); then
        state=unknown
    fi
    echo "simulator $SIMULATOR is not Booted after bootstatus (state: $state)" >&2
    if sim_test_shutdown_state "$state"; then
        return 2
    fi
    return 1
}

sim_test_ensure_booted() {
    local attempt rc
    for ((attempt = 1; attempt <= BOOT_ATTEMPTS; attempt++)); do
        rc=0
        sim_test_boot_once || rc=$?
        if (( rc == 0 )); then
            return 0
        fi
        if (( rc != 2 )); then
            return 1
        fi
        if (( attempt < BOOT_ATTEMPTS )); then
            echo "simulator $SIMULATOR was left in a shutdown state; booting it once more" >&2
            sim_test_wait_for_shutdown || return 1
        fi
    done
    echo "simulator $SIMULATOR is not booted after $BOOT_ATTEMPTS attempts" >&2
    return 1
}

sim_test_select() {
    local pair
    # This runs under `if ! sim_test_prepare` from the CLI, where errexit is off: every failure is checked.
    if ! pair=$(xcrun simctl list runtimes -j | python3 -c '
import json, re, sys
runtimes = [r for r in json.load(sys.stdin)["runtimes"] if r.get("isAvailable") and re.search(r"\.iOS-\d+-\d+$", r["identifier"])]
if not runtimes: sys.exit("No available iOS simulator runtime. Install one in Xcode Settings > Components.")
runtime = max(runtimes, key=lambda r: tuple(map(int, r["version"].split("."))))
ipads = [d for d in runtime.get("supportedDeviceTypes", []) if d.get("productFamily") == "iPad"]
if not ipads: sys.exit("The selected simulator runtime has no supported iPad device type.")
print(runtime["identifier"], ipads[0]["identifier"])
'); then
        echo "could not select an iPad simulator runtime and device type" >&2
        return 1
    fi
    read -r RUNTIME DEVICE_TYPE <<< "$pair"
    if [[ -z ${RUNTIME:-} || -z ${DEVICE_TYPE:-} ]]; then
        echo "the selected simulator runtime or device type was empty" >&2
        return 1
    fi
}

sim_test_prepare() {
    local name=${1:-Slashplayed AppKit tests}
    if [[ -z $SIMULATOR ]]; then
        if ! sim_test_select; then
            return 1
        fi
        if ! SIMULATOR=$(xcrun simctl create "$name" "$DEVICE_TYPE" "$RUNTIME"); then
            echo "could not create simulator $name" >&2
            return 1
        fi
        if [[ -z $SIMULATOR ]]; then
            echo "simctl create returned no UDID for $name" >&2
            return 1
        fi
        CREATED=1
    fi
    sim_test_ensure_booted
}

sim_test_cleanup() {
    if (( CREATED )); then
        xcrun simctl shutdown "$SIMULATOR" >/dev/null 2>&1 || true
        xcrun simctl delete "$SIMULATOR" >/dev/null 2>&1 || true
    fi
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    case ${1:-} in
    start)
        # A device created here must not outlive a failed boot: no UDID reaches $GITHUB_ENV, so the
        # workflow's cleanup step cannot find it. A UDID given by the caller is never deleted.
        if ! sim_test_prepare "${2:-Slashplayed AppKit tests}"; then
            sim_test_cleanup
            exit 1
        fi
        echo "$SIMULATOR"
        ;;
    stop)
        if [[ -n ${2:-} ]]; then
            SIMULATOR=$2
        fi
        if [[ -n $SIMULATOR ]] && sim_test_state "$SIMULATOR" >/dev/null 2>&1; then
            xcrun simctl shutdown "$SIMULATOR" >/dev/null 2>&1 || true
            xcrun simctl delete "$SIMULATOR" >/dev/null 2>&1 || true
        fi
        ;;
    *)
        echo "usage: $0 start [name] | stop [udid]" >&2
        exit 2
        ;;
    esac
fi
