"""Start NodeLab. In VS Code: open this file and choose Run Python File, or press F5."""
import sys

if sys.version_info < (3, 11):
    raise SystemExit(f"NodeLab behöver Python 3.13. Du använder {sys.version.split()[0]}.")
try:
    from nodelab.__main__ import main
    main()
except ModuleNotFoundError as e:
    raise SystemExit(f"Paketet {e.name} saknas i den Python som används:\n  {sys.executable}\n"
                     "Välj .venv med Python: Select Interpreter i VS Code, eller installera enligt README.") from None
