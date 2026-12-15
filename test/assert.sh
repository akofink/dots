#!/usr/bin/env bash

assertion_failed() {
  printf '%s:%s: %s\n' "${BASH_SOURCE[1]##*/}" "${BASH_LINENO[0]}" "$*" >&2
  exit 1
}

assert_no_match() {
  local status=0 reason
  "$@" || status=$?
  # grep and rg reserve exit 1 for no match; a search error is not a successful assertion.
  case $status in
    1) return 0 ;;
    0) reason='unexpected match' ;;
    *) reason="search failed (exit $status)" ;;
  esac
  printf '%s:%s: %s: %s\n' "${BASH_SOURCE[1]##*/}" "${BASH_LINENO[0]}" "$reason" "$*" >&2
  exit 1
}
