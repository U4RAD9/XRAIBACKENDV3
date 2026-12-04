import base64
import hashlib
import hmac
import os
from django.conf import settings


def _get_keys():
    secret = (getattr(settings, 'PARTNER_ENCRYPTION_KEY', None) or settings.SECRET_KEY or 'xrai-default-key').encode('utf-8')
    enc_key = hashlib.sha256(b'xrai-partner-enc-v1:' + secret).digest()
    mac_key = hashlib.sha256(b'xrai-partner-mac-v1:' + secret).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    blocks = []
    counter = 0
    while sum(len(b) for b in blocks) < length:
        blocks.append(hashlib.sha256(enc_key + nonce + counter.to_bytes(4, 'big')).digest())
        counter += 1
    return b''.join(blocks)[:length]


def encrypt_value(value):
    """
    Encrypts sensitive string fields (PAN, GSTIN) at rest using a 128-bit random nonce
    and Encrypt-then-MAC (SHA-256 CTR + HMAC-SHA256) without external package dependencies.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return ''
    if text.startswith('encv1:'):
        return text

    enc_key, mac_key = _get_keys()
    nonce = os.urandom(16)
    pt_bytes = text.encode('utf-8')
    ks = _keystream(enc_key, nonce, len(pt_bytes))
    ct_bytes = bytes(a ^ b for a, b in zip(pt_bytes, ks))
    tag = hmac.new(mac_key, b'encv1' + nonce + ct_bytes, hashlib.sha256).digest()
    payload = base64.urlsafe_b64encode(nonce + tag + ct_bytes).decode('ascii')
    return f'encv1:{payload}'


def decrypt_value(value):
    """
    Decrypts an `encv1:` value after verifying its HMAC-SHA256 authentication tag.
    """
    if value is None:
        return None
    text = str(value)
    if not text or not text.startswith('encv1:'):
        return text

    try:
        raw = base64.urlsafe_b64decode(text[6:].encode('ascii'))
        if len(raw) < 48:
            return ''
        nonce = raw[:16]
        tag = raw[16:48]
        ct_bytes = raw[48:]

        enc_key, mac_key = _get_keys()
        expected_tag = hmac.new(mac_key, b'encv1' + nonce + ct_bytes, hashlib.sha256).digest()
        if not hmac.compare_digest(expected_tag, tag):
            return ''

        ks = _keystream(enc_key, nonce, len(ct_bytes))
        pt_bytes = bytes(a ^ b for a, b in zip(ct_bytes, ks))
        return pt_bytes.decode('utf-8')
    except Exception:
        return ''


def mask_sensitive(value, visible_start=2, visible_end=2):
    if not value:
        return '-'
    s = str(value).strip()
    if len(s) <= visible_start + visible_end:
        return '*' * len(s)
    return f"{s[:visible_start]}{'*' * (len(s) - visible_start - visible_end)}{s[-visible_end:]}"
