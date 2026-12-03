#!/usr/bin/env bash
# Qualification of the actual source-preparation inputs, not a Modal launcher.
# Install only inside a fresh disposable Debian container with public network.
set -euo pipefail
test "${ANDARIUM_DISPOSABLE_CI:-}" = 1
test "$(id -u)" = 0
test "$(uname -m)" = x86_64
. /etc/os-release
test "$ID" = debian
test "$VERSION_CODENAME" = bookworm
test -f /.dockerenv
test -d /qualification/producer/.git
test ! -e /qualification/Kernarium
export DEBIAN_FRONTEND=noninteractive GIT_TERMINAL_PROMPT=0
# All packages are from signed Debian distribution repositories. The exact
# resolved package versions are recorded, not assumed to match the old VM.
packages=(ca-certificates git git-lfs rsync repo python3 openjdk-17-jdk-headless zip unzip curl jq util-linux)
# Reproduce the missing package under the original main-only index.
apt-get update
if apt-cache show repo >/dev/null 2>&1 && apt-cache policy repo | grep -Eq 'Candidate: [0-9]'; then
    echo 'Original package absence not reproduced; review base image' >&2
    exit 1
fi
echo ORIGINAL_MAIN_ONLY_REPO_ABSENCE_REPRODUCED
# Only add the missing component to the existing signed Debian source.
source_file=/etc/apt/sources.list.d/debian.sources
test -f "$source_file"
test ! -L "$source_file"
grep -Fx 'Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg' "$source_file"
test "$(grep -c '^Components: main install "${packages[@]}"
printf 'DEBIAN_PACKAGE_ARCHIVE_BYTES=%s\n' "$(du -sb /var/cache/apt/archives | cut -f1)"
apt-get -y --no-install-recommends install "${packages[@]}"
for command in repo git python3 zip unzip java javac jq flock rsync; do
    command -v "$command"
done
git --version
git lfs version
python3 --version
java -version
javac -version
dpkg-query -W -f='${Package}=${Version}\n' "${packages[@]}"
# Repo launcher package is installed. Actual Repo init/sync and LFS data
# checkout belong to the restored Android source and are not run here.
test -x "$(command -v repo)"
python3 - <<'PY'
import py_compile, shutil
py_compile.compile(shutil.which('repo'), cfile='/tmp/andarium-repo-launcher.pyc', doraise=True)
PY
echo DEBIAN_SOURCE_PREPARATION_PREREQUISITES_PASS
# Container sees only the explicit checkout. No inherited Git config.
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/tmp/andarium-qualification.gitconfig
git config --global user.name "Andarium Red source qualification"
git config --global user.email "andarium@localhost.invalid"
# Bind the exact public Red producer, not readiness branch HEAD.
red=/qualification/producer
vendor=/qualification/Kernarium
# Explicitly trust only this runner-owned bind-mounted checkout.
git config --global --add safe.directory "$red"
test "$(git -C "$red" rev-parse HEAD)" = 9c8ef6179fc2eac39b206f6afdd2beff350aa999
test -z "$(git -C "$red" status --porcelain --untracked-files=all)"
git clone --filter=blob:none --no-checkout https://github.com/imxieyi/Kernarium.git "$vendor"
git -C "$vendor" checkout --detach fbe12ee72d195f0241c4fc24090a98b259026604
test -z "$(git -C "$vendor" status --porcelain --untracked-files=all)"
python3 -B "$red/integrate_andarium.py" --kernarium "$vendor" --source "$red" --diagnostic-userdebug --dry-run
test -z "$(git -C "$vendor" status --porcelain --untracked-files=all)"
python3 -B "$red/integrate_andarium.py" --kernarium "$vendor" --source "$red" --diagnostic-userdebug
test "$(git -C "$vendor" rev-parse HEAD)" = fbe12ee72d195f0241c4fc24090a98b259026604
test -n "$(git -C "$vendor" status --porcelain --untracked-files=all)"
echo EXACT_RED_OVERLAY_APPLIED_TO_PINNED_KERNARIUM
original="$vendor/android/lineage-24/build/prepare-sources.sh"
derived="$vendor/android/lineage-24/build/prepare-sources.andarium-ci.sh"
test "$(git hash-object "$original")" = 3bd188d89b13faf2cdc2d0c341bdcd2630d5c9d6
python3 -B "$red/scripts/create_verified_repo_sync_driver.py" --original "$original" --derived "$derived" --audit /tmp/andarium-source-preparer-audit.txt
sh -n "$derived"
test "$(git hash-object "$original")" = 3bd188d89b13faf2cdc2d0c341bdcd2630d5c9d6
echo EXACT_ORIGINAL_SOURCE_PREPARATION_DRIVER_READY
echo SOURCE_PREPARATION_INPUTS_QUALIFIED_ON_DISPOSABLE_DEBIAN_ONLY
echo 'NO_ANDROID_REPO_SYNC_OR_LFS_CHECKOUT; NO_MODAL_ALLOCATION; NO_COMPILE_ADMISSION'
 "$source_file")" -ge 1
