#!/usr/bin/env python3
# Legends: Z-A: the Switch 2 Edition's higher-resolution textures in the Switch 1 game, built from the player's own two dumps (nothing of the game is shipped).
# The Switch 2 RomFS keeps every path of the Switch 1 one (same 238,546 file hashes in arc/data.trpfd); 2,278+ textures are stored at twice the width and height with one
# more mip, the same BNTX format and tiling, so the Switch 1 game reads them as they are. dm/games/0100F43008C44000/hires_s2.txt lists those files' path hashes (a list of
# 64-bit FNV-1a hashes, made on the PC by comparing the BNTX headers: no game data in it). Effects (ptcl / trtml) and shaders are left alone: theirs are Ampere code.
#
# apply: each Switch 1 pack holding a listed file is rebuilt with that file's Switch 2 entry (the compressed bytes as stored: the game's own Oodle decodes them), the
#   rebuilt packs are appended to arc/data.trpfs, a new pack table follows them and the header points at it; arc/data.trpfd gets the rebuilt packs' sizes. Nothing
#   else in the archive moves, no file is decoded. undo: truncate to the old size, the old table offset back in the header, the saved descriptor back.
#   za_hires.py apply <Switch 1 RomFS (extracted, changed in place)> <Switch 2 RomFS or its arc/data.trpfs> [hash list]
#   za_hires.py undo  <Switch 1 RomFS>
#   za_hires.py build <Switch 1 RomFS> <Switch 2 RomFS> <hash list> <out dir>   (tail.bin / header.bin / data.trpfd / undo.txt, for pushing to a phone)
# Trinity layout (dm/gfx/tools/shader_split.py trpfs_jobs): data.trpfs = 'ONEPACK\0', u64 offset of {0 pack name hashes [u64] (sorted), 1 pack offsets [u64]}; a pack =
#   {0 file hashes [u64], 1 files [{1 compression i8, 2 u8, 3 size u64, 4 data [u8]}]}; data.trpfd {0 file hashes, 1 pack names, 2 file infos [{0 pack index}],
#   3 pack infos [{0 pack size u64, 1 file count u64}]}; a pack's descriptor entry is found through its first file's hash.
import mmap, os, shutil, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '../gfx/tools'))
os.environ.setdefault('DM_GAME', '0100F43008C44000')
from shader_split import fb_root, fb_vec, fb_refs, fb_field

HERE = os.path.dirname(os.path.abspath(__file__))
LIST = os.path.join(HERE, '../games/0100F43008C44000/hires_s2.txt')
UNDO = 'arc/.hires_s2_undo'

def fs_path(p): return p if p.endswith('.trpfs') else os.path.join(p, 'arc', 'data.trpfs')

def mm(path):
    f = open(path, 'rb'); return mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)

def pack_entries(d, o):
    pr = fb_root(d, o); hs, hn = fb_vec(d, pr, 0); fs = fb_refs(d, pr, 1); r = []
    for k in range(hn):
        t = fs[k]
        def g(i, fmt, z):
            p = fb_field(d, t, i); return struct.unpack_from(fmt, d, p)[0] if p is not None else z
        ds, dn = fb_vec(d, t, 4)
        r.append((struct.unpack_from('<Q', d, hs + 8 * k)[0], g(1, '<b', 0), g(2, '<B', 0), g(3, '<Q', 0), bytes(d[ds:ds + dn])))
    return r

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

