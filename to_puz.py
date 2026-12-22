import argparse
import os
import re
import struct
import sys
from typing import NoReturn

from shared import (
    BARS,
    CLUE_FIELDS,
    CLUE_LABELS,
    CLUE_LINKS,
    CUSTOM_LABELS,
    FORMATTING,
    MULTI_VALUES,
    ORIENTED_STYLES,
    OTHER_DIRECTIONS,
    SHADED_SQUARES,
    SOLUTION_LABELS,
    STYLES,
    ZONES,
    cell_background_color,
    cell_value,
    clue_group,
    clue_number,
    clue_text,
    extract_entries,
    is_circled,
    load_ipuz,
    make_is_playable,
    markers,
    named_styles,
    plain_text,
    print_warning,
)

MAGIC = b"ACROSS&DOWN"
FILE_VERSION = b"1.3\x00"
PUZZLE_TYPE_NORMAL = 0x0001
SOLUTION_STATE_UNLOCKED = 0x0000

BLACK_SQUARE = "."
BLACK_SQUARE_ALT = ":"
BLANK_SQUARE = "-"

CIRCLED = 0x80
SHADED = 0x08

NOT_CARRIED_OVER = "not carried over"

HEADER_FORMAT = "<H11s xH8s4s2sH12sBBHHH"
EXTENSION_FORMAT = "<4sHH"

_MASK = b"ICHEATED"
_IPUZ_TAG = re.compile(r"</?ipuz:[^>]*>", re.IGNORECASE)

_TEXT_TRANSLATION = str.maketrans(
    {
        "\x00": " ",
        "\r": " ",
        "\n": " ",
        "\t": " ",
        "\u00a0": " ",
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u2026": "...",
        "\u00ad": "",
    }
)
_CHAR_TRANSLATION = str.maketrans(
    {key: value for key, value in _TEXT_TRANSLATION.items() if len(value) == 1}
)

UNUSED_FIELDS = (
    "intro",
    "explanation",
    "publisher",
    "publication",
    "editor",
    "date",
    "url",
    "uniqueid",
    "annotation",
    "difficulty",
    "origin",
    "charset",
    "checksum",
    "showenumerations",
    "clueplacement",
    "answer",
    "answers",
    "enumeration",
    "enumerations",
    "misses",
)


def _fail(ipuz_file, reason) -> NoReturn:
    """Reports why a puzzle cannot be converted and exits.

    Args:
        ipuz_file: Path of the offending file.
        reason: The rest of the sentence that starts with the file name.

    Raises:
        SystemExit: Always.
    """
    print(f"Error: '{ipuz_file}' {reason}.")
    sys.exit(1)


def _clean_text(text, for_grid=False):
    """Prepares text for a PUZ file, which is encoded in ISO-8859-1.

    Args:
        text: The text to prepare.
        for_grid: If True, the text is a one-character-per-cell grid, so characters are
            only ever replaced by a single character.

    Returns:
        The text with control characters and common punctuation that ISO-8859-1 cannot
        represent replaced by ASCII equivalents.
    """
    translation = _CHAR_TRANSLATION if for_grid else _TEXT_TRANSLATION
    text = str(text).translate(translation)
    if not for_grid:
        text = _IPUZ_TAG.sub("", text)
    return text


class _TextEncoder:
    """Encodes text as the ISO-8859-1 bytes a PUZ file holds."""

    def __init__(self):
        self.replaced = False

    def encode(self, text):
        """Encodes a string, noting any character that had to be replaced.

        Args:
            text: The text to encode.

        Returns:
            The ISO-8859-1 bytes of the cleaned text.
        """
        cleaned = _clean_text(text)
        try:
            return cleaned.encode("iso-8859-1")
        except UnicodeEncodeError:
            self.replaced = True
            return cleaned.encode("iso-8859-1", errors="replace")

    def encode_grid(self, grid):
        """Encodes a solution or fill grid, one byte per cell.

        Args:
            grid: The grid as a string of single characters.

        Returns:
            The ISO-8859-1 bytes of the cleaned grid.
        """
        cleaned = _clean_text(grid, for_grid=True)
        try:
            encoded = cleaned.encode("iso-8859-1")
        except UnicodeEncodeError:
            self.replaced = True
            encoded = cleaned.encode("iso-8859-1", errors="replace")
        if len(encoded) != len(grid):
            self.replaced = True
            encoded = encoded[: len(grid)].ljust(len(grid), b"?")
        return encoded


