import importlib.util
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Если aiogram не установлен (офлайн-окружение) — подставляем заглушку из tests/_stubs
# USE_STUBS=1 — прогнать офлайн-сценарии, даже если aiogram установлен
STUBBED = os.getenv("USE_STUBS") == "1" or importlib.util.find_spec("aiogram") is None
if STUBBED:
    sys.path.insert(0, str(pathlib.Path(__file__).parent / "_stubs"))
