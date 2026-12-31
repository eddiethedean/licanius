#!/usr/bin/env bash
set -euo pipefail

mkdir ipc-only
cp tests/node/csv.mjs tests/node/ipc-only.cjs tests/node/types.cts tests/node/builders.cts ipc-only/
npm install --offline --ignore-scripts --no-fund --no-audit --omit=optional --prefix ipc-only ./node-dist/licanius-0.20.0.tgz
npm ci --ignore-scripts --no-fund --no-audit --prefix tests/node
npm install --offline --ignore-scripts --no-fund --no-audit --no-save --prefix tests/node ./node-dist/licanius-0.20.0.tgz
node tests/node/node_modules/typescript/bin/tsc --strict --declaration --target ES2022 --module NodeNext --outDir ipc-only/compiled ipc-only/builders.cts
node ipc-only/ipc-only.cjs node-fixtures
node --expose-gc ipc-only/csv.mjs
node tests/node/node_modules/typescript/bin/tsc --strict --noEmit --target ES2022 --module NodeNext tests/node/types.cts tests/node/types.mts ipc-only/types.cts ipc-only/compiled/builders.d.cts
node tests/node/node_modules/typescript/bin/tsc --strict --declaration --target ES2022 --module NodeNext --outDir tests/node/compiled tests/node/models.mts
node tests/node/compiled/models.mjs node-fixtures
node tests/node/installed.mjs node-fixtures
node tests/node/docs.mjs node-fixtures
