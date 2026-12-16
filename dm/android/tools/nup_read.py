#!/usr/bin/env python3
# Reading a game in a NUP container (one .nup file, https://github.com/a55uka/nup SPEC.md v1: the format Switch 2 dumps come in) for the phone's setup (setup_game.py):
#   the container checked (superblock, the table of contents against its SHA-256, every record's bounds), which programs, updates and DLC it holds (scan), and a
#   package's exefs/ and romfs/ trees written to disk as loose files (extract_tree), each file streamed and checked against its SHA-256 as it is written.
# The files are not encrypted, so no keys are needed. Each is stored raw, as LZ4B blocks (codec 2) or as one zstd frame (codec 1).
#   LZ4B: lz4.block when it can be imported (the app's dm/android/pyshim/lz4 over liblz4.so on the phone, the lz4 package on a PC), else a pure-Python decoder (slow).
#   zstd: compression.zstd (Python 3.14+) or backports.zstd when present; a container that needs it and has neither is said so before anything is written.
# Memory: the container is mapped (mmap), never read whole; a file is written in chunks of at most 8 MB (an LZ4B block is at most 64 KB).
#
# Ported from seedds/nxnative scripts/pack_nup.py (MIT), with its readers of dm/tools/npdm.py, nacp.py and decomp.py:
#   Copyright (c) 2026 seedds
#   Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the
#   Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the
#   Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions: The above copyright notice and this permission
#   notice shall be included in all copies or substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
#   IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
#   COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
#   CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
# What is left out of pack_nup.py: the RomFS image writer (setup wants loose files, as nx_extract writes them), the build folder, the localized icons record.
#
# Usage (a check on a PC): nup_read.py <game.nup> [list | verify | extract <out dir> [--romfs]]
#   list: the packages and the program chosen; verify: every file against its SHA-256, nothing written; extract: ExeFS/ (and RomFS/ with --romfs) of the chosen version
import hashlib, mmap, os, struct, sys


class Error(Exception): pass
class Damaged(Error): pass   # a file that does not match its size or SHA-256 (a copy cut short or corrupted)


SUPER = struct.Struct('<4sHHQQ32sQQII16s32s')   # 0x80
TOC = struct.Struct('<4sIQQQQQ')   # 0x30
PKG = struct.Struct('<QIIIIBBHIQI20x')   # 0x40
DIR = struct.Struct('<IIIIQ')   # 0x18
FILE = struct.Struct('<IIQQQ32sBBH12x')   # 0x50
TLV = struct.Struct('<HHI')
LZ4B = 2
LZ4B_HEADER = struct.Struct('<4sIII')
LZ4B_OFFSET = struct.Struct('<Q')
LZ4_MAX_RATIO = 255
NO_DIR = 0xFFFFFFFF
BASE, UPDATE, ADDON = 0, 1, 2
KINDS = ('base', 'update', 'addon', 'addon_update', 'system')
STANDALONE = 1   # package flags bit 0: an update in a container without a base
T_NACP, T_ICON, T_BUILD_ID = 2, 3, 7   # SPEC §5's meta record types
NACP_SIZE = 0x4000
NACP_AOC_BASE = 0x3070   # ApplicationControlProperty: AddOnContentBaseId, then SaveDataOwnerId (the application's ID)
ARTIFACTS = {b'.listing'}   # dump-tool files a packer may have kept (SPEC §6.3): not game files
CHUNK = 8 << 20


# ---- LZ4 blocks: lz4.block when there is one, else pure Python

try:
    import lz4.block as _lz4
except Exception:   # (ImportError, or the phone's stand-in failing to load liblz4.so)
    _lz4 = None


