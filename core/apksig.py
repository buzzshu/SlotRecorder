"""Signer certificate of an APK, in pure Python (no Java / apksigner on the colleague PCs).

An app update is only safe to install when the new APK is signed with the SAME certificate as the one we already
trust (the cached / installed copy). Android itself refuses an upgrade signed by someone else, but a brand-new emulator
has nothing to compare with -> we compare before installing.

Reads the APK Signature Scheme v3 / v2 block (every Play app since 2017 has one); falls back to the v1 JAR signature
(META-INF/*.RSA|DSA|EC) by pulling the certificate out of the PKCS#7 blob. -> SHA-256 hex of the signer cert DER.
"""
import hashlib, struct, zipfile

V2, V3, V31 = 0x7109871a, 0xf05368c0, 0x1b93ad61
MAGIC = b'APK Sig Block 42'


def _u32(b, o): return struct.unpack_from('<I', b, o)[0]


def _lp(b, o):
    """length-prefixed (uint32) slice at o -> (bytes, next offset)"""
    n = _u32(b, o); return b[o + 4:o + 4 + n], o + 4 + n


def _sig_block(f):
    """-> {id: value} pairs of the APK Signing Block, or {} when the APK has none"""
    f.seek(0, 2); size = f.tell()
    tail = min(size, 65536 + 22); f.seek(size - tail); t = f.read(tail)
    eocd = t.rfind(b'PK\x05\x06')
    if eocd < 0: return {}
    cd_off = _u32(t, eocd + 16)
    if cd_off < 32: return {}
    f.seek(cd_off - 24); foot = f.read(24)
    if foot[8:] != MAGIC: return {}
    blk = struct.unpack_from('<Q', foot, 0)[0]
    f.seek(cd_off - blk - 8); b = f.read(blk - 24 + 8)     # size field + pairs (without the trailing size + magic)
    out, o = {}, 8
    while o + 12 <= len(b):
        n = struct.unpack_from('<Q', b, o)[0]
        out[_u32(b, o + 8)] = b[o + 12:o + 8 + n]; o += 8 + n
    return out


def _first_cert_v2v3(val):
    """v2/v3 value: signers[ signer( signed_data( digests, certificates[ cert ], ... ), ... ) ] -> first cert DER"""
    signers, _ = _lp(val, 0)
    signer, _ = _lp(signers, 0)
    signed, _ = _lp(signer, 0)
    _, o = _lp(signed, 0)                                   # digests
    certs, _ = _lp(signed, o)
    cert, _ = _lp(certs, 0)
    return cert


def _der(b, o):
    """DER TLV at o -> (tag, content_start, content_end)"""
    tag = b[o]; ln = b[o + 1]; o += 2
    if ln & 0x80:
        k = ln & 0x7f; ln = int.from_bytes(b[o:o + k], 'big'); o += k
    return tag, o, o + ln


def _cert_from_pkcs7(p7):
    """PKCS#7 SignedData -> first certificate DER ([0] IMPLICIT certificates set)"""
    _, s, e = _der(p7, 0)                                   # ContentInfo SEQUENCE
    _, s, e = _der(p7, s)                                   # contentType OID
    t, s2, e2 = _der(p7, e)                                 # [0] EXPLICIT content
    _, s3, e3 = _der(p7, s2)                                # SignedData SEQUENCE
    o = s3
    while o < e3:
        t, cs, ce = _der(p7, o)
        if t == 0xa0:                                       # certificates [0]
            _, c1, c2 = _der(p7, cs)
            return p7[cs:c2]
        o = ce
    return None


def cert_sha256(apk_path):
    """SHA-256 (hex) of the APK's signer certificate, or None when it cannot be read."""
    try:
        with open(apk_path, 'rb') as f:
            pairs = _sig_block(f)
        for k in (V31, V3, V2):
            if k in pairs: return hashlib.sha256(_first_cert_v2v3(pairs[k])).hexdigest()
        with zipfile.ZipFile(apk_path) as z:                 # v1-only APK
            for n in z.namelist():
                u = n.upper()
                if u.startswith('META-INF/') and u.endswith(('.RSA', '.DSA', '.EC')):
                    c = _cert_from_pkcs7(z.read(n))
                    if c: return hashlib.sha256(c).hexdigest()
    except (OSError, ValueError, IndexError, struct.error, zipfile.BadZipFile):
        pass
    return None


def certs_of(apks):
    """{file name: cert sha256 or None} for a list of apk paths"""
    import os
    return {os.path.basename(a): cert_sha256(a) for a in apks}


def same_signer(new_apks, ref_apks):
    """(ok, new_cert, ref_cert): every new apk carries one readable cert that equals the reference base cert."""
    import os
    def base(lst): return next((a for a in lst if 'base' in os.path.basename(a)), lst[0] if lst else None)
    rb = base(ref_apks); ref = cert_sha256(rb) if rb else None
    news = {cert_sha256(a) for a in new_apks}
    new = next(iter(news)) if len(news) == 1 else None
    return (bool(ref and new and ref == new), new if new else ('mixed:' + ','.join(sorted(str(x) for x in news))), ref)


if __name__ == '__main__':
    import sys
    for p in sys.argv[1:]: print(cert_sha256(p), p)
