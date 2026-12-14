from collections import namedtuple

Franja = namedtuple('Franja', 'clave desde hasta nombre corto color texto')

FRANJAS = [
    Franja('100', 100, 100, 'Obra maestra personal', 'Obra maestra', 'var(--accent)', '#000'),
    Franja('85-99', 85, 99, 'Me encantó', 'Me encantó', '#9D00FF', '#fff'),
    Franja('74-84', 74, 84, 'Me gustó', 'Me gustó', '#00E676', '#000'),
    Franja('51-73', 51, 73, 'Meh', 'Meh', '#FFEA00', '#000'),
    Franja('0-50', 0, 50, 'No me gustó', 'No me gustó', '#FF1744', '#fff'),
]

ME_GUSTO_DESDE = 74


def franja(rating):
    if rating is None:
        return None
    return next((f for f in FRANJAS if f.desde <= rating <= f.hasta), FRANJAS[-1])


def contar(ratings):
    conteo = {f.clave: 0 for f in FRANJAS}
    for r in ratings:
        if r is not None:
            conteo[franja(r).clave] += 1
    return conteo


def texto_prompt():
    partes = [f"{f.desde}" if f.desde == f.hasta else f"{f.desde}-{f.hasta}" for f in reversed(FRANJAS)]
    nombres = [f.nombre.upper() for f in reversed(FRANJAS)]
    return "ESCALA DE PUNTAJES DEL USUARIO (0-100): " + "; ".join(f"{p} = {n}" for p, n in zip(partes, nombres)) + \
        ". El 100 es excepcional y exclusivo: no lo equipares con otras notas altas."