def lz4_py(src, size):
    """One raw LZ4 block (no frame) → size bytes, in pure Python: the fallback when lz4.block is missing"""
    out = bytearray(); src = memoryview(src); i, n = 0, len(src)
    while i < n:
        tok = src[i]; i += 1
        lit = tok >> 4
        if lit == 15:
            while True:
                b = src[i]; i += 1; lit += b
                if b != 255: break
        out += src[i:i + lit]; i += lit
        if i >= n: break   # the last sequence is literals only
        off = src[i] | src[i + 1] << 8; i += 2
        if not off or off > len(out): raise ValueError('invalid LZ4 match offset')
        ml = tok & 15
        if ml == 15:
            while True:
                b = src[i]; i += 1; ml += b
                if b != 255: break
        ml += 4; start = len(out) - off
        if ml <= off: out += out[start:start + ml]
        else:   # overlapping copy: the pattern repeats
            for k in range(ml): out.append(out[start + k])
        if len(out) > size: raise ValueError('LZ4 block decodes past its size')
    return bytes(out)


def lz4_block(data, size):
    if size and (not data or size > LZ4_MAX_RATIO * len(data)): raise ValueError(f'an LZ4 block of {len(data)} bytes that would expand to {size}')
    if _lz4 is not None:
        try: out = _lz4.decompress(bytes(data), uncompressed_size=size)
        except Exception as e: raise ValueError(f'invalid LZ4 block: {e}') from e
    else:
        try: out = lz4_py(data, size)
        except IndexError: raise ValueError('truncated LZ4 block') from None
    if len(out) != size: raise ValueError(f'LZ4 decoded {len(out):#x} bytes, expected {size:#x}')
    return out


def _zstd():
    try:
        from compression import zstd   # Python 3.14+
        return zstd
    except ImportError: pass
    try:
        from backports import zstd
        return zstd
    except ImportError: return None


# ---- the container

def npdm_program_id(data):
    """The 64-bit program ID of an NPDM: its ACI0 section (offset and size at META +0x70), ID at +0x10"""
    if len(data) < 0x80 or data[:4] != b'META': raise Error('main.npdm is not an NPDM')
    off, size = struct.unpack_from('<II', data, 0x70)
    if off < 0x80 or size < 0x18 or off + size > len(data) or data[off:off + 4] != b'ACI0': raise Error('main.npdm has no ACI0 section')
    return struct.unpack_from('<Q', data, off + 0x10)[0]


def _image(v): return v is not None and (v[:2] == b'\xff\xd8' or v[:4] == b'\x89PNG')


class Package:
    def __init__(self, nup, index, rec):
        self.nup, self.index = nup, index
        self.title_id, self.root, self.exefs, self.romfs, self.version, self.kind, self.flags, r1, r2, self.meta_off, self.meta_size = rec
        if self.kind >= len(KINDS): raise Error(f'{nup.name}: package {index} of unknown kind {self.kind}')
        if r1 or r2 or self.flags & ~STANDALONE: raise Error(f'{nup.name}: package {index} has reserved fields or flags set')
        self.name = f'{KINDS[self.kind]}' + (f' v{self.version}' if self.kind == UPDATE else f' {self.title_id:016X}' if self.kind == ADDON else '')

    def meta(self):
        """{record type: payload} of the package's meta block (SPEC §5), the first of each type. Containers from nup PR #20 number the types one too low: read one up
        when the NACP / icon are found there (pack_nup.py shifted_meta, its content test)"""
        recs, p = {}, 0
        b = self.nup.mm[self.meta_off:self.meta_off + self.meta_size] if self.meta_size else b''
        while p + TLV.size <= len(b):
            t, _, n = TLV.unpack_from(b, p); p += TLV.size
            if p + n > len(b): raise Error(f'{self.nup.name}: package {self.index}: meta record {t:#x} runs past its block')
            recs.setdefault(t, b[p:p + n]); p += n
        nacp = lambda v: v is not None and len(v) == NACP_SIZE and not _image(v)
        shifted = None
        for test, at in ((nacp, T_NACP), (_image, T_ICON)):
            low, spec = test(recs.get(at - 1)), test(recs.get(at))
            if low != spec: shifted = low; break
        if shifted is None: shifted = 0 in recs or (recs.get(T_BUILD_ID) is not None and len(recs[T_BUILD_ID]) != 32)
        if shifted: recs = {t + 1: v for t, v in recs.items()}
        if T_NACP in recs and len(recs[T_NACP]) != NACP_SIZE: del recs[T_NACP]
        return recs

    def nacp_ids(self):   # (application ID, add-on content base ID) from the NACP; None for each it does not give
        b = self.meta().get(T_NACP)
        if b is None: return None, None
        aoc, owner = struct.unpack_from('<QQ', b, NACP_AOC_BASE)
        return owner or None, aoc or None


