#!/usr/bin/env bash
# Real offline installation into a disposable Debian bookworm x86_64 host.
# Caller must supply an independently sealed manifest and actual network block.
set -euo pipefail
[[ $# == 2 && "$1" == /* && "$2" =~ ^[0-9a-f]{64}$ ]]
donor="$1"; seal="$2"
[[ "$(id -u)" == 0 && "$(uname -m)" == x86_64 ]]
[[ "$(realpath -e "$donor")" == "$donor" && -d "$donor" && ! -L "$donor" ]]
findmnt -n -o OPTIONS --target "$donor" | tr ',' '\n' | grep -Fx ro >/dev/null
. /etc/os-release
[[ "$ID" == debian && "$VERSION_CODENAME" == bookworm && "$(dpkg --print-architecture)" == amd64 ]]
[[ -z "$(dpkg --audit)" ]]
[[ -f "$donor/manifest.txt" && ! -L "$donor/manifest.txt" ]]
[[ "$(stat -c %s "$donor/manifest.txt")" -le 131072 ]]
[[ "$(sha256sum "$donor/manifest.txt" | cut -d' ' -f1)" == "$seal" ]]
base="$(dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\t${db:Status-Abbrev}\n' | LC_ALL=C sort | sha256sum | cut -d' ' -f1)"
# One manifest stream; the isolated root intentionally lacks /dev/fd.
{
    read -r schema expected_base expected_total
    [[ "$schema" == andarium-host-v1 && "$base" == "$expected_base" && "$expected_total" =~ ^[1-9][0-9]{0,8}$ && "$expected_total" -le 268435456 ]]
    declare -A seen=()
    declare -a packages=()
    total=0
    while read -r digest size name extra; do
        [[ "$digest" =~ ^[0-9a-f]{64}$ && "$size" =~ ^[1-9][0-9]{0,8}$ && "$name" =~ ^[A-Za-z0-9_.+%~-]+\.deb$ && -z "$extra" ]]
        [[ -z "${seen[$name]+present}" && "${#packages[@]}" -lt 512 ]]
        seen["$name"]=1
        path="$donor/$name"
        [[ -f "$path" && ! -L "$path" && "$(stat -c %s "$path")" == "$size" ]]
        total=$((total+size))
        [[ "$total" -le "$expected_total" && "$(sha256sum "$path" | cut -d' ' -f1)" == "$digest" ]]
        packages+=("$path")
    done
} < "$donor/manifest.txt"
[[ "$total" == "$expected_total" && "${#packages[@]}" -gt 0 ]]
[[ "$(find "$donor" -mindepth 1 -maxdepth 1 -printf '.' | wc -c)" == "$((${#packages[@]}+1))" ]]
[[ "$(df --output=avail -B1 / | tail -1)" -ge 1073741824 ]]
export DEBIAN_FRONTEND=noninteractive
# APT --no-download skips its local-file acquisition phase as well. Use
# normal local package acquisition, but with no repository sources, no
# inherited package indexes or archives, and an externally blocked network.
# Never change the installed host's repository configuration.
apt_state="$(mktemp -d)"
trap 'rm -rf -- "$apt_state"' EXIT
chmod 0755 "$apt_state"
mkdir -p "$apt_state/lists/partial" "$apt_state/archives/partial" "$apt_state/sources"
apt_args=(-o Dir::Etc::sourcelist=/dev/null -o "Dir::Etc::sourceparts=$apt_state/sources"
          -o "Dir::State::lists=$apt_state/lists" -o "Dir::Cache::archives=$apt_state/archives"
          -o Dir::Cache::pkgcache= -o Dir::Cache::srcpkgcache=
          -o Acquire::Retries=0 --no-install-recommends --no-remove)
apt-get "${apt_args[@]}" -s install "${packages[@]}"
apt-get "${apt_args[@]}" -y install "${packages[@]}"
[[ -z "$(dpkg --audit)" ]]
for package in ca-certificates git git-lfs rsync repo python3 openjdk-17-jdk-headless zip unzip curl jq util-linux; do
    [[ "$(dpkg-query -W -f='${db:Status-Abbrev}' "$package")" == 'ii ' ]]
done
for command in repo git python3 zip unzip java javac jq flock rsync; do command -v "$command"; done
git --version; git lfs version; python3 --version; java -version; javac -version
echo "ACTUAL_OFFLINE_SEALED_HOST_INSTALL_PASS bytes=$total"
