#!/usr/bin/env bash
# The ripgrep release fallback in setup/env.sh, with a PATH of stubs and a scratch HOME.

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
bash_bin=$(command -v bash)

# install_case <arch> <release target>: curl serves only that asset, as the real release does.
install_case() {
  local arch=$1 target=$2 bin="$tmp/$1/bin" home="$tmp/$1/home" tool output
  mkdir -p "$bin" "$home"
  for tool in basename dirname id mkdir mktemp rm install tar gzip chmod; do
    ln -s "$(command -v "$tool")" "$bin/$tool"
  done
  printf '#!/bin/sh\n[ "$1" = -m ] && echo %s || echo Linux\n' "$arch" > "$bin/uname"
  printf '#!/bin/sh\nexit 0\n' > "$bin/yum"
  cat > "$bin/curl" <<STUB
#!/bin/sh
# curl -fsSL <url> -o <file>
archive=\${2##*/}
dir=\${archive%.tar.gz}
case \$dir in
  ripgrep-*-$target) ;;
  *) exit 22 ;;
esac
mkdir -p "$tmp/$arch/pack/\$dir"
printf '#!/bin/sh\n' > "$tmp/$arch/pack/\$dir/rg"
tar -czf "\$4" -C "$tmp/$arch/pack" "\$dir"
STUB
  chmod +x "$bin/uname" "$bin/yum" "$bin/curl"
  # shellcheck disable=SC2016 # expanded by the child shell
  output=$(env -i HOME="$home" USER=root PATH="$bin" "$bash_bin" -c 'source "$1/setup/env.sh"' _ "$repo_root" 2>&1) ||
    assertion_failed "$arch: setup/env.sh failed: $output"
  [[ -x "$home/.local/bin/rg" ]] || assertion_failed "$arch: rg was not installed: $output"
}

install_case x86_64 x86_64-unknown-linux-musl
install_case aarch64 aarch64-unknown-linux-gnu

printf 'setup/env.sh installs ripgrep from a published release asset\n'
