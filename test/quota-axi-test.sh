#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

cat > "$tmp/npx" <<'EOF'
#!/usr/bin/env bash
printf '<%s>\n' "$@"
exit 42
EOF
chmod +x "$tmp/npx"
export PATH="$tmp:$repo_root/bin:$PATH"

status=0
output=$(MACHINE_CLASS=work quota-axi --help 2> "$tmp/stderr") || status=$?
[[ $status == 1 && -z $output ]]
grep -Fxq 'quota-axi: unavailable on work machines' "$tmp/stderr"

status=0
output=$(MACHINE_CLASS=personal quota-axi --provider 'two words' '' '*') || status=$?
[[ $status == 42 && $output == $'<-y>\n<quota-axi>\n<--provider>\n<two words>\n<>\n<*>' ]]

# Exercise the installer with isolated homes and no package, template, or shell changes.
printf '#!/bin/sh\nexit 0\n' > "$tmp/zsh"
chmod +x "$tmp/zsh"
for machine_class in personal work agent; do
  home="$tmp/$machine_class"
  mkdir -p "$home/.oh-my-zsh/custom/plugins/zsh-autosuggestions" "$home/.local/bin"
  touch "$home/.oh-my-zsh/oh-my-zsh.sh"
  # shellcheck disable=SC2016
  env -i HOME="$home" PATH="$PATH" USER=tester PLATFORM=Linux DOTS_REPO="$repo_root" \
    MACHINE_CLASS="$machine_class" REPOS_SETUP_COMPLETE=1 bash -ec '
      ZSH_BUILD_DEPS=()
      SUDO=()
      eval_template() { :; }
      install_symlink() { ln -s "$1" "$2"; }
      getent() { printf "tester:x:1000:1000::/home/tester:%s\n" "$(command -v zsh)"; }
      chsh() { return 1; }
      source "$DOTS_REPO/setup/zsh.sh"
    '
  link="$home/.local/bin/quota-axi"
  if [[ "$machine_class" == personal ]]; then
    [[ -L "$link" && "$(readlink "$link")" == "$repo_root/bin/quota-axi" ]]
  else
    [[ ! -e "$link" && ! -L "$link" ]]
  fi
done

echo 'quota-axi-test: ok'
