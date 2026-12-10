"""Testes do controle de fluxo; OCR simulado, sem dados pessoais."""
import unittest
from unittest.mock import patch
from processamento.detector_tabela import TabelaAmbiguaError
from servicos import processar_presencas as p


class TesteContinuacao(unittest.TestCase):
    def setUp(self):
        self.arquivos = [('MD37 03.11.2026.pdf', b'a'), ('MD37 04.11.2026.pdf', b'b')]
        mocks = {
            'ler_pdf': {'return_value': [object()]},
            'preprocessar_tabela': {'return_value': [{'linha': 1, 'nome_original': None, 'assinatura_original': None, 'assinatura_tratada': None}]},
            'reconhecer_nomes': {'return_value': [{'linha': 1, 'numero_impresso': 1, 'nome': 'ALUNO EXEMPLO', 'texto_ocr': '1 ALUNO EXEMPLO', 'confianca': 99, 'revisao': False, 'motivo': ''}]},
            'detectar_assinaturas': {'return_value': [{'linha': 1, 'status': 'PRESENTE', 'motivo': ''}]},
            'detectar_anotacoes': {'return_value': [{'linha': 1}]},
        }
        for nome, args in mocks.items():
            ctx=patch.object(p,nome,**args); ctx.start(); self.addCleanup(ctx.stop)

    def test_interrompe_por_padrao(self):
        with patch.object(p,'detectar_tabela',side_effect=TabelaAmbiguaError('ambigua')):
            with self.assertRaisesRegex(TabelaAmbiguaError, '03.11.2026.pdf.*pagina 1'):
                p.processar_presencas(self.arquivos,'MD37')

    def test_continua_registra_pagina(self):
        ignoradas=[]
        with patch.object(p,'detectar_tabela',side_effect=[TabelaAmbiguaError('ambigua'), {}]):
            r,a,_=p.processar_presencas(self.arquivos,'MD37',ignorar_ambiguas=True,paginas_ignoradas=ignoradas)
        self.assertEqual(len(r),1)
        self.assertEqual(a,['2026-11-04'])
        self.assertEqual(ignoradas[0]['aula'],'2026-11-03')
        self.assertEqual(ignoradas[0]['pagina'],1)

    def test_nao_ignora_outros_erros(self):
        with patch.object(p,'detectar_tabela',side_effect=ValueError('outro erro')):
            with self.assertRaisesRegex(ValueError,'outro erro'):
                p.processar_presencas(self.arquivos,'MD37',ignorar_ambiguas=True,paginas_ignoradas=[])

    def test_todas_ignoradas(self):
        ignoradas=[]
        with patch.object(p,'detectar_tabela',side_effect=TabelaAmbiguaError('ambigua')):
            with self.assertRaisesRegex(ValueError,'Nenhuma pagina'):
                p.processar_presencas(self.arquivos,'MD37',ignorar_ambiguas=True,paginas_ignoradas=ignoradas)
        self.assertEqual(len(ignoradas),2)

if __name__=='__main__': unittest.main(verbosity=2)
