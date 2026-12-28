#!/usr/bin/env bash
# setup/gh.sh with a PATH of stubs, so the host's gh and package manager stay out of it.

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
bash_bin=$(command -v bash)

# A release archive shaped like the real one, and the packaged gh of a given version.
mkdir -p "$tmp/release/gh_fixture/bin"
printf '#!/bin/sh\necho "gh version 2.108.0 (fixture)"\n' > "$tmp/release/gh_fixture/bin/gh"

# The link and backup helpers from setup/util.sh, which as a whole would set up the environment.
{
  echo 'fatal() { echo "$@" >&2; exit 1; }'
  for function in backup_path_prefix move_to_backup install_symlink remove_symlink_if_points_to; do
    sed -n "/^$function() {/,/^}/p" "$repo_root/setup/util.sh"
  done
} > "$tmp/links.sh"

# install_case <name> <package manager result: ok|fail> [apk] [packaged version] [checksum: good|bad] [platform]
install_case() {
  local name=$1 result=$2 bin="$tmp/$1/bin" home="$tmp/$1/home" tool
  mkdir -p "$bin" "$home"
  for tool in mktemp mkdir rm mv install chmod cp tar gzip grep sha256sum readlink dirname basename date; do
    ln -s "$(command -v "$tool")" "$bin/$tool"
  done
  printf '#!/bin/sh\necho x86_64\n' > "$bin/uname"
  printf '#!/bin/sh\necho "gh version %s (packaged)"\n' "${4:-2.108.0}" > "$tmp/$name/packaged-gh"
  cat > "$bin/pkg" <<STUB
#!/bin/sh
echo "\$*" >> "$tmp/$name/packages"
[ $result = ok ] || exit 1
cp "$tmp/$name/packaged-gh" "$bin/gh"
chmod +x "$bin/gh"
STUB
  cat > "$bin/curl" <<STUB
#!/bin/sh
# curl -fsSL <url> -o <file>
url=\$2
file=\${url##*/}
case \$file in
  *.gpg) echo "${APT_KEYRING:-}" > "\$4" ;;
  *_checksums.txt)
    version=\${file%_checksums.txt}
    cd "$tmp/$name/pack" || exit 1
    if [ ${5:-good} = good ]; then
      "$(command -v sha256sum)" "\${version}"_linux_amd64.tar.gz > "\$4"
    else
      printf '%064d  %s\\n' 0 "\${version}_linux_amd64.tar.gz" > "\$4"
    fi
    ;;
  *)
    mkdir -p "$tmp/$name/pack/\${file%.tar.gz}/bin"
    cp "$tmp/release/gh_fixture/bin/gh" "$tmp/$name/pack/\${file%.tar.gz}/bin/gh"
    tar -czf "$tmp/$name/pack/\$file" -C "$tmp/$name/pack" "\${file%.tar.gz}"
    cp "$tmp/$name/pack/\$file" "\$4"
    ;;
esac
STUB
  chmod +x "$bin/uname" "$bin/pkg" "$bin/curl"
  if [[ ${3:-} == apk ]]; then
    printf '#!/bin/sh\n' > "$bin/apk"
    chmod +x "$bin/apk"
  fi
  if [[ -n ${APT_KEYRING:-} ]]; then
    printf '#!/bin/sh\necho amd64\n' > "$bin/dpkg"
    # apt-get install puts the repository's gh in place of the packaged one.
    cat > "$bin/apt-get" <<STUB
#!/bin/sh
echo "\$*" >> "$tmp/$name/apt"
[ "\$1" != update ] || [ -z "${APT_UPDATE_FAILS:-}" ] || exit 100
[ "\$1" != install ] || cp "$tmp/release/gh_fixture/bin/gh" "$bin/gh"
STUB
    # The real keyring is not here: its pinned hash matches the file that says "good".
    rm "$bin/sha256sum"
    cat > "$bin/sha256sum" <<STUB
#!/bin/sh
read -r sum file
case \$sum in
  6084d5d7*) [ "\$(cat "\$file")" = good ] ;;
  *) echo "\$sum  \$file" | "$(command -v sha256sum)" -c - ;;