def _checksum(data, cksum=0):
    """Checksums a region of a PUZ file.

    The PUZ checksum is a variant of CRC-16: each byte is added after the running
    checksum is shifted right by one, bringing a 1 around from the bit that falls off
    into the top bit.

    Args:
        data: The bytes to checksum.
        cksum: The starting checksum, used to checksum regions in pieces.

    Returns:
        The checksum as an integer between 0 and 0xFFFF.
    """
    for byte in data:
        cksum = (cksum >> 1) | (0x8000 if cksum & 0x0001 else 0)
        cksum = (cksum + byte) & 0xFFFF
    return cksum


def _extension(name, payload):
    """Packs one optional PUZ extension section.

    Args:
        name: The four-byte section name, such as ``b"GEXT"``.
        payload: The section's data, without its trailing NUL.

    Returns:
        The section as it appears in the file: name, data length,
        checksum of the data, the data, and a terminating NUL.
    """
    return (
        struct.pack(EXTENSION_FORMAT, name, len(payload), _checksum(payload))
        + payload
        + b"\x00"
    )


def _normalise_number(number):
    """Reads a clue number as the string PUZ numbering would give it.

    Args:
        number: A clue number as written in an ipuz file, which may be an int or a
            string such as ``"07"``.

    Returns:
        The number as a plain decimal string, or None if the value is not a number at
        all.
    """
    if number is None or isinstance(number, bool):
        return None
    text = str(number).strip()
    if text.isascii() and text.isdigit():
        return str(int(text))
    return text or None


def _clue_text_value(clue):
    """Reads the text of a clue in any common ipuz format.

    A clue dictionary whose own text is missing but which gives hints is read as its
    first hint, since the hints replace the clue text when they are given.

    Args:
        clue: A clue in ipuz form.

    Returns:
        The clue text as plain text.
    """
    text = clue_text(clue)
    if not text and isinstance(clue, dict):
        hints = clue.get("hints")
        if isinstance(hints, list) and hints:
            text = hints[0]
    return plain_text(text)


def _clue_cells_key(clue):
    """Reads the cells a clue dictionary names for its entry.

    ipuz gives these as ``[column, row]`` pairs, one-based. PUZ has no such field -- the
    entry is known from its number -- but a clue that lists its cells can still be
    matched to its entry by them.

    Args:
        clue: A clue in ipuz form.

    Returns:
        A sorted tuple of ``(row, column)`` zero-based coordinates, or None if the clue
        lists no cells that can be read.
    """
    if not isinstance(clue, dict):
        return None
    cells = clue.get("cells")
    if not isinstance(cells, list) or not cells:
        return None
    try:
        return tuple(sorted((int(row) - 1, int(col) - 1) for col, row in cells))
    except (TypeError, ValueError):
        return None


def build_clue_texts(data, entries):
    """Matches an ipuz puzzle's clues to its entries, in PUZ order.

    PUZ stores one clue string per entry, Across and Down entries interleaved in reading
    order, with the Across clue first where a cell starts both. It assigns numbers
    itself from the shape of the grid, so each ipuz clue is matched to its entry by the
    cells it lists, then by its number against the number its first cell is labelled
    with in the ipuz grid, then by its number against the standard number. A clue with
    no number at all takes the next entry of its direction that no numbered clue has
    claimed, in list order. A clue serving several entries, given with ``"numbers"``,
    has its text repeated for each of them. Entries no clue is matched to are given an
    empty string.

    Args:
        data: The parsed ipuz data.
        entries: The entry list produced by :func:`extract_entries` for the puzzle's
            grid, already in PUZ clue order.

    Returns:
        A tuple ``(texts, missing, unmatched)`` where ``texts`` holds one plain-text
        clue per entry, ``missing`` counts the entries no clue was matched to, and
        ``unmatched`` counts the Across and Down clues matched to no entry.
    """
    by_cells = {}
    by_number = {}
    unnumbered = {"Across": [], "Down": []}
    total = 0

    for direction in ("Across", "Down"):
        for clue in clue_group(data.get("clues"), direction)[1]:
            total += 1
            text = _clue_text_value(clue)
            cells_key = _clue_cells_key(clue)
            if cells_key is not None:
                by_cells[cells_key] = (text, total)
                continue

            numbers = clue.get("numbers") if isinstance(clue, dict) else None
            if isinstance(numbers, list) and numbers:
                for number in numbers:
                    by_number[(direction, _normalise_number(number))] = (text, total)
                continue

            number = _normalise_number(clue_number(clue))
            if number is None:
                unnumbered[direction].append((text, total))
            else:
                by_number[(direction, number)] = (text, total)

    texts = []
    used = set()
    missing = 0
    queues = {direction: list(clues) for direction, clues in unnumbered.items()}

    for entry in entries:
        found = by_cells.get(tuple(sorted(entry["cells"])))
        if found is None:
            found = by_number.get(
                (entry["direction"], _normalise_number(entry["label"]))
            )
        if found is None:
            found = by_number.get((entry["direction"], str(entry["number"])))
        if found is None and queues[entry["direction"]]:
            found = queues[entry["direction"]].pop(0)

        if found is None:
            texts.append("")
            missing += 1
        else:
            texts.append(found[0])
            used.add(found[1])

    return texts, missing, total - len(used)


