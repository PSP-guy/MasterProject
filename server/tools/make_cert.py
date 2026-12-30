# -*- coding: utf-8 -*-
"""生成本地 HTTPS 自签证书（openssl 不可用时的纯 Python 兜底）。

用法：
    python server/tools/make_cert.py [--out-dir server/cert] [--days 3650]

生成 server.key / server.pem，属性与 client/patches/make_cert.ps1 的 openssl 版本一致：
CN=mt.bd2.pmang.cloud，CA:FALSE，serverAuth，SAN 覆盖游戏域名与 localhost/127.0.0.1。
私钥仅保存在本机，不随源码仓库或发行包提供。
"""
from __future__ import annotations

import argparse
import ipaddress
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "缺少 cryptography 依赖；请使用发行包内置 runtime\\python，或安装 cryptography 后重试。"
    ) from exc

DOMAINS = [
    "mt.bd2.pmang.cloud",
    "api.bd2.pmang.cloud",
    "dl.bd2.pmang.cloud",
    "localhost",
]


def generate(out_dir: Path, days: int) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    key_path = out_dir / "server.key"
    pem_path = out_dir / "server.pem"

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, DOMAINS[0]),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "BD2 Local"),
    ])
    now = datetime.now(timezone.utc)
    alt_names = [x509.DNSName(name) for name in DOMAINS]
    alt_names.append(x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")))
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
        .sign(key, hashes.SHA256())
    )

    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    pem_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return key_path, pem_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成本地 HTTPS 自签证书（CA:FALSE）")
    ap.add_argument("--out-dir", default="server/cert", help="输出目录（默认 server/cert）")
    ap.add_argument("--days", type=int, default=3650, help="有效天数（默认 3650）")
    args = ap.parse_args(argv)
    if args.days < 1 or args.days > 36500:
        ap.error("--days 必须在 1 到 36500 之间")
    key_path, pem_path = generate(Path(args.out_dir), args.days)
    print("SAN: mt.bd2.pmang.cloud / api.bd2.pmang.cloud / dl.bd2.pmang.cloud / localhost / 127.0.0.1")
    print("已生成：")
    print(f"  私钥 {key_path}")
    print(f"  证书 {pem_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
