"""Dois modelos financeiros Educacional Web; ausência de pagamento não é dívida."""
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
from servicos.comparador_nomes import normalizar_nome, nome_valido

PENDENTES = 'PENDENTES'
SEM_PENDENCIAS = 'SEM_PENDENCIAS'


def _texto(v):
    if v is None:
        return ''
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _valor_pago(v):
    if not v:
        return None
    s = v.replace('R$', '').strip()
    if ',' in s:
        s = s.replace('.', '').replace(',', '.')
    try:
        d = Decimal(s)
        if not d.is_finite() or d < 0:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        raise ValueError('Total Pago inválido.') from None
    return str(d)


def extrair_relatorio(linhas):
    cab = None
    modo = None
    registros = []
    total = None
    matriculas = set()
    preambulo = []
    for numero, linha in enumerate(linhas, 1):
        valores = [_texto(v) for v in linha]
        campos = [normalizar_nome(v).upper() for v in valores]
        if not any(valores):
            continue
        if cab is None:
            mat = next((x for x in ('NO MATRICULA', 'Nº MATRICULA', 'N° MATRICULA') if x in campos), None)
            parc = next((x for x in ('NO PARCELAS', 'Nº PARCELAS', 'N° PARCELAS') if x in campos), None)
            if 'ALUNO' in campos and mat and (parc or 'TOTAL PAGO' in campos):
                if parc and 'TOTAL PAGO' in campos:
                    raise ValueError('Cabeçalho financeiro ambíguo: contém Nº Parcelas e Total Pago.')
                modo = PENDENTES if parc else SEM_PENDENCIAS
                labels = ('ALUNO', mat, parc or 'TOTAL PAGO')
                if any(campos.count(x) != 1 for x in labels):
                    raise ValueError('Cabeçalho financeiro duplicado.')
                cab = tuple(campos.index(x) for x in labels)
                continue
            preambulo.extend(v for v in valores if v)
            continue
        if total is not None:
            raise ValueError('Conteúdo inesperado após a totalização.')
        rodape = next((m for c in campos if (m := re.fullmatch(r'TOTAL DE REGISTROS\s*:\s*(\d+)', c))), None)
        if rodape:
            total = int(rodape.group(1))
            continue
        if max(cab) >= len(valores):
            raise ValueError(f'Linha {numero}: registro incompleto.')
        nome, matricula, valor = (valores[i] for i in cab)
        chave = normalizar_nome(nome)
        if not nome_valido(chave) or not matricula:
            raise ValueError(f'Linha {numero}: nome ou matrícula inválido.')
        if matricula in matriculas:
            raise ValueError(f'Linha {numero}: matrícula duplicada.')
        matriculas.add(matricula)
        r = {'nome': nome, 'matricula': matricula}
        if modo == PENDENTES:
            try:
                q = Decimal(valor.replace(',', '.'))
                if not q.is_finite() or q < 1 or q != q.to_integral_value():
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                raise ValueError(f'Linha {numero}: quantidade de parcelas inválida.') from None
            r['parcelas'] = int(q)
        else:
            try:
                r['total_pago'] = _valor_pago(valor)
            except ValueError as e:
                raise ValueError(f'Linha {numero}: {e}') from None
        registros.append(r)
    if cab is None:
        raise ValueError('Cabeçalho não reconhecido. Esperado Aluno, Nº Matrícula e Nº Parcelas ou Total Pago.')
    if total is None or total != len(registros):
        raise ValueError(f'Totalização financeira não confere: {len(registros)} linhas lidas; total informado: {total}.')
    contagem = Counter(normalizar_nome(r['nome']) for r in registros)
    homonimos = sorted(n for n,c in contagem.items() if c > 1)
    filtro = ' '.join(normalizar_nome(s) for s in preambulo)
    # O cabeçalho Total Pago, sozinho, não comprova ausência de pendências.
    if modo == SEM_PENDENCIAS and not re.search(r'EXIBIR\s*:\s*TODOS OS SEM PARCELAS PENDENTES\b', filtro):
        raise ValueError('Relatório Total Pago sem filtro explícito "Todos os sem parcelas pendentes". Não é possível validar a situação financeira.')
    if modo == PENDENTES and ('SEM PARCELAS PENDENTES' in filtro or homonimos):
        raise ValueError('Relatório de pendentes com filtro incompatível ou possível homônimo.')
    unidade = next((s.strip() for s in preambulo if normalizar_nome(s).endswith('DIGITAL COLLEGE')), None)
    periodo = None
    m = re.search(r'PERIODO ENTRE\s*:\s*(\d{2}/\d{2}/\d{4})\s+E\s+(\d{2}/\d{2}/\d{4})', filtro)
    if m:
        periodo = tuple(datetime.strptime(x, '%d/%m/%Y').date().isoformat() for x in m.groups())
        if periodo[0] > periodo[1]:
            raise ValueError('Período financeiro inválido.')
    return {'modelo': modo, 'registros': registros, 'total': total,
            'homonimos': homonimos, 'unidade': unidade, 'periodo': periodo}