def _reject_unsupported_saved(data, ipuz_file):
    """Refuses a saved grid holding several or per-direction values.

    PUZ's second grid holds one character per cell, so a saved cell that gives a value
    for each direction, or several values at once, cannot be carried over.

    Args:
        data: The parsed ipuz data.
        ipuz_file: Path of the file, for error messages.

    Raises:
        SystemExit: If the saved grid uses such values.
    """
    for row in data.get("saved") or []:
        for cell in row:
            if isinstance(cell, list) or (
                isinstance(cell, dict)
                and any(key not in ("value", "style", "cell") for key in cell)
            ):
                _fail(
                    ipuz_file,
                    "the saved grid holds several or direction-specific "
                    "values, which PUZ cannot represent",
                )


def build_grids(data, rows, cols, encoder, ipuz_file):
    """Builds the PUZ solution and fill grids and extension sections.

    Black and omitted squares become ``"."`` in both grids. A solution value of more
    than one character becomes a rebus square: its first letter goes in the solution
    grid, and the full value is carried in the GRBS and RTBL extensions. The fill grid
    starts blank, except for letters the puzzle gives in its cells and any solve saved
    in the ipuz ``"saved"`` grid. Circled squares, and shaded squares as a plain
    shaded/unshaded distinction, are carried in a GEXT extension when the puzzle has
    any.

    Args:
        data: The parsed ipuz data.
        rows: Number of rows in the grid.
        cols: Number of columns in the grid.
        encoder: The :class:`_TextEncoder` to encode the grids with.
        ipuz_file: Path of the file, for error messages.

    Returns:
        A tuple ``(solution, fill, extensions)`` holding the two grids
        as bytes and the list of extension sections, already packed.

    Raises:
        SystemExit: If a playable square has no solution letter, or the saved grid
            cannot be represented.
    """
    _reject_unsupported_saved(data, ipuz_file)

    block, empty = markers(data)
    styles = named_styles(data)
    puzzle = data["puzzle"]
    solution_grid = data.get("solution") or []
    saved_grid = data.get("saved") or []
    is_playable = make_is_playable(puzzle, block)

    solution_chars = []
    fill_chars = []
    markup = bytearray()
    rebus_grid = bytearray()
    rebus_solutions = []
    rebus_keys = {}
    rebus_fill = {}

    for r in range(rows):
        for c in range(cols):
            index = r * cols + c
            if not is_playable(r, c):
                solution_chars.append(BLACK_SQUARE)
                fill_chars.append(BLACK_SQUARE)
                markup.append(0)
                rebus_grid.append(0)
                continue

            try:
                solution_cell = solution_grid[r][c]
            except IndexError:
                solution_cell = None

            answer = cell_value(solution_cell, block, empty).strip().upper()
            if not answer:
                _fail(
                    ipuz_file,
                    "the solution has no letter for the playable cell at "
                    f"row {r + 1}, column {c + 1}",
                )

            if len(answer) > 1:
                key = rebus_keys.get(answer)
                if key is None:
                    if len(rebus_solutions) >= 255:
                        _fail(
                            ipuz_file,
                            "the puzzle uses more than 255 different "
                            "rebus squares, which PUZ cannot represent",
                        )
                    key = len(rebus_solutions)
                    rebus_keys[answer] = key
                    rebus_solutions.append(answer)
                rebus_grid.append(key + 1)
                first = answer[0]
                solution_chars.append(
                    "?" if first in (BLACK_SQUARE, BLACK_SQUARE_ALT) else first
                )
            else:
                rebus_grid.append(0)
                solution_chars.append(answer)

            fill = ""
            puzzle_cell = puzzle[r][c]
            if isinstance(puzzle_cell, dict):
                given = puzzle_cell.get("value")
                if given not in (None, "") and str(given) != str(empty):
                    fill = str(given).strip().upper()
            try:
                saved_cell = saved_grid[r][c]
            except IndexError:
                saved_cell = None
            saved = cell_value(saved_cell, block, empty).strip().upper()
            if saved:
                fill = saved

            if fill:
                first = fill[0]
                fill_chars.append(
                    "?" if first in (BLACK_SQUARE, BLACK_SQUARE_ALT) else first
                )
                if len(fill) > 1 and rebus_grid[index]:
                    rebus_fill[index] = fill
            else:
                fill_chars.append(BLANK_SQUARE)

            flags = 0
            if is_circled(puzzle_cell, styles) or (
                isinstance(solution_cell, dict) and is_circled(solution_cell, styles)
            ):
                flags |= CIRCLED
            if cell_background_color(puzzle_cell, styles) is not None or (
                isinstance(solution_cell, dict)
                and cell_background_color(solution_cell, styles) is not None
            ):
                flags |= SHADED
            markup.append(flags)

    extensions = []

    if rebus_solutions:
        extensions.append(_extension(b"GRBS", bytes(rebus_grid)))
        table = "".join(
            f"{key:>2}:{answer};" for key, answer in enumerate(rebus_solutions)
        )
        rtbl = encoder.encode(table)
        if len(rtbl) > 0xFFFF:
            _fail(ipuz_file, "the rebus squares are too many to fit in a PUZ file")
        extensions.append(_extension(b"RTBL", rtbl))

    if any(markup):
        extensions.append(_extension(b"GEXT", bytes(markup)))

    if rebus_fill:
        payload = bytearray()
        for index in range(rows * cols):
            payload.extend(encoder.encode(rebus_fill.get(index, "")))
            payload.append(0)
        if len(payload) > 0xFFFF:
            _fail(ipuz_file, "the rebus squares are too many to fit in a PUZ file")
        extensions.append(_extension(b"RUSR", bytes(payload)))

    return (
        encoder.encode_grid("".join(solution_chars)),
        encoder.encode_grid("".join(fill_chars)),
        extensions,
    )


