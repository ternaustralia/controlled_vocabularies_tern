SHELL := /bin/bash

PYTHON ?= python3
WORKFLOW := src/workflow.py
CONFIG ?= config/schemes.yaml
COLLECTIONS_CONFIG ?= config/collections.yaml
VIOLATIONS_DIR ?=
MAX_DEPTH ?= 3

PIPELINE_FLAGS ?=
COLLECTION_PIPELINE_FLAGS ?=
PULL_FLAGS ?=
COLLECTION_PULL_FLAGS ?=
VALIDATE_FLAGS ?=
NORMALIZE_FLAGS ?=

.PHONY: pipeline
pipeline:
	@if [ -z "$(VIOLATIONS_DIR)" ]; then \
		echo "VIOLATIONS_DIR is required. Usage: make pipeline VIOLATIONS_DIR=<path-to-store-violations>"; \
		exit 1; \
	fi
	$(PYTHON) $(WORKFLOW) pipeline --config "$(CONFIG)" --violations-dir "$(VIOLATIONS_DIR)" $(PIPELINE_FLAGS) $(if $(SCHEME),--scheme "$(SCHEME)") $(if $(ENDPOINT),--endpoint "$(ENDPOINT)")

.PHONY: collection-pipeline
collection-pipeline:
	@if [ -z "$(VIOLATIONS_DIR)" ]; then \
		echo "VIOLATIONS_DIR is required. Usage: make collection-pipeline VIOLATIONS_DIR=<path-to-store-violations>"; \
		exit 1; \
	fi
	$(PYTHON) $(WORKFLOW) collection-pipeline --config "$(COLLECTIONS_CONFIG)" --violations-dir "$(VIOLATIONS_DIR)" $(COLLECTION_PIPELINE_FLAGS) $(if $(COLLECTION),--collection "$(COLLECTION)") $(if $(ENDPOINT),--endpoint "$(ENDPOINT)") --max-depth "$(MAX_DEPTH)"

.PHONY: pull
pull:
	$(PYTHON) $(WORKFLOW) pull --config "$(CONFIG)" $(PULL_FLAGS) $(if $(SCHEME),--scheme "$(SCHEME)") $(if $(ENDPOINT),--endpoint "$(ENDPOINT)")

.PHONY: collection-pull
collection-pull:
	$(PYTHON) $(WORKFLOW) collection-pull --config "$(COLLECTIONS_CONFIG)" $(COLLECTION_PULL_FLAGS) $(if $(COLLECTION),--collection "$(COLLECTION)") $(if $(ENDPOINT),--endpoint "$(ENDPOINT)") --max-depth "$(MAX_DEPTH)"

.PHONY: validate
validate:
	@if [ -z "$(SNAPSHOT)" ]; then \
		echo "SNAPSHOT is required. Usage: make validate SNAPSHOT=<path> VIOLATIONS_DIR=<dir>"; \
		exit 1; \
	fi
	@if [ -z "$(VIOLATIONS_DIR)" ]; then \
		echo "VIOLATIONS_DIR is required. Usage: make validate SNAPSHOT=<path> VIOLATIONS_DIR=<dir>"; \
		exit 1; \
	fi
	$(PYTHON) $(WORKFLOW) validate "$(SNAPSHOT)" --violations-dir "$(VIOLATIONS_DIR)" $(VALIDATE_FLAGS)

.PHONY: normalize
normalize:
	@if [ -z "$(SNAPSHOT)" ]; then \
		echo "SNAPSHOT is required. Usage: make normalize SNAPSHOT=<path>"; \
		exit 1; \
	fi
	$(PYTHON) $(WORKFLOW) normalize "$(SNAPSHOT)" $(NORMALIZE_FLAGS)

# Registry names of the vocabularies released to RVA.
RELEASE_SCHEMES ?= "Platform Types" "Parameters" "Instrument Types"
RELEASE_COLLECTIONS ?= "TERN Methods" "TERN Categorical Collections" "AusPlots Rangelands Methods" "AusPlots Forest Methods"

.PHONY: release
release:
	@if [ -z "$(VIOLATIONS_DIR)" ]; then \
		echo "VIOLATIONS_DIR is required. Usage: make release VIOLATIONS_DIR=<dir>"; \
		exit 1; \
	fi
	@for s in $(RELEASE_SCHEMES); do \
		$(PYTHON) $(WORKFLOW) pipeline --config "$(CONFIG)" --violations-dir "$(VIOLATIONS_DIR)" --scheme "$$s" $(PIPELINE_FLAGS) || exit 1; \
	done
	@for c in $(RELEASE_COLLECTIONS); do \
		$(PYTHON) $(WORKFLOW) collection-pipeline --config "$(COLLECTIONS_CONFIG)" --violations-dir "$(VIOLATIONS_DIR)" --collection "$$c" --max-depth "$(MAX_DEPTH)" $(COLLECTION_PIPELINE_FLAGS) || exit 1; \
	done

# Publishes the snapshots in data/release-manifest.json. Needs RVA_USERNAME and RVA_PASSWORD.
.PHONY: publish
publish:
	@if [ -z "$(ENV)" ]; then \
		echo "ENV is required. Usage: make publish ENV=test|prod (ONLY=<name> | ALL=1) [DRY_RUN=1] [VERSION=YYYY-MM-DD]"; \
		exit 1; \
	fi
	$(PYTHON) $(WORKFLOW) publish --environment "$(ENV)" $(if $(ONLY),--only "$(ONLY)") $(if $(ALL),--all) $(if $(DRY_RUN),--dry-run) $(if $(VERSION),--version "$(VERSION)") $(PUBLISH_FLAGS)
