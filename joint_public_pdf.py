"""Bounded, text-layer-only PDF worker. Receives original bytes, no URL, query or credentials."""
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import sys
from threading import BoundedSemaphore

LIMIT = 8_000_000
MAX_PAGES = 500
READ_PAGES = 48
_MAX_CHARS = 160_000
_SLOTS = BoundedSemaphore(2)
_MAPS = {
    'CNS1': (7, '8375afd535e153a7e3bcf448be93e5012b26229547a20d52520e46e3c386351f'),
    'GB1': (5, '368b40ec05568faf323cfbbddf23c60d566bbc88e366981eb6541b026381a3b8'),
}


class PageTexts(list):
    """Physical pages in order, with the fallback resources actually used on each."""

    def __init__(self, texts, mappings):
        super().__init__(texts)
        self.mappings = mappings


def document(raw):
    return (type(raw) is bytes and 0 < len(raw) <= LIMIT
            and re.match(rb'%PDF-(?:1\.[0-7]|2\.0)[\r\n]', raw) and raw.rstrip().endswith(b'%%EOF')
            and not re.search(rb'/(?:JavaScript|JS|Launch|RichMedia|EmbeddedFiles?|XFA|SubmitForm|ImportData)\b', raw))


def pages(raw):
    """Keep parser crashes and decompression failures away from the caller."""
    if not document(raw) or not _SLOTS.acquire(timeout=.25):
        return None
    try:
        result = subprocess.run([sys.executable, '-I', '-B', __file__], input=raw, env={}, cwd='/',
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=True)
        if len(result.stdout) > 1_000_000:
            return None
        total, texts, mappings = json.loads(result.stdout)
        if (type(total) is int and 1 <= total <= MAX_PAGES and isinstance(texts, list)
                and 1 <= len(texts) <= min(total, READ_PAGES) and all(type(t) is str for t in texts)
                and isinstance(mappings, list) and len(mappings) == len(texts)
                and all(row is None or isinstance(row, list) and row == sorted(set(row)) and set(row) <= _MAPS.keys()
                        for row in mappings)
                and sum(map(len, texts)) <= _MAX_CHARS):
            return total, PageTexts(texts, mappings)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None
    finally:
        _SLOTS.release()


def _restrict(event, args):
    if event.startswith(('socket.', 'sqlite3.', 'subprocess.', 'os.exec', 'os.spawn', 'os.system', 'os.fork')):
        raise PermissionError('text extraction only')


def _visible(operator, operands, *_):
    if operator == b'Tr' and operands and int(operands[0]) in (3, 7):
        raise ValueError('non-rendered text')


@lru_cache(maxsize=2)
def _unicode_table(order):
    """Parse only bundled, pinned Adobe data, never an arbitrary CMap path from a PDF."""
    from pypdf._cmap import get_encoding
    from pypdf.generic import DecodedStreamObject, NameObject

    _, expected = _MAPS[order]
    data = (Path(__file__).resolve().parent / 'assets' / 'cmaps' / f'Adobe-{order}-UCS2').read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError('unrecognised character data')
    stream = DecodedStreamObject()
    stream.set_data(data)
    return get_encoding({'/ToUnicode': stream, '/Encoding': NameObject('/Identity-H')})[1]


def _cid_map(font):
    """Recognise only horizontal identity CIDs with matching embedded CFF metadata."""
    if '/ToUnicode' in font:
        from pypdf._cmap import get_encoding
        _, cmap = get_encoding(font)
        return '', {ord(c) for c, value in cmap.items() if len(c) == 1 and value}, None
    if (font.get('/Subtype') != '/Type0' or font['/Encoding'] != '/Identity-H'
            or '/DescendantFonts' not in font):
        return None
    children = font['/DescendantFonts']
    if len(children) != 1:
        return None
    child = children[0].get_object()
    if child.get('/Subtype') != '/CIDFontType0' or '/CIDSystemInfo' not in child:
        return None
    info = child['/CIDSystemInfo']
    order = info.get('/Ordering')
    if info.get('/Registry') != 'Adobe' or order not in _MAPS:
        return None
    from fontTools.cffLib import CFFFontSet
    from pypdf.generic import DecodedStreamObject, NumberObject

    supplement = info.get('/Supplement')
    embedded = child['/FontDescriptor']['/FontFile3']
    if (not isinstance(supplement, NumberObject) or not 0 <= supplement <= _MAPS[order][0]
            or embedded.get('/Subtype') != '/CIDFontType0C'):
        raise ValueError('unsupported CID font')
    cff = CFFFontSet()
    cff.decompile(BytesIO(embedded.get_data()), None)
    if len(cff.fontNames) != 1:
        raise ValueError('ambiguous embedded font')
    face = cff[cff.fontNames[0]]
    if (face.ROS != ('Adobe', order, supplement) or not 1 < len(face.charset) <= 8192
            or face.charset[0] != '.notdef'):
        raise ValueError('CID collection mismatch or oversized subset')
    glyphs = {int(g[3:]) for g in face.charset if re.fullmatch(r'cid[0-9]{1,5}', g)}
    if len(glyphs) + 1 != len(face.charset) or min(glyphs) < 1 or max(glyphs) >= 0xD800:
        raise ValueError('invalid CID subset')
    # A post-extraction substitution would already have reordered some CIDs as RTL.
    # Install only the real subset, before layout. Unknown glyphs cannot become text.
    chars = _unicode_table(order)
    pairs = [f'<{cid:04x}> <{chars.get(chr(cid), "�").encode("utf-16-be").hex()}>' for cid in sorted(glyphs)]
    lines = ['begincmap', '1 begincodespacerange', '<0000> <ffff>', 'endcodespacerange']
    for start in range(0, len(pairs), 100):
        block = pairs[start:start + 100]
        lines.extend([f'{len(block)} beginbfchar', *block, 'endbfchar'])
    stream = DecodedStreamObject()
    stream.set_data(('\n'.join(lines) + '\nendcmap\n').encode('ascii'))
    return str(order), {cid for cid in glyphs if chars.get(chr(cid)) not in (None, '', '�')}, stream


