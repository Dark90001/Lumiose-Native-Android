#!/usr/bin/env python3
# Packs the Vulkan shader set (<key>.spv + <key>.vkr, dm/android/tools/vk_shaders.sh) into one file the replay maps (nvn_vk.c, DM_SPV_PAK): 77,000 small files are slow to copy to a phone.
# Layout (little endian): "NXSP" u32 version, u32 count, char chain[16], sorted index, then the data.
# Versions 1/2 have 32-byte entries {key[8], spv_off, spv_len, vkr_off, vkr_len}; versions 3/4 add {gl_spv_off, gl_spv_len}.
# Versions 2/4 store every blob as u32 size + zlib stream (Android ships it inside the APK; nvn_vk.c pak_blob inflates on load).
# Blobs with the same bytes are stored once: their index entries hold the same offset (every reader goes by the offsets: nvn_vk.c pak_find, setup_game.py pak_merge).
#   About half of Sword / Shield's 38,501 shaders are another shader's code under a different key (same code, a control section that differs in 8 bytes) and
#   translate to the same SPIR-V: 22 % of the pack's bytes (census 2026-11-22). DM_PAK_DEDUP=0: every blob stored for itself, as before.
# Usage: spv_pak.py <dir b-<chain>> <out.pak>  |  spv_pak.py --compress <in.pak> <out.pak>
import hashlib, os, struct, sys, zlib
DEDUP = os.environ.get('DM_PAK_DEDUP', '1') != '0'
if sys.argv[1] == '--compress':
    src, out = sys.argv[2], sys.argv[3]; f = open(src, 'rb'); h = f.read(28)
    assert h[:4] == b'NXSP' and struct.unpack('<I', h[4:8])[0] in (1, 3), 'not an uncompressed shader pack'
    ver = struct.unpack('<I', h[4:8])[0]; n = struct.unpack('<I', h[8:12])[0]; stride = 44 if ver == 3 else 32
    # zlib level 6, on every core: on a real Shield pack level 9 gave the same size (ratio 0.297 both) at a quarter of the speed, on one core (#262: this step took a
    #   good part of the 42-minute "pack the shaders" on a Snapdragon 8+ Gen 1). zlib lets go of the GIL, so threads compress side by side; the blobs are written in
    #   the same order as before, as they come, and the index last (its size is known up front): no 700 MB of compressed blobs held in memory
    from concurrent.futures import ThreadPoolExecutor
    level = int(os.environ.get('DM_PAK_LEVEL', '6')); workers = max(1, min(8, os.cpu_count() or 4))
    idx = f.read(stride * n); off = 28 + stride * n; ents = []; jobs = []; same = {}   # same: a source blob (offset, length) → every index slot that names it
    for i in range(n):
        e = idx[stride * i:stride * (i + 1)]; so, sl, ro, rl = struct.unpack('<QIQI', e[8:32]); row = [e[:8]]
        pairs = [(so, sl), (ro, rl)]
        if ver == 3:
            go, gl = struct.unpack('<QI', e[32:44]); pairs.append((go, gl))
        for o, l in pairs:
            if l:
                slots = same.setdefault((o, l), []) if DEDUP else []
                if not slots: jobs.append((len(ents), len(row), o, l))
                slots.append((len(ents), len(row)))
            row += [0, 0]
        ents.append(row)
    def comp(b): return struct.pack('<I', len(b)) + zlib.compress(b, level)
    with open(out, 'wb') as g, ThreadPoolExecutor(workers) as ex:
        compressed_ver = 4 if ver == 3 else 2
        g.write(b'NXSP' + struct.pack('<II', compressed_ver, n) + h[12:28]); g.write(b'\0' * (stride * n))
        W = 1024   # blobs read and compressed at a time
        for w0 in range(0, len(jobs), W):
            win = jobs[w0:w0 + W]; raw = []
            for _, _, o, l in win: f.seek(o); raw.append(f.read(l))
            for (ei, k, o, l), z in zip(win, ex.map(comp, raw)):
                for ei2, k2 in (same.get((o, l)) or [(ei, k)]): ents[ei2][k2] = off; ents[ei2][k2 + 1] = len(z)
                g.write(z); off += len(z)
        g.seek(28)
        for row in ents:
            if ver == 3: g.write(row[0] + struct.pack('<QIQIQI', *row[1:]))
            else: g.write(row[0] + struct.pack('<QIQI', *row[1:]))
    print(f'{out}: {n} shaders, {off / 1e6:.0f} MB compressed (from {os.path.getsize(src) / 1e6:.0f} MB)'); sys.exit(0)
d, out = sys.argv[1], sys.argv[2]; chain = os.path.basename(d.rstrip('/'))[2:]
# Two passes over the files, nothing held: the first reads each blob once for its size and hash (where it goes), the index is written, and the second reads the blobs
#   that are stored again, in the same order, straight into the file. The pack used to keep every blob in memory until the end: a Switch 2 game's 113,037 shaders
#   are ~1.4 GB of SPIR-V and reflection, 3.4 GB in Python, and on a phone with other apps open the setup died there out of memory (Scudo "internal map failure")
#   after its 95-minute translation. Same bytes out as before
keys = sorted(f[:-4] for f in os.listdir(d) if f.endswith('.spv') and not f.endswith('.gl.spv') and os.path.exists(os.path.join(d, f[:-4] + '.vkr')))
has_gl = any(os.path.exists(os.path.join(d, k + '.gl.spv')) for k in keys)
ver = 3 if has_gl else 1; ent = 44 if has_gl else 32; head = 4 + 4 + 4 + 16; off = head + ent * len(keys); idx = []; order = []; seen = {}; shared = [0, 0]
def put(path):   # the blob's offset and length: where an equal one already is, else at the end (read again in the second pass)
    global off
    b = open(path, 'rb').read(); n = len(b)
    h = hashlib.sha256(b).digest() if DEDUP else None
    if h in seen: shared[0] += 1; shared[1] += n; return seen[h], n
    o = off; order.append(path); off += n
    if DEDUP: seen[h] = o
    return o, n
for k in keys:
    so, sl = put(os.path.join(d, k + '.spv')); ro, rl = put(os.path.join(d, k + '.vkr'))
    glp = os.path.join(d, k + '.gl.spv')
    if has_gl and os.path.exists(glp):
        go, gl = put(glp); idx.append((bytes.fromhex(k), so, sl, ro, rl, go, gl))
    elif has_gl: idx.append((bytes.fromhex(k), so, sl, ro, rl, 0, 0))
    else: idx.append((bytes.fromhex(k), so, sl, ro, rl))
with open(out, 'wb') as f:
    f.write(b'NXSP' + struct.pack('<II', ver, len(keys)) + chain.encode().ljust(16, b'\0'))
    for row in idx:
        if has_gl: f.write(row[0] + struct.pack('<QIQIQI', *row[1:]))
        else: f.write(row[0] + struct.pack('<QIQI', *row[1:]))
    for path in order:
        with open(path, 'rb') as b: f.write(b.read())
    if f.tell() != off: sys.exit(f'[RED] {out}: {f.tell()} bytes written, {off} expected (a shader file changed while it was packed)')
print(f'{out}: {len(keys)} shaders, {off / 1e6:.0f} MB, chain {chain}, GL depth variants {sum(bool(r[-1]) for r in idx) if has_gl else 0}'
      + (f'; {shared[0]} blobs equal to another one stored once ({shared[1] / 1e6:.0f} MB less)' if shared[0] else ''))
