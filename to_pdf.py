import argparse
import math
import os
import sys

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

GRID_LINE_WIDTH = 1

PAGE_MARGIN = 36
SIDE_MARGIN = 36
BOTTOM_MARGIN = 36
COPYRIGHT_PT = 8
COLUMN_PADDING = 10
GRID_PADDING = 20
MAX_CLUE_PT = 14
CLUE_SPACING = 0.3

ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")


def register_asset_font(name, filename):
    """Register a TrueType font from the assets folder with reportlab.

    Args:
        name (str): The name to use for the font in reportlab calls.
        filename (str): The font file's name inside the assets folder.

    Returns:
        None
    """
    pdfmetrics.registerFont(TTFont(name, os.path.join(ASSETS_DIR, filename)))


BODY_FONT = "Saira-Regular"
BODY_FONT_BOLD = "Saira-Bold"
BODY_FONT_ITALIC = "Saira-Italic"
register_asset_font(BODY_FONT, "Saira-Regular.ttf")
register_asset_font(BODY_FONT_BOLD, "Saira-Bold.ttf")
register_asset_font(BODY_FONT_ITALIC, "Saira-Italic.ttf")

NUMBER_FONT = "Saira_Condensed-SemiBold"
register_asset_font(NUMBER_FONT, "Saira_Condensed-SemiBold.ttf")
NUMBER_INSET = 1.5

GRID_LETTER_FONT = "Saira-SemiBold"
register_asset_font(GRID_LETTER_FONT, "Saira-SemiBold.ttf")

CLUE_NUMBER_FONT = GRID_LETTER_FONT

LETTER_LEFT_PADDING = 0.5
LETTER_RIGHT_PADDING = 0
LETTER_BOTTOM_PADDING = 0
LETTER_TOP_PADDING = 0

CIRCLE_WIDTH = 0.035
CIRCLE_MIN_WIDTH = 0.5
CIRCLE_CLEARANCE = 0.035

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
        float: The font size in points, scaled with the cell but never smaller
            than 5.5 points.
    """
    return max(5.5, cell_size / 3.5)


def js_divide(numerator, denominator):
    """Divide the way JavaScript does, for parity with the web exporter.

    Args:
        numerator (float): The value to divide.
        denominator (float): The value to divide by.

    Returns:
        float: ``numerator / denominator``, or infinity (or NaN) where JavaScript
            would give one instead of raising on a zero denominator.
    """
    if denominator == 0:
        if numerator == 0:
            return math.nan
        return math.inf if numerator > 0 else -math.inf
    return numerator / denominator


def choose_columns(rows, cols, clue_length):
    """Choose how many clue columns to use, and how many run the full page.

    Follows the web exporter: tall puzzles get many columns, wide puzzles fewer,
    and puzzles with short clues just enough columns to hold them. The columns
    that do not run the full page sit beside the grid instead.

    Args:
        rows (int): Height of the puzzle grid.
        cols (int): Width of the puzzle grid.
        clue_length (int): Total number of characters across all clues.

    Returns:
        tuple[int, int]: The number of clue columns and the number of them that
            run the full height of the page.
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
        text (str): The clue text, whose first line is the heading when
            `has_header` is set.
        width (float): Width available to the clue in points.
        font (str): Name of the font the clue is set in.
        size (float): Font size in points.
        has_header (bool, optional): Whether the first line is a heading that is
            never wrapped. Defaults to False.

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

    A dark shading would swallow the usual black ink, so white is used there instead;
    on a light shading, and on an unshaded white square, the ink stays black.

    Args:
        rgb (tuple): The ``(r, g, b)`` background colour of the cell, each component
            between 0 and 1.

    Returns:
        tuple: ``(1, 1, 1)`` if the background is dark, else ``(0, 0, 0)``.
    """
    luminance = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    return (1, 1, 1) if luminance < 0.5 else (0, 0, 0)


def draw_circle(c, x, y, cell_size, label=None, color=(0, 0, 0)):
    """Draw the circle of a circled square.

    The circle is the largest that fits inside the cell's border. Where the cell's
    clue number would overlap it, the arc behind the number is left out, so the number
    sits clear of the circle with the rest of the circle unbroken.

    The number occupies a box in the top left corner of the cell. Where the corner of
    that box nearest the centre lies on or outside the circle, the circle never meets
    the box and is drawn whole. Otherwise the circle crosses the box's right edge near
    the top of the cell and its bottom edge near the left, and the arc between those
    two points is the part that is left out.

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
            ``(direction, number)``. An entry is also keyed by the label its first
            cell carries, if that differs from the number, so that clues numbered by
            either can find it.
    """
    answers = {}
    for entry in extract_entries(puzzle, block, empty):
        word = "".join(
            letter_at(solution, r, col, block, empty) for r, col in entry["cells"]
        )
        answers[(entry["direction"], str(entry["number"]))] = word
        answers.setdefault((entry["direction"], entry["label"]), word)
    return answers


def read_details(details_file):
    """Read an author's details from a text file.

    Args:
        details_file (str): Path to a UTF-8 text file holding the details, one line
            of the details per line of the file.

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


