"""Compile locale/fr/LC_MESSAGES/django.po en django.mo, sans gettext.

L'image Docker n'a pas les outils gettext : ce petit compilateur suffit pour
un catalogue simple (pas de pluriels, pas de contextes).
Usage : python backend/locale/compile.py
"""
import ast
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent


def parse_po(path):
    entries, msgid, msgstr, current = {}, None, None, None
    for raw in path.read_text(encoding='utf-8').splitlines() + ['']:
        line = raw.strip()
        if not line or line.startswith('#'):
            if msgid is not None and msgstr is not None:
                entries[msgid] = msgstr
            msgid = msgstr = current = None
            continue
        if line.startswith('msgid '):
            msgid, current = ast.literal_eval(line[6:]), 'id'
        elif line.startswith('msgstr '):
            msgstr, current = ast.literal_eval(line[7:]), 'str'
        elif line.startswith('"'):
            if current == 'id':
                msgid += ast.literal_eval(line)
            else:
                msgstr += ast.literal_eval(line)
    return entries


def write_mo(entries, path):
    keys = sorted(entries)
    ids = b''.join(k.encode('utf-8') + b'\0' for k in keys)
    strs = b''.join(entries[k].encode('utf-8') + b'\0' for k in keys)
    n = len(keys)
    key_start = 7 * 4 + 16 * n
    value_start = key_start + len(ids)
    koffsets, voffsets, ko, vo = [], [], 0, 0
    for k in keys:
        kb, vb = k.encode('utf-8'), entries[k].encode('utf-8')
        koffsets += [len(kb), key_start + ko]
        voffsets += [len(vb), value_start + vo]
        ko += len(kb) + 1
        vo += len(vb) + 1
    header = struct.pack('Iiiiiii', 0x950412de, 0, n, 7 * 4, 7 * 4 + 8 * n, 0, 0)
    path.write_bytes(header + struct.pack(f'{len(koffsets)}i', *koffsets)
                     + struct.pack(f'{len(voffsets)}i', *voffsets) + ids + strs)


if __name__ == '__main__':
    for po in HERE.glob('*/LC_MESSAGES/*.po'):
        entries = parse_po(po)
        write_mo(entries, po.with_suffix('.mo'))
        print(f'{po.with_suffix(".mo").relative_to(HERE)} : {len(entries) - 1} textes')