def build(s1, s2, want, size_limit=None):
    """→ (tail bytes, new table offset, new descriptor, original size, original table offset, files swapped, packs rebuilt)"""
    d1, d2 = mm(fs_path(s1)), mm(fs_path(s2))
    if d1[:8] != b'ONEPACK\0' or d2[:8] != b'ONEPACK\0': sys.exit('not a Trinity data.trpfs')
    to, offs, names = table(d1); _, offs2, _ = table(d2); e2 = {}
    for o in offs2:
        pr = fb_root(d2, o); a, c = fb_vec(d2, pr, 0)
        if any(h in want for h in struct.unpack_from(f'<{c}Q', d2, a)):
            for e in pack_entries(d2, o):
                if e[0] in want: e2[e[0]] = e
    size = len(d1); pos = size; tail = bytearray(); newsize = {}; swapped = 0
    for i, o in enumerate(offs):
        pr = fb_root(d1, o); a, c = fb_vec(d1, pr, 0); hl = struct.unpack_from(f'<{c}Q', d1, a)
        if not any(h in e2 for h in hl): continue
        ents = [e2.get(e[0], e) for e in pack_entries(d1, o)]; swapped += sum(e[0] in e2 for e in ents)
        p = build_pack(ents); offs[i] = pos; tail += p; pos += len(p); newsize[hl[0]] = len(p)
    n = len(offs); tb = bytearray(struct.pack('<I', 12) + struct.pack('<4H', 8, 12, 4, 8) + struct.pack('<iII', 8, 0, 0))
    while (len(tb) + 4) % 8: tb.append(0)
    a = len(tb); tb += struct.pack('<I', n) + struct.pack(f'<{n}Q', *names); struct.pack_into('<I', tb, 16, a - 16)
    while (len(tb) + 4) % 8: tb.append(0)
    a = len(tb); tb += struct.pack('<I', n) + struct.pack(f'<{n}Q', *offs); struct.pack_into('<I', tb, 20, a - 20)
    tail += tb
    fdp = os.path.join(s1, 'arc', 'data.trpfd'); fd = bytearray(open(fdp, 'rb').read()); fr = fb_root(fd)
    hst, hn = fb_vec(fd, fr, 0); hashes = struct.unpack_from(f'<{hn}Q', fd, hst); fis = fb_refs(fd, fr, 2); pis = fb_refs(fd, fr, 3); done = set()
    for h, t in zip(hashes, fis):
        if h not in newsize: continue
        p = struct.unpack_from('<Q', fd, fb_field(fd, t, 0))[0] if fb_field(fd, t, 0) is not None else 0
        if p not in done: struct.pack_into('<Q', fd, fb_field(fd, pis[p], 0), newsize[h]); done.add(p)
    if len(done) != len(newsize): sys.exit(f'descriptor: {len(done)} of {len(newsize)} rebuilt packs found')
    return bytes(tail), pos, bytes(fd), size, to, swapped, len(newsize)

def main():
    if len(sys.argv) < 3: sys.exit(__doc__ or 'usage: za_hires.py apply|undo|build ...')
    cmd, s1 = sys.argv[1], sys.argv[2]; undo = os.path.join(s1, UNDO)
    if cmd == 'undo':
        if not os.path.isdir(undo): sys.exit('no Switch 2 textures applied here')
        u = dict(l.split() for l in open(os.path.join(undo, 'undo.txt')))
        with open(fs_path(s1), 'r+b') as f: f.seek(8); f.write(struct.pack('<Q', int(u['orig_table']))); f.truncate(int(u['orig_size']))
        shutil.copyfile(os.path.join(undo, 'data.trpfd'), os.path.join(s1, 'arc', 'data.trpfd')); shutil.rmtree(undo); print('Switch 1 textures back'); return
    s2 = sys.argv[3]; want = read_list(sys.argv[4] if len(sys.argv) > 4 else LIST)
    if cmd == 'apply' and os.path.isdir(undo): sys.exit('already applied (undo first)')
    tail, newto, fd, size, to, swapped, packs = build(s1, s2, want)
    if cmd == 'build':
        out = sys.argv[5]; os.makedirs(out, exist_ok=True)
        open(os.path.join(out, 'tail.bin'), 'wb').write(tail); open(os.path.join(out, 'header.bin'), 'wb').write(struct.pack('<Q', newto))
        open(os.path.join(out, 'data.trpfd'), 'wb').write(fd); open(os.path.join(out, 'undo.txt'), 'w').write(f'orig_size {size}\norig_table {to}\n')
    elif cmd == 'apply':
        os.makedirs(undo); shutil.copyfile(os.path.join(s1, 'arc', 'data.trpfd'), os.path.join(undo, 'data.trpfd'))
        open(os.path.join(undo, 'undo.txt'), 'w').write(f'orig_size {size}\norig_table {to}\n')
        with open(fs_path(s1), 'r+b') as f:
            f.seek(size); f.write(tail); f.flush(); os.fsync(f.fileno())
            f.seek(8); f.write(struct.pack('<Q', newto))   # (the switch: before it, the game still reads the old table)
        tmp = os.path.join(s1, 'arc', 'data.trpfd.new'); open(tmp, 'wb').write(fd); os.replace(tmp, os.path.join(s1, 'arc', 'data.trpfd'))
    else: sys.exit(f'unknown command {cmd}')
    print(f'{swapped} textures from the Switch 2 Edition ({len(want)} listed), {packs} packs rebuilt, {len(tail) / 1e9:.2f} GB added')

if __name__ == '__main__': main()