class _Reader:
    """The container read with positioned reads where it cannot be mapped: slices (step 1) and len, as the mmap gives them"""
    def __init__(self, path):
        self.f = open(path, 'rb'); self.n = os.fstat(self.f.fileno()).st_size
    def __len__(self): return self.n
    def __getitem__(self, s):
        a, b, _ = s.indices(self.n)
        if b <= a: return b''
        if hasattr(os, 'pread'): return os.pread(self.f.fileno(), b - a, a)
        self.f.seek(a); return self.f.read(b - a)
    def close(self): self.f.close()


class Nup:
    """A validated NUP (SPEC §6.1). File content is checked against its SHA-256 as it is read"""
    def __init__(self, path):
        self.path = path; self.name = os.path.basename(path)
        if not os.path.getsize(path): raise Error(f'{self.name}: empty file')
        with open(path, 'rb') as f:
            try: self.mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            except (OSError, ValueError): self.mm = _Reader(path)   # (storage that cannot be mapped: read with positioned reads instead)
        try: self._read()
        except BaseException: self.close(); raise

    def _read(self):
        if len(self.mm) < SUPER.size: raise Error(f'{self.name}: not a NUP (too short)')
        magic, hsize, _, toc_off, toc_size, toc_sha, self.blob, fsize, npkg, flags, self.uuid, _ = SUPER.unpack(self.mm[:SUPER.size])
        if magic[:3] != b'NUP': raise Error(f'{self.name}: not a NUP')
        if magic[3] != 1: raise Error(f'{self.name}: NUP format version {magic[3]}; this app reads version 1')
        if hsize < SUPER.size or toc_off != hsize or flags: raise Error(f'{self.name}: unsupported NUP header')
        if fsize != len(self.mm):
            raise Error(f'{self.name} is incomplete: it has {len(self.mm)} of its {fsize} bytes ({100 * len(self.mm) / max(fsize, 1):.1f}%)')
        if self.blob < toc_off + toc_size or self.blob % 16 or self.blob > fsize: raise Error(f'{self.name}: TOC and data regions overlap')
        toc = self.mm[toc_off:toc_off + toc_size]
        self.toc_sha = toc_sha
        if hashlib.sha256(toc).digest() != toc_sha: raise Damaged(f'{self.name}: its table of contents does not match its SHA-256')
        tmagic, tpkg, self.ndirs, nfiles, pool_off, pool_size, _ = TOC.unpack_from(toc)
        need = TOC.size + tpkg * PKG.size + self.ndirs * DIR.size + nfiles * FILE.size
        if tmagic != b'TOC\x01' or tpkg != npkg or not npkg or len(toc) < need or pool_off < need or pool_off + pool_size > len(toc) or (pool_off - need) % 4:
            raise Error(f'{self.name}: malformed table of contents')
        pool = toc[pool_off:pool_off + pool_size]
        def name(off, n):
            if off + n > len(pool): raise Error(f'{self.name}: name out of bounds')
            return pool[off:off + n]
        p = TOC.size
        self.packages = [Package(self, i, PKG.unpack_from(toc, p + i * PKG.size)) for i in range(npkg)]; p += npkg * PKG.size
        self.dirs = []   # (name, first child slot, child count)
        for _ in range(self.ndirs):
            o, n, first, count, _ = DIR.unpack_from(toc, p); p += DIR.size
            self.dirs.append((name(o, n), first, count))
        self.files = []   # (name, size, sha256, extent offset, extent size, codec)
        for _ in range(nfiles):
            o, n, size, eoff, esz, sha, codec, cflags, _ = FILE.unpack_from(toc, p); p += FILE.size
            if codec not in (0, 1, LZ4B) or cflags: raise Error(f'{self.name}: file {name(o, n)!r} uses unsupported codec {codec} or codec flags {cflags:#x}')
            if size and (eoff < self.blob or eoff + esz > fsize or eoff % 16 or not esz or codec == 0 and esz != size): raise Error(f'{self.name}: file {name(o, n)!r} out of bounds')
            if not size and (eoff or esz or codec): raise Error(f'{self.name}: empty file {name(o, n)!r} with data')
            self.files.append((name(o, n), size, sha, eoff, esz, codec))
        self.slots = struct.unpack_from(f'<{(pool_off - p) // 4}I', toc, p)
        for n, first, count in self.dirs:
            if first + count > len(self.slots): raise Error(f'{self.name}: folder {n!r} out of bounds')
        for s in self.slots:
            if s >= self.ndirs + nfiles: raise Error(f'{self.name}: child {s} out of bounds')
        self._acyclic()
        for _, first, count in self.dirs:   # names are labels (§6.1): only plain path components are written as files
            for s in self.slots[first:first + count]:
                child = self.dirs[s][0] if s < self.ndirs else self.files[s - self.ndirs][0]
                if child in (b'', b'.', b'..') or b'/' in child or b'\\' in child or b'\0' in child:
                    raise Error(f'{self.name}: invalid {"folder" if s < self.ndirs else "file"} name {child!r}')
        for k in self.packages:
            if k.root >= self.ndirs or any(d != NO_DIR and d >= self.ndirs for d in (k.exefs, k.romfs)) or k.meta_size and k.meta_off + k.meta_size > fsize:
                raise Error(f'{self.name}: package {k.index} out of bounds')
            if k.romfs == NO_DIR and k.exefs != NO_DIR: k.romfs = self._program_romfs(k)

    def _program_romfs(self, k):   # packers that index ExeFS but leave out the RomFS index of program/<index>/romfs
        matches = []
        for name, isdir, root in self.children(k.root):
            if name != b'program' or not isdir: continue
            for _, is_program, program in self.children(root):
                if not is_program: continue
                dirs = {name: d for name, isdir, d in self.children(program) if isdir}
                if dirs.get(b'exefs') == k.exefs: matches.append(dirs.get(b'romfs', NO_DIR))
        return matches[0] if len(matches) == 1 else NO_DIR

    def _acyclic(self):   # a folder that contains itself at any depth would make every walk loop for ever
        kids = [[s for s in self.slots[first:first + count] if s < self.ndirs] for _, first, count in self.dirs]
        state = bytearray(self.ndirs)
        for top in range(self.ndirs):
            if state[top]: continue
            state[top], stack = 1, [(top, 0)]
            while stack:
                d, i = stack[-1]
                if i == len(kids[d]): state[d] = 2; stack.pop(); continue
                stack[-1] = (d, i + 1); c = kids[d][i]
                if state[c] == 1: raise Error(f'{self.name}: folder {self.dirs[c][0]!r} contains itself (damaged file)')
                if not state[c]: state[c] = 1; stack.append((c, 0))

    def close(self): self.mm.close()
    def __enter__(self): return self
    def __exit__(self, *a): self.close()

    def children(self, d):   # [(name, is dir, index into dirs or files)], sorted by name, artifacts left out
        _, first, count = self.dirs[d]
        out = []
        for s in self.slots[first:first + count]:
            if s < self.ndirs: out.append((self.dirs[s][0], True, s))
            elif self.files[s - self.ndirs][0] not in ARTIFACTS: out.append((self.files[s - self.ndirs][0], False, s - self.ndirs))
        return sorted(out)

    def child(self, d, name):   # the index of file name in folder d, or None
        return next((i for n, isdir, i in self.children(d) if n == name and not isdir), None)

    def walk(self, d, rel=''):   # every file under folder d: (relative path, file index), folders first-to-last in name order
        for name, isdir, i in self.children(d):
            p = rel + os.fsdecode(name)
            if isdir: yield from self.walk(i, p + '/')
            else: yield p, i

    def tree_bytes(self, d):
        return sum(self.files[i][1] for _, i in self.walk(d))

    def codecs(self, d):
        return {self.files[i][5] for _, i in self.walk(d) if self.files[i][1]}

    def _lz4b_blocks(self, i):
        name, size, _, start, extent_size, _ = self.files[i]
        where = f'{self.name}: {os.fsdecode(name)}'
        if extent_size < LZ4B_HEADER.size: raise Error(f'{where}: truncated LZ4B header')
        magic, shift, count, flags = LZ4B_HEADER.unpack(self.mm[start:start + LZ4B_HEADER.size])
        if magic != b'LZ4B' or not 12 <= shift <= 16 or flags: raise Error(f'{where}: invalid LZ4B header')
        block_size = 1 << shift
        if count != (size + block_size - 1) // block_size: raise Error(f'{where}: invalid LZ4B block count')
        table = start + LZ4B_HEADER.size
        table_size = LZ4B_HEADER.size + LZ4B_OFFSET.size * (count + 1)
        if table_size > extent_size: raise Error(f'{where}: truncated LZ4B offset table')
        offs = struct.unpack(f'<{count + 1}Q', self.mm[table:table + 8 * (count + 1)])
        if offs[0] != table_size or offs[-1] != extent_size: raise Error(f'{where}: invalid LZ4B extent bounds')
        for block in range(count):
            raw_size = min(block_size, size - block * block_size)
            stored = offs[block + 1] - offs[block]
            if not 0 < stored <= raw_size: raise Damaged(f'{where}: LZ4B block {block} has invalid bounds')
            data = self.mm[start + offs[block]:start + offs[block + 1]]
            if stored < raw_size:
                try: data = lz4_block(data, raw_size)
                except ValueError as e: raise Damaged(f'{where}: LZ4B block {block}: {e}') from e
            yield data

    def copy(self, i, out, allow_damaged=False):
        """File i's content to out (anything with write), streamed and checked against its size and SHA-256; returns (size, whether it matched). A mismatch raises
        Damaged unless allow_damaged (then it is written as read)"""
        name, size, sha, eoff, esz, codec = self.files[i]
        h, n = hashlib.sha256(), 0
        def put(b):
            nonlocal n
            if b: h.update(b); out.write(b); n += len(b)
        if codec == 0:
            for p in range(eoff, eoff + esz, CHUNK): put(self.mm[p:min(p + CHUNK, eoff + esz)])
        elif codec == LZ4B:
            for b in self._lz4b_blocks(i): put(b)
        else:
            zstd = _zstd()
            if zstd is None: raise Error(f'{self.name}: {os.fsdecode(name)} is zstd-compressed, which this app\'s Python cannot read')
            d = zstd.ZstdDecompressor()
            try:
                for p in range(eoff, eoff + esz, 4 << 20):
                    put(d.decompress(self.mm[p:min(p + (4 << 20), eoff + esz)], max_length=1 << 20))
                    while not d.eof and not d.needs_input: put(d.decompress(b'', max_length=1 << 20))
            except (zstd.ZstdError, EOFError) as e: raise Damaged(f'{self.name}: {os.fsdecode(name)}: {e}') from e
        ok = n == size and h.digest() == sha
        if not ok and not allow_damaged: raise Damaged(f'{self.name}: {os.fsdecode(name)} does not match its size or SHA-256')
        return n, ok

    def read(self, i):
        import io
        b = io.BytesIO(); self.copy(i, b); return b.getvalue()


