#!/usr/bin/env bash
# Fails if anything staged under prototype/stat-pivot looks like a credential, a private key or a
# non-placeholder LLM endpoint. The repository is public: endpoints, keys and certificates are supplied
# at deploy/run time only (see .env.example).
#
# Use as a pre-commit check:   prototype/stat-pivot/scripts/check_no_secrets.sh
# Or scan the working tree:    prototype/stat-pivot/scripts/check_no_secrets.sh --all
set -euo pipefail

repo_root="$(git rev-parse --show-toplevel)"
cd "${repo_root}"
scope="prototype/stat-pivot"

if [[ "${1:-}" == "--all" ]]; then
  mapfile -t files < <(git ls-files --cached --others --exclude-standard -- "${scope}")
else
  mapfile -t files < <(git diff --cached --name-only --diff-filter=ACM -- "${scope}")
fi

# This script necessarily contains the patterns it looks for.
self="${scope}/scripts/check_no_secrets.sh"
filtered=()
for file in "${files[@]}"; do
  [[ "${file}" == "${self}" || ! -f "${file}" ]] || filtered+=("${file}")
done
files=("${filtered[@]+"${filtered[@]}"}")

if [[ ${#files[@]} -eq 0 ]]; then
  echo "check_no_secrets: nothing to check"
  exit 0
fi

patterns=(
  'sk-[A-Za-z0-9_-]{16,}'                                  # OpenAI / LiteLLM style keys
  '-----BEGIN [A-Z ]*PRIVATE KEY-----'                     # private keys
  '-----BEGIN CERTIFICATE-----'                            # certificates belong in deploy-time config
  '(api[_-]?key|token|secret)["'"'"']?\s*[:=]\s*["'"'"']?[A-Za-z0-9_\-]{20,}'  # key = long literal
  'https?://[A-Za-z0-9.-]+\.(gov\.uk|internal|corp|lan|intranet)\b'           # organisation hosts
)

status=0
for pattern in "${patterns[@]}"; do
  if matches=$(grep -nEI -- "${pattern}" "${files[@]}" 2>/dev/null); then
    echo "check_no_secrets: possible secret matching /${pattern}/:"
    echo "${matches}"
    status=1
  fi
done

if [[ ${status} -eq 0 ]]; then
  echo "check_no_secrets: ${#files[@]} file(s) clean"
fi
exit ${status}
