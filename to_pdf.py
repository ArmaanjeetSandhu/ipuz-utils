import argparse
import math
import os
import sys
from dataclasses import dataclass

from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfdoc import PDFDate, PDFDictionary, PDFInfo, PDFString
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from shared import (
    BARS,
    CLUE_CELLS,
    CLUE_FIELDS,
    FORMATTING,
    GIVENS,
    MULTI_ENTRY_CLUES,
    MULTI_VALUES,
    ORIENTED_STYLES,
    OTHER_DIRECTIONS,
    STYLES,
    UNNUMBERED_CLUES,
    ZONES,
    cell_background_color,
    cell_label,
    cell_value,
    clue_heading,
    clue_number,
    clue_text,
    extract_entries,
    is_block,
    is_circled,
    is_omitted,
    letter_at,
    load_ipuz,
    markers,
    named_styles,
    plain_text,
    print_warning,
    split_direction,
)

UNPRINTED_FIELDS = (
    "intro",
    "notes",
    "publisher",
    "publication",
    "editor",
    "date",
    "difficulty",
    "showenumerations",
    "clueplacement",
)

NOT_DRAWN = "not drawn"

ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")

BODY_FONT = "Saira-Regular"
BODY_FONT_BOLD = "Saira-Bold"
BODY_FONT_ITALIC = "Saira-Italic"
NUMBER_FONT = "Saira_Condensed-SemiBold"
GRID_LETTER_FONT = "Saira-SemiBold"
CLUE_NUMBER_FONT = GRID_LETTER_FONT


def register_asset_font(name, filename):
    """Register a TrueType font from the assets folder with reportlab.

    Args:
        name (str): The name to use for the font in reportlab calls.
        filename (str): The font file's name inside the assets folder.

    Returns:
        None
    """
    pdfmetrics.registerFont(TTFont(name, os.path.join(ASSETS_DIR, filename)))


register_asset_font(BODY_FONT, "Saira-Regular.ttf")
register_asset_font(BODY_FONT_BOLD, "Saira-Bold.ttf")
register_asset_font(BODY_FONT_ITALIC, "Saira-Italic.ttf")
register_asset_font(NUMBER_FONT, "Saira_Condensed-SemiBold.ttf")
register_asset_font(GRID_LETTER_FONT, "Saira-SemiBold.ttf")

WHITE = (1, 1, 1)
BLACK = (0, 0, 0)

PAGE_MARGIN = 36
SIDE_MARGIN = 36
BOTTOM_MARGIN = 36
COPYRIGHT_PT = 8
COLUMN_PADDING = 10
MIN_COLUMN_WIDTH = 90
GRID_PADDING = 20
GRID_LINE_WIDTH = 1
GRID_TOP_GAP = 3
GRID_HEIGHT_RATIO = 4 / 9

HEADER_LEFT = 30
HEADER_TOP = 40
HEADER_TITLE_SIZE = 16
HEADER_TITLE_GAP = 14
HEADER_AUTHOR_SIZE = 10
HEADER_AUTHOR_GAP = 12
HEADER_COPYRIGHT_SIZE = 8
HEADER_COPYRIGHT_GAP = 12
HEADER_RULE_GAP = 2
HEADER_RULE_WIDTH = 1
HEADER_TO_CONTENT = 20
HEADER_LINE_LEADING = 1.25

MAX_CLUE_PT = 14
CLUE_SPACING = 0.3
LINE_MARGIN_SPACES = 1.5
HEADING_EXTRA = 2
EMPTY_CLUE_LINES = 4
FIT_ATTEMPTS = 1000
FIT_EPSILON = 0.001
SHRINK_FAST_DIVISOR = 10
SHRINK_SLOW_DIVISOR = 50
GROW_DIVISOR = 10
SPACING_STEP_DIVISOR = 20
MAX_CLUE_PADDING_RATIO = 2
MAX_COLUMN_PADDING_RATIO = 2.5
COLUMN_PADDING_RESET_RATIO = 0.5
SPACING_STRICTNESS = 1.2
SPACING_STRICTNESS_STEP = 0.1
EMERGENCY_LIMIT = 20

HEADING_FONT_EXTRA = 2
HEADING_RULE_GAP = 1.5
HEADING_RULE_WIDTH = 0.5

NUMBER_INSET = 1.5
MIN_NUMBER_PT = 5.5
NUMBER_SIZE_RATIO = 3.5
LETTER_LEFT_PADDING = 0.5
LETTER_RIGHT_PADDING = 0
LETTER_BOTTOM_PADDING = 0
LETTER_TOP_PADDING = 0
MIN_LETTER_PT = 8
LETTER_SIZE_RATIO = 1.5

CIRCLE_WIDTH = 0.035
CIRCLE_MIN_WIDTH = 0.5
CIRCLE_CLEARANCE = 0.035

INK_LUMINANCE = 0.5

SUBMISSION_MARGIN = 30
SUBMISSION_AUTHOR_FONT = (BODY_FONT_BOLD, 12)
SUBMISSION_AUTHOR_LEADING = 14.5
SUBMISSION_GRID_WIDTH = 432
SUBMISSION_GRID_MAX_HEIGHT = 540
SUBMISSION_TOP = 60
SUBMISSION_BOTTOM = 60
SUBMISSION_FONT_SIZE = 10
SUBMISSION_LINE_HEIGHT = 12.5
SUBMISSION_ENTRY_SPACING = 3
SUBMISSION_COLUMN_GAP = 18
SUBMISSION_MAX_ANSWER_SHARE = 0.4
SUBMISSION_HEADING_SIZE = 12
SUBMISSION_HEADING_GAP = 3
SUBMISSION_NUMBER_GAP = 4
SUBMISSION_GROUP_GAP = 8


@dataclass(frozen=True)
class GridLayout:
    """Where the puzzle grid is drawn, and how big its cells are."""

    rows: int
    cols: int
    cell_size: float
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class ColumnLayout:
    """How the clue columns are arranged around the grid."""

    columns: int
    full_columns: int
    width: float
    left: float
    header_height: float
    grid_placement: str
    grid_y_limit: float
    grid_height: float


@dataclass(frozen=True)
class ClueFit:
    """The clue font size and spacing chosen to fill the columns."""

    size: float
    line_padding: float
    column_padding: dict
    skip_column: bool
    manual_spacing: bool
    number_length: int


class PuzzleInfo(PDFInfo):
    """Info dictionary for a puzzle PDF, holding only its title and author."""

    _dateFormatter = None

    def format(self, document):
        """Serialize the Info dictionary.

        Args:
            document (PDFDocument): The document the dictionary belongs to.

        Returns:
            bytes: The serialized dictionary, with only the fields this class keeps.
        """
        entries = {}
        if self.title:
            entries["Title"] = PDFString(self.title)
        if self.author:
            entries["Author"] = PDFString(self.author)
        date = PDFDate(ts=document._timeStamp, dateFormatter=self._dateFormatter)
        entries["ModDate"] = entries["CreationDate"] = date
        return PDFDictionary(entries).format(document)


