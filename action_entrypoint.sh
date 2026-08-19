#!/usr/bin/env bash
# Entrypoint for the Ozon Product Uploader GitHub Action (Docker).
# GitHub passes action inputs as INPUT_<NAME> environment variables
# (uppercased, spaces -> underscores). Credentials are supplied by the
# workflow as env vars (OZON_CLIENT_ID / OZON_API_KEY / OZON_WAREHOUSE_ID).
set -euo pipefail

PRODUCT_JSON="${INPUT_PRODUCT_JSON:-data/input/sample_single_sku.json}"
LIVE="${INPUT_LIVE:-false}"
PROCESS_IMAGES="${INPUT_PROCESS_IMAGES:-false}"
RESULT_PATH="${INPUT_RESULT_PATH:-output/result.json}"

ARGS=(python3 upload.py --json "$PRODUCT_JSON" --out "$RESULT_PATH")
if [ "${LIVE}" = "true" ]; then
  ARGS+=(--live)
fi
if [ "${PROCESS_IMAGES}" = "true" ]; then
  ARGS+=(--process-images)
fi

echo "[ozon-uploader] running: ${ARGS[*]}"
"${ARGS[@]}"

# Surface the result path as an action output for downstream steps.
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  echo "result_path=${RESULT_PATH}" >> "$GITHUB_OUTPUT"
fi
