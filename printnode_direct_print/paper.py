import io
import re

from pypdf import PdfWriter, Transformation

CUPS_POINTS_PAPER = re.compile(r"w(\d+)h(\d+)")
PWG_MEDIA_PAPER = re.compile(r"[a-z0-9]+_[^_]*_(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)(in|mm)")
POINTS_PER_UNIT = {"pt": 1, "in": 72, "mm": 72 / 25.4}
TENTHS_MM_PER_POINT = 254 / 72
POINTS_PER_INCH = 72


def paper_points(name: str) -> tuple[float, float] | None:
    if points := CUPS_POINTS_PAPER.fullmatch(name):
        width, length, unit = *points.groups(), "pt"
    elif media := PWG_MEDIA_PAPER.fullmatch(name):
        width, length, unit = media.groups()
    else:
        return None
    scale = POINTS_PER_UNIT[unit]
    return float(width) * scale, float(length) * scale


def cups_paper_size(name: str) -> tuple[int, int] | None:
    points = paper_points(name)
    if points is None:
        return None
    return round(points[0] * TENTHS_MM_PER_POINT), round(points[1] * TENTHS_MM_PER_POINT)


def whole_dots(length: float, dpi: int) -> float:
    dot = POINTS_PER_INCH / dpi
    return round(length / dot) * dot


def placement_on_paper(
    width: float, height: float, paper_width: float, paper_length: float, dpi: int, origin: tuple[float, float] = (0, 0)
) -> Transformation:
    at_origin = Transformation().translate(-origin[0], -origin[1])
    if (width > height) == (paper_width > paper_length):
        left = whole_dots((paper_width - width) / 2, dpi)
        top = whole_dots((paper_length - height) / 2, dpi)
        return at_origin.translate(left, paper_length - top - height)
    right = whole_dots((paper_width + height) / 2, dpi)
    top = whole_dots((paper_length - width) / 2, dpi)
    return at_origin.rotate(-90).translate(right - height, paper_length - top)


def pdf_on_driver_paper(pdf: bytes, paper_width: float, paper_length: float, dpi: int) -> bytes:
    writer = PdfWriter()
    for page in PdfWriter(clone_from=io.BytesIO(pdf)).pages:
        if page.rotation:
            page.transfer_rotation_to_content()
        box = page.mediabox
        origin = (float(box.left), float(box.bottom))
        placement = placement_on_paper(float(box.width), float(box.height), paper_width, paper_length, dpi, origin)
        writer.add_blank_page(paper_width, paper_length).merge_transformed_page(page, placement)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()
