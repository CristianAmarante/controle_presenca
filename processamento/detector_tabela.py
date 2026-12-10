import cv2
import numpy as np


class TabelaAmbiguaError(ValueError):
    """A grade nao pode ser escolhida com seguranca."""


def _binarizar(imagem):
    cinza = cv2.cvtColor(imagem, cv2.COLOR_RGB2GRAY)
    return cv2.adaptiveThreshold(
        cinza, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV, 51, 12
    )


def _horizontais(binaria):
    h, w = binaria.shape
    # Fecha somente pequenas interrupcoes horizontais na mascara de deteccao.
    # A imagem original e os recortes de assinaturas nao sao alterados.
    ligada = cv2.morphologyEx(binaria, cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, round(w * 0.004)), 1)))
    mascara = cv2.morphologyEx(
        ligada, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (max(1, w // 6), 1))
    )
    _, rotulos, stats, _ = cv2.connectedComponentsWithStats(mascara)
    linhas = []
    for i, (x, y, largura, altura, _) in enumerate(stats[1:], 1):
        if largura > w * 0.65 and altura < h * 0.025:
            linhas.append((y + altura // 2, i))
    return sorted(linhas), rotulos


def _grupo_linhas(linhas, altura, binaria=None):
    ys = [y for y, _ in linhas]
    distancias = np.diff(ys)
    candidatas = distancias[(distancias > altura * 0.008) &
                            (distancias < altura * 0.035)]
    if len(candidatas) < 3:
        raise ValueError('Linhas da tabela nao identificadas.')
    passo = float(np.median(candidatas))
    grupos = [[ys[0]]]
    for anterior, atual in zip(ys, ys[1:]):
        if 0.7 * passo <= atual - anterior <= 1.3 * passo:
            grupos[-1].append(atual)
        else:
            grupos.append([atual])
    grupo = max(grupos, key=len)
    if len(grupo) < 4:
        raise ValueError('Tabela fora do padrao esperado.')
    empatados = [g for g in grupos if len(g) == len(grupo)]
    if len(empatados) == 1:
        return grupo

    # O cabeçalho do documento também pode ter linhas equidistantes.
    # Só desempata se uma única grade tiver o padrão de duas colunas
    # e não houver outra grade compatível ou continuação suspeita.
    if binaria is not None:
        compativeis = []
        for candidato in empatados:
            xs = _divisorias(binaria, candidato)
            if _duas_colunas(xs, binaria.shape[1]):
                compativeis.append((candidato, xs))
        if len(compativeis) == 1:
            candidato, xs = compativeis[0]
            if _cabecalho_compativel(binaria, ys, candidato, xs, passo):
                if not _continuacao_suspeita(binaria, ys, candidato, xs, passo):
                    return candidato
    raise TabelaAmbiguaError('Mais de uma tabela candidata; nao foi possivel identificar com seguranca a lista de alunos.')


def _divisorias(binaria, ys):
    topo, base = ys[0], ys[-1]
    w = binaria.shape[1]
    recorte = binaria[topo:base, :]
    vertical = cv2.morphologyEx(
        recorte, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(1, (base - topo) // 4)))
    )
    _, _, stats, _ = cv2.connectedComponentsWithStats(vertical)
    return sorted(int(x + largura // 2) for x, _, largura, altura, _ in stats[1:]
                  if altura > 0.65 * (base - topo) and largura < w * 0.025)


def _duas_colunas(xs, w):
    return len(xs) == 3 and min(np.diff(xs)) >= w * 0.2


def _mesmas_divisorias(binaria, y1, y2, xs):
    encontradas = _divisorias(binaria, [y1, y2])
    return _duas_colunas(encontradas, binaria.shape[1]) and all(
        abs(a - b) <= max(5, binaria.shape[1] * 0.012)
        for a, b in zip(encontradas, xs)
    )


def _cabecalho_compativel(binaria, ys, candidato, xs, passo):
    i = ys.index(candidato[0])
    if i == 0:
        return False
    anterior = ys[i - 1]
    # Nas fichas conhecidas, o cabeçalho Alunos/Assinatura é ~1,5 linha.
    return (1.25 * passo <= candidato[0] - anterior <= 2.4 * passo
            and _mesmas_divisorias(binaria, anterior, candidato[0], xs))


def _continuacao_suspeita(binaria, ys, candidato, xs, passo):
    i = ys.index(candidato[-1])
    if i + 1 == len(ys):
        return False
    seguinte = ys[i + 1]
    return (seguinte - candidato[-1] <= 4 * passo and
            _mesmas_divisorias(binaria, candidato[-1], seguinte, xs))


def detectar_tabela(imagem: np.ndarray) -> dict:
    """Recebe RGB; devolve imagem alinhada e caixas (x1,y1,x2,y2)."""
    h, w = imagem.shape[:2]
    binaria = _binarizar(imagem)
    linhas, rotulos = _horizontais(binaria)
    grupo = _grupo_linhas(linhas, h, binaria)
    # Estima a inclinacao das linhas reais da tabela.
    angulos = []
    for y, indice in linhas:
        if y in grupo:
            yy, xx = np.where(rotulos == indice)
            vx, vy, _, _ = cv2.fitLine(
                np.column_stack((xx, yy)).astype(np.float32),
                cv2.DIST_L2, 0, 0.01, 0.01
            ).ravel()
            angulos.append(np.degrees(np.arctan(float(vy) / float(vx))))
    angulo = float(np.median(angulos))
    matriz = cv2.getRotationMatrix2D((w / 2, h / 2), angulo, 1)
    alinhada = cv2.warpAffine(imagem, matriz, (w, h), borderValue=(255, 255, 255))

    binaria = _binarizar(alinhada)
    linhas, _ = _horizontais(binaria)
    ys = _grupo_linhas(linhas, h, binaria)
    topo, base = ys[0], ys[-1]
    xs = _divisorias(binaria, ys)
    if len(xs) != 3 or min(np.diff(xs)) < w * 0.2:
        raise ValueError(f'Esperadas 3 divisorias verticais; encontradas {len(xs)}.')
    esquerda, meio, direita = xs
    alunos = []
    for i, (y1, y2) in enumerate(zip(ys, ys[1:]), 1):
        alunos.append({'linha': i,
                       'nome': (esquerda, y1, meio, y2),
                       'assinatura': (meio, y1, direita, y2)})
    return {'imagem': alinhada, 'alunos': alunos,
            'tabela': (esquerda, topo, direita, base), 'angulo': angulo}