esac
STUB
    chmod +x "$bin/dpkg" "$bin/apt-get" "$bin/sha256sum"
    ln -s "$(command -v cat)" "$bin/cat"
  fi
  # shellcheck disable=SC2016 # expanded by the child shell
  output=$(env -i HOME="$home" PATH="$bin" DOTS_APT_DIR="$tmp/$name/etc" DOTS_BACKUP_DIR="$tmp/$name/backups" DOTS_SYSTEM_GH="${DOTS_SYSTEM_GH:-}" "$bash_bin" -c 'set -e
    warn() { echo "$@" >&2; }
    fatal() { warn "$@"; exit 1; }
    PKG_INSTALL=(pkg add) PLATFORM=$2 SUDO=()
    [[ -z "$3" ]] || SUDO=("$3")
    DOTS_REPO=$1
    source "$4"
    source "$1/setup/gh.sh"
    dots_install_gh
    command -v gh' _ "$repo_root" "${6:-Linux}" "${SUDO_COMMAND_STUB:-}" "$tmp/links.sh" 2>&1) || assertion_failed "$name: gh was not installed: $output"
}

install_case packaged ok
[[ "$(<"$tmp/packaged/packages")" == 'add gh' ]] || assertion_failed 'the gh package was not installed'
install_case alpine ok apk
[[ "$(<"$tmp/alpine/packages")" == 'add github-cli' ]] || assertion_failed 'apk needs the github-cli package'
install_case unpackaged fail
[[ -x "$tmp/unpackaged/home/.local/bin/gh" ]] || assertion_failed 'the release fallback installed nothing'
[[ ! -e "$tmp/packaged/home/.local/bin/gh" ]] || assertion_failed 'a current gh was replaced'

install_case outdated ok '' 2.46.0
[[ "$output" == "$tmp/outdated/home/.local/bin/gh" ]] || assertion_failed "an old gh was not replaced: $output"
install_case tampered ok '' 2.46.0 bad
[[ "$output" == *'Unable to install gh'* && ! -e "$tmp/tampered/home/.local/bin/gh" ]] ||
  assertion_failed "an archive with the wrong checksum was installed: $output"
[[ -z "$(ls -A "$tmp/tampered/home/.local/bin" 2>/dev/null)" ]] || assertion_failed 'a partial gh was left'
install_case homebrew ok '' 2.46.0 good Darwin
[[ ! -e "$tmp/homebrew/home/.local/bin/gh" ]] || assertion_failed 'macOS got a release gh'

APT_KEYRING=good install_case apt ok '' 2.46.0
[[ "$output" == "$tmp/apt/bin/gh" && ! -e "$tmp/apt/home/.local/bin/gh" ]] ||
  assertion_failed "apt did not replace an old gh: $output"
[[ "$(<"$tmp/apt/apt")" == $'update\ninstall -y gh' ]] || assertion_failed "unexpected apt calls: $(<"$tmp/apt/apt")"
[[ "$(<"$tmp/apt/etc/sources.list.d/github-cli.list")" == \
  "deb [arch=amd64 signed-by=$tmp/apt/etc/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" ]] ||
  assertion_failed 'wrong apt source'
grep -qx 'Pin-Priority: 600' "$tmp/apt/etc/preferences.d/github-cli" || assertion_failed 'gh is not pinned'
APT_KEYRING=bad install_case apt-keyring ok '' 2.46.0
[[ ! -e "$tmp/apt-keyring/etc" && ! -e "$tmp/apt-keyring/apt" && -x "$tmp/apt-keyring/home/.local/bin/gh" ]] ||
  assertion_failed "an unverified keyring was used, or no release fallback: $output"

# Another source for the repository, whatever its name or format: nothing is written.
for other in githubcli.list vendor.sources sources.list; do
  apt="$tmp/other-$other/etc"
  mkdir -p "$apt/sources.list.d"
  file="$apt/sources.list.d/$other"
  [[ $other != sources.list ]] || file="$apt/$other"
  if [[ $other == *.sources ]]; then
    printf 'Types: deb\nURIs: https://cli.github.com/packages\nSigned-By: /usr/share/keyrings/x.gpg\n' > "$file"
  else
    echo 'deb [signed-by=/usr/share/keyrings/x.gpg] https://cli.github.com/packages stable main' > "$file"
  fi
  APT_KEYRING=good install_case "other-$other" ok '' 2.46.0
  [[ "$(find "$apt" -type f)" == "$file" ]] || assertion_failed "$other: apt files were written"
  [[ "$(<"$tmp/other-$other/apt")" == $'update\ninstall -y gh' ]] || assertion_failed "$other: unexpected apt calls"
