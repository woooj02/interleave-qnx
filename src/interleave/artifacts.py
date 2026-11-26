"""Reserve output paths without destroying retained execution evidence."""
from contextlib import contextmanager
from pathlib import Path


def prepare_empty_directory(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise ValueError("Execution output must be a new or empty directory; existing evidence was preserved")


@contextmanager
def reserve_empty_directory(directory: Path):
    """One writer may fill an empty directory; existing results remain intact."""
    directory.mkdir(parents=True, exist_ok=True)
    reservation = directory / ".output-reservation"
    try:
        with reservation.open("x"):
            pass
    except FileExistsError:
        raise ValueError("Output is already reserved; choose a fresh directory") from None
    try:
        if any(path != reservation for path in directory.iterdir()):
            raise ValueError("Output is not empty; earlier results were preserved")
        yield
    finally:
        reservation.unlink()


@contextmanager
def reserve_replay_output(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)

    def check_completed():
        if any((directory / name).exists() or (directory / name).is_symlink()
               for name in ("replay.json", "replay.html")):
            raise ValueError("Replay output already contains a result; choose a fresh --output directory")

    check_completed()
    reservation = directory / ".replay-reservation"
    try:
        with reservation.open("x"):
            pass
    except FileExistsError:
        raise ValueError("Replay output is already reserved; choose a fresh --output directory") from None
    try:
        check_completed()  # Another replay may have completed before reservation.
        yield
    finally:
        reservation.unlink()
