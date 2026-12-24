IMAGE ?= debian


.PHONY: default
default:
	cat Makefile

# `verify` is what the pre-commit hook and the GitHub `check` workflow both run; add new
# gates to it (or to what it depends on), never to only one of the two.
.PHONY: verify
verify: check test notes-consumers

# The private notes tests that call the installed notes-task; only when bin/notes-task.py changed.
.PHONY: notes-consumers
notes-consumers:
	bash bin/check-notes-consumers.sh

.PHONY: check
check:
	bash bin/lint-shell.sh

# Runs every test/*-test.{sh,py,rb} in parallel with a scratch HOME (see test/run.py).
.PHONY: test
test:
	python3 test/run.py

.PHONY: clean
clean:
	@bash setup/clean.sh --print

SETUP_SOURCES := $(shell find . -type f -name '*.sh' -not -path './.git/*' | sort)

bootstrap.sh: $(SETUP_SOURCES)
	./create_bootstrap.sh

.PHONY: docker-run
docker-run: bootstrap.sh
	docker run -itv $(PWD):$(PWD) -w$(PWD) \
		-v /var/cache -v /var/lib/apt/lists -v /root/dev \
		$(IMAGE) \
		bash -c \
		'./bootstrap.sh; exec bash'

.PHONY: docker-run-alpine
docker-run-alpine:
	IMAGE=alpine make docker-run

.PHONY: docker-run-debian
docker-run-debian:
	IMAGE=debian make docker-run

.PHONY: docker-run-fedora
docker-run-fedora:
	IMAGE=fedora make docker-run
