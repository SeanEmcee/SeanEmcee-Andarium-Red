#!/usr/bin/env bash
# Use the authenticated V5 runtime directory and proof on the Apple runner.
# No SDK token, new provider request or downloaded code with credentials.
set -euo pipefail
[[ ( $# == 3 || $# == 4 ) && "$1" == /* && "$2" == /* && "$3" =~ ^[a-f0-9]{64}$ ]]
test -z "${MODAL_TOKEN_ID:-}${MODAL_TOKEN_SECRET:-}"
test "$(uname -s)" = Darwin
test "$(uname -m)" = arm64
test "$(xcodebuild -version | tail -1)" = 'Build version 27B52'
test "$(xcrun --sdk iphoneos --show-sdk-version)" = 27.2
source_root="$(cd "$(dirname "$0")/.." && pwd -P)"
cd "$source_root"
k="$(cd "$1" && pwd -P)"
test "$(git -C "$k" rev-parse HEAD)" = fbe12ee72d195f0241c4fc24090a98b259026604
test "$(git -C "$k" rev-parse HEAD^{tree})" = 4bbe785cc473594874a0067b6281aa7c9d81f179
test -z "$(git -C "$k" status --porcelain --untracked-files=no)"
test "$(git rev-parse HEAD:host)" = 9ea3fc022434a042d1308edd56d0e4aaa5de2d90
proof="$source_root/.build/red-proof"
out="$source_root/.build/ipa"
test ! -e "$out" && test ! -L "$out" || exit 1
mkdir -p .build
python3 -B scripts/verify_ios_runtime_xcframeworks.py --root "$k/.build/kernarium-xcframeworks" --kernarium "$k"
python3 -B scripts/andarium_v5_proof.py "$2" "$3" "$proof"
if [[ $# == 4 ]]; then
  # Use only the pinned linked host. Complete the deferred resource copy
  # after the same source, kernel, runtime and real guest checks.
  python3 -B scripts/andarium_v5_restore_host.py "$4" "$source_root/.build"
  app="$source_root/.build/device-host/Andarium.app"
  bash scripts/first_build.sh "$k" --with-apps
  test ! -e "$k/.build/andarium-system" && test ! -L "$k/.build/andarium-system" || exit 1
  python3 -B "$k/Andarium/scripts/stage-system-image.py" --release "$proof" --unsigned-proof
  python3 -B tools/first_build_gate.py --kernarium "$k" --source "$source_root" --require-artifacts
  mv "$k/.build/andarium-system" "$app/andarium-system"
else
  export ANDARIUM_REUSE_VERIFIED_RUNTIME=1
  export ANDARIUM_HOST_DERIVED_DATA_PATH="$k/.build/DerivedDataAndariumHost"
  test ! -e "$ANDARIUM_HOST_DERIVED_DATA_PATH" && test ! -L "$ANDARIUM_HOST_DERIVED_DATA_PATH" || exit 1
  bash scripts/first_build.sh "$k" --build --with-apps --guest-proof "$proof"
  app="$ANDARIUM_HOST_DERIVED_DATA_PATH/Build/Products/Release-iphoneos/Andarium.app"
fi
python3 -B scripts/verify_red_android17_guest.py --proof "$proof" --kernarium "$k"
python3 -B scripts/verify_red_android17_guest.py --app "$app" --kernarium "$k"
cmp "$proof/guest/system.img" "$app/andarium-system/guest/system.img"
bash scripts/package_unsigned_ipa.sh "$app" "$out" "$k"
