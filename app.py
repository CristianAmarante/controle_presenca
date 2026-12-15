from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
import hashlib
from time import perf_counter
import pandas as pd
import streamlit as st
from servicos.processar_presencas import processar_presencas, identificar_aula
from processamento.detector_tabela import TabelaAmbiguaError
from servicos.automacao import consolidar_automatico
from servicos.leitor_inadimplentes import ler_relatorio_financeiro, aplicar_sem_pendencias, PENDENTES, SEM_PENDENCIAS
from servicos.certificados import gerar_certificados, periodo_certificado

st.set_page_config(page_title='Controle de presença', page_icon='📋', layout='wide')


def motivo(r):
    if r['selecionado']: return 'Selecionado'
    if r['situacao_selecao'] == 'ANALISE ESTIMADA': return 'Frequência integral detectada — tabela recuperada, resultado estimado'
    if r['situacao'] == 'MATRICULA TRANCADA': return 'Anotação de trancamento identificada'
    if r.get('suspeita_trancamento'): return 'Possível matrícula trancada (não confirmada)'
    if r['situacao_selecao'] == 'FINANCEIRO NAO VALIDADO': return 'Frequência integral; arquivo financeiro não validado'
    if r['situacao_selecao'] == 'FINANCEIRO NAO CONFIRMADO': return 'Não consta na lista de alunos sem parcelas pendentes'
    if r['situacao_selecao'] == 'EXCLUIDO POR INADIMPLENCIA': return 'Nome consta na lista financeira'
    if r['situacao_selecao'] in ('REVISAR FINANCEIRO','REVISAR IDENTIDADE'): return 'Identidade ou nome financeiro inconclusivo'
    if r['faltas']: return 'Falta detectada'
    if r.get('revisar') and r.get('nao_listado'): return 'Nome ou assinatura inconclusivo'
    if r['nao_listado']: return 'Não consta em todas as fichas'
    return 'Nome ou assinatura inconclusivo'


def tabela(rows):
    return pd.DataFrame([{'Aluno':r['nome'], 'Presenças':f"{r['presentes']} de {r['aulas']}",
        'Faltas detectadas':r['faltas'], 'Resultado':motivo(r)} for r in rows], columns=['Aluno','Presenças','Faltas detectadas','Resultado'])


def seguro(v):
    return "'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v


def excel(registros,resultado,paginas_recuperadas=()):
    buf = BytesIO()
    with pd.ExcelWriter(buf,engine='openpyxl') as w:
        if paginas_recuperadas:
            pd.DataFrame([{'Aviso':'ANÁLISE ESTIMADA: páginas processadas com recuperação alternativa. A grade escolhida pode não corresponder à lista completa. Não comprova 100% no período.'}]).to_excel(w,sheet_name='Aviso',index=False)
            df_rec = pd.DataFrame(paginas_recuperadas)
            for c in df_rec.columns: df_rec[c]=df_rec[c].map(seguro)
            df_rec.to_excel(w,sheet_name='Paginas recuperadas',index=False)
        if paginas_recuperadas:
            df_est=tabela([r for r in resultado if r.get('candidato_estimado')])
            for c in df_est.columns: df_est[c]=df_est[c].map(seguro)
            df_est.to_excel(w,sheet_name='Candidatos estimados',index=False)
        for nome,df in [('Selecionados',tabela([r for r in resultado if r['selecionado']])),
                        ('Todos os alunos',tabela(resultado)),('Detalhes',pd.DataFrame(resultado)),('Registros',pd.DataFrame(registros))]:
            for c in df.columns: df[c]=df[c].map(seguro)
            df.to_excel(w,sheet_name=nome,index=False)
            ws=w.sheets[nome]; ws.freeze_panes='A2'; ws.auto_filter.ref=ws.dimensions
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width=min(70,max(15,max(len(str(c.value or '')) for c in col)+2))
    return buf.getvalue()