done
# A commented line is no source.
mkdir -p "$tmp/commented/etc/sources.list.d"
echo '# deb https://cli.github.com/packages stable main' > "$tmp/commented/etc/sources.list.d/old.list"
APT_KEYRING=good install_case commented ok '' 2.46.0
[[ -e "$tmp/commented/etc/sources.list.d/github-cli.list" ]] || assertion_failed 'a commented source counted'
# A failed update takes away what this run added, and only that.
mkdir -p "$tmp/update-fails/etc/preferences.d"
echo mine > "$tmp/update-fails/etc/preferences.d/github-cli"
APT_UPDATE_FAILS=1 APT_KEYRING=good install_case update-fails ok '' 2.46.0
[[ "$(find "$tmp/update-fails/etc" -type f)" == "$tmp/update-fails/etc/preferences.d/github-cli" ]] ||
  assertion_failed "a failed update left: $(find "$tmp/update-fails/etc" -type f)"
[[ "$(<"$tmp/update-fails/apt")" == update && -x "$tmp/update-fails/home/.local/bin/gh" ]] ||
  assertion_failed 'no release fallback after a failed update'
# Without sudo, apt is not touched.
SUDO_COMMAND_STUB=no-such-sudo APT_KEYRING=good install_case no-sudo ok '' 2.46.0
[[ ! -e "$tmp/no-sudo/apt" && ! -e "$tmp/no-sudo/etc" && -x "$tmp/no-sudo/home/.local/bin/gh" ]] ||
  assertion_failed "apt was used without sudo: $output"
# A launcher whose system gh is gone is dropped, so that gh gets installed.
mkdir -p "$tmp/dangling/home/.local/bin"
ln -s "$repo_root/bin/gh-wsl" "$tmp/dangling/home/.local/bin/gh"
DOTS_SYSTEM_GH="$tmp/no-such-gh" install_case dangling ok
[[ ! -e "$tmp/dangling/home/.local/bin/gh" && "$output" == *"$tmp/dangling/bin/gh" ]] ||
  assertion_failed "the launcher outlived its gh: $output"

# The WSL launcher. link_case <name> <platform> <kernel version> <token line in hosts.yml>
# The system gh is signed in when the bus is hidden, no token variable stands in, and hosts.yml has a
# token under github.com, as the first line there.
link_case() {
  local home="$tmp/$1/home" bin="$tmp/$1/bin" tool
  mkdir -p "$home/.config/gh" "$home/.local/bin" "$bin"
  for tool in bash sh mkdir ln rm mv grep readlink dirname basename timeout date sed; do
    ln -sf "$(command -v "$tool")" "$bin/$tool"
  done
  printf 'github.com:\n    %s\nother.example:\n    oauth_token: fixture\n' "$4" > "$home/.config/gh/hosts.yml"
  cat > "$tmp/$1/system-gh" <<STUB
#!/bin/sh
case "\$*" in
  --version) echo 'gh version 2.108.0 (system)' ;;
  'auth status --hostname github.com --active')
    [ "\$DBUS_SESSION_BUS_ADDRESS" = unix:path=/nonexistent ] && [ -z "\${GH_TOKEN:-}\${GITHUB_TOKEN:-}" ] &&
      "$(command -v sed)" -n 2p "$home/.config/gh/hosts.yml" | "$(command -v grep)" -q oauth_token: ;;
  *) echo "bus=\$DBUS_SESSION_BUS_ADDRESS args=\$*" ;;
esac
STUB
  chmod +x "$tmp/$1/system-gh"
  echo "Linux version $3" > "$tmp/$1/version"
  # shellcheck disable=SC2016 # expanded by the child shell
  env -i HOME="$home" PATH="$home/.local/bin:$bin" GH_TOKEN=inherited DOTS_PROC_VERSION="$tmp/$1/version" \
    DOTS_BACKUP_DIR="$tmp/$1/backups" \
    DOTS_SYSTEM_GH="$tmp/$1/system-gh" "$bash_bin" -c 'set -e
    DOTS_REPO=$1 PLATFORM=$2
    source "$3"
    source "$1/setup/gh.sh"
    dots_link_gh_wsl' _ "$repo_root" "$2" "$tmp/links.sh" || assertion_failed "$1: linking failed"
}

