#!/usr/bin/env python3
# nup_read.py (the .nup reader of the phone's setup): a small NUP built here (raw and LZ4B files, an ExeFS with a main.npdm, a RomFS tree) read back, checked and
# extracted; a damaged file found; the pure-Python LZ4 decoder against lz4.block. With a real container (DM_TEST_NUP=<file.nup>, and DM_TEST_EXEFS=<a folder with
# its main already extracted> to compare), its TOC, program ID and ExeFS are checked too, and a few small RomFS files.
# Run: python3 dm/android/tools/tests/t_nup_read.py
import hashlib, os, random, struct, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import nup_read as N

checks = fails = 0
def check(ok, what):
    global checks, fails
    checks += 1; fails += not ok; print(('✓ ' if ok else '✗ ') + what)

try: import lz4.block as LZ4
except ImportError: LZ4 = None

def lz4b(data, shift=12):   # codec 2: header, offsets, blocks (compressed when that is smaller)
    bs = 1 << shift; blocks = []
    for p in range(0, len(data), bs):
        raw = data[p:p + bs]; c = LZ4.compress(raw, store_size=False) if LZ4 else raw
        blocks.append(c if len(c) < len(raw) else raw)
    count = len(blocks); off = N.LZ4B_HEADER.size + 8 * (count + 1); offs = [off]
    for b in blocks: off += len(b); offs.append(off)
    return N.LZ4B_HEADER.pack(b'LZ4B', shift, count, 0) + struct.pack(f'<{count + 1}Q', *offs) + b''.join(blocks)

def build(path, pid, files, damage=None):
    """files: {'exefs/main': bytes, 'romfs/a/b.bin': bytes, ...} under one base package; codec 2 for names ending in .lz"""
    dirs = {'': []}   # folder path → children (names)
    for p in files:
        parts = p.split('/')
        for k in range(len(parts)):
            d = '/'.join(parts[:k]); dirs.setdefault(d, [])
            child = '/'.join(parts[:k + 1])
            if child not in dirs[d]: dirs[d].append(child)
            if k < len(parts) - 1: dirs.setdefault(child, [])
    dnames = list(dirs); fnames = list(files)
    idx = {d: i for i, d in enumerate(dnames)}; fidx = {f: len(dnames) + i for i, f in enumerate(fnames)}
    pool = bytearray(); slots = []
    def nm(s):
        o = len(pool); b = s.split('/')[-1].encode(); pool.extend(b); return o, len(b)
    drecs = []
    for d in dnames:
        kids = dirs[d]; o, n = nm(d) if d else (0, 0)
        drecs.append(N.DIR.pack(o, n, len(slots), len(kids), 0)); slots += [idx[c] if c in idx else fidx[c] for c in kids]
    blobs, frecs = [], []
    head = N.SUPER.size
    toc_size = N.TOC.size + N.PKG.size + N.DIR.size * len(dnames) + N.FILE.size * len(fnames) + 4 * len(slots)
    pool_off = toc_size
    for f in fnames: nm(f)
    toc_size += len(pool); blob = (head + toc_size + 15) & ~15
    pool = bytearray(); [nm(d) for d in dnames if d]   # names again, in the same order
    pos = blob; data = bytearray()
    for f in fnames:
        raw = files[f]; codec = 2 if f.endswith('.lz') else 0
        ext = lz4b(raw) if codec else raw
        o, n = nm(f)
        frecs.append(N.FILE.pack(o, n, len(raw), pos if raw else 0, len(ext) if raw else 0, hashlib.sha256(raw).digest(), codec if raw else 0, 0, 0))
        if raw:
            if damage == f: ext = ext[:-1] + bytes([ext[-1] ^ 1])
            data += ext; pad = (-len(ext)) % 16; data += bytes(pad); pos += len(ext) + pad
    pkg = N.PKG.pack(pid, idx[''], idx['exefs'], idx['romfs'], 0, N.BASE, 0, 0, 0, 0, 0)
    toc = N.TOC.pack(b'TOC\x01', 1, len(dnames), len(fnames), pool_off, len(pool), 0) + pkg + b''.join(drecs) + b''.join(frecs) + struct.pack(f'<{len(slots)}I', *slots) + bytes(pool)
    fsize = blob + len(data)
    sup = N.SUPER.pack(b'NUP\x01', head, 0, head, len(toc), hashlib.sha256(toc).digest(), blob, fsize, 1, 0, bytes(16), bytes(32))
    with open(path, 'wb') as f: f.write(sup + toc + bytes(blob - head - len(toc)) + data)

def npdm(pid):
    b = bytearray(0x100); b[:4] = b'META'; struct.pack_into('<II', b, 0x70, 0x80, 0x40); b[0x80:0x84] = b'ACI0'; struct.pack_into('<Q', b, 0x90, pid); return bytes(b)

rnd = random.Random(7)
text = b''.join(b'trinity %d pokemon scarlet ' % rnd.randrange(50) for _ in range(20000))   # compressible, about 500 KB
noise = bytes(rnd.randrange(256) for _ in range(5000))
files = {'exefs/main.npdm': npdm(0x0400A3D008C5C000), 'exefs/main.lz': text, 'exefs/sdk': noise, 'romfs/arc/data.trpfd': noise * 3,
         'romfs/arc/big.lz': text * 3, 'romfs/empty.bin': b'', 'romfs/audio/x/y.bnk': b'abc'}

