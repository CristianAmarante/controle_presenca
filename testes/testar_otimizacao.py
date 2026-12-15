"""Regressões da V13; sem baixar modelos ou usar dados pessoais."""
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import numpy as np
import pymupdf
from processamento.detector_tabela import _pontos_linha
from processamento.leitor_pdf import iterar_pdf, ler_pdf
from processamento import ocr_paddle
from servicos import processar_presencas as p


class TesteOtimizacao(unittest.TestCase):
    def test_pontos_identicos_em_faixas(self):
        rotulos = np.zeros((1000, 500), np.int32)
        for i, y in enumerate((4, 150, 500, 994), 1):
            rotulos[max(0,y-4):min(1000,y+5),20:480] = i
            a,b = _pontos_linha(rotulos,y,i)
            x,z = np.where(rotulos==i)
            np.testing.assert_array_equal(a,x)
            np.testing.assert_array_equal(b,z)

    def test_pdf_em_fluxo(self):
        with TemporaryDirectory() as pasta:
            caminho = Path(pasta)/'teste.pdf'
            with pymupdf.open() as doc:
                for texto in ('PAGINA UM','PAGINA DOIS'):
                    doc.new_page(width=100,height=100).insert_text((10,20),texto,fontsize=8)
                doc.save(caminho)
            iterador = iterar_pdf(caminho)
            self.assertIs(iter(iterador),iterador)
            paginas = ler_pdf(caminho)
            for a,b in zip(iterador,paginas,strict=True):
                np.testing.assert_array_equal(a,b)
            self.assertEqual(len(paginas),2)

    def test_sem_recortes_mantem_resultados(self):
        arquivos=[('FS40 01.11.2026.pdf', b'a')]
        celulas=[dict(linha=1,nome_original=np.ones((20,30,3)),assinatura_original=None,assinatura_tratada=None)]
        nomes=[dict(linha=1,numero_impresso=1,nome='ALUNO EXEMPLO',texto_ocr='1 ALUNO EXEMPLO',confianca=99,revisao=False,motivo='')]
        with patch.object(p,'ler_pdf',return_value=[object()]),patch.object(p,'iterar_pdf',return_value=iter([object()])) as fluxo,patch.object(p,'detectar_tabela',return_value={}),patch.object(p,'preprocessar_tabela',return_value=celulas),patch.object(p,'reconhecer_nomes',return_value=nomes),patch.object(p,'detectar_assinaturas',return_value=[dict(linha=1,status='PRESENTE',motivo='')]),patch.object(p,'detectar_anotacoes',return_value=[dict(linha=1)]):
            antigo=p.processar_presencas(arquivos,'FS40')
            novo=p.processar_presencas(arquivos,'FS40',manter_recortes=False)
        self.assertEqual(antigo[:2],novo[:2]); self.assertTrue(antigo[2]); self.assertEqual(novo[2],{})
        fluxo.assert_called_once()

    def test_ocr_preserva_batch_e_ordem(self):
        class Modelo:
            def predict(self,input,batch_size):
                self.batch=batch_size
                return [dict(rec_text=str(i),rec_score=.99) for i in input]
        modelo=Modelo()
        self.assertEqual(ocr_paddle.ler_recortes(list(range(9)),modelo),[(str(i),99.0) for i in range(9)])
        self.assertEqual(modelo.batch,4)

if __name__=='__main__': unittest.main(verbosity=2)