link=home/.local/bin/gh
wsl=6.18-microsoft-standard-WSL2
link_case wsl Linux $wsl 'oauth_token: fixture'
[[ "$(readlink "$tmp/wsl/$link")" == "$repo_root/bin/gh-wsl" ]] || assertion_failed 'WSL got no launcher'
[[ "$(DOTS_SYSTEM_GH="$tmp/wsl/system-gh" "$tmp/wsl/$link" pr list)" == 'bus=unix:path=/nonexistent args=pr list' ]] ||
  assertion_failed 'the launcher did not hide the keyring from the packaged gh'
link_case refreshable Linux $wsl 'refreshable_oauth_token: fixture'
[[ -L "$tmp/refreshable/$link" ]] || assertion_failed 'a refreshable token got no launcher'
link_case mac Darwin $wsl 'oauth_token: fixture'
link_case native Linux 6.18-generic 'oauth_token: fixture'
# Signed in to another host only: github.com's sign-in is in the keyring.
link_case keyring Linux $wsl 'user: fixture'
for name in mac native keyring; do
  [[ ! -e "$tmp/$name/$link" ]] || assertion_failed "$name: got the launcher"
done
mkdir -p "$tmp/release-copy/home/.local/bin"
printf 'ELF' > "$tmp/release-copy/$link"
link_case release-copy Linux $wsl 'oauth_token: fixture'
[[ ! -L "$tmp/release-copy/$link" ]] || assertion_failed 'a release binary was replaced by the launcher'
mkdir -p "$tmp/script/home/.local/bin"
printf '#!/bin/sh\necho mine\n' > "$tmp/script/$link"
link_case script Linux $wsl 'oauth_token: fixture'
[[ -L "$tmp/script/$link" && "$(cat "$tmp/script/backups/${tmp#/}/script/$link".old.* 2>/dev/null)" == *'echo mine'* ]] ||
  assertion_failed "an existing script was not backed up: $(find "$tmp/script")"
for linked in new linked; do
  name="newer-$linked"
  mkdir -p "$tmp/$name/bin" "$tmp/$name/home/.local/bin"
  printf '#!/bin/sh\necho "gh version 2.200.0 (elsewhere)"\n' > "$tmp/$name/bin/gh"
  chmod +x "$tmp/$name/bin/gh"
  [[ $linked == new ]] || ln -s "$repo_root/bin/gh-wsl" "$tmp/$name/$link"
  link_case "$name" Linux $wsl 'oauth_token: fixture'
  [[ ! -e "$tmp/$name/$link" && ! -L "$tmp/$name/$link" ]] || assertion_failed "$name: the launcher hides a newer gh"
done

# The version check reaches the gh behind the launcher, and a release install replaces the link only.
linked_home() {
  mkdir -p "$tmp/$1/home/.local/bin"
  ln -s "$repo_root/bin/gh-wsl" "$tmp/$1/home/.local/bin/gh"
  printf '#!/bin/sh\necho "gh version %s (system)"\n' "$2" > "$tmp/$1.system"
  chmod +x "$tmp/$1.system"
}
before=$(cksum "$repo_root/bin/gh-wsl")
linked_home behind-current 2.108.0
DOTS_SYSTEM_GH="$tmp/behind-current.system" install_case behind-current ok
[[ -L "$tmp/behind-current/$link" && ! -e "$tmp/behind-current/packages" ]] || assertion_failed 'a current gh was not left'
linked_home behind-old 2.46.0
DOTS_SYSTEM_GH="$tmp/behind-old.system" install_case behind-old ok
[[ -f "$tmp/behind-old/$link" && ! -L "$tmp/behind-old/$link" ]] || assertion_failed 'an old gh behind the launcher was kept'
[[ "$(cksum "$repo_root/bin/gh-wsl")" == "$before" ]] || assertion_failed 'the release install wrote through the link'

printf 'setup/gh.sh installs gh from the package manager, its apt repository or a release\n'