def number_font_size(cell_size):
    """Work out the size of the clue number printed in a cell.

    Args:
        cell_size (float): Side of a grid cell in points.

    Returns:
        float: The font size in points, scaled with the cell but never smaller than 5.5
            points.
    """
    return max(MIN_NUMBER_PT, cell_size / NUMBER_SIZE_RATIO)


def js_divide(numerator, denominator):
    """Divide the way JavaScript does.

    Args:
        numerator (float): The value to divide.
        denominator (float): The value to divide by.

    Returns:
        float: ``numerator / denominator``, or infinity (or NaN) where JavaScript would
            give one instead of raising on a zero denominator.
    """
    if denominator == 0:
        if numerator == 0:
            return math.nan
        return math.inf if numerator > 0 else -math.inf
    return numerator / denominator


def choose_columns(rows, cols, clue_length):
    """Choose how many clue columns to use, and how many run the full page.

    Tall puzzles get many columns, wide puzzles fewer, and puzzles with short clues just
    enough columns to hold them. The columns that do not run the full page sit beside
    the grid instead.

    Args:
        rows (int): Height of the puzzle grid.
        cols (int): Width of the puzzle grid.
        clue_length (int): Total number of characters across all clues.

    Returns:
        tuple[int, int]: The number of clue columns and the number of them that run the
            full height of the page.
    """
    if rows > 2 * cols:
        return 5, 3
    if clue_length <= 1000:
        return max(math.ceil(clue_length / 400), 2), 0
    if rows >= 17:
        return 6, 2
    if cols > 17:
        return 4, 1
    if clue_length >= 1600:
        return 5, 2
    return 3, 1


def wrap_clue(text, width, font, size, has_header=False):
    """Wrap a clue to a column width, keeping a heading on its own line.

    Args:
        text (str): The clue text, whose first line is the heading when `has_header` is
            set.
        width (float): Width available to the clue in points.
        font (str): Name of the font the clue is set in.
        size (float): Font size in points.
        has_header (bool, optional): Whether the first line is a heading that is never
            wrapped. Defaults to False.

    Returns:
        list[str]: The wrapped lines of the clue.
    """
    lines = text.split("\n")
    header = None
    if has_header:
        header = lines[0]
        text = "\n".join(lines[1:])
    wrapped = simpleSplit(text, font, size, width)
    return [header, *wrapped] if has_header else wrapped


def foreground_on(rgb):
    """Works out the colour to draw a cell's number and markings in.

    A dark shading would swallow the usual black ink, so white is used there instead; on
    a light shading, and on an unshaded white square, the ink stays black.

    Args:
        rgb (tuple): The ``(r, g, b)`` background colour of the cell, each component
            between 0 and 1.

    Returns:
        tuple: White if the background is dark, else black.
    """
    luminance = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    return WHITE if luminance < INK_LUMINANCE else BLACK


def draw_circle(c, x, y, cell_size, label=None, color=BLACK):
    """Draw the circle of a circled square.

    The circle is the largest that fits inside the cell's border. Where the cell's clue
    number would overlap it, the arc behind the number is left out, so the number sits
    clear of the circle with the rest of the circle unbroken.

    The number occupies a box in the top left corner of the cell. Where the corner of
    that box nearest the centre lies on or outside the circle, the circle never meets
    the box and is drawn whole. Otherwise the circle crosses the box's right edge near
    the top of the cell and its bottom edge near the left, and the arc between those two
    points is the part that is left out.

    Args:
        c (canvas.Canvas): The canvas to draw on.
        x (float): X coordinate of the cell's lower left corner.
        y (float): Y coordinate of the cell's lower left corner.
        cell_size (float): Side of the cell in points.
        label (str, optional): The clue number printed in the cell, if any.
        color (tuple, optional): The ``(r, g, b)`` colour of the circle. Defaults to
            black; a shaded square dark enough to need white ink passes white here.

    Returns:
        None
    """
    width = max(CIRCLE_MIN_WIDTH, cell_size * CIRCLE_WIDTH)
    radius = (cell_size - GRID_LINE_WIDTH - width) / 2
    cx = x + cell_size / 2
    cy = y + cell_size / 2

    arc = None
    if label:
        font_size = number_font_size(cell_size)
        clearance = CIRCLE_CLEARANCE * cell_size + width / 2
        right = (
            NUMBER_INSET
            + c.stringWidth(label, NUMBER_FONT, font_size)
            + clearance
            - cell_size / 2
        )
        bottom = font_size + clearance - cell_size / 2
        if right * right + bottom * bottom < radius * radius:
            start = 2 * math.pi - math.acos(right / radius)
            end = 3 * math.pi - math.asin(bottom / radius)
            arc = (-math.degrees(end), math.degrees(end - start))

    c.saveState()
    c.setStrokeColorRGB(*color)
    c.setLineWidth(width)
    c.setLineCap(1)
    if arc:
        c.arc(cx - radius, cy - radius, cx + radius, cy + radius, *arc)
    else:
        c.circle(cx, cy, radius, stroke=1, fill=0)
    c.restoreState()


def solution_answers(puzzle, solution, block, empty):
    """Read the answer to every entry of a puzzle from its solution grid.

    Args:
        puzzle (list): The ``"puzzle"`` grid, which decides where entries start.
        solution (list): The ``"solution"`` grid, which holds the letters.
        block: The file's ``"block"`` marker.
        empty: The file's ``"empty"`` marker.

    Returns:
        dict[tuple[str, str], str]: The answer to each entry, uppercase, keyed by
            ``(direction, number)``. An entry is also keyed by the label its first cell
            carries, if that differs from the number, so that clues numbered by either
            can find it; where the two clash, the grid's own label takes priority.
    """
    entries = extract_entries(puzzle, block, empty)
    words = [
        "".join(letter_at(solution, r, c, block, empty) for r, c in entry["cells"])
        for entry in entries
    ]
    answers = {
        (entry["direction"], str(entry["number"])): word
        for entry, word in zip(entries, words, strict=True)
    }
    answers.update(
        {
            (entry["direction"], entry["label"]): word
            for entry, word in zip(entries, words, strict=True)
        }
    )
    return answers


