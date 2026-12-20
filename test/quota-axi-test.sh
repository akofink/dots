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

echo 'quota-axi-test: ok'
