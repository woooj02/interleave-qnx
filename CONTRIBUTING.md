# Contributing

Bug reports, new test cases and doc fixes are welcome.

## Set up and run the tests

Needs Linux, Python 3.10+, CMake and a C++17 compiler. The tests build the host examples and never install or
start QNX, so no QNX SDK is needed.

```sh
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -e . pytest
python -m pytest -q
```

Before you commit, check that no secrets or machine-specific paths slipped in:

```sh
python tools/check_publication.py
```

CI runs both of these, plus the README quickstart on a clean machine.

## Changes that touch QNX

If your change affects native runs, run it on a QNX 8.0 target
([setup guide](docs/engineering-guide.md#qnx-8-target-setup)) and say in the pull request which cases you ran and
what they printed. Never commit anything from the QNX SDK, its licence files or a QNX system image.

## Reporting a bug

Open an issue with the command you ran, the platform (Linux or QNX 8.0), and the `report.json` or `witness.json`
from the output folder if there is one. Terms used in reports are explained in the [glossary](docs/glossary.md).

## Licence

By contributing you agree that your work is released under the [MIT licence](LICENSE).