def read_details(details_file):
    """Read an author's details from a text file.

    Args:
        details_file (str): Path to a UTF-8 text file holding the details, one line of
            the details per line of the file.

    Returns:
        list[str]: The lines of the details, without trailing whitespace and without
            blank lines.

    Raises:
        SystemExit: If the file cannot be found or read as UTF-8 text; the program
            prints an error message and exits with status code 1.
    """
    try:
        with open(details_file, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        print(f"Error: Could not find the file '{details_file}'")
        sys.exit(1)
    except (OSError, UnicodeDecodeError) as exc:
        print(f"Error: Could not read '{details_file}' as text ({exc}).")
        sys.exit(1)
    return [line.rstrip() for line in lines if line.strip()]


def load_puzzle(ipuz_file, submission, show_solution):
    """Read an ipuz file, refusing the features the PDF cannot draw.

    Args:
        ipuz_file (str): Path to the input .ipuz JSON file.
        submission (bool): Whether the PDF is a submission.
        show_solution (bool): Whether the grid is filled with the solution.

    Returns:
        dict: The parsed puzzle data.
    """
    if submission:
        require = ("puzzle", "solution", "clues")
        reject = (
            BARS,
            MULTI_VALUES,
            OTHER_DIRECTIONS,
            UNNUMBERED_CLUES,
            MULTI_ENTRY_CLUES,
            CLUE_CELLS,
        )
    else:
        require = ("puzzle", "solution") if show_solution else ("puzzle",)
        reject = (BARS, MULTI_VALUES) if show_solution else (BARS,)

    return load_ipuz(
        ipuz_file,
        require=require,
        reject=reject,
        warn={
            STYLES: NOT_DRAWN,
            ORIENTED_STYLES: NOT_DRAWN,
            GIVENS: NOT_DRAWN,
            ZONES: NOT_DRAWN,
            FORMATTING: "shown as plain text",
            CLUE_FIELDS: "not shown",
        },
        unused_fields=(UNPRINTED_FIELDS, "not shown"),
    )


def clue_groups(data):
    """Collect a puzzle's clue lists in the order they are drawn.

    Args:
        data (dict): The parsed ipuz data.

    Returns:
        list[tuple]: ``(direction, heading, clues)`` for each clue list, with
            Across before Down and any other direction after them.
    """
    groups = []
    for key, clues in (data.get("clues") or {}).items():
        direction, heading = split_direction(key)
        groups.append((direction, plain_text(heading), clues))
    lead = {"Across": 0, "Down": 1}
    groups.sort(key=lambda group: lead.get(group[0], 2))
    return groups


def wrap_header_lines(text, font, size, width):
    """Wrap a header field to the width between the page margins.

    Words wider than the available width are broken across lines, so that even an
    unbroken title or copyright notice stays inside the page.

    Args:
        text (str): The text to wrap.
        font (str): Name of the font the text is set in.
        size (float): Font size in points.
        width (float): Width available in points.

    Returns:
        list[str]: The wrapped lines of text.
    """
    lines = []
    for paragraph in text.split("\n"):
        for line in simpleSplit(paragraph, font, size, width) or [""]:
            if pdfmetrics.stringWidth(line, font, size) <= width:
                lines.append(line)
                continue
            chunk = ""
            for char in line:
                if chunk and pdfmetrics.stringWidth(chunk + char, font, size) > width:
                    lines.append(chunk)
                    chunk = char
                else:
                    chunk += char
            if chunk:
                lines.append(chunk)
    return lines or [""]


def draw_header_block(c, text, y, width, font, size, leading, gap):
    """Draw a wrapped header field and return the y coordinate below it.

    Args:
        c (canvas.Canvas): The canvas to draw on.
        text (str): The text to draw.
        y (float): Baseline of the field's first line, in page coordinates.
        width (float): Maximum width of a line in points.
        font (str): Name of the font to set.
        size (float): Font size in points.
        leading (float): Distance between the baselines of wrapped lines.
        gap (float): Distance from the last line's baseline to the next field.

    Returns:
        float: The y coordinate for the next header field.
    """
    lines = wrap_header_lines(text, font, size, width)
    c.setFont(font, size)
    for i, line in enumerate(lines):
        c.drawString(HEADER_LEFT, y, line)
        y -= leading if i < len(lines) - 1 else gap
    return y


def draw_header(c, page_width, page_height, title, author, copyright_text):
    """Draw the title block above the grid.

    The title, author and copyright line are wrapped to the width between the page
    margins, and the header's height includes every line drawn.

    Args:
        c (canvas.Canvas): The canvas to draw on.
        page_width (float): Width of the page in points.
        page_height (float): Height of the page in points.
        title (str): The puzzle's title.
        author (str): The puzzle's author.
        copyright_text (str): The puzzle's copyright line, or an empty string.

    Returns:
        float: The height of the header, for laying out the rest of the page.
    """
    width = page_width - 2 * HEADER_LEFT
    y = page_height - HEADER_TOP

    y = draw_header_block(
        c,
        title,
        y,
        width,
        BODY_FONT_BOLD,
        HEADER_TITLE_SIZE,
        HEADER_TITLE_SIZE * HEADER_LINE_LEADING,
        HEADER_TITLE_GAP,
    )
    y = draw_header_block(
        c,
        author,
        y,
        width,
        BODY_FONT,
        HEADER_AUTHOR_SIZE,
        HEADER_AUTHOR_SIZE * HEADER_LINE_LEADING,
        HEADER_AUTHOR_GAP,
    )
    if copyright_text:
        y = draw_header_block(
            c,
            copyright_text,
            y,
            width,
            BODY_FONT_ITALIC,
            HEADER_COPYRIGHT_SIZE,
            HEADER_COPYRIGHT_SIZE * HEADER_LINE_LEADING,
            HEADER_COPYRIGHT_GAP,
        )

    y -= HEADER_RULE_GAP
    c.setLineWidth(HEADER_RULE_WIDTH)
    c.line(HEADER_LEFT, y, page_width - HEADER_LEFT, y)

    content_start_y = y - HEADER_TO_CONTENT
    return (page_height - content_start_y) - PAGE_MARGIN


def draw_submission_header(c, page_height, author, details):
    """Write the author's name, and their details below it, in the top-left corner.

    Args:
        c (canvas.Canvas): The canvas to draw on.
        page_height (float): Height of the page in points.
        author (str): The puzzle's author, or an empty string.
        details (list[str]): Further lines to print under the name.

    Returns:
        None
    """
    c.setFont(*SUBMISSION_AUTHOR_FONT)
    y = page_height - SUBMISSION_MARGIN - SUBMISSION_AUTHOR_FONT[1]
    for line in ([author] if author else []) + details:
        c.drawString(SUBMISSION_MARGIN, y, line)
        y -= SUBMISSION_AUTHOR_LEADING


def layout_submission_grid(page_width, page_height, rows, cols):
    """Centre the solved grid on the first page of a submission.

    Args:
        page_width (float): Width of the page in points.
        page_height (float): Height of the page in points.
        rows (int): Height of the puzzle grid.
        cols (int): Width of the puzzle grid.

    Returns:
        GridLayout: The grid's placement and cell size.
    """
    cell_size = min(SUBMISSION_GRID_WIDTH / cols, SUBMISSION_GRID_MAX_HEIGHT / rows)
    width = cell_size * cols
    height = cell_size * rows
    return GridLayout(
        rows=rows,
        cols=cols,
        cell_size=cell_size,
        x=(page_width - width) / 2,
        y=(page_height - height) / 2,
        width=width,
        height=height,
    )


def layout_puzzle_page(
    page_width, page_height, rows, cols, groups, header_height, orientation
):
    """Work out where the grid and the clue columns go on a puzzle page.

    The grid is sized from the puzzle's dimensions and the number of clue columns the
    puzzle wants. If that would make it taller than the space between the header and the
    bottom margin, the grid is scaled down to fit and the clue columns are re-picked
    from the room left beside it, so that a tall, narrow puzzle lays out on one page.

    Args:
        page_width (float): Width of the page in points.
        page_height (float): Height of the page in points.
        rows (int): Height of the puzzle grid.
        cols (int): Width of the puzzle grid.
        groups (list[tuple]): The clue lists, for their total length.
        header_height (float): Height taken by the title block.
        orientation (str): ``"left"`` or ``"right"`` placement of the grid.

    Returns:
        tuple[GridLayout, ColumnLayout]: The grid's placement and the clue columns'
            arrangement.
    """
    clue_length = sum(
        len(plain_text(clue_text(clue))) for _, _, clues in groups for clue in clues
    )
    num_columns, num_full_columns = choose_columns(rows, cols, clue_length)

    column_width = (
        page_width - 2 * SIDE_MARGIN - (num_columns - 1) * COLUMN_PADDING
    ) / num_columns

    grid_width = (
        page_width
        - 2 * SIDE_MARGIN
        - num_full_columns * (column_width + COLUMN_PADDING)
    )
    if num_columns == 2:
        grid_width = page_width - 2 * SIDE_MARGIN

    if num_full_columns == 0:
        grid_height = page_height * GRID_HEIGHT_RATIO
        grid_width = (grid_height / rows) * cols
        if grid_width > page_width - 2 * PAGE_MARGIN:
            grid_width = page_width - 2 * PAGE_MARGIN

    grid_height = (grid_width / cols) * rows

    grid_placement = "left" if orientation == "left" else "top"
    grid_x = (
        SIDE_MARGIN
        if grid_placement == "left"
        else page_width - SIDE_MARGIN - grid_width
    )
    if num_columns == 2:
        grid_x = (page_width - grid_width) / 2

    column_left = SIDE_MARGIN

    available_height = (
        page_height - (PAGE_MARGIN + header_height + GRID_TOP_GAP) - BOTTOM_MARGIN
    )
    if grid_height > available_height:
        grid_height = available_height
        grid_width = (grid_height / rows) * cols

        max_grid_width = (
            page_width - 2 * SIDE_MARGIN - 2 * MIN_COLUMN_WIDTH - 2 * COLUMN_PADDING
        )
        if grid_width > max_grid_width:
            grid_width = max_grid_width
            grid_height = (grid_width / cols) * rows

        grid_x = (
            SIDE_MARGIN
            if grid_placement == "left"
            else page_width - SIDE_MARGIN - grid_width
        )

        column_space = page_width - 2 * SIDE_MARGIN - grid_width - COLUMN_PADDING
        fitting = int(
            (column_space + COLUMN_PADDING) // (MIN_COLUMN_WIDTH + COLUMN_PADDING)
        )
        num_columns = max(2, min(num_columns, fitting))
        num_full_columns = num_columns
        column_width = (column_space - (num_columns - 1) * COLUMN_PADDING) / num_columns
        if grid_placement == "left":
            column_left = SIDE_MARGIN + grid_width + COLUMN_PADDING

    grid_y_limit = page_height - BOTTOM_MARGIN - grid_height - COPYRIGHT_PT
    cell_size = grid_width / cols
    grid_top = (
        PAGE_MARGIN + header_height + GRID_TOP_GAP
        if grid_placement == "top"
        else grid_y_limit
    )
    grid_y = page_height - (grid_top + grid_height)

    grid = GridLayout(
        rows=rows,
        cols=cols,
        cell_size=cell_size,
        x=grid_x,
        y=grid_y,
        width=grid_width,
        height=grid_height,
    )
    columns = ColumnLayout(
        columns=num_columns,
        full_columns=num_full_columns,
        width=column_width,
        left=column_left,
        header_height=header_height,
        grid_placement=grid_placement,
        grid_y_limit=grid_y_limit,
        grid_height=grid_height,
    )
    return grid, columns


def column_max_y(columns, column, page_height):
    """Lowest y a clue may reach in a column, in top-down coordinates.

    Args:
        columns (ColumnLayout): The clue columns' arrangement.
        column (int): The clue column being filled.
        page_height (float): Height of the page in points.

    Returns:
        float: The y coordinate, measured from the top, that the column's clues must not
            pass.
    """
    if columns.grid_placement == "left":
        if column < columns.columns - columns.full_columns:
            return columns.grid_y_limit - GRID_PADDING
        return page_height - BOTTOM_MARGIN - COPYRIGHT_PT
    if column < columns.full_columns:
        return page_height - BOTTOM_MARGIN - COPYRIGHT_PT
    return columns.grid_y_limit - GRID_PADDING


def grid_offset(columns, column):
    """Space taken by the grid above a clue column, in top-down coordinates.

    Args:
        columns (ColumnLayout): The clue columns' arrangement.
        column (int): The clue column being drawn.

    Returns:
        float: The grid's height plus its padding if the grid sits above this column,
            else 0.
    """
    if column >= columns.full_columns and columns.grid_placement == "top":
        return columns.grid_height + GRID_PADDING
    return 0


def longest_rebus(solution, block, empty):
    """Find the longest multi-character solution value in a puzzle.

    A solution cell holding more than one character is a rebus, and its length decides
    how small the grid letters must be set for it to fit inside a single cell.

    Args:
        solution (list): The ``"solution"`` grid.
        block: The file's ``"block"`` marker.
        empty: The file's ``"empty"`` marker.

    Returns:
        str: The longest rebus value, or an empty string if the grid has none.
    """
    longest = ""
    for row in solution:
        for cell in row:
            value = cell_value(cell, block, empty)
            if len(value) > len(longest):
                longest = value
    return longest


def letter_font_size(c, cell_size, longest_rebus=""):
    """Work out the font size to draw the grid letters in.

    Letters are normally sized from the cell. Where the grid has rebuses, the font is
    shrunk until the longest rebus fits across a cell, and that one size is used for
    every letter in the grid so they stay uniform.

    Args:
        c (canvas.Canvas): The canvas to measure text on.
        cell_size (float): Side of a grid cell in points.
        longest_rebus (str, optional): The longest multi-character solution value in the
            grid, or an empty string if there are no rebuses.

    Returns:
        float: The font size in points.
    """
    size = max(MIN_LETTER_PT, int(cell_size / LETTER_SIZE_RATIO))
    if not longest_rebus:
        return size
    available_width = cell_size - LETTER_LEFT_PADDING - LETTER_RIGHT_PADDING
    base_width = c.stringWidth(longest_rebus, GRID_LETTER_FONT, size)
    if base_width <= available_width:
        return size
    return size * available_width / base_width


def draw_solution_letter(
    c, solution, r, col, x, y, cell_size, font_size, ink, block, empty
):
    """Draw a cell's solution letter centred in the cell, if it has one.

    Args:
        c (canvas.Canvas): The canvas to draw on.
        solution (list): The ``"solution"`` grid.
        r (int): Row of the cell.
        col (int): Column of the cell.
        x (float): X coordinate of the cell's lower left corner.
        y (float): Y coordinate of the cell's lower left corner.
        cell_size (float): Side of the cell in points.
        font_size (float): Size of the grid letters in points.
        ink (tuple): The colour the cell's markings are drawn in.
        block: The file's ``"block"`` marker.
        empty: The file's ``"empty"`` marker.

    Returns:
        None
    """
    if not (r < len(solution) and col < len(solution[r])):
        return
    letter = cell_value(solution[r][col], block, empty)
    if not letter:
        return

    c.setFont(GRID_LETTER_FONT, font_size)
    letter_width = c.stringWidth(letter, GRID_LETTER_FONT, font_size)
    available_width = cell_size - LETTER_LEFT_PADDING - LETTER_RIGHT_PADDING
    available_height = cell_size - LETTER_BOTTOM_PADDING - LETTER_TOP_PADDING
    lx = x + LETTER_LEFT_PADDING + (available_width - letter_width) / 2
    ly = y + LETTER_BOTTOM_PADDING + (available_height - font_size) / 2

    c.setFillColorRGB(*(ink if ink == WHITE else BLACK))
    c.drawString(lx, ly, letter)
    c.setFillColorRGB(*ink)


def draw_grid(c, puzzle, solution, grid, show_solution, block, empty, styles):
    """Draw every cell of the puzzle grid, filling in the solution if asked.

    Blocks are filled black, and cells that ipuz marks as omitted are left undrawn.
    Circled squares are drawn with a circle inscribed in the square, shaded squares with
    their style's colour, and on a shading dark enough to swallow black ink the markings
    are drawn in white instead.

    Args:
        c (canvas.Canvas): The canvas to draw on.
        puzzle (list): The ``"puzzle"`` grid.
        solution (list): The ``"solution"`` grid, or an empty list.
        grid (GridLayout): Where the grid sits and how big its cells are.
        show_solution (bool): Whether to fill each cell with its solution letter.
        block: The file's ``"block"`` marker.
        empty: The file's ``"empty"`` marker.
        styles (dict): The file's named styles.

    Returns:
        None
    """
    letter_size = (
        letter_font_size(c, grid.cell_size, longest_rebus(solution, block, empty))
        if show_solution
        else 0
    )
    c.setLineWidth(GRID_LINE_WIDTH)
    for r in range(grid.rows):
        for col in range(grid.cols):
            cell = puzzle[r][col]
            if is_omitted(cell):
                continue

            x = grid.x + col * grid.cell_size
            y = grid.y + (grid.rows - 1 - r) * grid.cell_size

            if is_block(cell, block):
                c.setFillColorRGB(*BLACK)
                c.rect(x, y, grid.cell_size, grid.cell_size, fill=1)
                continue

            shading = cell_background_color(cell, styles)
            background = shading or WHITE
            ink = foreground_on(background)

            c.setFillColorRGB(*background)
            c.rect(x, y, grid.cell_size, grid.cell_size, fill=1)
            c.setFillColorRGB(*ink)

            label = cell_label(cell, empty, block)
            if is_circled(cell, styles):
                draw_circle(c, x, y, grid.cell_size, label, ink)

            if show_solution:
                draw_solution_letter(
                    c,
                    solution,
                    r,
                    col,
                    x,
                    y,
                    grid.cell_size,
                    letter_size,
                    ink,
                    block,
                    empty,
                )

            if label:
                number_size = number_font_size(grid.cell_size)
                c.setFont(NUMBER_FONT, number_size)
                c.setFillColorRGB(*ink)
                c.drawString(x + NUMBER_INSET, y + grid.cell_size - number_size, label)


def draw_submission_pages(c, groups, answers, left, right, page_height):
    """Draw the clue and solution pages that follow a submission's grid page.

    Every clue is set in a left column, left-aligned, with its solution opposite it in a
    right column, right-aligned. The clue column starts at ``left`` and the solution
    column ends at ``right``, so that both line up with the edges of the grid on the
    first page. Clue lists are drawn in the order given, each under its own heading, and
    continue onto further pages as needed. Clue numbers hang to the left of the clue
    text, so that a clue that runs over several lines stays aligned.

    Args:
        c (canvas.Canvas): The canvas to draw on, whose first page is already done.
        groups (list[tuple]): ``(direction, heading, clues)`` for each clue list, in the
            order to draw them.
        answers (dict): The answers, as returned by :func:`solution_answers`.
        left (float): The x coordinate of the left edge of the clue column.
        right (float): The x coordinate of the right edge of the solution column.
        page_height (float): Height of the page in points.

    Returns:
        None
    """
    font, bold, size = BODY_FONT, BODY_FONT_BOLD, SUBMISSION_FONT_SIZE
    line_height = SUBMISSION_LINE_HEIGHT
    top = page_height - SUBMISSION_TOP

    rows = []
    for direction, heading, clues in groups:
        entries = []
        for clue in clues:
            number = clue_number(clue)
            answer = answers.get((direction, number), "")
            if not answer:
                print_warning(
                    f"no solution found for the {direction} clue '{number}'; "
                    "its solution is left blank."
                )
            entries.append((clue_heading(clue), plain_text(clue_text(clue)), answer))
        if entries:
            rows.append((heading, entries))

    total_width = right - left
    answer_width = min(
        max(
            (
                c.stringWidth(a, font, size)
                for _, entries in rows
                for _, _, a in entries
            ),
            default=0,
        ),
        total_width * SUBMISSION_MAX_ANSWER_SHARE,
    )
    number_width = (
        max(
            (
                c.stringWidth(f"{num}.", bold, size)
                for _, entries in rows
                for num, _, _ in entries
            ),
            default=0,
        )
        + SUBMISSION_NUMBER_GAP
    )
    text_width = total_width - answer_width - SUBMISSION_COLUMN_GAP - number_width

    c.showPage()
    y = top

    def make_room(needed):
        nonlocal y
        if y - needed < SUBMISSION_BOTTOM:
            c.showPage()
            y = top

    for index, (heading, entries) in enumerate(rows):
        if index:
            y -= SUBMISSION_GROUP_GAP
        first_lines = simpleSplit(entries[0][1], font, size, text_width) or [""]
        make_room(line_height * 2 + len(first_lines) * line_height)

        c.setFont(bold, SUBMISSION_HEADING_SIZE)
        c.drawString(left, y, heading)
        heading_width = c.stringWidth(heading, bold, SUBMISSION_HEADING_SIZE)
        c.setLineWidth(HEADING_RULE_WIDTH)
        c.line(left, y - HEADING_RULE_GAP, left + heading_width, y - HEADING_RULE_GAP)
        y -= line_height + SUBMISSION_HEADING_GAP

        for num, text, answer in entries:
            lines = simpleSplit(text, font, size, text_width) or [""]
            make_room(len(lines) * line_height)

            if num:
                c.setFont(bold, size)
                c.drawString(left, y, f"{num}.")
            c.setFont(font, size)
            for i, line in enumerate(lines):
                c.drawString(left + number_width, y, line)
                if i == 0:
                    c.drawRightString(right, y, answer)
                y -= line_height
            y -= SUBMISSION_ENTRY_SPACING


def clue_arrays(groups):
    """Flatten the clue lists into arrays of clue text and clue numbers.

    Each list's first clue has its heading put on a line of its own above it, and an
    empty clue separates one list from the next.

    Args:
        groups (list[tuple]): ``(direction, heading, clues)`` for each clue list.

    Returns:
        tuple[list[list[str]], list[list[str]]]: The clue texts and the clue numbers,
            list by list.
    """
    clues_by_list = []
    numbers_by_list = []
    for index, (_, heading, clues) in enumerate(groups):
        these_clues = []
        these_numbers = []
        for i, clue in enumerate(clues):
            number = clue_heading(clue)
            text = plain_text(clue_text(clue))
            these_clues.append(f"{heading}\n{text}" if i == 0 else text)
            these_numbers.append(number)
        if index < len(groups) - 1:
            these_clues.append("")
            these_numbers.append("")
        clues_by_list.append(these_clues)
        numbers_by_list.append(these_numbers)
    return clues_by_list, numbers_by_list


def spare_padding(
    max_y, header_height, heading_pt, lines, clues, clue_pt, line_padding
):
    """Work out the padding to leave between the clues of a column.

    Divides the space left in the column, after its clues, between the gaps between
    them, the way JavaScript would when there is only one clue.

    Args:
        max_y (float): The column's lowest allowed y, in top-down coordinates.
        header_height (float): Height taken by the title block.
        heading_pt (float): Extra height taken by the column's heading.
        lines (int): Lines of text in the column.
        clues (int): Clues in the column.
        clue_pt (float): Font size of the clues.
        line_padding (float): Extra space after each line.

    Returns:
        float: The padding between clues, which may be infinity or NaN.
    """
    return js_divide(
        (max_y - (PAGE_MARGIN + header_height + heading_pt))
        - lines * (clue_pt + line_padding),
        clues - 1,
    )


def usable_padding(padding, clue_pt):
    """Clamp a column's clue padding to a value that can be drawn.

    The fitting pass shares a column's spare space between its clues, so a column
    holding a single clue, or one that has overflowed the page, can produce infinity,
    minus infinity or NaN. Padding that is not a finite number, or is wider than the
    column, is reset to a small fixed share of the font size, so that a clue is never
    pushed off the page.

    Args:
        padding (float): The padding worked out by the fitting pass.
        clue_pt (float): Font size of the clues.

    Returns:
        float: The padding to use, which is always a finite number.
    """
    if not math.isfinite(padding) or padding > MAX_COLUMN_PADDING_RATIO * clue_pt:
        return COLUMN_PADDING_RESET_RATIO * clue_pt
    return padding


def fit_clues(c, clues_by_list, numbers_by_list, columns, page_height, font):
    """Choose the clue font size and spacing that fill the columns.

    Clues run down columns whose number is chosen from the puzzle's dimensions and clue
    length; columns that do not run the full page sit beside the grid instead; and the
    clue font is grown or shrunk until the clues just fill their columns, with the
    leftover space shared out between them.

    Args:
        c (canvas.Canvas): The canvas to measure text on.
        clues_by_list (list[list[str]]): The clue texts, list by list.
        numbers_by_list (list[list[str]]): The clue numbers, list by list.
        columns (ColumnLayout): The clue columns' arrangement.
        page_height (float): Height of the page in points.
        font (str): Name of the font the clues are set in.

    Returns:
        ClueFit: The chosen font size and spacing.
    """
    max_number_length = max(
        (len(number) for numbers in numbers_by_list for number in numbers if number),
        default=1,
    )

    clue_pt = MAX_CLUE_PT
    max_pt = MAX_CLUE_PT
    line_padding = 0
    clue_padding = clue_pt * CLUE_SPACING
    column_padding = {}
    manual_spacing = columns.full_columns == 0
    spacing_strictness = SPACING_STRICTNESS
    emergency_button = 0
    skip_column = False
    max_line_ypos = page_height - BOTTOM_MARGIN - COPYRIGHT_PT

    for _ in range(FIT_ATTEMPTS):
        if manual_spacing:
            break

        number_margin = c.stringWidth("9" * max_number_length, font, clue_pt)
        line_margin = LINE_MARGIN_SPACES * c.stringWidth(" ", font, clue_pt)
        line_ypos = PAGE_MARGIN + columns.header_height + clue_pt
        my_column = 0
        clues_in_column = 0
        lines_in_column = 0
        heading_pt = 0
        skip_column = False

        for clues in clues_by_list:
            for i, clue in enumerate(clues):
                max_line_ypos = column_max_y(columns, my_column, page_height)
                lines = wrap_clue(
                    clue,
                    columns.width - (number_margin + line_margin),
                    font,
                    clue_pt,
                    i == 0,
                )

                if (
                    line_ypos + (len(lines) - 1) * (clue_pt + line_padding)
                ) > max_line_ypos:
                    column_padding[my_column] = spare_padding(
                        max_line_ypos,
                        columns.header_height,
                        heading_pt,
                        lines_in_column,
                        clues_in_column,
                        clue_pt,
                        line_padding,
                    )
                    my_column += 1
                    line_ypos = PAGE_MARGIN + columns.header_height + clue_pt
                    clues_in_column = 0
                    lines_in_column = 0
                    heading_pt = 0
                elif (not lines or not lines[0]) and (
                    line_ypos + EMPTY_CLUE_LINES * (clue_pt + line_padding)
                    > max_line_ypos
                ):
                    skip_column = True
                    column_padding[my_column] = spare_padding(
                        max_line_ypos,
                        columns.header_height,
                        heading_pt,
                        lines_in_column,
                        clues_in_column,
                        clue_pt,
                        line_padding,
                    )
                    my_column += 1
                    line_ypos = PAGE_MARGIN + columns.header_height + clue_pt
                    clues_in_column = 0
                    lines_in_column = 0
                    heading_pt = 0

                for j, line in enumerate(lines):
                    lines_in_column += 1

                    if (
                        line_ypos == PAGE_MARGIN + columns.header_height + clue_pt
                        and not line
                    ):
                        line_ypos -= clue_pt + clue_padding + line_padding
                        lines_in_column -= 1
                        clues_in_column -= 1

                    if i == 0 and j == 0:
                        heading_pt += HEADING_EXTRA
                        line_ypos += (
                            clue_pt + line_padding + clue_padding + HEADING_EXTRA
                        )
                        clues_in_column += 1
                    else:
                        line_ypos += clue_pt + line_padding

                clues_in_column += 1
                line_ypos += clue_padding

        column_padding[my_column] = spare_padding(
            max_line_ypos,
            columns.header_height,
            0,
            lines_in_column,
            clues_in_column,
            clue_pt,
            line_padding,
        )

        if my_column > columns.columns - 1:
            clue_pt -= clue_pt / (
                SHRINK_FAST_DIVISOR
                if my_column > columns.columns
                else SHRINK_SLOW_DIVISOR
            )
            clue_padding = clue_pt * CLUE_SPACING
        elif my_column < columns.columns - 1:
            clue_pt = min(clue_pt + clue_pt / GROW_DIVISOR, max_pt)
            clue_padding = clue_pt * CLUE_SPACING
        elif (
            column_padding[my_column]
            > spacing_strictness * column_padding.get(my_column - 1, math.nan)
        ) and clue_padding < MAX_CLUE_PADDING_RATIO * clue_pt:
            clue_padding += clue_pt / SPACING_STEP_DIVISOR
            emergency_button += 1
            if emergency_button > EMERGENCY_LIMIT:
                clue_pt = max_pt
                clue_padding = clue_pt * CLUE_SPACING
                spacing_strictness += SPACING_STRICTNESS_STEP
                emergency_button = 0
        else:
            candidate = ClueFit(
                size=clue_pt,
                line_padding=line_padding,
                column_padding=column_padding,
                skip_column=skip_column,
                manual_spacing=manual_spacing,
                number_length=max_number_length,
            )
            if clues_fit_on_page(
                c, clues_by_list, numbers_by_list, columns, page_height, candidate, font
            ):
                break
            max_pt = clue_pt - clue_pt / SHRINK_FAST_DIVISOR
            clue_pt = max_pt
            clue_padding = clue_pt * CLUE_SPACING

    return ClueFit(
        size=clue_pt,
        line_padding=line_padding,
        column_padding=column_padding,
        skip_column=skip_column,
        manual_spacing=manual_spacing,
        number_length=max_number_length,
    )


def clue_layout_events(
    c, clues_by_list, numbers_by_list, columns, page_height, fit, font
):
    """Walk the clue page in drawing order, yielding each thing to draw.

    The same walk draws the page and, while fitting, checks that the clues really stay
    inside their columns.

    Args:
        c (canvas.Canvas): The canvas to measure text on.
        clues_by_list (list[list[str]]): The clue texts, list by list.
        numbers_by_list (list[list[str]]): The clue numbers, list by list.
        columns (ColumnLayout): The clue columns' arrangement.
        page_height (float): Height of the page in points.
        fit (ClueFit): The font size and spacing to lay the clues out with.
        font (str): Name of the font the clues are set in.

    Yields:
        tuple[str, float, float, str, float]: ``(kind, x, y, text, size)``, where
            ``kind`` is ``"heading"``, ``"number"`` or ``"line"``, ``x`` and ``y`` are
            the coordinates to draw at, and ``size`` is the font size.
    """
    clue_pt = fit.size
    line_padding = fit.line_padding
    column_padding = fit.column_padding
    skip_column = fit.skip_column
    manual_spacing = fit.manual_spacing

    number_margin = c.stringWidth("9" * fit.number_length, font, clue_pt)
    number_xpos = columns.left + number_margin
    line_margin = LINE_MARGIN_SPACES * c.stringWidth(" ", font, clue_pt)
    line_xpos = number_xpos + line_margin
    line_ypos = PAGE_MARGIN + columns.header_height + clue_pt
    my_column = 0
    clue_padding = usable_padding(
        column_padding.get(0, clue_pt * CLUE_SPACING), clue_pt
    )

    if manual_spacing:
        clue_padding = clue_pt * CLUE_SPACING
        clue_pt = MAX_CLUE_PT

    for group, (clues, numbers) in enumerate(
        zip(clues_by_list, numbers_by_list, strict=False)
    ):
        for i, (clue, number) in enumerate(zip(clues, numbers, strict=False)):
            max_line_ypos = column_max_y(columns, my_column, page_height)
            lines = wrap_clue(
                clue,
                columns.width - (number_margin + line_margin),
                font,
                clue_pt,
                i == 0,
            )

            if not manual_spacing and (
                (
                    line_ypos + (len(lines) - 1) * (clue_pt + line_padding)
                    > max_line_ypos + FIT_EPSILON
                )
                or ((not lines or not lines[0]) and skip_column)
            ):
                my_column += 1
                number_xpos = (
                    columns.left
                    + number_margin
                    + my_column * (columns.width + COLUMN_PADDING)
                )
                line_xpos = number_xpos + line_margin
                line_ypos = PAGE_MARGIN + columns.header_height + clue_pt
                clue_padding = usable_padding(
                    column_padding.get(my_column, clue_pt * CLUE_SPACING), clue_pt
                )

            for j, line in enumerate(lines):
                if (
                    line_ypos == PAGE_MARGIN + columns.header_height + clue_pt
                    and not line
                ):
                    line_ypos -= clue_pt + clue_padding + line_padding

                if i == 0 and j == 0:
                    if manual_spacing and group == 1:
                        my_column += 1
                        number_xpos = (
                            columns.left
                            + number_margin
                            + my_column * (columns.width + COLUMN_PADDING)
                        )
                        line_xpos = number_xpos + line_margin
                        line_ypos = PAGE_MARGIN + columns.header_height + clue_pt

                    line_ypos += HEADING_EXTRA
                    yield (
                        "heading",
                        line_xpos,
                        page_height - (line_ypos + grid_offset(columns, my_column)),
                        line,
                        clue_pt + HEADING_FONT_EXTRA,
                    )
                    line_ypos += clue_pt + line_padding + clue_padding
                    yield (
                        "number",
                        number_xpos,
                        page_height - (line_ypos + grid_offset(columns, my_column)),
                        number,
                        clue_pt,
                    )
                else:
                    if j == 0:
                        yield (
                            "number",
                            number_xpos,
                            page_height - (line_ypos + grid_offset(columns, my_column)),
                            number,
                            clue_pt,
                        )
                    yield (
                        "line",
                        line_xpos,
                        page_height - (line_ypos + grid_offset(columns, my_column)),
                        line,
                        clue_pt,
                    )
                    line_ypos += clue_pt + line_padding

            line_ypos += clue_padding


def clues_fit_on_page(
    c, clues_by_list, numbers_by_list, columns, page_height, fit, font
):
    """Check that laid-out clues stay inside the clue columns and the page.

    The fitting pass estimates a column's space from the padding it is trying, while
    drawing uses each column's own recorded padding, so a tight puzzle can spill past
    its last column. This replays the drawing walk to catch that.

    Args:
        c (canvas.Canvas): The canvas to measure text on.
        clues_by_list (list[list[str]]): The clue texts, list by list.
        numbers_by_list (list[list[str]]): The clue numbers, list by list.
        columns (ColumnLayout): The clue columns' arrangement.
        page_height (float): Height of the page in points.
        fit (ClueFit): The layout to check.
        font (str): Name of the font the clues are set in.

    Returns:
        bool: True if every clue is drawn within the columns and on the page.
    """
    right = (
        columns.left
        + columns.columns * columns.width
        + (columns.columns - 1) * COLUMN_PADDING
    )
    return all(
        x <= right + FIT_EPSILON and -FIT_EPSILON <= y <= page_height + FIT_EPSILON
        for _, x, y, _, _ in clue_layout_events(
            c, clues_by_list, numbers_by_list, columns, page_height, fit, font
        )
    )


def draw_fitted_clues(
    c, clues_by_list, numbers_by_list, columns, page_height, fit, font, bold
):
    """Draw the clue lists using the layout chosen by :func:`fit_clues`.

    Args:
        c (canvas.Canvas): The canvas to draw on.
        clues_by_list (list[list[str]]): The clue texts, list by list.
        numbers_by_list (list[list[str]]): The clue numbers, list by list.
        columns (ColumnLayout): The clue columns' arrangement.
        page_height (float): Height of the page in points.
        fit (ClueFit): The chosen font size and spacing.
        font (str): Name of the font the clues are set in.
        bold (str): Name of the bold font used for headings and numbers.

    Returns:
        None
    """
    c.setFont(font, fit.size)
    for kind, x, y, text, size in clue_layout_events(
        c, clues_by_list, numbers_by_list, columns, page_height, fit, font
    ):
        if kind == "heading":
            c.setFont(bold, size)
            c.drawString(x, y, text)
            c.setLineWidth(HEADING_RULE_WIDTH)
            c.line(
                x,
                y - HEADING_RULE_GAP,
                x + c.stringWidth(text, bold, size),
                y - HEADING_RULE_GAP,
            )
        elif kind == "number":
            c.setFont(CLUE_NUMBER_FONT, size)
            c.drawRightString(x, y, text)
        else:
            c.setFont(font, size)
            c.drawString(x, y, text)


def draw_clue_lists(c, groups, columns, page_height):
    """Lay out and draw the puzzle's clue lists around the grid.

    Args:
        c (canvas.Canvas): The canvas to draw on.
        groups (list[tuple]): ``(direction, heading, clues)`` for each clue list, in the
            order to draw them.
        columns (ColumnLayout): The clue columns' arrangement.
        page_height (float): Height of the page in points.

    Returns:
        None
    """
    font, bold = BODY_FONT, BODY_FONT_BOLD
    clues_by_list, numbers_by_list = clue_arrays(groups)
    if not any(any(clues) for clues in clues_by_list):
        return

    fit = fit_clues(c, clues_by_list, numbers_by_list, columns, page_height, font)
    draw_fitted_clues(
        c, clues_by_list, numbers_by_list, columns, page_height, fit, font, bold
    )


def create_crossword_pdf(
    ipuz_file,
    pdf_file,
    orientation="right",
    show_solution=False,
    submission=False,
    details_file=None,
):
    """Render an ipuz crossword puzzle as a formatted PDF.

    Reads a crossword puzzle in ipuz JSON format, draws the title, author, and copyright
    line, then lays out the puzzle grid alongside its clue lists, wrapping clues into
    columns and spilling onto additional pages as needed. Can optionally fill in the
    solution.

    Blocks are recognised by the file's own block marker, and cells that ipuz marks as
    omitted are left undrawn. Circled squares are drawn with a circle inscribed in the
    square, which omits the arc behind the square's clue number. Shaded squares are
    filled with their ``"color"`` style: a hex value is used as given, while a numbered
    colour is read from a fixed palette (see :func:`shared.cell_background_color`). On a
    shading dark enough to swallow black ink, the square's number, circle, and solution
    letter are drawn in white instead. Parts of the puzzle that the PDF cannot show,
    such as other cell styles and colours it cannot read, are reported in a warning, and
    a puzzle that relies on bars between cells is refused.

    Args:
        ipuz_file (str): Path to the input .ipuz JSON file.
        pdf_file (str): Path where the generated PDF will be saved.
        orientation (str, optional): Layout orientation for the grid. Use "left" to
            place the grid in the bottom-left corner with clues above and to its right,
            or "right" (the default) to place the grid in the top-right corner with
            clues below and to its left.
        show_solution (bool, optional): Whether to fill the grid with the solution.
        submission (bool, optional): Whether to lay the PDF out for submitting the
            puzzle. The first page carries only the author's name, in its top-left
            corner, and the solved grid, centred on the page. The pages after it list
            every Across clue and then every Down clue, each clue left-aligned in a
            left column with its solution right-aligned in a right column. The two
            columns span the width of the grid. This mode always fills in the
            solution, ignores `orientation`, and needs the file to hold a solution and
            its clues. The author's name is set in bold.
        details_file (str, optional): Path to a text file holding the author's details,
            used only in submission mode. Its lines are set directly below the author's
            name, in the same bold font. Blank lines are skipped.

    Returns:
        None

    Raises:
        SystemExit: If `ipuz_file` cannot be found, cannot be parsed, or uses a feature
            that cannot be drawn, or if `details_file` cannot be read; the program
            prints an error message and exits with status code 1
    """
    show_solution = show_solution or submission
    details = read_details(details_file) if submission and details_file else []
    data = load_puzzle(ipuz_file, submission, show_solution)

    directory = os.path.dirname(pdf_file)
    if directory:
        os.makedirs(directory, exist_ok=True)

    c = canvas.Canvas(pdf_file, pagesize=letter)
    c._doc.info = PuzzleInfo()
    page_width, page_height = letter

    title = "Crossword Puzzle"
    if data.get("title") is not None:
        title = plain_text(data["title"])
    author = plain_text(data.get("author"))
    copyright_text = plain_text(data.get("copyright"))

    c.setTitle(title)
    c.setAuthor(author)

    rows = data["dimensions"]["height"]
    cols = data["dimensions"]["width"]
    puzzle = data["puzzle"]
    solution = data.get("solution") or []
    block, empty = markers(data)
    styles = named_styles(data)
    groups = clue_groups(data)

    if submission:
        grid = layout_submission_grid(page_width, page_height, rows, cols)
        draw_submission_header(c, page_height, author, details)
        draw_grid(c, puzzle, solution, grid, show_solution, block, empty, styles)
        draw_submission_pages(
            c,
            groups,
            solution_answers(puzzle, solution, block, empty),
            grid.x,
            grid.x + grid.width,
            page_height,
        )
    else:
        header_height = draw_header(
            c, page_width, page_height, title, author, copyright_text
        )
        grid, columns = layout_puzzle_page(
            page_width,
            page_height,
            rows,
            cols,
            groups,
            header_height,
            orientation,
        )
        draw_grid(c, puzzle, solution, grid, show_solution, block, empty, styles)
        draw_clue_lists(c, groups, columns, page_height)

    c.save()
    print(f"Successfully created {pdf_file}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Convert an ipuz crossword puzzle file into a formatted PDF."
    )
    parser.add_argument("ipuz_file", help="Path to the input .ipuz JSON file.")
    parser.add_argument(
        "--out",
        default=None,
        help=(
            "Path where the generated PDF will be saved (default: <name>.pdf, "
            "<name>_solution.pdf in solution mode, or <name>_submission.pdf in "
            "submission mode)."
        ),
    )
    parser.add_argument(
        "orientation",
        nargs="?",
        default="right",
        choices=["left", "right"],
        help='Grid orientation: "left" or "right" (default: "right").',
    )
    parser.add_argument(
        "-s",
        "--solution",
        action="store_true",
        help="Generate the PDF in solution mode (grid filled out).",
    )
    parser.add_argument(
        "--submission",
        action="store_true",
        help=(
            "Generate the PDF in submission mode: the author's name and the solved "
            "grid on the first page, followed by the Across and then the Down clues "
            "with their solutions. Cannot be combined with --solution."
        ),
    )
    parser.add_argument(
        "--details",
        default=None,
        metavar="FILE",
        help=(
            "Path to a text file holding the author's details, to be printed below "
            "the author's name in submission mode. Requires --submission."
        ),
    )

    args = parser.parse_args()
    if args.submission and args.solution:
        parser.error("--submission cannot be combined with --solution.")
    if args.details and not args.submission:
        parser.error("--details requires --submission.")

    out_file = args.out
    if out_file is None:
        stem = os.path.splitext(os.path.basename(args.ipuz_file))[0]
        suffix = ""
        if args.submission:
            suffix = "_submission"
        elif args.solution:
            suffix = "_solution"
        out_file = f"{stem}{suffix}.pdf"

    create_crossword_pdf(
        args.ipuz_file,
        out_file,
        args.orientation,
        args.solution,
        args.submission,
        args.details,
    )