with tempfile.TemporaryDirectory() as w:
    p = os.path.join(w, 'g.nup'); build(p, 0x0400A3D008C5C000, files)
    check(N.is_nup(p), 'is_nup: the magic')
    with N.Nup(p) as n:
        pid, k, dlc, aoc = N.scan(n)
        check(pid == 0x0400A3D008C5C000 and k.kind == N.BASE and not dlc, f'scan: program {pid:016X} from main.npdm, the base package, no DLC')
        check(n.codecs(k.exefs) == ({0, 2} if LZ4 else {0, 2}), f'codecs in ExeFS: {sorted(n.codecs(k.exefs))}')
        got = []
        bad = N.extract_tree(n, k.exefs, os.path.join(w, 'x', 'ExeFS'), skip_dot=True) + N.extract_tree(n, N.romfs_of(k), os.path.join(w, 'x', 'RomFS'), lambda a, b: got.append((a, b)))
        same = all(open(os.path.join(w, 'x', 'ExeFS' if f.startswith('exefs') else 'RomFS', *f.split('/')[1:]), 'rb').read() == v for f, v in files.items())
        check(not bad and same, 'extract: every file written as it went in (raw, LZ4B, empty)')
        check(got and got[-1][0] == got[-1][1] == sum(len(v) for f, v in files.items() if f.startswith('romfs')), 'progress ends at the RomFS size')
    real_mmap = N.mmap.mmap
    def no_map(*a, **k): raise OSError('no mmap here')
    N.mmap.mmap = no_map
    try:
        with N.Nup(p) as n:
            _, k, _, _ = N.scan(n)
            bad = N.extract_tree(n, N.romfs_of(k), os.path.join(w, 'r2'))
            same = all(open(os.path.join(w, 'r2', *f.split('/')[1:]), 'rb').read() == v for f, v in files.items() if f.startswith('romfs'))
            check(isinstance(n.mm, N._Reader) and not bad and same, 'storage that cannot be mapped: read with positioned reads, the same files')
    finally: N.mmap.mmap = real_mmap
    d = os.path.join(w, 'd.nup'); build(d, 0x0400A3D008C5C000, files, damage='romfs/arc/data.trpfd')
    with N.Nup(d) as n:
        _, k, _, _ = N.scan(n)
        try: N.extract_tree(n, N.romfs_of(k), os.path.join(w, 'y')); check(False, 'a damaged file raises Damaged')
        except N.Damaged as e: check('data.trpfd' in str(e), f'a damaged file raises Damaged ({e})')
        bad = N.extract_tree(n, N.romfs_of(k), os.path.join(w, 'z'), allow_damaged=True)
        check(bad == ['arc/data.trpfd'], f'allow_damaged: written as read, listed: {bad}')
    t = os.path.join(w, 't.nup'); open(t, 'wb').write(open(p, 'rb').read()[:-100])
    try: N.Nup(t); check(False, 'a cut-short file is refused')
    except N.Error as e: check('is incomplete' in str(e), f'a cut-short file is refused ({e})')

if LZ4:
    ok = True
    for data in (text[:65536], noise, b'a' * 70000, text[:4096] + noise[:300] + text[:9000]):
        for size in (len(data),):
            c = LZ4.compress(data, store_size=False)
            ok &= N.lz4_py(c, size) == data
    check(ok, 'pure-Python LZ4 decoder matches lz4.block (overlapping matches, literals, long runs)')
else: print('(lz4 not installed: the decoder comparison skipped)')

real = os.environ.get('DM_TEST_NUP')
if real:
    import time
    t0 = time.time()
    with N.Nup(real) as n:
        check(True, f'{os.path.basename(real)}: superblock and TOC SHA-256 check ({time.time() - t0:.2f} s)')
        print('  packages: ' + ', '.join(f'{k.name} {k.title_id:016X} v{k.version}' for k in n.packages))
        pid, k, dlc, _ = N.scan(n)
        check(pid == 0x0400A3D008C5C000, f'program ID {pid:016X} from main.npdm')
        with tempfile.TemporaryDirectory() as w:
            t0 = time.time(); N.extract_tree(n, k.exefs, w, skip_dot=True); dt = time.time() - t0
            names = sorted(os.listdir(w))
            check(names == ['main', 'main.npdm', 'rtld', 'sdk', 'subsdk0', 'subsdk1', 'subsdk2'], f'ExeFS: {names} ({dt:.2f} s)')
            ref = os.environ.get('DM_TEST_EXEFS')
            if ref:
                h = lambda f: hashlib.sha256(open(f, 'rb').read()).hexdigest()
                check(h(os.path.join(w, 'main')) == h(os.path.join(ref, 'main')), f'main matches {ref}\\main (sha256 {h(os.path.join(w, "main"))[:16]}...)')
            small = [(r, i) for r, i in n.walk(N.romfs_of(k)) if n.files[i][1] < (4 << 20)][:6]
            for r, i in small:
                dst = os.path.join(w, 'r', *r.split('/')); os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, 'wb') as f: n.copy(i, f)
                check(hashlib.sha256(open(dst, 'rb').read()).digest() == n.files[i][2], f'RomFS {r}: SHA-256 as in the TOC')

print(f'{checks} checks, {fails} failed'); sys.exit(fails != 0)
