PYTHON ?= python

.PHONY: install test demo eval eval-cn distill-replay serve-audit plot e2e check-env check-remote compile clean

install:
	$(PYTHON) -m pip install -e ".[dev]"

check-env:
	$(PYTHON) scripts/check_env.py

compile:
	$(PYTHON) -m compileall -q src tests scripts

test:
	$(PYTHON) -m pytest -v

demo:
	$(PYTHON) -m gui_agent.cli demo --privacy-mode placeholder --detector composite_cn

eval:
	$(PYTHON) -m gui_agent.cli eval --modes none,blackout,placeholder

eval-cn:
	$(PYTHON) -m gui_agent.cli eval --suite benchmark30 --detector composite_cn --modes placeholder --output-dir runs/benchmark30_cn

distill-replay:
	$(PYTHON) -m gui_agent.cli distill-replay --detector composite_cn --output-dir runs/distill_replay

serve-audit:
	$(PYTHON) -m gui_agent.cli serve-audit --dir runs --port 8765

plot:
	$(PYTHON) scripts/plot_results.py --out-dir docs/figures

e2e:
	$(PYTHON) scripts/run_playwright_e2e.py --domain crm --detector composite_cn --out-dir runs/playwright_e2e

check-remote:
	$(PYTHON) -m gui_agent.cli check-remote

clean:
	$(PYTHON) -c "import shutil, pathlib; [shutil.rmtree(p, ignore_errors=True) for p in [pathlib.Path('runs'), pathlib.Path('.pytest_cache'), pathlib.Path('build'), pathlib.Path('dist')]]"
