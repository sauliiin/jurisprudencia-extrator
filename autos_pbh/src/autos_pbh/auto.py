"""Leitura do PDF de um auto fiscal, em qualquer dos dois formatos do SIF."""

from __future__ import annotations

from autos_pbh import legado, novo
from autos_pbh._pdf import abrir
from autos_pbh._texto import ler_data, ler_dias, ler_prazo_cumprimento, numero_do_auto, primeira_lei
from autos_pbh.modelos import DadosAuto, Formato

# Um auto tem uma ou duas páginas; mais que isso não é auto.
PAGINAS_MAX = 10


def ler_auto(conteudo: bytes) -> DadosAuto:
    """Lê o PDF de um auto do SIF legado ou do SIF novo.

    Se o PDF não tiver nenhum dos campos de um auto, devolve ``Formato.DESCONHECIDO`` e os campos
    vazios. Levanta ``PdfInvalido`` se o arquivo não for um PDF legível.
    """
    with abrir(conteudo, paginas_max=PAGINAS_MAX) as pdf:
        texto = "\n".join(pagina.extract_text() or "" for pagina in pdf.pages)
        formato = Formato.NOVO if novo.eh_formato_novo(pdf) else Formato.LEGADO
        campos = novo.ler(pdf, texto) if formato is Formato.NOVO else legado.ler(pdf, texto)

    if not any(campos[campo] for campo in legado.CAMPOS):
        return DadosAuto(formato=Formato.DESCONHECIDO)
    dispositivo = campos["dispositivo_legal_transgredido"]
    return DadosAuto(
        formato=formato,
        numero_auto=numero_do_auto(texto),
        autuado=campos["autuado"],
        infracao=campos["infracao"],
        dispositivo_legal_transgredido=dispositivo,
        lei=primeira_lei(dispositivo),
        local_constatacao=campos["local_constatacao"],
        data_lavratura=ler_data(campos["data"]),
        prazo_defesa_dias=ler_dias(campos["prazo"]),
        prazo_cumprimento_dias=ler_prazo_cumprimento(campos.get("cumprimento", "")),
    )