def _text_checksum(cksum, title, author, copyright_text, clues, notes):
    """Checksums the PUZ strings section.

    Title, author, copyright, and notes are checksummed with their terminating NUL, but
    only when they are not empty; each clue is checksummed without one, again only when
    it is not empty. The notes are included because the file version written here is
    1.3.

    Args:
        cksum: The starting checksum.
        title: The encoded title bytes.
        author: The encoded author bytes.
        copyright_text: The encoded copyright bytes.
        clues: The encoded clue strings, without their terminating NULs.
        notes: The encoded notes bytes.

    Returns:
        The checksum over all of the strings given.
    """
    for text in (title, author, copyright_text):
        if text:
            cksum = _checksum(text + b"\x00", cksum)
    for clue in clues:
        if clue:
            cksum = _checksum(clue, cksum)
    if notes:
        cksum = _checksum(notes + b"\x00", cksum)
    return cksum


def to_puz(ipuz_file, out_file):
    """Writes an ipuz crossword to a file in Across Lite PUZ format.

    The PUZ format holds one character per square for the solution and for the player's
    current fill, the title, author, and copyright, one clue string per entry in reading
    order, and notes. Numbers are worked out by the reader from the shape of the grid,
    much as they are here, so clues are matched to entries by their ipuz numbers and
    renumbered accordingly; a numbered square that starts no entry of length two or more
    gets no clue. Circled squares go into a GEXT extension, shaded squares into the same
    extension as a non-standard shading flag, prefilled letters and any saved solve into
    the fill grid, and a solution value of more than one character into rebus
    extensions. Bars between cells, zones, entries in any direction other than Across
    and Down, and solution cells holding several or direction-specific values cannot be
    represented in PUZ, so a puzzle using them is refused; anything else PUZ has no
    place for is reported in a warning and left out.

    Args:
        ipuz_file: Path to the .ipuz file to convert.
        out_file: Path to write the .puz file to.

    Returns:
        None

    Raises:
        SystemExit: If the input cannot be read, has no solution, or uses a feature that
            cannot be represented in PUZ.
    """
    data = load_ipuz(
        ipuz_file,
        require=("puzzle", "solution"),
        reject=(BARS, MULTI_VALUES, OTHER_DIRECTIONS, ZONES),
        warn={
            CUSTOM_LABELS: "replaced by standard numbering",
            CLUE_LABELS: NOT_CARRIED_OVER,
            CLUE_LINKS: NOT_CARRIED_OVER,
            CLUE_FIELDS: NOT_CARRIED_OVER,
            FORMATTING: "converted to plain text",
            ORIENTED_STYLES: NOT_CARRIED_OVER,
            SHADED_SQUARES: (
                "written as a non-standard shaded flag that most PUZ readers "
                "ignore; the exact colours are lost"
            ),
            SOLUTION_LABELS: "removed, since PUZ numbering is derived from the grid",
            STYLES: NOT_CARRIED_OVER,
        },
        unused_fields=(UNUSED_FIELDS, f"{NOT_CARRIED_OVER} to the PUZ file"),
    )

    dimensions = data["dimensions"]
    cols = dimensions["width"]
    rows = dimensions["height"]
    if cols > 255 or rows > 255:
        _fail(
            ipuz_file,
            f"is {cols} by {rows}, and PUZ grids are at most 255 by 255",
        )

    encoder = _TextEncoder()
    entries = extract_entries(data["puzzle"], *markers(data))
    clue_texts, missing, unmatched = build_clue_texts(data, entries)
    if missing:
        print_warning(
            f"{missing} entr{'y has' if missing == 1 else 'ies have'} no clue "
            f"in '{ipuz_file}' and {'was' if missing == 1 else 'were'} left blank."
        )
    if unmatched:
        print_warning(
            f"{unmatched} clue(s) in '{ipuz_file}' belong to no entry in "
            "the grid and were left out."
        )

    solution, fill, extensions = build_grids(data, rows, cols, encoder, ipuz_file)

    title = encoder.encode(plain_text(data.get("title")))
    author = encoder.encode(plain_text(data.get("author")))
    copyright_text = encoder.encode(plain_text(data.get("copyright")))
    clues = [encoder.encode(text) for text in clue_texts]
    notes = encoder.encode(plain_text(data.get("notes")))

    cib = struct.pack(
        "<BBHHH", cols, rows, len(clues), PUZZLE_TYPE_NORMAL, SOLUTION_STATE_UNLOCKED
    )
    c_cib = _checksum(cib)
    c_sol = _checksum(solution)
    c_grid = _checksum(fill)
    c_part = _text_checksum(0, title, author, copyright_text, clues, notes)

    masked = bytearray(8)
    for i, cksum in enumerate((c_cib, c_sol, c_grid, c_part)):
        masked[i] = _MASK[i] ^ (cksum & 0xFF)
        masked[4 + i] = _MASK[4 + i] ^ (cksum >> 8)

    global_cksum = _text_checksum(
        _checksum(fill, _checksum(solution, c_cib)),
        title,
        author,
        copyright_text,
        clues,
        notes,
    )

    header = struct.pack(
        HEADER_FORMAT,
        global_cksum,
        MAGIC,
        c_cib,
        bytes(masked),
        FILE_VERSION,
        b"\x00\x00",
        0,
        b"\x00" * 12,
        cols,
        rows,
        len(clues),
        PUZZLE_TYPE_NORMAL,
        SOLUTION_STATE_UNLOCKED,
    )

    directory = os.path.dirname(out_file)
    if directory:
        os.makedirs(directory, exist_ok=True)

    with open(out_file, "wb") as f:
        f.write(header)
        f.write(solution)
        f.write(fill)
        f.writelines(
            text + b"\x00" for text in (title, author, copyright_text, *clues, notes)
        )
        f.writelines(extensions)

    if encoder.replaced:
        print_warning(
            f"characters in '{ipuz_file}' that ISO-8859-1 cannot represent "
            "were replaced with '?'."
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Convert an ipuz crossword puzzle file into an Across Lite "
        ".puz file."
    )
    parser.add_argument("ipuz_file", help="Path to the .ipuz file to read.")
    parser.add_argument(
        "--out",
        default=None,
        help="Path to write the .puz file to (default: <name>.puz).",
    )

    args = parser.parse_args()

    out_file = args.out
    if out_file is None:
        stem = os.path.splitext(os.path.basename(args.ipuz_file))[0]
        out_file = f"{stem}.puz"

    to_puz(args.ipuz_file, out_file)

    print(f"Wrote {out_file}")
