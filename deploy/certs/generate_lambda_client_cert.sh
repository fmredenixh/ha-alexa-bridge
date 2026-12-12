#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage:
  generate_lambda_client_cert.sh --ca-cert /path/to/ca.crt --ca-key /path/to/ca.key [options]

Options:
  --ca-cert PATH   Path to your Nginx Proxy Manager CA certificate (required)
  --ca-key PATH    Path to your Nginx Proxy Manager CA private key (required)
  --out-dir DIR    Output directory (default: deploy/certs/out, gitignored)
  --cn NAME        Common Name for the client certificate (default: aws-lambda-alexa-bridge)
  --days DAYS      Validity period in days (default: 1095)
  -h, --help       Show this help message
EOF
}

CA_CERT=""
CA_KEY=""
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${SCRIPT_DIR}/out"
CN="aws-lambda-alexa-bridge"
DAYS="1095"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --ca-cert) CA_CERT="$2"; shift 2 ;;
    --ca-key) CA_KEY="$2"; shift 2 ;;
    --out-dir) OUT_DIR="$2"; shift 2 ;;
    --cn) CN="$2"; shift 2 ;;
    --days) DAYS="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage; exit 1 ;;
  esac
done

if [[ -z "${CA_CERT}" || -z "${CA_KEY}" ]]; then
  echo "Error: --ca-cert and --ca-key are required." >&2
  usage
  exit 1
fi

if [[ ! -f "${CA_CERT}" || ! -f "${CA_KEY}" ]]; then
  echo "Error: CA certificate or key file not found." >&2
  exit 1
fi

mkdir -p "${OUT_DIR}"
chmod 700 "${OUT_DIR}"

KEY_FILE="${OUT_DIR}/lambda_client.key"
CSR_FILE="${OUT_DIR}/lambda_client.csr"
CERT_FILE="${OUT_DIR}/lambda_client.crt"
EXT_FILE="${OUT_DIR}/client_ext.cnf"

cat > "${EXT_FILE}" <<'EOF'
basicConstraints = CA:FALSE
keyUsage = digitalSignature, keyEncipherment
extendedKeyUsage = clientAuth
EOF

openssl genrsa -out "${KEY_FILE}" 4096
chmod 600 "${KEY_FILE}"

openssl req -new -key "${KEY_FILE}" -subj "/CN=${CN}" -out "${CSR_FILE}"

openssl x509 -req \
  -in "${CSR_FILE}" \
  -CA "${CA_CERT}" \
  -CAkey "${CA_KEY}" \
  -CAcreateserial \
  -out "${CERT_FILE}" \
  -days "${DAYS}" \
  -sha256 \
  -extfile "${EXT_FILE}"

openssl verify -CAfile "${CA_CERT}" "${CERT_FILE}"

rm -f "${CSR_FILE}" "${EXT_FILE}"

CERT_B64="$(base64 < "${CERT_FILE}" | tr -d '\n')"
KEY_B64="$(base64 < "${KEY_FILE}" | tr -d '\n')"

echo ""
echo "Client certificate generated in: ${OUT_DIR}"
echo "NEVER commit files from ${OUT_DIR} to Git!"
echo ""
echo "Copy these values into AWS Lambda -> Configuration -> Environment variables:"
echo ""
echo "MTLS_CLIENT_CERT_B64=${CERT_B64}"
echo ""
echo "MTLS_CLIENT_KEY_B64=${KEY_B64}"
