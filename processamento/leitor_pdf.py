"""Leitura de PDFs RGB: API anterior preservada e iterador para menor RAM."""
from pathlib import Path
import numpy as np
import pymupdf


def iterar_pdf(caminho: str | Path, dpi: int = 300):
    caminho = Path(caminho)
    if not caminho.is_file():
        raise FileNotFoundError(f'Arquivo não encontrado: {caminho}')
    with pymupdf.open(caminho) as doc:
        if doc.needs_pass:
            raise ValueError('PDF protegido por senha.')
        for pagina in doc:
            pix = pagina.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
            imagem = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3).copy()
            del pix
            yield imagem
            del imagem


def ler_pdf(caminho: str | Path, dpi: int = 300):
    return list(iterar_pdf(caminho, dpi))
