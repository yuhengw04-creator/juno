"""Rebuild Juno_body/page.h and Juno_body/page_test.h from the two HTML pages in this folder.
The Mega serves the pages gzip-compressed from flash (PROGMEM).  Run:  python3 make_pages.py"""
import gzip, hashlib, os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, '..', 'Juno_body')


def build(src, header, prefix, etag_letter):
    raw = open(os.path.join(HERE, src), 'rb').read()
    gz = gzip.compress(raw, 9, mtime=0)
    etag = etag_letter + hashlib.md5(raw).hexdigest()[:8]
    rows = [', '.join('0x%02x' % b for b in gz[i:i + 20]) for i in range(0, len(gz), 20)]
    text = ('// Generated from %s by make_pages.py -- do not edit by hand.\n#pragma once\n#include <Arduino.h>\n'
            '#define %s_ETAG "%s"\nconst uint16_t %s_GZ_LEN = %d;\nconst uint8_t %s_GZ[] PROGMEM = {\n  %s\n};\n'
            % (src, prefix, etag, prefix, len(gz), prefix, ',\n  '.join(rows)))
    open(os.path.join(OUT, header), 'w').write(text)
    print(header, len(raw), '->', len(gz), 'bytes')


build('page.html', 'page.h', 'PAGE', 'j')
build('page_test.html', 'page_test.h', 'TPAGE', 't')
