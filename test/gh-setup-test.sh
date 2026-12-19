#!/usr/bin/env bash
# setup/gh.sh with a PATH of stubs, so the host's gh and package manager stay out of it.

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
bash_bin=$(command -v bash)

# A release archive shaped like the real one.
mkdir -p "$tmp/release/gh_fixture/bin"
printf '#!/bin/sh\n' > "$tmp/release/gh_fixture/bin/gh"

# install_case <name> <package manager result: ok|fail> [apk]
install_case() {
  local name=$1 result=$2 bin="$tmp/$1/bin" home="$tmp/$1/home" tool
  mkdir -p "$bin" "$home"
  for tool in mktemp mkdir rm install chmod cp tar gzip; do
    ln -s "$(command -v "$tool")" "$bin/$tool"
  done
  printf '#!/bin/sh\necho x86_64\n' > "$bin/uname"
  cat > "$bin/pkg" <<STUB
#!/bin/sh
echo "\$*" >> "$tmp/$name/packages"
[ $result = ok ] || exit 1
cp "$tmp/release/gh_fixture/bin/gh" "$bin/gh"
chmod +x "$bin/gh"
STUB
  cat > "$bin/curl" <<STUB
#!/bin/sh
# curl -fsSL <url> -o <file>
url=\$2
archive=\${url##*/}
mkdir -p "$tmp/$name/pack/\${archive%.tar.gz}/bin"
cp "$tmp/release/gh_fixture/bin/gh" "$tmp/$name/pack/\${archive%.tar.gz}/bin/gh"
tar -czf "\$4" -C "$tmp/$name/pack" "\${archive%.tar.gz}"
STUB
  chmod +x "$bin/uname" "$bin/pkg" "$bin/curl"
  if [[ ${3:-} == apk ]]; then
    printf '#!/bin/sh\n' > "$bin/apk"
    chmod +x "$bin/apk"
  fi
  # shellcheck disable=SC2016 # expanded by the child shell
  output=$(env -i HOME="$home" PATH="$bin" "$bash_bin" -c 'set -e
    warn() { echo "$@" >&2; }
    fatal() { warn "$@"; exit 1; }
    PKG_INSTALL=(pkg add) PLATFORM=Linux
    source "$1/setup/gh.sh"
    dots_install_gh
    command -v gh' _ "$repo_root" 2>&1) || assertion_failed "$name: gh was not installed: $output"
}

install_case packaged ok
[[ "$(<"$tmp/packaged/packages")" == 'add gh' ]] || assertion_failed 'the gh package was not installed'
install_case alpine ok apk
[[ "$(<"$tmp/alpine/packages")" == 'add github-cli' ]] || assertion_failed 'apk needs the github-cli package'
install_case unpackaged fail
[[ -x "$tmp/unpackaged/home/.local/bin/gh" ]] || assertion_failed 'the release fallback installed nothing'

printf 'setup/gh.sh installs gh from the package manager or a release\n'
