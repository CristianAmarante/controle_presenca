import os
import cv2
import numpy as np

# Limita as threads nativas em servidores pequenos. Não altera a resolução.
cv2.setNumThreads(max(1, int(os.environ.get("PRESENCA_CV_THREADS", "2"))))


class TabelaAmbiguaError(ValueError):
    """A grade nao pode ser escolhida com seguranca."""


def _binarizar(imagem):
    cinza = cv2.cvtColor(imagem, cv2.COLOR_RGB2GRAY)
    return cv2.adaptiveThreshold(
        cinza, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV, 51, 12
    )


def _horizontais(binaria, fechamento=0.004):
    h, w = binaria.shape
    # Fecha somente pequenas interrupcoes horizontais na mascara de deteccao.
    # A imagem original e os recortes de assinaturas nao sao alterados.
    ligada = cv2.morphologyEx(binaria, cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, round(w * fechamento)), 1)))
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
    xs = sorted(int(x + largura // 2) for x, _, largura, altura, _ in stats[1:]
                if altura > 0.65 * (base - topo) and largura < w * 0.025)
    if len(xs) > 3:
        xs = _filtrar_divisorias_externas(binaria, ys, xs)
    return xs


def _filtrar_divisorias_externas(binaria, ys, xs):
    """Descarta margens somente com evidência repetida das bordas horizontais.

    Não elimina uma quarta divisória interna, não escolhe três linhas ao acaso
    e mantém a lista original se as extremidades não forem verificáveis.
    """
    h, w = binaria.shape
    if len(ys) < 2 or len(xs) <= 3:
        return xs
    raio = max(4, min(20, round(float(np.median(np.diff(ys))) * 0.28)))
    tolerancia = max(8, round(w * 0.012))
    extremidades = []
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, round(w * 0.004)), 1))
    longo = cv2.getStructuringElement(cv2.MORPH_RECT, (max(1, w // 6), 1))
    for y in ys:
        faixa = binaria[max(0, y-raio):min(h, y+raio+1), :]
        if not faixa.size:
            continue
        mascara = cv2.morphologyEx(faixa, cv2.MORPH_CLOSE, kernel)
        mascara = cv2.morphologyEx(mascara, cv2.MORPH_OPEN, longo)
        _, _, stats, _ = cv2.connectedComponentsWithStats(mascara)
        longas = [(int(x), int(x+largura-1)) for x, _, largura, _, _ in stats[1:]
                  if largura > w * 0.65]
        if len(longas) == 1:
            extremidades.append(longas[0])
    minimo = max(2, int(np.ceil(0.75 * len(ys))))
    if len(extremidades) < minimo:
        return xs
    esquerda, direita = np.median(extremidades, axis=0)
    consistentes = sum(abs(a-esquerda) <= tolerancia and abs(b-direita) <= tolerancia
                       for a,b in extremidades)
    if consistentes < minimo:
        return xs
    dentro = [x for x in xs if esquerda-tolerancia <= x <= direita+tolerancia]
    # Verifica que as duas bordas da grade existem na máscara vertical.
    # Se houver uma divisória extra dentro da grade, preserva a ambiguidade.
    if (len(dentro) == 3 and _duas_colunas(dentro, w)
            and abs(dentro[0]-esquerda) <= tolerancia
            and abs(dentro[-1]-direita) <= tolerancia):
        return dentro
    return xs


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


def _pontos_linha(rotulos, y, indice):
    # _horizontais aceita componentes com altura < 2,5% da página.
    # A faixa contém todos os pixels do componente, na mesma ordem original.
    h = rotulos.shape[0]
    raio = int(np.ceil(h * 0.025)) + 1
    inicio = max(0, y - raio)
    fim = min(h, y + raio + 1)
    yy, xx = np.where(rotulos[inicio:fim] == indice)
    return yy + inicio, xx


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
            yy, xx = _pontos_linha(rotulos, y, indice)
            vx, vy, _, _ = cv2.fitLine(
                np.column_stack((xx, yy)).astype(np.float32),
                cv2.DIST_L2, 0, 0.01, 0.01
            ).ravel()
            angulos.append(np.degrees(np.arctan(float(vy) / float(vx))))
    angulo = float(np.median(angulos))
    del rotulos
    matriz = cv2.getRotationMatrix2D((w / 2, h / 2), angulo, 1)
    alinhada = cv2.warpAffine(imagem, matriz, (w, h), borderValue=(255, 255, 255))

    binaria = _binarizar(alinhada)
    linhas, _ = _horizontais(binaria)
    ys = _grupo_linhas(linhas, h, binaria)
    topo, base = ys[0], ys[-1]
    xs = _divisorias(binaria, ys)
    if len(xs) != 3 or min(np.diff(xs)) < w * 0.2:
        raise TabelaAmbiguaError(f'Esperadas 3 divisorias verticais; encontradas {len(xs)}.')
    esquerda, meio, direita = xs
    alunos = []
    for i, (y1, y2) in enumerate(zip(ys, ys[1:]), 1):
        alunos.append({'linha': i,
                       'nome': (esquerda, y1, meio, y2),
                       'assinatura': (meio, y1, direita, y2)})
    return {'imagem': alinhada, 'alunos': alunos,
            'tabela': (esquerda, topo, direita, base), 'angulo': angulo}


def _candidatos_recuperacao(binaria, linhas):
    """Usa somente divisorias observadas, sem inventar linhas de alunos."""
    h, w = binaria.shape
    ys = [y for y, _ in linhas]
    ds = np.diff(ys)
    passos = ds[(ds > h * 0.008) & (ds < h * 0.035)]
    if not len(passos):
        return []
    passo = float(np.median(passos))
    grupos = [[ys[0]]]
    for a, b in zip(ys, ys[1:]):
        if 0.7 * passo <= b - a <= 1.3 * passo:
            grupos[-1].append(b)
        else:
            grupos.append([b])
    candidatos = []
    for g in grupos:
        if len(g) < 2:
            continue
        xs = _divisorias(binaria, g)
        if not _duas_colunas(xs, w):
            continue
        i = ys.index(g[0])
        anterior = ys[i-1] if i else None
        tem_cabecalho = _cabecalho_compativel(binaria, ys, g, xs, passo)
        # A grade deve ter um cabecalho plausivel ou ao menos 3 linhas.
        if len(g) < 4 and not tem_cabecalho:
            continue
        continuacao = _continuacao_suspeita(binaria, ys, g, xs, passo)
        candidatos.append(dict(ys=g, xs=xs, anterior=anterior,
                               cabecalho=tem_cabecalho, continuacao=continuacao))
    return candidatos


def recuperar_tabela(imagem, ler_cabecalhos=None):
    """Modo excepcional: tenta varias mascaras e processa a grade mais plausivel.

    O chamador deve marcar o resultado como estimado. Nunca descarta a pagina
    nem cria linhas artificiais. Se nao houver grade utilizavel, informa erro.
    ler_cabecalhos recebe recortes RGB e retorna pares (texto, confianca).
    """
    import unicodedata
    h, w = imagem.shape[:2]
    binaria = _binarizar(imagem)
    linhas, rotulos = _horizontais(binaria, 0.012)
    angulos = []
    for y, indice in linhas:
        yy, xx = _pontos_linha(rotulos, y, indice)
        if len(xx) < 2:
            continue
        vx, vy, _, _ = cv2.fitLine(np.column_stack((xx, yy)).astype(np.float32),
                                    cv2.DIST_L2, 0, 0.01, 0.01).ravel()
        if abs(float(vx)) > 1e-6:
            angulos.append(np.degrees(np.arctan(float(vy)/float(vx))))
    angulo = float(np.median(angulos)) if angulos else 0.0
    del rotulos
    matriz = cv2.getRotationMatrix2D((w/2, h/2), angulo, 1)
    alinhada = cv2.warpAffine(imagem, matriz, (w, h), borderValue=(255,255,255))
    binaria = _binarizar(alinhada)
    candidatos = []
    for fechamento in (0.004, 0.008, 0.012, 0.02, 0.03):
        linhas, _ = _horizontais(binaria, fechamento)
        for c in _candidatos_recuperacao(binaria, linhas):
            # Deduplicar a mesma grade encontrada com mascaras diferentes.
            if any(len(c['ys']) == len(d['ys']) and
                   max(abs(a-b) for a,b in zip(c['ys'],d['ys'])) <= 4 and
                   max(abs(a-b) for a,b in zip(c['xs'],d['xs'])) <= 4
                   for d in candidatos):
                continue
            c['fechamento'] = fechamento
            candidatos.append(c)
    if not candidatos:
        raise ValueError('A recuperação não encontrou uma grade utilizável nesta página. Nenhuma página foi descartada; envie uma digitalização mais nítida.')
    # A leitura dos titulos favorece a lista de alunos, nao as tabelas do topo.
    def normalizar(t):
        return ''.join(x for x in unicodedata.normalize('NFKD', str(t).upper()) if x.isalpha() and not unicodedata.combining(x))
    imagens, indices = [], []
    for i,c in enumerate(candidatos):
        c['titulos'] = 0
        a, b, d = c['xs']; y = c['anterior']; z = c['ys'][0]
        if c['cabecalho'] and y is not None and z-y > 10:
            imagens.extend([alinhada[y+3:z-3,a+4:b-4], alinhada[y+3:z-3,b+4:d-4]])
            indices.append(i)
    if imagens and ler_cabecalhos is not None:
        leituras = list(ler_cabecalhos(imagens))
        if len(leituras) != len(imagens):
            raise ValueError('Quantidade inesperada de leituras dos cabeçalhos.')
        for j,i in enumerate(indices):
            (t1,s1),(t2,s2) = leituras[2*j:2*j+2]
            candidatos[i]['titulos'] = int(normalizar(t1) in ('ALUNO','ALUNOS') and s1 >= 75) + int(normalizar(t2) in ('ASSINATURA','ASSINATURAS') and s2 >= 75)
    # Prioriza titulos, estrutura, grade completa e maior numero de linhas.
    # Empates residuais usam a posicao; toda recuperacao fica sinalizada.
    escolhido = max(candidatos, key=lambda c: (c['titulos'], c['cabecalho'],
                      not c['continuacao'], len(c['ys']), -c['ys'][0], -c['fechamento']))
    ys = escolhido['ys']; esquerda, meio, direita = escolhido['xs']
    alunos = [{'linha': i, 'nome': (esquerda,y1,meio,y2), 'assinatura': (meio,y1,direita,y2)}
              for i,(y1,y2) in enumerate(zip(ys,ys[1:]),1)]
    return dict(imagem=alinhada, alunos=alunos, tabela=(esquerda,ys[0],direita,ys[-1]),
                angulo=angulo, recuperacao={'linhas':len(alunos),'candidatas':len(candidatos),
                'titulos_confirmados':escolhido['titulos'], 'possivel_continuacao':bool(escolhido['continuacao'])})