def extrair_registros(linhas):
    """API antiga: exclusivamente lista de pendências, para evitar inversão."""
    rel = extrair_relatorio(linhas)
    if rel['modelo'] != PENDENTES:
        raise ValueError('Use ler_relatorio_financeiro para relatório de alunos sem pendências.')
    return rel['registros']


def ler_relatorio_financeiro(caminho):
    import xlrd
    caminho = Path(caminho)
    if caminho.suffix.lower() != '.xls':
        raise ValueError('Envie o relatório original no formato .xls.')
    livro = xlrd.open_workbook(str(caminho), on_demand=True)
    try:
        if livro.nsheets != 1:
            raise ValueError('Esperada uma única aba no relatório financeiro.')
        aba = livro.sheet_by_index(0)
        return extrair_relatorio(aba.row_values(i) for i in range(aba.nrows))
    finally:
        livro.release_resources()


def ler_inadimplentes(caminho):
    """Mantém compatibilidade com os testes antigos, sem inverter listas."""
    rel = ler_relatorio_financeiro(caminho)
    if rel['modelo'] != PENDENTES:
        raise ValueError('Este relatório é de alunos sem pendências, não de inadimplentes.')
    return rel['registros']


def aplicar_sem_pendencias(resultado, relatorio):
    """Recebe a seleção acadêmica; só mantém correspondências exatas únicas."""
    if relatorio['modelo'] != SEM_PENDENCIAS:
        raise ValueError('Modelo financeiro incompatível com esta regra.')
    contagem = Counter(normalizar_nome(r['nome']) for r in relatorio['registros'])
    saida = []
    for aluno in resultado:
        r = dict(aluno)
        if r['selecionado']:
            chave = normalizar_nome(r['nome'])
            n = contagem[chave]
            if n == 1:
                r.update(situacao_financeira='NOME ENCONTRADO SEM PENDENCIAS', situacao_selecao='SELECIONADO APOS CONFERENCIA', motivo_financeiro='Nome único no relatório de alunos sem parcelas pendentes.')
            elif n > 1:
                r.update(selecionado=False,situacao_financeira='REVISAR IDENTIDADE',situacao_selecao='REVISAR FINANCEIRO',motivo_financeiro='Nome associado a mais de uma matrícula no relatório financeiro.')
            else:
                r.update(selecionado=False,situacao_financeira='NAO CONFIRMADA',situacao_selecao='FINANCEIRO NAO CONFIRMADO',motivo_financeiro='Nome não encontrado de forma exata no relatório de alunos sem pendências. Não comprova inadimplência.')
        else:
            r['situacao_financeira'] = 'NAO APLICAVEL'
        saida.append(r)
    return saida
