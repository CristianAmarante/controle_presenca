"""Integra os modulos existentes, sem gravar relatorios automaticamente."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import re

from processamento.leitor_pdf import ler_pdf, iterar_pdf
from processamento.detector_tabela import detectar_tabela, TabelaAmbiguaError, recuperar_tabela
from processamento.preprocessamento import preprocessar_tabela
from processamento.ocr_paddle import reconhecer_nomes, ler_recortes, _bgr
from processamento.detector_assinaturas import detectar_assinaturas
from processamento.anotacoes import detectar_anotacoes


def identificar_aula(nome, turma):
    m = re.fullmatch(re.escape(turma) + r'\s+(\d{2}\.\d{2}\.\d{4})(?:\s*\(\d+\))?', Path(nome).stem, re.I)
    if not m or Path(nome).suffix.lower() != '.pdf':
        raise ValueError(f'Nome fora do padrao da turma: {nome}')
    return datetime.strptime(m[1], '%d.%m.%Y').date().isoformat()


def _indexar(items):
    d = {r['linha']: r for r in items}
    if len(d) != len(items):
        raise ValueError('Linhas duplicadas no processamento.')
    return d


def processar_presencas(arquivos, turma, progresso=None, *, recuperar_ambiguas=False, paginas_recuperadas=None, manter_recortes=True):
    """arquivos: lista de pares (nome, bytes). Retorna registros, aulas, recortes."""
    if not arquivos or not turma.strip():
        raise ValueError('Informe a turma e pelo menos um PDF.')
    if recuperar_ambiguas and paginas_recuperadas is None:
        raise ValueError("Informe a lista de páginas recuperadas para registrar a análise excepcional.")
    aulas, hashes, registros, recortes = set(), set(), [], {}
    entradas = []
    for nome, dados in arquivos:
        aula = identificar_aula(nome, turma.strip())
        digest = hashlib.sha256(dados).hexdigest()
        if aula in aulas or digest in hashes:
            raise ValueError(f'Possivel duplicidade ou duas aulas no mesmo dia: {nome}')
        aulas.add(aula)
        hashes.add(digest)
        entradas.append((nome, dados, aula))
    with TemporaryDirectory(prefix='presenca_') as pasta:
        for i, (nome, dados, aula) in enumerate(entradas, 1):
            caminho = Path(pasta) / f'{i}.pdf'
            caminho.write_bytes(dados)
            imagens = ler_pdf(caminho) if manter_recortes else iterar_pdf(caminho)
            pagina = 0
            for pagina, imagem in enumerate(imagens, 1):
                recuperada = False
                try:
                    tabela = detectar_tabela(imagem)
                except TabelaAmbiguaError as exc:
                    if not recuperar_ambiguas:
                        raise TabelaAmbiguaError(f'Arquivo "{nome}", pagina {pagina}: {exc}') from exc
                    try:
                        tabela = recuperar_tabela(imagem, lambda imgs: ler_recortes([_bgr(img) for img in imgs]))
                    except Exception as erro:
                        raise ValueError(f'Arquivo "{nome}", pagina {pagina}: recuperação falhou: {erro}') from erro
                    recuperada = True
                    paginas_recuperadas.append({"arquivo": nome, "pagina": pagina, "aula": aula,
                                               "motivo": str(exc), **tabela["recuperacao"]})
                except ValueError as exc:
                    raise ValueError(f'Arquivo "{nome}", pagina {pagina}: {exc}') from exc
                try:
                    celulas = preprocessar_tabela(tabela)
                except ValueError as exc:
                    raise ValueError(f'Arquivo "{nome}", pagina {pagina}: {exc}') from exc
                nomes = _indexar(reconhecer_nomes(celulas))
                assinaturas = _indexar(detectar_assinaturas(celulas))
                anotacoes = _indexar(detectar_anotacoes(celulas))
                linhas = _indexar(celulas)
                if not linhas or nomes.keys() != linhas.keys() or assinaturas.keys() != linhas.keys() or anotacoes.keys() != linhas.keys():
                    raise ValueError(f'Divergencia de linhas: {nome}, pagina {pagina}')
                for linha in sorted(linhas):
                    n, s, c = nomes[linha], assinaturas[linha], linhas[linha]
                    chave = f'{aula}:{pagina}:{linha}'
                    registros.append({'id_registro': chave, 'turma': turma, 'aula': aula,
                        'arquivo': nome, 'pagina': pagina, 'linha': linha,
                        'numero_impresso': n['numero_impresso'], 'nome': n['nome'],
                        'texto_ocr': n['texto_ocr'], 'confianca': n['confianca'],
                        'revisao_ocr': n['revisao'], 'motivo_ocr': n['motivo'],
                        'status': s['status'], 'motivo_assinatura': s['motivo'],
                        'tabela_recuperada': recuperada, 'revisao_humana': False, **{k: v for k, v in anotacoes[linha].items() if k != 'linha'}})
                    if manter_recortes:
                        recortes[chave] = {k: c[k] for k in ('nome_original', 'assinatura_original', 'assinatura_tratada')}
                # Não mantenha arrays da página anterior durante a próxima leitura.
                del tabela, celulas, linhas, c, imagem
            if not pagina:
                raise ValueError(f'PDF sem paginas: {nome}')
            if progresso:
                progresso(i, len(entradas))
    if not registros:
        raise ValueError("Nenhuma pagina de presenca foi analisada com sucesso. Nao ha resultados nem certificados disponiveis.")
    return registros, sorted({r["aula"] for r in registros}), recortes