def draw_submission_pages(c, groups, answers, left, right, page_height):
    """Draw the clue and solution pages that follow a submission's grid page.

    Every clue is set in a left column, left-aligned, with its solution opposite it
    in a right column, right-aligned. The clue column starts at ``left`` and the
    solution column ends at ``right``, so that both line up with the edges of the
    grid on the first page. Clue lists are drawn in the order given, each under its
    own heading, and continue onto further pages as needed. Clue numbers hang to the
    left of the clue text, so that a clue that runs over several lines stays aligned.

    Args:
        c (canvas.Canvas): The canvas to draw on, whose first page is already done.
        groups (list[tuple]): ``(direction, heading, clues)`` for each clue list, in
            the order to draw them.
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
        + 4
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
            y -= 8
        first_lines = simpleSplit(entries[0][1], font, size, text_width) or [""]
        make_room(line_height * 2 + len(first_lines) * line_height)

        c.setFont(bold, 12)
        c.drawString(left, y, heading)
        heading_width = c.stringWidth(heading, bold, 12)
        c.setLineWidth(0.5)
        c.line(left, y - 1.5, left + heading_width, y - 1.5)
        y -= line_height + 3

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
    colour is read from a fixed palette (see :func:`cell_background_color`). On a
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
            clues below and to its left, matching the web PDF exporter's default.
        show_solution (bool, optional): Whether to fill the grid with the solution.
        submission (bool, optional): Whether to lay the PDF out for submitting the
            puzzle. The first page carries only the author's name, in its top-left
            corner, and the solved grid, centred on the page. The pages after it list
            every Across clue and then every Down clue, each clue left-aligned in a
            left column with its solution right-aligned in a right column. The two
            columns span the width of the grid. This mode always fills in the
            solution, ignores `orientation`, and needs the file to hold a solution
            and its clues. The author's name is set in bold.
        details_file (str, optional): Path to a text file holding the author's
            details, used only in submission mode. Its lines are set directly below
            the author's name, in the same bold font. Blank lines are skipped.

    Returns:
        None

    Raises:
        SystemExit: If `ipuz_file` cannot be found, cannot be parsed, or uses a feature
            that cannot be drawn, or if `details_file` cannot be read; the program
            prints an error message and exits with status code 1
    """
    details = read_details(details_file) if submission and details_file else []

    if submission:
        show_solution = True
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
        require = ("puzzle",)
        reject = (BARS, MULTI_VALUES) if show_solution else (BARS,)

    data = load_ipuz(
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

    directory = os.path.dirname(pdf_file)
    if directory:
        os.makedirs(directory, exist_ok=True)

    letter_font = GRID_LETTER_FONT
    letter_color = (0, 0, 0)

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

    cols = data["dimensions"]["width"]
    rows = data["dimensions"]["height"]
    puzzle = data["puzzle"]
    solution = data.get("solution") or []
    block, empty = markers(data)
    styles = named_styles(data)

    clue_groups = []
    for key, clues in (data.get("clues") or {}).items():
        direction, heading = split_direction(key)
        clue_groups.append((direction, plain_text(heading), clues))

    lead = {"Across": 0, "Down": 1}
    clue_groups.sort(key=lambda group: lead.get(group[0], 2))

    content_start_y = 0

    grid_placement = "top"
    num_columns = 0
    num_full_columns = 0
    column_width = 0
    header_height = 0
    grid_ypos = 0

    if submission:
        cell_size = min(SUBMISSION_GRID_WIDTH / cols, SUBMISSION_GRID_MAX_HEIGHT / rows)
        grid_width_points = cell_size * cols
        grid_height_points = cell_size * rows

        start_x_grid = (page_width - grid_width_points) / 2
        start_y_grid = (page_height - grid_height_points) / 2

        c.setFont(*SUBMISSION_AUTHOR_FONT)
        author_y = page_height - SUBMISSION_MARGIN - SUBMISSION_AUTHOR_FONT[1]
        for line in ([author] if author else []) + details:
            c.drawString(SUBMISSION_MARGIN, author_y, line)
            author_y -= SUBMISSION_AUTHOR_LEADING
    else:
        current_y = page_height - 40

        c.setFont(BODY_FONT_BOLD, 16)
        c.drawString(30, current_y, title)
        current_y -= 14

        c.setFont(BODY_FONT, 10)
        c.drawString(30, current_y, author)
        current_y -= 12

        if copyright_text:
            c.setFont(BODY_FONT_ITALIC, 8)
            c.drawString(30, current_y, copyright_text)
            current_y -= 12

        current_y -= 2
        c.setLineWidth(1)
        c.line(30, current_y, page_width - 30, current_y)

        content_start_y = current_y - 20
        header_height = (page_height - content_start_y) - PAGE_MARGIN

        clue_length = sum(
            len(plain_text(clue_text(clue)))
            for _, _, clues in clue_groups
            for clue in clues
        )
        num_columns, num_full_columns = choose_columns(rows, cols, clue_length)

        column_width = (
            page_width - 2 * SIDE_MARGIN - (num_columns - 1) * COLUMN_PADDING
        ) / num_columns

        grid_width_points = (
            page_width
            - 2 * SIDE_MARGIN
            - num_full_columns * (column_width + COLUMN_PADDING)
        )
        if num_columns == 2:
            grid_width_points = page_width - 2 * SIDE_MARGIN

        if num_full_columns == 0:
            grid_height_points = page_height * 4 / 9
            grid_width_points = (grid_height_points / rows) * cols
            if grid_width_points > page_width - 2 * PAGE_MARGIN:
                grid_width_points = page_width - 2 * PAGE_MARGIN
                grid_height_points = (grid_width_points / cols) * rows

        grid_height_points = (grid_width_points / cols) * rows

        grid_xpos = page_width - SIDE_MARGIN - grid_width_points
        grid_placement = "top"
        if orientation == "left":
            grid_placement = "left"
            grid_xpos = SIDE_MARGIN
        if num_columns == 2:
            grid_xpos = (page_width - grid_width_points) / 2

        grid_ypos = page_height - BOTTOM_MARGIN - grid_height_points - COPYRIGHT_PT

        cell_size = grid_width_points / cols
        start_x_grid = grid_xpos
        grid_top = (
            PAGE_MARGIN + header_height + 3 if grid_placement == "top" else grid_ypos
        )
        start_y_grid = page_height - (grid_top + grid_height_points)

    c.setLineWidth(GRID_LINE_WIDTH)
    for r in range(rows):
        for col in range(cols):
            cell_val = puzzle[r][col]

            if is_omitted(cell_val):
                continue

            x = start_x_grid + col * cell_size
            y = start_y_grid + (rows - 1 - r) * cell_size

            if is_block(cell_val, block):
                c.setFillColorRGB(0, 0, 0)
                c.rect(x, y, cell_size, cell_size, fill=1)
            else:
                shading = cell_background_color(cell_val, styles)
                background = shading or (1, 1, 1)
                ink = foreground_on(background)

                c.setFillColorRGB(*background)
                c.rect(x, y, cell_size, cell_size, fill=1)
                c.setFillColorRGB(*ink)

                label = cell_label(cell_val, empty, block)
                if is_circled(cell_val, styles):
                    draw_circle(c, x, y, cell_size, label, ink)

                if show_solution and r < len(solution) and col < len(solution[r]):
                    sol_char = cell_value(solution[r][col], block, empty)
                    if sol_char:
                        letter_font_size = max(8, int(cell_size / 1.5))
                        c.setFont(letter_font, letter_font_size)

                        letter_width = c.stringWidth(
                            sol_char, letter_font, letter_font_size
                        )
                        available_width = (
                            cell_size - LETTER_LEFT_PADDING - LETTER_RIGHT_PADDING
                        )
                        available_height = (
                            cell_size - LETTER_BOTTOM_PADDING - LETTER_TOP_PADDING
                        )
                        lx = (
                            x
                            + LETTER_LEFT_PADDING
                            + (available_width - letter_width) / 2
                        )
                        ly = (
                            y
                            + LETTER_BOTTOM_PADDING
                            + (available_height - letter_font_size) / 2
                        )

                        c.setFillColorRGB(*(ink if ink == (1, 1, 1) else letter_color))
                        c.drawString(lx, ly, sol_char)
                        c.setFillColorRGB(*ink)

                if label:
                    font_size = number_font_size(cell_size)
                    c.setFont(NUMBER_FONT, font_size)
                    c.setFillColorRGB(*ink)
                    c.drawString(x + NUMBER_INSET, y + cell_size - font_size, label)

    if submission:
        draw_submission_pages(
            c,
            clue_groups,
            solution_answers(puzzle, solution, block, empty),
            start_x_grid,
            start_x_grid + grid_width_points,
            page_height,
        )
        c.save()
        print(f"Successfully created {pdf_file}")
        return

    def draw_all_clues(groups):
        """Lay out and draw the puzzle's clue lists around the grid.

        Follows the web exporter: clues run down columns whose number is chosen from
        the puzzle's dimensions and clue length; columns that do not run the full page
        sit beside the grid instead; and the clue font is grown or shrunk until the
        clues just fill their columns, with the leftover space shared out between them.

        Args:
            groups (list[tuple]): ``(direction, heading, clues)`` for each clue list, in
                the order to draw them, where ``heading`` is the text to print above the
                list and ``clues`` holds its clues in any ipuz clue format.

        Returns:
            None
        """
        font, bold = BODY_FONT, BODY_FONT_BOLD

        clue_arrays = []
        num_arrays = []
        for index, (_, heading, clues) in enumerate(groups):
            these_clues = []
            these_nums = []
            for i, clue in enumerate(clues):
                num = clue_heading(clue)
                text = plain_text(clue_text(clue))
                these_clues.append(f"{heading}\n{text}" if i == 0 else text)
                these_nums.append(num)
            if index < len(groups) - 1:
                these_clues.append("")
                these_nums.append("")
            clue_arrays.append(these_clues)
            num_arrays.append(these_nums)

        if not any(any(clues) for clues in clue_arrays):
            return

        def column_max_y(my_column):
            """Lowest y a clue may reach in a column, in top-down coordinates."""
            if grid_placement == "left":
                if my_column < num_columns - num_full_columns:
                    return grid_ypos - GRID_PADDING
                return page_height - BOTTOM_MARGIN - COPYRIGHT_PT
            if my_column < num_full_columns:
                return page_height - BOTTOM_MARGIN - COPYRIGHT_PT
            return grid_ypos - GRID_PADDING

        max_clue_num_length = max(
            (len(num) for nums in num_arrays for num in nums if num), default=1
        )

        clue_pt = MAX_CLUE_PT
        line_padding = 0
        clue_padding = clue_pt * CLUE_SPACING
        column_clue_padding = {}
        manual_spacing = num_full_columns == 0
        spacing_strictness = 1.2
        emergency_button = 0
        skip_column = False
        max_line_ypos = page_height - BOTTOM_MARGIN - COPYRIGHT_PT

        for _ in range(1000):
            if manual_spacing:
                break

            num_margin = c.stringWidth("9" * max_clue_num_length, font, clue_pt)
            line_margin = 1.5 * c.stringWidth(" ", font, clue_pt)
            line_ypos = PAGE_MARGIN + header_height + clue_pt
            my_column = 0
            clues_in_column = 0
            lines_in_column = 0
            heading_pt = 0
            skip_column = False

            for clues in clue_arrays:
                for i, clue in enumerate(clues):
                    max_line_ypos = column_max_y(my_column)
                    lines = wrap_clue(
                        clue,
                        column_width - (num_margin + line_margin),
                        font,
                        clue_pt,
                        i == 0,
                    )

                    if (
                        line_ypos + (len(lines) - 1) * (clue_pt + line_padding)
                    ) > max_line_ypos:
                        column_clue_padding[my_column] = js_divide(
                            (max_line_ypos - (PAGE_MARGIN + header_height + heading_pt))
                            - lines_in_column * (clue_pt + line_padding),
                            clues_in_column - 1,
                        )
                        my_column += 1
                        line_ypos = PAGE_MARGIN + header_height + clue_pt
                        clues_in_column = 0
                        lines_in_column = 0
                        heading_pt = 0
                    elif (not lines or not lines[0]) and (
                        line_ypos + 4 * (clue_pt + line_padding) > max_line_ypos
                    ):
                        skip_column = True
                        column_clue_padding[my_column] = js_divide(
                            (max_line_ypos - (PAGE_MARGIN + header_height + heading_pt))
                            - lines_in_column * (clue_pt + line_padding),
                            clues_in_column - 1,
                        )
                        my_column += 1
                        line_ypos = PAGE_MARGIN + header_height + clue_pt
                        clues_in_column = 0
                        lines_in_column = 0
                        heading_pt = 0

                    for j, line in enumerate(lines):
                        lines_in_column += 1

                        if (
                            line_ypos == PAGE_MARGIN + header_height + clue_pt
                            and not line
                        ):
                            line_ypos -= clue_pt + clue_padding + line_padding
                            lines_in_column -= 1
                            clues_in_column -= 1

                        if i == 0 and j == 0:
                            heading_pt += 2
                            line_ypos += clue_pt + line_padding + clue_padding + 2
                            clues_in_column += 1
                        else:
                            line_ypos += clue_pt + line_padding

                    clues_in_column += 1
                    line_ypos += clue_padding

            column_clue_padding[my_column] = js_divide(
                (max_line_ypos - (PAGE_MARGIN + header_height))
                - lines_in_column * (clue_pt + line_padding),
                clues_in_column - 1,
            )

            if my_column > num_columns - 1:
                clue_pt -= clue_pt / (10 if my_column > num_columns else 50)
                clue_padding = clue_pt * CLUE_SPACING
            elif my_column < num_columns - 1:
                clue_pt += clue_pt / 10
                clue_padding = clue_pt * CLUE_SPACING
            elif (
                column_clue_padding[my_column]
                > spacing_strictness * column_clue_padding.get(my_column - 1, math.nan)
            ) and clue_padding < 2 * clue_pt:
                clue_padding += clue_pt / 20
                emergency_button += 1
                if emergency_button > 20:
                    clue_pt = MAX_CLUE_PT
                    clue_padding = clue_pt * CLUE_SPACING
                    spacing_strictness += 0.1
                    emergency_button = 0
            else:
                break

        c.setFont(font, clue_pt)
        num_margin = c.stringWidth("9" * max_clue_num_length, font, clue_pt)
        num_xpos = SIDE_MARGIN + num_margin
        line_margin = 1.5 * c.stringWidth(" ", font, clue_pt)
        line_xpos = num_xpos + line_margin
        line_ypos = PAGE_MARGIN + header_height + clue_pt
        my_column = 0
        clue_padding = column_clue_padding.get(0, clue_pt * CLUE_SPACING)

        if manual_spacing:
            clue_padding = clue_pt * CLUE_SPACING
            clue_pt = MAX_CLUE_PT

        def grid_offset():
            """Space taken by the grid above a column, in top-down coordinates."""
            if my_column >= num_full_columns and grid_placement == "top":
                return grid_height_points + GRID_PADDING
            return 0

        for k, (clues, nums) in enumerate(zip(clue_arrays, num_arrays, strict=False)):
            for i, (clue, num) in enumerate(zip(clues, nums, strict=False)):
                max_line_ypos = column_max_y(my_column)
                lines = wrap_clue(
                    clue,
                    column_width - (num_margin + line_margin),
                    font,
                    clue_pt,
                    i == 0,
                )

                if not manual_spacing and (
                    (
                        line_ypos + (len(lines) - 1) * (clue_pt + line_padding)
                        > max_line_ypos + 0.001
                    )
                    or ((not lines or not lines[0]) and skip_column)
                ):
                    my_column += 1
                    num_xpos = (
                        SIDE_MARGIN
                        + num_margin
                        + my_column * (column_width + COLUMN_PADDING)
                    )
                    line_xpos = num_xpos + line_margin
                    line_ypos = PAGE_MARGIN + header_height + clue_pt
                    clue_padding = column_clue_padding.get(
                        my_column, clue_pt * CLUE_SPACING
                    )
                    if clue_padding > 2.5 * clue_pt:
                        clue_padding = 0.5 * clue_pt

                for j, line in enumerate(lines):
                    if line_ypos == PAGE_MARGIN + header_height + clue_pt and not line:
                        line_ypos -= clue_pt + clue_padding + line_padding

                    if i == 0 and j == 0:
                        if manual_spacing and k == 1:
                            my_column += 1
                            num_xpos = (
                                SIDE_MARGIN
                                + num_margin
                                + my_column * (column_width + COLUMN_PADDING)
                            )
                            line_xpos = num_xpos + line_margin
                            line_ypos = PAGE_MARGIN + header_height + clue_pt

                        line_ypos += 2
                        c.setFont(bold, clue_pt + 2)
                        heading_y = page_height - (line_ypos + grid_offset())
                        c.drawString(line_xpos, heading_y, line)
                        c.setLineWidth(0.5)
                        c.line(
                            line_xpos,
                            heading_y - 1.5,
                            line_xpos + c.stringWidth(line, bold, clue_pt + 2),
                            heading_y - 1.5,
                        )
                        line_ypos += clue_pt + line_padding + clue_padding
                        c.setFont(CLUE_NUMBER_FONT, clue_pt)
                        c.drawRightString(
                            num_xpos,
                            page_height - (line_ypos + grid_offset()),
                            num,
                        )
                    else:
                        if j == 0:
                            c.setFont(CLUE_NUMBER_FONT, clue_pt)
                            c.drawRightString(
                                num_xpos,
                                page_height - (line_ypos + grid_offset()),
                                num,
                            )
                        c.setFont(font, clue_pt)
                        c.drawString(
                            line_xpos,
                            page_height - (line_ypos + grid_offset()),
                            line,
                        )
                        line_ypos += clue_pt + line_padding

                line_ypos += clue_padding

    draw_all_clues(clue_groups)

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