# ---- what the container holds

def scan(n, program=None):
    """→ (program ID, the package to set up, {DLC title ID: package}, add-on content base ID). One application can hold several programs (a Switch 2 Edition: the
    Switch 1 program 01xx...000 and the Switch 2 program 04xx...001); they are told apart by their NPDM's program ID, whose low 12 bits are the program index. program:
    the index to set up, default the highest (pack_nup.py scan: a Switch 2 Edition's Switch 2 program), or the lowest for programs of one family. The newest update of
    that program is the package set up (its exefs/ is complete; without a romfs/ of its own, its base's is used: see romfs_of), else its base"""
    bases = [k for k in n.packages if k.kind == BASE]
    updates = [k for k in n.packages if k.kind == UPDATE]
    if not bases and (not updates or any(not k.flags & STANDALONE for k in updates)):
        raise Error(f'{n.name}: no base game in it: pack the base game and its update into one NUP')
    real = [k for k in bases if n.tree_bytes(k.root)]   # a base record with no files is no base game
    progs, loose = {}, []
    for k in real + updates:
        i = n.child(k.exefs, b'main.npdm') if k.exefs != NO_DIR else None
        if i is None:
            if k.kind == BASE: loose.append(k)
            continue
        try: pid = npdm_program_id(n.read(i))
        except Error as e: raise Error(f'{n.name}: {k.name}: {e}') from None
        progs.setdefault(pid, []).append(k)
    if not progs: raise Error(f'{n.name}: no exefs/main.npdm in the base game or its updates')
    if loose and (len(progs) > 1 or len(loose) > 1): raise Error(f'{n.name}: a base package without exefs/main.npdm among several programs')
    if loose: next(iter(progs.values())).insert(0, loose[0])
    owner = {pid: next((a for k in ks if (a := k.nacp_ids()[0]) is not None), pid & ~0xFFF) for pid, ks in progs.items()}
    if len(set(owner.values())) > 1:
        raise Error(f'{n.name}: packages of different games: ' + ', '.join(f'program {pid:016X} of {a:016X}' for pid, a in sorted(owner.items())))
    layout = {}
    for pid, ks in progs.items():
        own = [k for k in ks if k.kind == BASE]
        if len(own) > 1: raise Error(f'{n.name}: {len(own)} base packages of program {pid:016X}')
        vers = {}
        for k in ks:
            if k.kind != UPDATE: continue
            if k.version in vers or not k.version: raise Error(f'{n.name}: two updates of version {k.version}, or an update of version 0')
            vers[k.version] = k
        if (pid & 0xFFF) in layout: raise Error(f'{n.name}: two programs of index {pid & 0xFFF}')
        layout[pid & 0xFFF] = (pid, own[0] if own else None, vers)
    multi = len(layout) > 1 and all((pid & ~0xFFF) == owner[pid] for pid in progs)
    if program is None: program = min(layout) if multi else max(layout)
    if program not in layout: raise Error(f'{n.name}: no program {program}')
    pid, base, vers = layout[program]
    k = vers[max(vers)] if vers else base
    if k is None: raise Error(f'{n.name}: no base game or update of program {pid:016X}')
    k.base = base
    app = owner[pid]
    newest = [vers[v] for v in sorted(vers, reverse=True)] + ([base] if base else [])
    aoc_base = next((a for p in newest if (a := p.nacp_ids()[1]) is not None), None)
    if aoc_base is None:
        aoc_base = app + 0x1000
        s1 = (app & ~(0xFF << 56) | 0x01 << 56) + 0x1000   # a Switch 2 Edition's add-on content keeps the Switch 1 application's ID
        addons = [p.title_id for p in n.packages if p.kind == ADDON]
        if app >> 56 == 0x04 and addons and all(0 < t - s1 <= 2000 for t in addons): aoc_base = s1
    dlc = {}
    for p in n.packages:
        if p.kind != ADDON: continue
        if not 0 < p.title_id - aoc_base <= 2000: raise Error(f'{n.name}: {p.title_id:016X} is not a DLC of {app:016X}')
        if p.romfs == NO_DIR: raise Error(f'{n.name}: DLC {p.title_id:016X} has no romfs/')
        if p.title_id in dlc: raise Error(f'{n.name}: DLC {p.title_id:016X} more than once')
        dlc[p.title_id] = p
    return pid, k, dlc, aoc_base


