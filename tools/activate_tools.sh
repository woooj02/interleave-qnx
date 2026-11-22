# Source this file in Bash to expose the project-local QEMU wrappers.
INTERLEAVE_PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export PATH="${INTERLEAVE_PROJECT_ROOT}/.cache/tools/bin:${PATH}"
