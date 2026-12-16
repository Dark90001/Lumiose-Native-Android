#!/usr/bin/env python3
# Legends: Z-A: the Switch 2 Edition's higher-resolution textures in the Switch 1 game, built from the player's own two dumps (nothing of the game is shipped).
# The Switch 2 RomFS keeps every path of the Switch 1 one (same 238,546 file hashes in arc/data.trpfd); 3,343 textures are stored at twice the width and height with one
# more mip, the same BNTX format and tiling, so the Switch 1 game reads them as they are. dm/games/0100F43008C44000/hires_s2.txt lists those files' path hashes (a list of
# 64-bit FNV-1a hashes, made on the PC by comparing the BNTX headers: no game data in it). Effects (ptcl / trtml) and shaders are left alone: theirs are Ampere code.
#
# Each Switch 1 pack holding a listed file is rebuilt with that file's Switch 2 entry (the compressed bytes as stored: the game's own Oodle decodes them), and the archive
# is written again with every pack in its place: the game's pack table has its offsets rising, and Z-A 2.0.2 aborts at start (operator new failing, main+0x1795880) when
# the rebuilt packs are appended after the end instead (tested on the S25+ 12-09: in order it plays, appended it never reaches the title). arc/data.trpfd gets the rebuilt
# packs' sizes. No file is decoded. The replaced Switch 1 packs are kept (arc/.hires_s2_undo, about 0.3 GB) so undo writes the archive back as it was, byte for byte.
#   za_hires.py apply <Switch 1 RomFS (extracted; its archive is replaced)> <Switch 2 Edition: its .nup, its RomFS or its arc/data.trpfs> [hash list]
#   za_hires.py undo  <Switch 1 RomFS>
#   za_hires.py build <Switch 1 RomFS> <Switch 2 RomFS> <hash list> <out dir>   (data.trpfs + data.trpfd, for pushing to a phone)
# apply / undo write the new archive beside the old one, then swap it in: they need the archive's size free once more (Z-A: 5.4 GB) while they run.
# Trinity layout (dm/gfx/tools/shader_split.py trpfs_jobs): data.trpfs = 'ONEPACK\0', u64 offset of {0 pack name hashes [u64] (sorted), 1 pack offsets [u64]}; a pack =
#   {0 file hashes [u64], 1 files [{1 compression i8, 2 u8, 3 size u64, 4 data [u8]}]}; data.trpfd {0 file hashes, 1 pack names, 2 file infos [{0 pack index}],
#   3 pack infos [{0 pack size u64, 1 file count u64}]}; a pack's descriptor entry is found through its first file's hash.
import mmap, os, shutil, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '../gfx/tools'))
os.environ.setdefault('DM_GAME', '0100F43008C44000')
from shader_split import fb_root, fb_vec, fb_refs, fb_field

HERE = os.path.dirname(os.path.abspath(__file__))
LIST = os.path.join(HERE, '../games/0100F43008C44000/hires_s2.txt')
UNDO = os.path.join('arc', '.hires_s2_undo')

def fs_path(p): return p if p.endswith('.trpfs') else os.path.join(p, 'arc', 'data.trpfs')

def mm(path):
    f = open(path, 'rb'); return mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)

def pack_entries(d, o):
    """[(hash, compression, field 2, size, data bytes)] of the pack at o, in its order"""
    pr = fb_root(d, o); hs, hn = fb_vec(d, pr, 0); fs = fb_refs(d, pr, 1); r = []
    for k in range(hn):
        t = fs[k]
        def g(i, fmt, z):
            p = fb_field(d, t, i); return struct.unpack_from(fmt, d, p)[0] if p is not None else z
        ds, dn = fb_vec(d, t, 4)
        r.append((struct.unpack_from('<Q', d, hs + 8 * k)[0], g(1, '<b', 0), g(2, '<B', 0), g(3, '<Q', 0), bytes(d[ds:ds + dn])))
    return r

def first_hash(d, o):
    pr = fb_root(d, o); a, _ = fb_vec(d, pr, 0); return struct.unpack_from('<Q', d, a)[0]

def build_pack(ents):
    """a pack laid out like the game's own (vtables 8/12 and 14/24, field 3's u64 8-aligned, data 16-aligned)"""
    n = len(ents); b = bytearray()
    def al(a):
        while len(b) % a: b.append(0)
    b += b'\0' * 4
    pvt = len(b); b += struct.pack('<4H', 8, 12, 4, 8)
    fvt = len(b); b += struct.pack('<7H', 14, 24, 0, 6, 7, 12, 8)
    al(4); root = len(b); b += struct.pack('<iII', root - pvt, 0, 0); struct.pack_into('<I', b, 0, root)
    while (len(b) + 4) % 8: b.append(0)
    hv = len(b); b += struct.pack('<I', n) + struct.pack(f'<{n}Q', *[e[0] for e in ents]); struct.pack_into('<I', b, root + 4, hv - (root + 4))
    al(4); fv = len(b); b += struct.pack('<I', n) + b'\0' * 4 * n; struct.pack_into('<I', b, root + 8, fv - (root + 8))
    tabs = []
    for k, (h, comp, f2, size, data) in enumerate(ents):
        while len(b) % 8 != 4: b.append(0)
        t = len(b); b += struct.pack('<i', t - fvt) + b'\0\0' + struct.pack('<bB', comp, f2) + b'\0' * 4 + struct.pack('<Q', size) + b'\0' * 4
        tabs.append(t); struct.pack_into('<I', b, fv + 4 + 4 * k, t - (fv + 4 + 4 * k))
    for k, e in enumerate(ents):
        while (len(b) + 4) % 16: b.append(0)
        v = len(b); b += struct.pack('<I', len(e[4])) + e[4]; struct.pack_into('<I', b, tabs[k] + 8, v - (tabs[k] + 8))
    al(16); return bytes(b)

