#!/usr/bin/env bash
# 生成局域网自签证书：手机浏览器访问 https://<电脑IP>:8765 时才允许开摄像头/麦克风。
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p certs
IP="$(ipconfig getifaddr en0 2>/dev/null || true)"
if [ -z "${IP:-}" ]; then IP="$(ipconfig getifaddr en1 2>/dev/null || true)"; fi
if [ -z "${IP:-}" ]; then IP="127.0.0.1"; fi

cat > certs/openssl.cnf <<EOF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = agent-robot-brain
[ext]
subjectAltName = IP:${IP},IP:127.0.0.1,DNS:localhost
basicConstraints = CA:FALSE
keyUsage = digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
EOF

openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
  -keyout certs/key.pem -out certs/cert.pem -config certs/openssl.cnf >/dev/null 2>&1

echo "已生成 certs/cert.pem 与 certs/key.pem（SAN: IP ${IP}、IP 127.0.0.1、DNS localhost）"
echo "在 .env 中设置： TLS_CERT=certs/cert.pem  TLS_KEY=certs/key.pem"
echo "重启大脑后，用手机打开 https://${IP}:8765/ ，在浏览器警告页选择“继续访问/高级→继续”。"