def romfs_of(k):   # the RomFS folder a package runs with: its own, else its base game's
    base = getattr(k, 'base', None)
    d = k.romfs if k.romfs != NO_DIR else base.romfs if base is not None else NO_DIR
    if d == NO_DIR: raise Error(f'{k.nup.name}: {k.name}: no romfs/ in it or its base game')
    return d


def control(k):   # (NACP bytes or None, icon bytes or None) of the package, the base game's when it has none
    m = k.meta(); base = getattr(k, 'base', None)
    bm = base.meta() if base is not None and base is not k else {}
    return m.get(T_NACP) or bm.get(T_NACP), m.get(T_ICON) or bm.get(T_ICON)


def is_nup(path):
    try:
        with open(path, 'rb') as f: return f.read(3) == b'NUP'
    except OSError: return False


def extract_tree(n, d, dst, progress=None, allow_damaged=False, skip_dot=False):
    """Every file under folder d of the container → dst/<its path>, checked against its SHA-256 as it is written. progress(bytes done, bytes total) after each file
    (and every 256 MB inside a big one). Returns the relative paths of the files that failed their check (written as read: allow_damaged only, else Damaged is raised)"""
    files = [(p, i) for p, i in n.walk(d) if not (skip_dot and p.startswith('.'))]
    total = sum(n.files[i][1] for _, i in files); done = 0; bad = []
    class Out:
        def __init__(self, f): self.f, self.n, self.shown = f, 0, 0
        def write(self, b):
            self.f.write(b); self.n += len(b)
            if progress and self.n - self.shown >= (256 << 20): self.shown = self.n; progress(done + self.n, total)
    made = set()
    for rel, i in files:
        path = os.path.join(dst, *rel.split('/'))
        parent = os.path.dirname(path)
        if parent not in made: os.makedirs(parent, exist_ok=True); made.add(parent)
        with open(path, 'wb') as f:
            _, ok = n.copy(i, Out(f), allow_damaged)
        if not ok: bad.append(rel)
        done += n.files[i][1]
        if progress: progress(done, total)
    return bad


