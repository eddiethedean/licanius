#!/usr/bin/env bash
# Check the exact four-platform tarball on each supported native Mac runtime.
set -euo pipefail
bundle=$(cd "$1" && pwd)
fixtures=$(cd "$2" && pwd)
runtimes=$(cd "$3" && pwd)
commit=$(git rev-parse HEAD)
python3 scripts/package_node.py --bundle "$bundle" --commit "$commit"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
for version in 22.14.0 22.24.0 24.0.0 24.22.0 26.0.0 26.7.0; do
  project="$work/$version"
  mkdir "$project"
  git archive "$commit" tests/node docs/guide docs/NODE_API.md README.md scripts/test_node_install.sh | tar -x -C "$project"
  cp -R "$bundle" "$project/node-dist"
  cp -R "$fixtures" "$project/node-fixtures"
  (
    cd "$project"
    export PATH="$runtimes/node-v$version-darwin-arm64/bin:$PATH"
    test -x "$runtimes/node-v$version-darwin-arm64/bin/node"
    test "$(node -p 'process.platform + "-" + process.arch + "-" + process.version')" = "darwin-arm64-v$version"
    echo "Testing Apple Silicon Node $version"
    bash scripts/test_node_install.sh
  )
done
