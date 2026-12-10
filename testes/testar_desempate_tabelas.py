import unittest
import cv2
import numpy as np
from processamento.detector_tabela import detectar_tabela


def grade(img, ys, xs):
    for y in ys:
        cv2.line(img, (xs[0], y), (xs[-1], y), (0, 0, 0), 2)
    for x in xs:
        cv2.line(img, (x, ys[0]), (x, ys[-1]), (0, 0, 0), 2)


def exemplo(duas_validas=False):
    img = np.full((1400, 1000, 3), 255, np.uint8)
    grade(img, [100, 136, 160, 184, 208, 232],
          [70, 480, 930] if duas_validas else [70, 300, 600, 930])
    grade(img, [300, 336, 360, 384, 408, 432], [70, 480, 930])
    return img


class TesteDesempate(unittest.TestCase):
    def test_desempate_por_colunas(self):
        r = detectar_tabela(exemplo())
        self.assertEqual(len(r['alunos']), 4)
        self.assertAlmostEqual(r['tabela'][1], 336, delta=3)

    def test_duas_tabelas_validas_nao_escolhe_ao_acaso(self):
        with self.assertRaisesRegex(ValueError, 'Mais de uma tabela candidata'):
            detectar_tabela(exemplo(True))

    def test_tabela_unica(self):
        img = np.full((1400, 1000, 3), 255, np.uint8)
        grade(img, [300, 336, 360, 384, 408, 432], [70, 480, 930])
        self.assertEqual(len(detectar_tabela(img)['alunos']), 4)

if __name__ == '__main__':
    unittest.main(verbosity=2)