def main(argv):
    if len(argv) < 2: sys.exit(__doc__ or 'usage: nup_read.py <game.nup> [list | verify | extract <out dir> [--romfs]]')
    import time
    with Nup(argv[1]) as n:
        cmd = argv[2] if len(argv) > 2 else 'list'
        print(f'{n.name}: {len(n.packages)} package(s), {len(n.dirs)} folders, {len(n.files)} files, {sum(f[1] for f in n.files) / 2**30:.2f} GB; '
              f'codecs {sorted({f[5] for f in n.files if f[1]})}; lz4: {"lz4.block" if _lz4 else "pure Python"}')
        for k in n.packages:
            print(f'  package {k.index}: {k.name}, title {k.title_id:016X}, version {k.version}, {n.tree_bytes(k.root) / 2**30:.2f} GB')
        pid, k, dlc, aoc = scan(n)
        print(f'program {pid:016X}: {k.name}' + (f', {len(dlc)} DLC' if dlc else ''))
        if cmd == 'verify':
            bad = 0
            for i in range(len(n.files)):
                class Sink:
                    def write(self, b): pass
                try: n.copy(i, Sink())
                except Damaged as e: print(f'[RED] {e}'); bad += 1
            print(f'{bad} of {len(n.files)} files damaged'); sys.exit(bad != 0)
        if cmd == 'extract':
            out = argv[3]; t = time.time()
            extract_tree(n, k.exefs, os.path.join(out, 'ExeFS'), skip_dot=True)
            if '--romfs' in argv:
                def prog(a, b): print(f'  {a / 2**30:.2f} / {b / 2**30:.2f} GB, {a / 2**20 / max(time.time() - t, 1e-3):.0f} MB/s', flush=True)
                extract_tree(n, romfs_of(k), os.path.join(out, 'RomFS'), prog)
            print(f'extracted in {time.time() - t:.1f} s')


if __name__ == '__main__':
    try: main(sys.argv)
    except Error as e: sys.exit(f'[RED] {e}')
