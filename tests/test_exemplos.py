"""Entender pedido: formatos de valor, linhas coladas, texto livre e amostra de coluna."""

from catalogo import exemplos, montador, validar

LINHAS_USUARIO = (
    "1.07001.01.002\tUsinagem Mecanica Pesada\n1.07001.01.004\tFerramentaria\n1.07001.02.001\tPreparação\n"
    "1.07001.03.001\tPré-Montagem\n1.07001.03.003\tAcabamento/Pintura\n1.07001.03.004\tMontagem Mecânica\n"
)




def test_ler_linhas_tab_e_ponto_e_virgula():
    assert exemplos.ler_linhas("a\tb\nc\td") == [["a", "b"], ["c", "d"]]
    assert exemplos.ler_linhas("a;b") == [["a", "b"]]
    assert exemplos.ler_linhas("texto sem tabela") == []










def test_comparacao_ignora_acento():
    assert validar._normalizar("Preparação") == validar._normalizar("PREPARACAO")
