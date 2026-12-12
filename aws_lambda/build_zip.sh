#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DIST_DIR="${SCRIPT_DIR}/dist"
OUT_ZIP="${DIST_DIR}/ha_alexa_bridge_lambda.zip"

mkdir -p "${DIST_DIR}"
rm -f "${OUT_ZIP}"

python3 - "${SCRIPT_DIR}/lambda_function.py" "${OUT_ZIP}" <<'PY'
import sys
import zipfile

src, out = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    zf.write(src, arcname="lambda_function.py")
print(f"Built {out}")
PY