st.title('Controle de presença')
st.caption('Envie os documentos e obtenha a lista de alunos com presença em todas as aulas. OCR: PP-OCRv6 Medium.')
with st.sidebar:
    st.header('1. Documentos')
    turma=st.text_input('Código da turma',placeholder='FS40').strip().upper()
    pdfs=st.file_uploader('Fichas de presença (.pdf)',type=['pdf'],accept_multiple_files=True)
    st.caption('Exemplo: FS40 06.10.2026 (1).pdf. Envie todas as fichas do período.')
    fin=st.file_uploader('Relatório financeiro (.xls) — opcional',type=['xls'])
    st.caption('Aceita a lista de parcelas pendentes ou a lista de alunos sem parcelas pendentes (Total Pago).')
    st.caption('Sem o Excel, a seleção considera apenas a presença. Use o relatório financeiro do período correto.')
    iniciar=st.button('Processar documentos',type='primary')
    if st.button('Limpar resultados'):
        st.session_state.pop('auto_resultado',None)
        st.session_state.pop('tabela_ambigua',None)
        st.session_state.pop('auto_academico',None)
        st.session_state.pop('auto_certificados',None)
        st.session_state.pop('auto_excel',None)
        st.session_state.pop('tempo_analise',None)
        st.session_state.pop('certificado_excepcional',None)
    st.caption('Uso institucional autorizado. Processamento no servidor da aplicação; resultados ficam na sessão.')

# Vincula o resultado aos documentos atuais, evitando exportacao desatualizada.
chave=(turma,tuple(sorted((a.name,hashlib.sha256(a.getvalue()).hexdigest()) for a in pdfs)),
       (fin.name,hashlib.sha256(fin.getvalue()).hexdigest()) if fin is not None else None, 'financeiro_v13')
# Retém somente o lote corrente; dados pessoais nunca entram em cache global.
for _k in ('auto_resultado','auto_certificados','auto_excel'):
    _v = st.session_state.get(_k)
    if _v and _v[0] != chave:
        st.session_state.pop(_k, None)
if st.session_state.get('auto_academico') and st.session_state['auto_academico'][0] != chave[:2]:
    st.session_state.pop('auto_academico', None)
pendente=st.session_state.get('tabela_ambigua')
if pendente and pendente[0]!=chave:
    st.session_state.pop('tabela_ambigua',None)
    pendente=None
continuar=False
if pendente and not iniciar:
    st.warning('Não foi possível identificar uma tabela com segurança: '+pendente[1])
    st.info('Ao continuar, o sistema tentará recuperar a tabela da própria página e analisar seus alunos. Nenhuma página será descartada. Se a recuperação funcionar, o resultado será estimado e a emissão excepcional continuará disponível.')
    continuar=st.button('Continuar processamento mesmo assim',type='primary',key='recuperar_ambiguas')
if iniciar or continuar:
    st.session_state.pop('tabela_ambigua',None)
    st.session_state.pop('certificado_excepcional',None)
    st.session_state.pop('auto_resultado',None)
    st.session_state.pop('auto_certificados',None)
    st.session_state.pop('auto_excel',None)
    st.session_state.pop('tempo_analise',None)
    if not turma or not pdfs:
        st.warning('Informe a turma e envie pelo menos uma ficha de presença.')
    else:
        barra=st.progress(0,text='Analisando documentos…')
        inicio_analise=perf_counter()
        try:
            # Reusa o processamento academico quando apenas o financeiro muda.
            cache=st.session_state.get('auto_academico')
            recuperadas=[]
            todas_aulas=sorted({identificar_aula(a.name,turma) for a in pdfs})
            if cache and cache[0]==chave[:2] and not continuar:
                registros,aulas=cache[1:]
            else:
                registros,aulas,_=processar_presencas([(a.name,a.getvalue()) for a in pdfs],turma,lambda i,n:barra.progress(i/n,text=f'Fichas analisadas: {i} de {n}'), recuperar_ambiguas=continuar,paginas_recuperadas=recuperadas, manter_recortes=False)
                if not recuperadas:
                    st.session_state['auto_academico']=(chave[:2],registros,aulas)
            registros_brutos=registros
            # Preserva o processamento acadêmico mesmo que o Excel seja inválido.
            registros,academico=consolidar_automatico(registros,aulas,None)
            resultado=academico
            financeiro={'modelo':None,'total':None,'erro':None}
            if fin is not None:
                try:
                    with TemporaryDirectory(prefix='financeiro_') as pasta:
                        p=Path(pasta)/'relatorio.xls'; p.write_bytes(fin.getvalue())
                        rel=ler_relatorio_financeiro(p)
                    financeiro={k:rel[k] for k in ('modelo','total','unidade','periodo')}
                    financeiro['erro']=None
                    if rel['modelo']==SEM_PENDENCIAS:
                        if rel['periodo'] and not all(rel['periodo'][0] <= a <= rel['periodo'][1] for a in todas_aulas):
                            raise ValueError('As datas das fichas estão fora do período informado no relatório financeiro.')
                        resultado=aplicar_sem_pendencias(academico,rel)
                    else:
                        registros,resultado=consolidar_automatico(registros_brutos,aulas,[r['nome'] for r in rel['registros']])
                except Exception as e:
                    financeiro['erro']=str(e)
                    resultado=[dict(r, selecionado=False, situacao_financeira='NAO VALIDADA', situacao_selecao='FINANCEIRO NAO VALIDADO', motivo_financeiro='Relatório financeiro não validado.') if r['selecionado'] else dict(r) for r in academico]
            if recuperadas:
                # Recuperação alternativa não equivale a confirmação da grade.
                resultado=[dict(r, selecionado=False, candidato_estimado=bool(r['selecionado']),
                    situacao_selecao='ANALISE ESTIMADA' if r['selecionado'] else r['situacao_selecao'],
                    analise_estimada=True) for r in resultado]
            st.session_state['auto_resultado']=(chave,registros,aulas,resultado,financeiro,recuperadas,todas_aulas)
            st.session_state['tempo_analise']=perf_counter()-inicio_analise
        except TabelaAmbiguaError as e:
            if continuar:
                st.error(f'Não foi possível recuperar a tabela: {e}. Nenhuma página foi ignorada.')
            else:
                st.session_state['tabela_ambigua']=(chave,str(e))
                st.rerun()
        except Exception as e:
            st.error(f'Não foi possível concluir o processamento: {e}')
        finally:
            barra.empty()

