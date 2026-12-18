"""PDFs sintéticos para os testes: texto em posições fixas e células com borda, sem biblioteca.

As posições seguem a medida do pdfplumber: ``x`` a partir da esquerda e ``topo`` a partir do alto
da página A4. Os dados dos testes são fictícios.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Self

ALTURA = 842
LARGURA = 595
CORPO = 7
ENTRELINHA = 9


@dataclass
class Pagina:
    textos: list[tuple[float, float, str]] = field(default_factory=list)
    caixas: list[tuple[float, float, float, float]] = field(default_factory=list)

    def texto(self, x: float, topo: float, texto: str) -> Self:
        self.textos.append((x, topo, texto))
        return self

    def linhas(self, x: float, topo: float, *linhas: str) -> Self:
        for i, linha in enumerate(linhas):
            self.texto(x, topo + i * ENTRELINHA, linha)
        return self

    def celula(self, x0: float, topo: float, x1: float, fundo: float, *linhas: str) -> Self:
        """Célula de tabela com borda e o texto (rótulo e valor) em linhas a partir do alto."""
        self.caixas.append((x0, topo, x1, fundo))
        return self.linhas(x0 + 2, topo + 3, *linhas)

    def _conteudo(self) -> bytes:
        def escapa(texto: str) -> str:
            return texto.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

        caixas = " ".join(f"{x0} {ALTURA - fundo} {x1 - x0} {fundo - topo} re S" for x0, topo, x1, fundo in self.caixas)
        textos = " ".join(
            f"1 0 0 1 {x} {ALTURA - topo - CORPO} Tm ({escapa(texto)}) Tj" for x, topo, texto in self.textos
        )
        return f"0.5 w {caixas} BT /F1 {CORPO} Tf {textos} ET".encode("cp1252")


def montar_pdf(*paginas: Pagina) -> bytes:
    """PDF 1.4 mínimo, com Helvetica (WinAnsi) e uma página por ``Pagina``."""
    n = len(paginas)
    filhos = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{filhos}] /Count {n} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for i, pagina in enumerate(paginas):
        conteudo = pagina._conteudo()
        objetos.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {LARGURA} {ALTURA}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode()
        )
        objetos.append(b"<< /Length %d >>\nstream\n" % len(conteudo) + conteudo + b"\nendstream")

    pdf = b"%PDF-1.4\n"
    posicoes = []
    for numero, objeto in enumerate(objetos, start=1):
        posicoes.append(len(pdf))
        pdf += b"%d 0 obj\n" % numero + objeto + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % posicao for posicao in posicoes)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objetos) + 1, xref)
    return pdf