def table(d):
    to = struct.unpack_from('<Q', d, 8)[0]; sr = fb_root(d, to); st, n = fb_vec(d, sr, 1); hs, _ = fb_vec(d, sr, 0)
    return to, list(struct.unpack_from(f'<{n}Q', d, st)), struct.unpack_from(f'<{n}Q', d, hs)

def read_list(p): return {int(l.split()[0], 16) for l in open(p) if l.strip() and not l.startswith('#')}

def extents(d):
    """{pack offset: its end (the next pack's offset, or the table's)}"""
    to, offs, _ = table(d); s = sorted(offs)
    return {s[k]: (s[k + 1] if k + 1 < len(s) else to) for k in range(len(s))}

S2_PROGRAM = 0x0400F43008C44001   # the Switch 2 Edition's program (its .nup's base package)

def s2_archive(s2):
    """The Switch 2 Edition's arc/data.trpfs, mapped: the file itself, its RomFS folder's, or the one inside its .nup (the format Switch 2 dumps come in,
    dm/android/tools/nup_read.py). A .nup stores it raw, so it is read in place (a view of the mapped container): nothing is unpacked, no extra storage"""
    if not s2.lower().endswith('.nup'): return mm(fs_path(s2)), fs_path(s2)
    sys.path.insert(0, os.path.join(HERE, '../android/tools')); import nup_read
    n = nup_read.Nup(s2); pid, k, _, _ = nup_read.scan(n)
    if pid != S2_PROGRAM: sys.exit(f'{s2} holds program {pid:016X}, not the Switch 2 Edition of Legends: Z-A ({S2_PROGRAM:016X})')
    arc = next((i for nm, isdir, i in n.children(nup_read.romfs_of(k)) if isdir and nm == b'arc'), None)
    f = n.child(arc, b'data.trpfs') if arc is not None else None
    if f is None: sys.exit(f'{s2}: its RomFS has no arc/data.trpfs')
    _, size, _, eoff, esz, codec = n.files[f]
    if codec != 0 or esz != size: sys.exit(f'{s2}: arc/data.trpfs is stored compressed (codec {codec}): unpack the .nup\'s RomFS and choose that folder instead')
    return memoryview(n.mm)[eoff:eoff + size], f'{s2}:romfs/arc/data.trpfs'

def s2_replacements(d1, s2, want):
    """{first file hash of a Switch 1 pack: the pack rebuilt with the Switch 2 entries of its listed files}, files swapped"""
    d2, where = s2_archive(s2)
    if bytes(d2[:8]) != b'ONEPACK\0': sys.exit(f'{where}: not a Trinity archive')
    _, offs2, _ = table(d2); e2 = {}
    for o in offs2:
        pr = fb_root(d2, o); a, c = fb_vec(d2, pr, 0)
        if any(h in want for h in struct.unpack_from(f'<{c}Q', d2, a)):
            for e in pack_entries(d2, o):
                if e[0] in want: e2[e[0]] = e
    _, offs, _ = table(d1); repl = {}; swapped = 0
    for o in offs:
        pr = fb_root(d1, o); a, c = fb_vec(d1, pr, 0); hl = struct.unpack_from(f'<{c}Q', d1, a)
        if any(h in e2 for h in hl):
            ents = [e2.get(e[0], e) for e in pack_entries(d1, o)]; swapped += sum(e[0] in e2 for e in ents); repl[hl[0]] = build_pack(ents)
    return repl, swapped