lote=st.session_state.get('auto_resultado')
if not lote or lote[0]!=chave:
    st.session_state.pop('certificado_excepcional',None)
    st.subheader('Como começar')
    st.info('Informe a turma, envie as fichas e clique em Processar documentos. Se quiser, envie também a lista financeira.')
    st.stop()
_,registros,aulas,resultado,financeiro,recuperadas,todas_aulas=lote
selecionados=[r for r in resultado if r['selecionado']]
trancados=[r for r in resultado if r['situacao']=='MATRICULA TRANCADA']
inconclusivos=[r for r in resultado if not r['selecionado'] and motivo(r) in ('Nome ou assinatura inconclusivo','Não consta em todas as fichas','Identidade ou nome financeiro inconclusivo','Possível matrícula trancada (não confirmada)')]
excluidos=[r for r in resultado if r['situacao_selecao']=='EXCLUIDO POR INADIMPLENCIA']
st.subheader('2. Resultado da análise automática')
st.caption(f'Turma {turma} · {len(aulas)} de {len(todas_aulas)} data(s) processada(s) · {todas_aulas[0]} a {todas_aulas[-1]}')
if recuperadas:
    st.warning(f'ANÁLISE ESTIMADA: {len(recuperadas)} página(s) processada(s) com recuperação alternativa. Nenhuma página foi descartada. A tabela recuperada pode conter erros de recorte ou omitir linhas. Certificados automáticos não serão emitidos.')
    st.dataframe(pd.DataFrame(recuperadas).rename(columns={'arquivo':'Arquivo','pagina':'Página','aula':'Data','motivo':'Motivo','linhas':'Linhas processadas','candidatas':'Grades candidatas','titulos_confirmados':'Títulos reconhecidos','possivel_continuacao':'Possível continuação'}),hide_index=True,use_container_width=True)
a,b,c,d=st.columns(4)
a.metric('Alunos identificados',len(resultado)); b.metric('Selecionados',len(selecionados)); c.metric('Trancamentos identificados',len(trancados)); d.metric('Não conclusivos',len(inconclusivos))
if financeiro['erro']:
    st.error('A frequência foi analisada, mas a conferência financeira não foi concluída: '+financeiro['erro'])
    st.info('O relatório acadêmico está disponível. A seleção final e os certificados estão bloqueados enquanto o filtro financeiro solicitado não for validado.')
    candidatos=[r for r in resultado if r['situacao_selecao']=='FINANCEIRO NAO VALIDADO']
    st.markdown('### Candidatos com 100% de presença (sem validação financeira)')
    if candidatos: st.dataframe(tabela(candidatos),hide_index=True,use_container_width=True)
    else: st.info('Nenhum candidato acadêmico sem alertas.')
elif financeiro['modelo'] is None:
    st.info('Filtro financeiro não aplicado. Resultado baseado somente nas fichas.')
elif financeiro['modelo']==SEM_PENDENCIAS:
    st.info(f"Modelo identificado: alunos sem parcelas pendentes — {financeiro['total']} registros. Somente os candidatos com nome único encontrado foram mantidos. Nome ausente não comprova inadimplência.")
else:
    st.info(f"Modelo identificado: parcelas pendentes — {financeiro['total']} registros; {len(excluidos)} candidatos encontrados na lista. Ausência do nome não comprova quitação.")
