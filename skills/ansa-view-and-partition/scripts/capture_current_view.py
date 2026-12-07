"""Save the current ANSA canvas without changing its display or model."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ansa import base, utils


def capture_current_view(expected_database, expected_deck, output_path):
    database = Path(expected_database)
    current_database = base.DataBaseName()
    if not database.is_absolute() or not current_database:
        raise ValueError("A named ANSA database and its expected absolute path are required")
    if Path(current_database).resolve() != database.resolve():
        raise ValueError("Current ANSA database differs from the bound snapshot")

    deck = base.CurrentDeck()
    if type(expected_deck) is not int or deck != expected_deck:
        raise ValueError("Current ANSA deck differs from the bound snapshot")

    output = Path(output_path)
    if not output.is_absolute() or output.suffix.lower() != ".png" or not output.parent.is_dir():
        raise ValueError("Provide a new absolute PNG path in an existing artifact directory")
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)

    with TemporaryDirectory(prefix="ansa-view-", dir=output.parent) as directory:
        snapshot = Path(directory) / "canvas.png"
        status = utils.SnapShot(str(snapshot), image_format="PNG", copy_to_clipboard=False)
        if type(status) is not int or status != 0 or not snapshot.is_file():
            raise RuntimeError(f"ANSA SnapShot did not produce an image (status={status!r})")
        payload = snapshot.read_bytes()
        if not payload.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") or not payload.endswith(
            b"\x00\x00\x00\x00IEND\xaeB\x60\x82"
        ):
            raise RuntimeError("ANSA SnapShot did not produce a complete PNG container")
        with output.open("xb") as stream:
            stream.write(payload)

    return {"path": str(output), "sha256": sha256(payload).hexdigest(), "database": current_database, "deck": deck}
