# Makefile for easy development workflows.
# See development.md for docs.
# Note GitHub Actions call uv directly, not this Makefile.

.DEFAULT_GOAL := default

.PHONY: default install lint test test-backend user-checks smoke specimen specimen-measure docs-serve docs-build docs-check upgrade build trust-report action-icons clean

DOCS_ADDR ?= localhost:8000

default: install lint test

install:
	uv sync --locked --all-extras --dev

# Work on ClickNick with local pyclickplc, pyrung and laddercodec without changing release dependencies.
# Set UV_NO_SYNC=1 for subsequent make lint/test and app runs in this environment.
# SIBLINGS is the folder holding those checkouts (a worktree elsewhere passes it).
# --no-sources ignores each checkout's [tool.uv.sources]. pyrung's names laddercodec's git main,
# and uv refuses that beside the editable laddercodec checkout.
SIBLINGS ?= ..
.PHONY: install-dev
install-dev:
	uv pip install --no-sources --editable $(SIBLINGS)/pyclickplc --editable $(SIBLINGS)/pyrung --editable $(SIBLINGS)/laddercodec

lint:
	uv run python devtools/lint.py

test:
	uv run pytest --quiet --tb=short

# Cross-backend oracle: Access ODBC vs the Jet worker on the same MDB. Not run in CI.
test-backend:
	uv run pytest --quiet --tb=short -m backend tests/test_backend_oracle.py

# Walk Sam's user checks in the real app, with a mock project and no CLICK (tests/user_checks).
# Not run in CI. CHECK=name runs the checks whose names contain name. The page of texts
# that the checks saw goes to dist/user-checks/notices.md.
user-checks:
	uv run pytest --quiet --tb=short -m usercheck tests/user_checks $(if $(CHECK),-k $(CHECK))

# Check ClickNick against new projects that the CLICK runner makes (devtools/click_smoke.py).
# It starts CLICK on this desktop, so it is not run in CI. SMOKE_ARGS passes options,
# such as SMOKE_ARGS="--cpu C2-03CPU".
smoke:
	uv run python devtools/click_smoke.py $(SMOKE_ARGS)

# The page shows the pictures that differ from HEAD. tests/test_specimen.py fails when a drawing differs from its picture.
# The page shows the pictures that differ from HEAD. tests/test_specimen.py fails until they are committed.
# SPECIMEN_ARGS passes options, such as SPECIMEN_ARGS="--ref main". See devtools/specimen/README.md.
specimen:
	uv run python devtools/specimen/specimen.py draw $(SPECIMEN_ARGS)

# Measure the drawing fonts again and write devtools/specimen/metrics.json. Run it only when
# the fonts or the app's font sizes change.
specimen-measure:
	uv run python devtools/specimen/specimen.py measure

docs-serve:
	uv run --group docs zensical serve --dev-addr $(DOCS_ADDR)

docs-build:
	uv run --group docs zensical build --clean --strict
	uv run --group docs python .github/scripts/check_public_site.py site

docs-check: docs-build

upgrade:
	uv lock --upgrade
	uv sync --locked --all-extras --dev

build:
	uv build

# Release trust report: SBOM + dependency table + release checks (dist/trust/).
# Needs network for uv audit; add TRUST_ARGS=--skip-audit when offline.
trust-report: build
	uv run python devtools/trust_report.py $(TRUST_ARGS)

action-icons:
	powershell -NoProfile -ExecutionPolicy Bypass -File devtools/generate_action_icons.ps1

# Improved Windows detection
ifeq ($(OS),Windows_NT)
    WINDOWS := 1
else
    ifeq ($(shell uname -s),Windows)
        WINDOWS := 1
    else
        WINDOWS := 0
    endif
endif

ifeq ($(WINDOWS),1)
	# Windows commands
	RM = powershell -Command "Remove-Item -Recurse -Force"
	FIND_PYCACHE = powershell -Command "Get-ChildItem -Path . -Filter '__pycache__' -Recurse -Directory | Remove-Item -Recurse -Force"
else
    # Unix commands
    RM = rm -rf
    FIND_PYCACHE = find . -type d -name "__pycache__" -exec rm -rf {} +
endif

clean:
	$(RM) dist/
	$(RM) *.egg-info/
	$(RM) .pytest_cache/
	$(RM) .mypy_cache/
	$(RM) .venv/
	$(FIND_PYCACHE)
