"""Renderiza o farol de alocacoes como PNG usando Pillow."""
from __future__ import annotations

import io
import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .farol import BAD, BRT as BRT_TZ, OK, WARN, Farol, FarolRow, format_datetime

FAROL_WIDTH = 1080
PAD = 36
HEADER_H = 100
CHIP_H = 92
TABLE_HEAD_H = 42
ROW_H = 62
ROW_GAP = 8
FOOTER_H = 46

BG = "#EEF2F7"
CARD = "#FFFFFF"
BORDER = "#DCE3EE"
INK = "#0F1B2D"
MUTED = "#64748B"
HEADER_BG = "#0F1B2D"
HEADER_SUB = "#9FB0C7"
ROW_ALT = "#F6F8FC"

STATE_COLORS = {
    OK: ("#0F7A4A", "#E3F5EC"),
    WARN: ("#9A5B00", "#FFF1D6"),
    BAD: ("#B42318", "#FDE8E6"),
}

FONT_DIRS = (
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/usr/share/fonts/dejavu"),
    Path("/usr/share/fonts/truetype/liberation"),
    Path("/usr/share/fonts"),
    Path("C:/Windows/Fonts"),
    Path("/Library/Fonts"),
)
BOLD_NAMES = ("DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "segoeuib.ttf", "arialbd.ttf")
REGULAR_NAMES = ("DejaVuSans.ttf", "LiberationSans.ttf", "segoeui.ttf", "arial.ttf")


@lru_cache(maxsize=None)
def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    dirs: list[Path] = []
    env_dir = os.environ.get("FAROL_FONT_DIR", "").strip()
    if env_dir:
        dirs.append(Path(env_dir))
    dirs.extend(FONT_DIRS)
    names = BOLD_NAMES if bold else REGULAR_NAMES
    for directory in dirs:
        for name in names:
            path = directory / name
            if path.is_file():
                try:
                    return ImageFont.truetype(str(path), size)
                except OSError:
                    continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow antigo
        return ImageFont.load_default()


def _truncate(draw: ImageDraw.ImageDraw, text: str, font, max_width: float) -> str:
    if max_width <= 0:
        return ""
    if draw.textlength(text, font=font) <= max_width:
        return text
    ellipsis = "…"
    while text and draw.textlength(text + ellipsis, font=font) > max_width:
        text = text[:-1]
    return (text.rstrip() + ellipsis) if text else ellipsis


def _route_lines(
    draw: ImageDraw.ImageDraw, route: str, font, max_width: float
) -> list[str]:
    parts = [part for part in route.split(" → ") if part]
    if not parts:
        return ["sem rota"]
    current = parts[0]
    idx = 1
    while idx < len(parts):
        candidate = f"{current} → {parts[idx]}"
        if draw.textlength(candidate, font=font) <= max_width:
            current = candidate
            idx += 1
        else:
            break
    lines = [_truncate(draw, current, font, max_width)]
    if idx < len(parts):
        rest = "→ " + " → ".join(parts[idx:])
        lines.append(_truncate(draw, rest, font, max_width))
    return lines[:2]


def _pill(
    draw: ImageDraw.ImageDraw,
    x: float,
    cy: float,
    text: str,
    font,
    state: str,
    max_width: float,
) -> None:
    fg, bg = STATE_COLORS.get(state, STATE_COLORS[WARN])
    label = _truncate(draw, text, font, max_width - 24)
    width = min(max_width, draw.textlength(label, font=font) + 24)
    draw.rounded_rectangle([x, cy - 15, x + width, cy + 15], radius=15, fill=bg)
    draw.text((x + 12, cy), label, font=font, fill=fg, anchor="lm")


def _draw_header(
    draw: ImageDraw.ImageDraw, farol: Farol, top: int
) -> int:
    left = PAD
    right = FAROL_WIDTH - PAD
    draw.rounded_rectangle([left, top, right, top + HEADER_H], radius=20, fill=HEADER_BG)

    draw.ellipse([left + 26, top + 30, left + 44, top + 48], fill="#3B82F6")
    draw.text(
        (left + 58, top + 39),
        "Farol de Alocações",
        font=_font(31, True),
        fill="#FFFFFF",
        anchor="lm",
    )
    stamp = farol.generated_at.astimezone(BRT_TZ).strftime("%d/%m/%Y %H:%M")
    draw.text(
        (left + 28, top + 74),
        f"3ZX Transportes · expressas com pendência · {stamp} (Brasília)",
        font=_font(16),
        fill=HEADER_SUB,
        anchor="lm",
    )
    window = f"{format_datetime(farol.window_start)} – {format_datetime(farol.window_end)}"
    draw.text(
        (right - 26, top + 50),
        window,
        font=_font(16, True),
        fill="#D7E1EE",
        anchor="rm",
    )
    return top + HEADER_H


def _draw_chips(draw: ImageDraw.ImageDraw, farol: Farol, top: int) -> int:
    gap = 16
    left = PAD
    total_width = FAROL_WIDTH - 2 * PAD
    width = (total_width - 2 * gap) / 3
    chips = [
        ("PENDÊNCIAS", str(farol.total), INK if farol.total else STATE_COLORS[OK][0]),
        (
            "MOTORISTA",
            str(farol.driver_pending),
            STATE_COLORS[WARN if farol.driver_pending else OK][0],
        ),
        (
            "VEÍCULO",
            str(farol.vehicle_pending),
            STATE_COLORS[WARN if farol.vehicle_pending else OK][0],
        ),
    ]
    for index, (label, value, color) in enumerate(chips):
        x = left + index * (width + gap)
        draw.rounded_rectangle(
            [x, top, x + width, top + CHIP_H], radius=16, fill=CARD, outline=BORDER
        )
        draw.text(
            (x + 22, top + 26),
            label,
            font=_font(12, True),
            fill=MUTED,
            anchor="lm",
        )
        draw.text(
            (x + 22, top + 60),
            value,
            font=_font(32, True),
            fill=color,
            anchor="lm",
        )
    return top + CHIP_H


def _draw_table_header(draw: ImageDraw.ImageDraw, top: int) -> int:
    labels = [
        ("TRAVEL", PAD + 18),
        ("ROTA", PAD + 136),
        ("CARREGAMENTO", PAD + 418),
        ("MOTORISTA", PAD + 626),
        ("VEÍCULO", PAD + 822),
    ]
    font = _font(12, True)
    for text, x in labels:
        draw.text((x, top + TABLE_HEAD_H / 2), text, font=font, fill=MUTED, anchor="lm")
    return top + TABLE_HEAD_H


def _draw_row(draw: ImageDraw.ImageDraw, row: FarolRow, top: int) -> int:
    left = PAD
    right = FAROL_WIDTH - PAD
    draw.rounded_rectangle(
        [left, top, right, top + ROW_H], radius=14, fill=CARD, outline=BORDER
    )
    if row.late:
        accent = STATE_COLORS[BAD][0]
    elif row.pending:
        accent = STATE_COLORS[WARN][0]
    else:
        accent = STATE_COLORS[OK][0]
    draw.rounded_rectangle([left + 2, top + 12, left + 6, top + ROW_H - 12], radius=2, fill=accent)

    cy = top + ROW_H / 2

    travel_font = _font(17, True)
    draw.text(
        (left + 18, cy),
        _truncate(draw, row.travel_id or "-", travel_font, 100),
        font=travel_font,
        fill=INK,
        anchor="lm",
    )

    route_font = _font(16)
    route_lines = _route_lines(draw, row.route, route_font, 264)
    if len(route_lines) == 1:
        draw.text((left + 136, cy), route_lines[0], font=route_font, fill=INK, anchor="lm")
    else:
        draw.text(
            (left + 136, top + 23),
            route_lines[0],
            font=_font(15),
            fill=INK,
            anchor="lm",
        )
        draw.text(
            (left + 136, top + 44),
            route_lines[1],
            font=_font(13),
            fill=MUTED,
            anchor="lm",
        )

    countdown_color = STATE_COLORS[BAD][0] if row.late else INK
    draw.text(
        (left + 418, top + 23),
        _truncate(draw, row.countdown, _font(19, True), 190),
        font=_font(19, True),
        fill=countdown_color,
        anchor="lm",
    )
    if row.eta_label:
        draw.text(
            (left + 418, top + 44),
            row.eta_label,
            font=_font(13),
            fill=MUTED,
            anchor="lm",
        )

    _pill(
        draw,
        left + 626,
        cy,
        row.driver_label,
        _font(15, True),
        row.driver_state,
        176,
    )
    _pill(
        draw,
        left + 822,
        cy,
        row.vehicle_label,
        _font(15, True),
        row.vehicle_state,
        170,
    )
    return top + ROW_H + ROW_GAP


def _draw_empty(draw: ImageDraw.ImageDraw, farol: Farol, top: int) -> int:
    height = 120
    left = PAD
    right = FAROL_WIDTH - PAD
    draw.rounded_rectangle(
        [left, top, right, top + height], radius=16, fill=CARD, outline=BORDER
    )
    draw.text(
        (FAROL_WIDTH / 2, top + 48),
        "Nenhuma carga expressa com pendência",
        font=_font(20, True),
        fill=INK,
        anchor="mm",
    )
    window = (
        f"Janela: {format_datetime(farol.window_start)} – {format_datetime(farol.window_end)}"
    )
    draw.text(
        (FAROL_WIDTH / 2, top + 80),
        window,
        font=_font(14),
        fill=MUTED,
        anchor="mm",
    )
    return top + height


def _draw_footer(draw: ImageDraw.ImageDraw, farol: Farol, top: int) -> int:
    left = PAD
    right = FAROL_WIDTH - PAD
    cy = top + FOOTER_H / 2
    parts = []
    if farol.last_success_at:
        parts.append("Última atualização: " + format_datetime(farol.last_success_at))
    if farol.next_run_at:
        parts.append("Próxima atualização: " + format_datetime(farol.next_run_at))
    text = "  ·  ".join(parts) if parts else "Farol de Alocações 3ZX"
    draw.text(
        (left, cy),
        _truncate(draw, text, _font(13), 640),
        font=_font(13),
        fill=MUTED,
        anchor="lm",
    )

    if farol.hidden > 0:
        suffix = f"+{farol.hidden} carga" + ("s" if farol.hidden != 1 else "")
        suffix += " expressa" + ("s" if farol.hidden != 1 else "") + " não exibida"
        suffix += "s" if farol.hidden != 1 else ""
        color = STATE_COLORS[WARN][0]
    else:
        suffix = "3ZX · dash-alocações"
        color = MUTED
    draw.text(
        (right, cy),
        suffix,
        font=_font(13, True),
        fill=color,
        anchor="rm",
    )
    return top + FOOTER_H


def render_farol(farol: Farol) -> bytes:
    rows_height = len(farol.rows) * (ROW_H + ROW_GAP)
    body_height = rows_height if farol.rows else 120
    footer_block = 14 + FOOTER_H
    height = (
        PAD
        + HEADER_H
        + 22
        + CHIP_H
        + 26
        + TABLE_HEAD_H
        + body_height
        + footer_block
        + PAD
    )

    image = Image.new("RGB", (FAROL_WIDTH, height), BG)
    draw = ImageDraw.Draw(image)

    y = _draw_header(draw, farol, PAD)
    y = _draw_chips(draw, farol, y + 22)
    y = _draw_table_header(draw, y + 26)
    if farol.rows:
        for row in farol.rows:
            y = _draw_row(draw, row, y)
        y -= ROW_GAP
    else:
        y = _draw_empty(draw, farol, y)
    _draw_footer(draw, farol, y + 14)

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