def _page_text(page, cache):
    from pypdf.generic import NameObject

    resources = page['/Resources'] if '/Resources' in page else {}
    fonts = resources['/Font'] if '/Font' in resources else {}
    # None in the page provenance means that an *actually used* font or form
    # could not be verified. Keep text for restriction checks but prohibit citation.
    tracked = {}
    for name, ref in fonts.items():
        font = ref.get_object()
        if '/Encoding' not in font or font['/Encoding'] not in ('/Identity-H', '/Identity-V'):
            continue
        key = id(font)
        if key not in cache:
            try:
                cache[key] = _cid_map(font)
            except MemoryError:
                raise
            except Exception:
                # A broken or unsupported resource is not a whole-document error.
                cache[key] = None
        tracked[name] = (font, *(cache[key] or ('', frozenset(), None)))
    objects = resources['/XObject'] if '/XObject' in resources else {}
    used, stack = set(), [None]
    verified = True

    def inspect(op, args, *_):
        nonlocal verified
        _visible(op, args)
        if op == b'Do' and (args[0] not in objects or objects[args[0]].get('/Subtype') != '/Image'):
            # Forms have private resources and may reuse the parent font names.
            verified = False
        elif op == b'q':
            stack.append(stack[-1])
        elif op == b'Q' and len(stack) > 1:
            stack.pop()
        elif op == b'Tf':
            stack[-1] = tracked.get(args[0])
        elif op in (b'Tj', b'TJ', b"'", b'"') and stack[-1]:
            _, order, glyphs, _ = stack[-1]
            for raw in (args[0] if op == b'TJ' else [args[-1]]):
                if not isinstance(raw, (str, bytes)):
                    continue
                data = raw.original_bytes if isinstance(raw, str) else raw
                if len(data) % 2 or any(int.from_bytes(data[i:i+2], 'big') not in glyphs
                                        for i in range(0, len(data), 2)):
                    verified = False
                if data and order:
                    used.add(order)

    key = NameObject('/ToUnicode')
    try:
        for font, _, _, stream in tracked.values():
            if stream is not None:
                font[key] = stream
        text = page.extract_text(visitor_operand_before=inspect) or ''
        return text, sorted(used) if verified else None
    finally:
        for font, _, _, stream in tracked.values():
            if stream is not None:
                font.pop(key, None)


def _limit_memory(size):
    import resource
    if sys.platform == 'darwin':
        # Darwin rejects RLIMIT_AS and RLIMIT_DATA on this runtime. Monitor
        # the child's RSS in addition to the stream and CPU limits below.
        import os
        from threading import Thread
        from time import sleep

        def monitor():
            while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss <= size:
                sleep(.02)
            os._exit(1)
        Thread(target=monitor, daemon=True).start()
    else:
        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        bound = size if hard == resource.RLIM_INFINITY else min(size, hard)
        resource.setrlimit(resource.RLIMIT_AS, (bound, bound))


def _worker():
    # Only inside the disposable subprocess. Never change the web server's limits.
    import resource
    sys.addaudithook(_restrict)
    _limit_memory(320 * 1024 * 1024)
    for kind, cap in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_CPU, 4)):
        _, hard = resource.getrlimit(kind)
        bound = cap if hard == resource.RLIM_INFINITY else min(cap, hard)
        resource.setrlimit(kind, (bound, bound))
    from pypdf import PdfReader, overwrite_configuration

    overwrite_configuration(
        disable_legacy_handling=True, jbig2dec_binary=None, maximum_declared_stream_length=LIMIT,
        stream_decoding_work_maximum_length=12_000_000, zlib_maximum_output_length=4_000_000,
        lzw_maximum_output_length=4_000_000, run_length_maximum_output_length=4_000_000,
        brotli_maximum_output_length=4_000_000, array_based_stream_maximum_output_length=4_000_000,
        jbig2_maximum_output_length=4_000_000, image_maximum_buffer_size=4_000_000,
        stream_parsing_work_maximum_count=300_000, page_tree_maximum_entries=2 * MAX_PAGES,
        xform_maximum_invocations_per_extraction=128)
    raw = sys.stdin.buffer.read(LIMIT + 1)
    if not document(raw):
        return
    reader = PdfReader(BytesIO(raw), strict=True)
    if reader.is_encrypted or not 1 <= len(reader.pages) <= MAX_PAGES:
        return
    texts, mappings, cache, size = [], [], {}, 0
    for page in reader.pages[:READ_PAGES]:
        text, used = _page_text(page, cache)
        if len(text) > 24000:
            return
        size += len(text)
        if size > _MAX_CHARS:
            break
        texts.append(text)
        mappings.append(used)
    if texts:
        sys.stdout.buffer.write(json.dumps([len(reader.pages), texts, mappings], ensure_ascii=False).encode())


if __name__ == '__main__':
    _worker()
