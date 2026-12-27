PYTHON ?= python

.PHONY: install test demo eval check-env check-remote compile clean

install:
	$(PYTHON) -m pip install -e ".[dev]"

check-env:
	$(PYTHON) scripts/check_env.py

compile:
	$(PYTHON) -m compileall -q src tests scripts

test:
	$(PYTHON) -m pytest

demo:
	$(PYTHON) -m gui_agent.cli demo --privacy-mode placeholder

eval:
	$(PYTHON) -m gui_agent.cli eval --modes none,blackout,placeholder

check-remote:
	$(PYTHON) -m gui_agent.cli check-remote

clean:
	$(PYTHON) -c "import shutil, pathlib; [shutil.rmtree(p, ignore_errors=True) for p in [pathlib.Path('runs'), pathlib.Path('.pytest_cache'), pathlib.Path('build'), pathlib.Path('dist')]]"
