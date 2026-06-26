#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DEFAULT_RUNNER="local"
if [[ "$(uname -s)" == "Linux" ]]; then
  DEFAULT_RUNNER="docker"
fi
RUNNER="${AST_GREP_RUNNER:-${DEFAULT_RUNNER}}"
AST_GREP_VERSION="${DOCKER_AST_GREP_VERSION:-0.42.1}"
PYTHON_BIN="${PYTHON:-python3}"
WORK_ROOT="${CR_MASTER_DEMO_WORK_ROOT:-/tmp/cr-master-ast-grep-demo}"
REPO_DIR="${WORK_ROOT}/repo"

if [[ "${RUNNER}" != "docker" && "${RUNNER}" != "local" ]]; then
  echo "AST_GREP_RUNNER must be docker or local." >&2
  exit 2
fi

rm -rf "${WORK_ROOT}"
mkdir -p "${REPO_DIR}"

cp "${SCRIPT_DIR}/before/sample.cpp" "${REPO_DIR}/sample.cpp"
cat >"${REPO_DIR}/.luna.yaml" <<'YAML'
schema_version: 1
defaults:
  rulesets:
    - vibe-bundled-demo
YAML
cat >"${REPO_DIR}/.luna.rulesets.yaml" <<YAML
schema_version: 1
rulesets:
  vibe-bundled-demo:
    source: local
    path: ${SKILL_ROOT}/ast-grep/rules
YAML

git -C "${REPO_DIR}" init >/dev/null
git -C "${REPO_DIR}" config user.email "cr-master-demo@example.com"
git -C "${REPO_DIR}" config user.name "CR Master Demo"
git -C "${REPO_DIR}" add sample.cpp .luna.yaml .luna.rulesets.yaml
git -C "${REPO_DIR}" commit -m "base sample" >/dev/null

cp "${SCRIPT_DIR}/after/sample.cpp" "${REPO_DIR}/sample.cpp"
git -C "${REPO_DIR}" add sample.cpp
git -C "${REPO_DIR}" commit -m "trigger ast-grep review rules" >/dev/null

COMMIT_ID="$(git -C "${REPO_DIR}" rev-parse HEAD)"

"${PYTHON_BIN}" "${SKILL_ROOT}/scripts/review_commit.py" \
  --repo-path "${REPO_DIR}" \
  --commit-id "${COMMIT_ID}" \
  --ast-grep-runner "${RUNNER}" \
  --docker-ast-grep-version "${AST_GREP_VERSION}"

JSON_PATH="${REPO_DIR}/.code-review/code_review_${COMMIT_ID:0:12}.json"
MD_PATH="${REPO_DIR}/.code-review/code_review_${COMMIT_ID:0:12}.md"

"${PYTHON_BIN}" - "${JSON_PATH}" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
data = json.loads(path.read_text())
print()
print("Demo repo:", data["repo_path"])
print("Reviewed commit:", data["commit"]["commit_id"])
print("JSON output:", path)
print("Markdown output:", path.with_suffix(".md"))
print()
print("Rule recall stats:")
print(json.dumps(data.get("rule_recall_stats", {}), ensure_ascii=False, indent=2))
print()
print("Matched rules by block:")
for block_id, rules in sorted(data.get("matched_rules", {}).items()):
    rule_ids = [rule["rule_id"] for rule in rules]
    print(f"- {block_id}: {', '.join(rule_ids) if rule_ids else '(none)'}")
print()
warnings = data.get("warnings") or []
if warnings:
    print("Warnings:")
    for item in warnings:
        print(f"- {item}")
PY

echo
echo "Markdown output: ${MD_PATH}"
