"""Configure container TLS trust stores with an optional verified host CA without bypassing verification."""
import os
from pathlib import Path
import ssl
import tempfile


_EXTRA_CA_CANDIDATES = (
    '/run/secrets/certs/host-extra-ca.pem',
    '/run/secrets/google-ca-bundle.pem',
)


def _find_extra_ca(extra_ca_path=None):
    explicit = extra_ca_path or os.environ.get('FACTORY_EXTRA_CA_CERT')
    candidates = [explicit] if explicit else list(_EXTRA_CA_CANDIDATES)
    for item in candidates:
        if not item:
            continue
        p = Path(item)
        if p.is_file():
            text = p.read_text(encoding='utf-8', errors='replace')
            if '-----BEGIN CERTIFICATE-----' in text:
                return p
    return None


def configure_ca_bundle(extra_ca_path=None):
    """Merge system CA bundle + certifi + optional verified host CA PEM into one bundle.

    Never disables TLS verification; if no extra CA file is present, leaves defaults untouched.
    """
    candidate = _find_extra_ca(extra_ca_path)
    if candidate is None:
        return os.environ.get('SSL_CERT_FILE') or None

    extra_text = candidate.read_text(encoding='utf-8', errors='replace').strip()
    parts = []
    seen_blocks = set()

    def _add_pem(text):
        for chunk in text.split('-----END CERTIFICATE-----'):
            if '-----BEGIN CERTIFICATE-----' not in chunk:
                continue
            block = chunk[chunk.index('-----BEGIN CERTIFICATE-----'):].strip() + '\n-----END CERTIFICATE-----'
            if block not in seen_blocks:
                seen_blocks.add(block)
                parts.append(block)

    for base in (
        Path('/etc/ssl/certs/ca-certificates.crt'),
        Path('/etc/ssl/cert.pem'),
    ):
        if base.is_file():
            _add_pem(base.read_text(encoding='utf-8', errors='replace'))
            break
    try:
        import certifi
        certifi_path = Path(certifi.where())
        if certifi_path.is_file():
            _add_pem(certifi_path.read_text(encoding='utf-8', errors='replace'))
    except Exception:
        pass
    _add_pem(extra_text)

    if not parts:
        return None

    target = Path(tempfile.gettempdir()) / 'factory-ca-bundle.crt'
    bundle_text = '\n'.join(parts) + '\n'
    if not target.is_file() or target.read_text(encoding='utf-8', errors='replace') != bundle_text:
        tmp = target.with_suffix('.tmp')
        tmp.write_text(bundle_text, encoding='utf-8')
        os.replace(tmp, target)
    bundle = str(target)
    for env_key in ('SSL_CERT_FILE', 'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE', 'HTTPLIB2_CA_CERTS', 'PIP_CERT'):
        os.environ[env_key] = bundle
    return bundle


def httpx_verify():
    """Return a strict, certificate-verifying SSLContext (or True) for httpx clients with trust_env=False."""
    bundle = configure_ca_bundle()
    cafile = bundle if bundle and Path(bundle).is_file() else None
    ctx = ssl.create_default_context(cafile=cafile)
    # Keep strict certificate + hostname verification; tolerate proxy-induced abrupt EOF without close_notify.
    if hasattr(ssl, 'OP_IGNORE_UNEXPECTED_EOF'):
        ctx.options |= ssl.OP_IGNORE_UNEXPECTED_EOF
    return ctx