sed -i 's/^Components: main$/Components: main contrib/' "$source_file"
apt-get update
apt-cache policy repo
apt-cache policy repo | grep -Eq 'Candidate: [0-9]'
apt-cache show repo | grep -E '^Section: contrib/'
echo SIGNED_BOOKWORM_CONTRIB_REPO_AVAILABLE
apt-get -y --no-install-recommends --download-only install "${packages[@]}"
printf 'DEBIAN_PACKAGE_ARCHIVE_BYTES=%s\n' "$(du -sb /var/cache/apt/archives | cut -f1)"
apt-get -y --no-install-recommends install "${packages[@]}"
for command in repo git python3 zip unzip java javac jq flock rsync; do
    command -v "$command"
done
git --version
git lfs version
python3 --version
java -version
javac -version
dpkg-query -W -f='${Package}=${Version}\n' "${packages[@]}"
# Repo launcher package is installed. Actual Repo init/sync and LFS data
# checkout belong to the restored Android source and are not run here.
test -x "$(command -v repo)"
python3 - <<'PY'
import py_compile, shutil
py_compile.compile(shutil.which('repo'), cfile='/tmp/andarium-repo-launcher.pyc', doraise=True)
PY
echo DEBIAN_SOURCE_PREPARATION_PREREQUISITES_PASS
# Container sees only the explicit checkout. No inherited Git config.
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/tmp/andarium-qualification.gitconfig
git config --global user.name "Andarium Red source qualification"
git config --global user.email "andarium@localhost.invalid"
# Bind the exact public Red producer, not readiness branch HEAD.
red=/qualification/producer
vendor=/qualification/Kernarium
# Explicitly trust only this runner-owned bind-mounted checkout.
git config --global --add safe.directory "$red"
test "$(git -C "$red" rev-parse HEAD)" = 9c8ef6179fc2eac39b206f6afdd2beff350aa999
test -z "$(git -C "$red" status --porcelain --untracked-files=all)"
git clone --filter=blob:none --no-checkout https://github.com/imxieyi/Kernarium.git "$vendor"
git -C "$vendor" checkout --detach fbe12ee72d195f0241c4fc24090a98b259026604
test -z "$(git -C "$vendor" status --porcelain --untracked-files=all)"
python3 -B "$red/integrate_andarium.py" --kernarium "$vendor" --source "$red" --diagnostic-userdebug --dry-run
test -z "$(git -C "$vendor" status --porcelain --untracked-files=all)"
python3 -B "$red/integrate_andarium.py" --kernarium "$vendor" --source "$red" --diagnostic-userdebug
test "$(git -C "$vendor" rev-parse HEAD)" = fbe12ee72d195f0241c4fc24090a98b259026604
test -n "$(git -C "$vendor" status --porcelain --untracked-files=all)"
echo EXACT_RED_OVERLAY_APPLIED_TO_PINNED_KERNARIUM
original="$vendor/android/lineage-24/build/prepare-sources.sh"
derived="$vendor/android/lineage-24/build/prepare-sources.andarium-ci.sh"
test "$(git hash-object "$original")" = 3bd188d89b13faf2cdc2d0c341bdcd2630d5c9d6
python3 -B "$red/scripts/create_verified_repo_sync_driver.py" --original "$original" --derived "$derived" --audit /tmp/andarium-source-preparer-audit.txt
sh -n "$derived"
test "$(git hash-object "$original")" = 3bd188d89b13faf2cdc2d0c341bdcd2630d5c9d6
echo EXACT_ORIGINAL_SOURCE_PREPARATION_DRIVER_READY
echo SOURCE_PREPARATION_INPUTS_QUALIFIED_ON_DISPOSABLE_DEBIAN_ONLY
echo 'NO_ANDROID_REPO_SYNC_OR_LFS_CHECKOUT; NO_MODAL_ALLOCATION; NO_COMPILE_ADMISSION'