if financeiro.get('unidade'):
    st.caption('Unidade do relatório financeiro: '+financeiro['unidade'])
if financeiro.get('periodo'):
    st.caption('Período financeiro: '+' a '.join(financeiro['periodo']))
if inconclusivos: st.warning('Registros que o sistema não conseguiu interpretar ficaram fora da seleção. Não é necessário corrigir para baixar o relatório.')
st.markdown('### Alunos selecionados')
st.write('Presença detectada em todas as fichas enviadas, sem pendências de identificação e conforme o filtro escolhido.')
if selecionados: st.dataframe(tabela(selecionados),hide_index=True,use_container_width=True)
elif recuperadas:
    st.info('Seleção automática indisponível: análise estimada. Confira abaixo os candidatos identificados pela análise.')
    estimados=[r for r in resultado if r.get('candidato_estimado')]
    if estimados:
        st.markdown('#### Candidatos com presença integral detectada')
        st.dataframe(tabela(estimados),hide_index=True,use_container_width=True)
else: st.info('Seleção final indisponível enquanto o relatório financeiro não for validado.' if financeiro['erro'] else 'Nenhum aluno atendeu aos critérios automáticos.')
# O Excel é serializado apenas uma vez por análise, não a cada clique.
cache_excel = st.session_state.get('auto_excel')
if not cache_excel or cache_excel[0] != chave:
    cache_excel = (chave, excel(registros,resultado,recuperadas))
    st.session_state['auto_excel'] = cache_excel
