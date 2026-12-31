"""Synthetic PDF sample shared by the NAS tests."""


def synthetic_pdf(path, company_name='合成公司', title='2025 年度报告'):
    """Write an extractable one-page PDF with UTF-16 mapped glyphs."""
    lines = [f'600900 {title} 公司名称 {company_name}'] + ['主要业务 市场布局 供应链 核心竞争力 ' * 2] * 20
    codepoints = sorted(set(''.join(lines)))
    mappings = '\n'.join(f'<{ord(char):04x}> <{ord(char):04x}>' for char in codepoints)
    cmap = (f'begincmap\n1 begincodespacerange\n<0000> <ffff>\nendcodespacerange\n'
            f'{len(codepoints)} beginbfchar\n{mappings}\nendbfchar\nendcmap').encode('ascii')
    content = 'BT /F1 10 Tf 12 TL 72 720 Td\n' + '\n'.join(
        f'<{line.encode("utf-16-be").hex()}> Tj T*' for line in lines) + '\nET'

    def stream(data):
        return f'<< /Length {len(data)} >>\nstream\n'.encode() + data + b'\nendstream'

    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 7 0 R >>',
        b'<< /Type /Font /Subtype /Type0 /BaseFont /Fixture /Encoding /Identity-H /DescendantFonts [5 0 R] /ToUnicode 6 0 R >>',
        b'<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Fixture /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /DW 500 >>',
        stream(cmap),
        stream(content.encode('ascii')),
    ]
    pdf = bytearray(b'%PDF-1.4\n')
    offsets = []
    for index, item in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f'{index} 0 obj\n'.encode() + item + b'\nendobj\n')
    start = len(pdf)
    pdf.extend(f'xref\n0 {len(offsets)+1}\n0000000000 65535 f \n'.encode())
    pdf.extend(''.join(f'{offset:010d} 00000 n \n' for offset in offsets).encode())
    pdf.extend(f'trailer\n<< /Size {len(offsets)+1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n'.encode())
    path.write_bytes(pdf)
