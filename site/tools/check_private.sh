#!/usr/bin/env bash
# Usage: tools/check_private.sh <dir>
# Exit 1 (and list the hits) if any file under <dir> contains a string that must
# not be published: a local path, an email provider, a LAN address, a temp path,
# a private-key header, or an API-key prefix. These are the GENERIC patterns.
# Checks that name a person or a project live outside this repo, in the release
# pipeline, which applies them before anything is published.
#
# Exit status: 0 clean, 1 a private string was found OR grep itself failed
# (an unreadable file is a failed check, never a pass), 2 usage.
set -u
dir=${1:?usage: check_private.sh <dir>}
[ -d "$dir" ] || { echo "check_private: not a directory: $dir" >&2; exit 2; }
status=0
check() {  # label, grep flags, pattern
  local out rc
  out=$(grep -rnaE$2 -e "$3" "$dir" 2>/dev/null | cut -c1-200; exit "${PIPESTATUS[0]}")
  rc=$?
  if [ "$rc" -ge 2 ]; then
    echo "PRIVATE CHECK FAILED TO RUN ($1): grep exited $rc" >&2
    status=1
  elif [ -n "$out" ]; then
    echo "PRIVATE STRING ($1) found:" >&2
    echo "$out" | head -5 >&2
    status=1
  fi
}
check "/home/"       ""  '/home/'
check "gmail"        "i" 'gmail'
check "192.168."     ""  '192\.168\.'
check "/tmp/"        ""  '/tmp/'
check "private key"  ""  '-----BEGIN [A-Z ]*PRIVATE KEY-----'
check "sk-ant"       ""  'sk-ant'
exit $status