st.download_button('Baixar relatório Excel',cache_excel[1],file_name=f'frequencia_{turma}{"_ESTIMADO" if recuperadas else ""}.xlsx',mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',type='primary',on_click='ignore')
if 'tempo_analise' in st.session_state:
    st.caption(f"Tempo de análise: {st.session_state['tempo_analise']:.1f} s (sem exportação).")
st.markdown('### Certificados Aluno Nota 10')
mes_cert, ano_cert = periodo_certificado(todas_aulas)
st.caption(f'Mês de referência: {mes_cert.capitalize()} de {ano_cert} · Sede Sul')
if len({a[:7] for a in todas_aulas}) > 1:
    st.warning('As fichas abrangem mais de um mês. O certificado usa o mês da ficha mais recente. Para premiar um único mês, envie apenas as fichas daquele período.')
unidade_cert_incompativel = bool(financeiro.get('unidade') and 'SUL' not in financeiro['unidade'].upper())
if unidade_cert_incompativel and not financeiro['erro']:
    st.warning('O relatório financeiro é de outra unidade. O template atual diz Sede Sul; a emissão de certificados está bloqueada para evitar certificados com unidade incorreta.')
if financeiro['erro'] or unidade_cert_incompativel or recuperadas or not selecionados:
    st.session_state.pop('auto_certificados',None)
    st.info('Certificados bloqueados: relatório financeiro não validado.' if financeiro['erro'] else 'Certificados indisponíveis: template da unidade incompatível.' if unidade_cert_incompativel else 'Certificados automáticos bloqueados: análise estimada.' if recuperadas else 'Nenhum certificado gerado, pois não há alunos selecionados.')
else:
    try:
        cache_cert = st.session_state.get('auto_certificados')
        if not cache_cert or cache_cert[0] != chave:
            with st.spinner('Preparando certificados...'):
                pacote = gerar_certificados(resultado,aulas)
            st.session_state['auto_certificados'] = (chave,pacote)
        else:
            pacote = cache_cert[1]
        st.success(f"{len(pacote['arquivos'])} certificado(s) pronto(s).")
        st.download_button('Baixar todos os certificados (ZIP)',pacote['zip'],
                           file_name=f'certificados_{turma}_{mes_cert}_{ano_cert}.zip',
                           mime='application/zip',type='primary',key='baixar_certificados_zip',on_click='ignore')
        # Um download individual de cada vez, sem registrar dezenas de botões
        # e payloads binários no servidor.
        itens = pacote['arquivos']
        escolhido = st.selectbox('Baixar certificado individual', range(len(itens)),
                                  index=None, format_func=lambda i: itens[i]['nome'],
                                  placeholder='Escolha o aluno', key='certificado_individual_v13')
        if escolhido is not None:
            item = itens[escolhido]
            st.download_button('Baixar PDF',item['pdf'],file_name=item['arquivo'],
                               mime='application/pdf',key='certificado_individual_download',on_click='ignore')
    except Exception as e:
        st.session_state.pop('auto_certificados',None)
        st.error(f'Não foi possível gerar os certificados: {e}. O relatório de frequência continua disponível.')
# Emissão por exceção: seção fixa, sem justificativa nem motivos.
st.markdown('### Emitir certificado por exceção')
st.caption('Escolha um aluno não selecionado. Utilize somente para emissões autorizadas. A frequência e a seleção automática não serão modificadas.')
nao_selecionados = sorted(
    (i for i, r in enumerate(resultado) if not r['selecionado']),
    key=lambda i: resultado[i]['nome'].casefold()
)
if financeiro['erro'] or unidade_cert_incompativel:
    st.session_state.pop('certificado_excepcional', None)
    st.warning('Emissão excepcional indisponível: valide o relatório financeiro ou utilize um template compatível com a unidade.')
elif not nao_selecionados:
    st.session_state.pop('certificado_excepcional', None)
    st.info('Todos os alunos foram selecionados. Não há certificados por exceção a emitir.')
else:
    # Chave estável durante os reruns; registros homônimos continuam distintos.
    id_lote = hashlib.sha256(repr(chave).encode('utf-8')).hexdigest()
    contagem_nomes = {}
    for i in nao_selecionados:
        nome_chave = resultado[i]['nome'].strip().casefold()
        contagem_nomes[nome_chave] = contagem_nomes.get(nome_chave, 0) + 1

    def rotulo_excecao(i):
        nome = resultado[i]['nome']
        return f'{nome} (registro {i+1})' if contagem_nomes[nome.strip().casefold()] > 1 else nome

    aluno_i = st.selectbox('Selecione o aluno', nao_selecionados,
                           index=None, format_func=rotulo_excecao,
                           placeholder='Escolha ou digite o nome do aluno',
                           key=f'excecao_aluno_{id_lote}')
    if aluno_i is None:
        st.session_state.pop('certificado_excepcional', None)
    else:
        aluno = resultado[aluno_i]
        chave_aluno = f'{id_lote}_{aluno_i}'
        chave_emissao = (chave, aluno_i)
        autorizado = st.checkbox('Confirmo que a emissão deste certificado está autorizada.',
                                key=f'excecao_autorizacao_{chave_aluno}')
        anterior = st.session_state.get('certificado_excepcional')
        if anterior and (anterior[0] != chave_emissao or not autorizado):
            st.session_state.pop('certificado_excepcional', None)
        if st.button('Gerar certificado deste aluno', type='primary',
                     key=f'excecao_gerar_{chave_aluno}', disabled=not autorizado):
            st.session_state.pop('certificado_excepcional', None)
            if autorizado:
                try:
                    # Somente uma cópia é enviada ao gerador.
                    pacote_excecao = gerar_certificados([dict(aluno, selecionado=True)], todas_aulas)
                    item = pacote_excecao['arquivos'][0]
                    st.session_state['certificado_excepcional'] = (chave_emissao, item)
                except Exception as e:
                    st.error(f'Não foi possível gerar o certificado excepcional: {e}')
        emitido = st.session_state.get('certificado_excepcional')
        if emitido and emitido[0] == chave_emissao and autorizado:
            item = emitido[1]
            st.success('Certificado pronto para baixar.')
            st.download_button('Baixar certificado individual (PDF)', item['pdf'],
                file_name='EXCECAO_' + item['arquivo'], mime='application/pdf',
                key=f'excecao_download_{chave_aluno}',on_click='ignore')
    st.caption('Certificados excepcionais são baixados separadamente do ZIP automático.')
st.caption('Modelo institucional fornecido, com Sede Sul e assinatura impressa. Emissão restrita a uso autorizado; a análise automática verifica presença e o filtro escolhido, não participação ou desempenho.')
if st.checkbox(f'Mostrar alunos não selecionados ({len(resultado)-len(selecionados)})', key='mostrar_nao_selecionados_v13'):
    st.dataframe(tabela([r for r in resultado if not r['selecionado']]),hide_index=True,use_container_width=True)
if st.checkbox('Ver presença de todos por data', key='mostrar_detalhes_v13'):
    rotulos={'PRESENTE':'Presente','FALTA':'Falta','REVISAR':'Não conclusivo','NAO_LISTADO':'Não identificado na análise estimada' if recuperadas else 'Não consta'}
    st.dataframe(pd.DataFrame([{'Aluno':r['nome'],**{a:rotulos[r['aula_'+a]] for a in aulas},'Resultado':motivo(r)} for r in resultado]),hide_index=True,use_container_width=True)
st.caption('A leitura de anotações manuscritas pelo PaddleOCR é experimental. O relatório é uma análise automatizada das fichas, não uma confirmação oficial de matrícula ou presença.')
