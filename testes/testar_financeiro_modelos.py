import argparse
from collections import Counter
from pathlib import Path
import unittest
from servicos.leitor_inadimplentes import (extrair_relatorio, extrair_registros,
    ler_relatorio_financeiro, aplicar_sem_pendencias, PENDENTES, SEM_PENDENCIAS)
from servicos.inadimplencia import aplicar_inadimplencia

CAB = ['Aluno','Nº Matrícula','Total Pago']
FILTRO = ['Exibir: Todos os sem parcelas pendentes. Com Período entre: 02/11/2026 e 30/11/2026.']

def rel(*rows):
    return extrair_relatorio([FILTRO,CAB,*rows,[f'Total de Registros: {len(rows)}']])

def candidato(nome):
    return {'nome':nome,'situacao':'100% CONFIRMADO','selecionado':True,'frequencia_pct':100}

class TesteModelos(unittest.TestCase):
    def test_antigo(self):
        r=extrair_relatorio([['Aluno','Nº Matrícula','Nº Parcelas'],['Maria Silva','01',2],['Total de Registros: 1']])
        self.assertEqual(r['modelo'],PENDENTES)
        self.assertFalse(aplicar_inadimplencia([candidato('Maria Silva')],[x['nome'] for x in r['registros']])[0]['selecionado'])
    def test_novo_com_pagamento_e_vazio(self):
        r=rel(['Maria Silva','01','1.234,56'],['João Souza','02',''])
        self.assertEqual(r['modelo'],SEM_PENDENCIAS)
        self.assertEqual(r['periodo'],('2026-11-02','2026-11-30'))
        self.assertEqual([x['total_pago'] for x in r['registros']],['1234.56',None])
        self.assertTrue(all(x['selecionado'] for x in aplicar_sem_pendencias([candidato('Maria Silva'),candidato('JOAO SOUZA')],r)))
    def test_ausente_nao_e_inadimplente(self):
        r=aplicar_sem_pendencias([candidato('João Souza')],rel(['Maria Silva','01','']))[0]
        self.assertFalse(r['selecionado']); self.assertEqual(r['situacao_selecao'],'FINANCEIRO NAO CONFIRMADO'); self.assertEqual(r['frequencia_pct'],100)
    def test_homonimo_nao_bloqueia_outros(self):
        r=rel(['Maria Silva','01',''],['Maria Silva','02',''],['João Souza','03',''])
        a,b=aplicar_sem_pendencias([candidato('Maria Silva'),candidato('Joao Souza')],r)
        self.assertFalse(a['selecionado']); self.assertTrue(b['selecionado'])
    def test_total_divergente(self):
        with self.assertRaises(ValueError): extrair_relatorio([FILTRO,CAB,['Maria Silva','01',''],['Total de Registros: 2']])
    def test_filtro_desconhecido(self):
        with self.assertRaises(ValueError): extrair_relatorio([CAB,['Maria Silva','01',''],['Total de Registros: 1']])
    def test_api_antiga_nao_inverte(self):
        with self.assertRaises(ValueError): extrair_registros([FILTRO,CAB,['Maria Silva','01',''],['Total de Registros: 1']])
    def test_matricula_duplicada(self):
        with self.assertRaises(ValueError): rel(['Maria Silva','01',''],['João Souza','01',''])
    def test_nao_promove_pendencia_academica(self):
        a=dict(candidato('Maria Silva'),selecionado=False,situacao='REVISAR')
        self.assertFalse(aplicar_sem_pendencias([a],rel(['Maria Silva','01','']))[0]['selecionado'])
    def test_lista_vazia_validada(self):
        self.assertFalse(aplicar_sem_pendencias([candidato('Maria Silva')],rel())[0]['selecionado'])

def main():
    p=argparse.ArgumentParser(); p.add_argument('--arquivo',type=Path); args=p.parse_args()
    if not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(TesteModelos)).wasSuccessful(): raise SystemExit(1)
    if args.arquivo:
        r=ler_relatorio_financeiro(args.arquivo)
        print('Modelo:',r['modelo']); print('Registros:',r['total']); print('Homônimos:',len(r['homonimos'])); print('Unidade:',r['unidade']); print('Período:',r['periodo'])
        if r['modelo']==SEM_PENDENCIAS:
            print('Total Pago informado:',sum(x['total_pago'] is not None for x in r['registros']))
            print('Total Pago vazio:',sum(x['total_pago'] is None for x in r['registros']))
        else: print('Parcelas:',dict(sorted(Counter(x['parcelas'] for x in r['registros']).items())))

if __name__=='__main__': main()