def rewrite(d1, repl, out_fs, raw_table=None):
    """the archive d1 written to out_fs with the packs of repl (by first file hash) in their places, every pack in its order. → {first hash: new size} of those packs"""
    to, offs, names = table(d1); ext = extents(d1); order = sorted(range(len(offs)), key=lambda i: offs[i])
    newoff = list(offs); sizes = {}
    with open(out_fs, 'wb') as f:
        f.write(d1[:offs[order[0]]]); pos = offs[order[0]]
        for i in order:
            o = offs[i]; newoff[i] = pos; h = first_hash(d1, o)
            if h in repl: blob = repl[h]; sizes[h] = len(blob)
            else: blob = d1[o:ext[o]]   # (the pack with its padding, as stored)
            f.write(blob); pos += len(blob)
            while pos % 16: f.write(b'\0'); pos += 1
        n = len(offs); tb = bytearray(struct.pack('<I', 12) + struct.pack('<4H', 8, 12, 4, 8) + struct.pack('<iII', 8, 0, 0))
        while (len(tb) + 4) % 8: tb.append(0)
        a = len(tb); tb += struct.pack('<I', n) + struct.pack(f'<{n}Q', *names); struct.pack_into('<I', tb, 16, a - 16)
        while (len(tb) + 4) % 8: tb.append(0)
        a = len(tb); tb += struct.pack('<I', n) + struct.pack(f'<{n}Q', *newoff); struct.pack_into('<I', tb, 20, a - 20)
        if raw_table is not None and pos == struct.unpack_from('<Q', raw_table, 0)[0]: tb = raw_table[8:]   # (undo: the packs back where they were, the game's own table)
        f.write(tb); f.seek(8); f.write(struct.pack('<Q', pos)); f.flush(); os.fsync(f.fileno())
    return sizes

def descriptor(fdp, sizes):
    """data.trpfd's bytes with the given packs' sizes (by first file hash)"""
    fd = bytearray(open(fdp, 'rb').read()); fr = fb_root(fd)
    hst, hn = fb_vec(fd, fr, 0); hashes = struct.unpack_from(f'<{hn}Q', fd, hst); fis = fb_refs(fd, fr, 2); pis = fb_refs(fd, fr, 3); done = set()
    for h, t in zip(hashes, fis):
        if h not in sizes: continue
        p = struct.unpack_from('<Q', fd, fb_field(fd, t, 0))[0] if fb_field(fd, t, 0) is not None else 0
        if p not in done: struct.pack_into('<Q', fd, fb_field(fd, pis[p], 0), sizes[h]); done.add(p)
    if len(done) != len(sizes): sys.exit(f'descriptor: {len(done)} of {len(sizes)} rebuilt packs found')
    return bytes(fd)

def swap_in(tmp, dst):
    os.replace(tmp, dst)

def main():
    if len(sys.argv) < 3: sys.exit('usage: za_hires.py apply|undo|build ...')
    cmd, s1 = sys.argv[1], sys.argv[2]; undo = os.path.join(s1, UNDO)
    fsp, fdp = fs_path(s1), os.path.join(s1, 'arc', 'data.trpfd')
    d1 = mm(fsp)
    if d1[:8] != b'ONEPACK\0': sys.exit(f'{fsp}: not a Trinity archive')
    if cmd == 'undo':
        if not os.path.isdir(undo): sys.exit('no Switch 2 textures applied here')
        repl, blob = {}, open(os.path.join(undo, 'packs.bin'), 'rb').read()
        for l in open(os.path.join(undo, 'packs.tsv')):
            h, o, n = l.split(); repl[int(h, 16)] = blob[int(o):int(o) + int(n)]
        tmp = fsp + '.new'; rewrite(d1, repl, tmp, open(os.path.join(undo, 'table.bin'), 'rb').read()); d1.close(); swap_in(tmp, fsp)
        shutil.copyfile(os.path.join(undo, 'data.trpfd'), fdp); shutil.rmtree(undo); print('Switch 1 textures back'); return
    s2 = sys.argv[3]; want = read_list(sys.argv[4] if len(sys.argv) > 4 else LIST)
    if cmd == 'apply' and os.path.isdir(undo): sys.exit('already applied (undo first)')
    repl, swapped = s2_replacements(d1, s2, want)
    if cmd == 'build':
        out = sys.argv[5]; os.makedirs(out, exist_ok=True)
        sizes = rewrite(d1, repl, os.path.join(out, 'data.trpfs')); open(os.path.join(out, 'data.trpfd'), 'wb').write(descriptor(fdp, sizes))
    elif cmd == 'apply':
        # the replaced Switch 1 packs, for undo (their bytes as stored, padding left out: the archive is written in order again either way)
        os.makedirs(undo); ext = extents(d1); _, offs, _ = table(d1); pos = 0
        with open(os.path.join(undo, 'packs.bin'), 'wb') as pb, open(os.path.join(undo, 'packs.tsv'), 'w') as pt:
            for o in sorted(offs):
                h = first_hash(d1, o)
                if h in repl: blob = d1[o:ext[o]]; pb.write(blob); pt.write(f'{h:016x} {pos} {len(blob)}\n'); pos += len(blob)
        shutil.copyfile(fdp, os.path.join(undo, 'data.trpfd'))
        to = struct.unpack_from('<Q', d1, 8)[0]; open(os.path.join(undo, 'table.bin'), 'wb').write(struct.pack('<Q', to) + d1[to:])
        tmp = fsp + '.new'; sizes = rewrite(d1, repl, tmp)
        fdn = fdp + '.new'; open(fdn, 'wb').write(descriptor(fdp, sizes)); d1.close()
        swap_in(tmp, fsp); os.replace(fdn, fdp)
    else: sys.exit(f'unknown command {cmd}')
    print(f'{swapped} textures from the Switch 2 Edition ({len(want)} listed), {len(repl)} packs rebuilt')

if __name__ == '__main__': main()
