.PHONY: check hooks test-all

check:
	scripts/check.sh

# Both test suites of the one repository: the Stack's (tests/) and the
# bridge's (bridge/). See scripts/test_all.sh.
test-all:
	scripts/test_all.sh

hooks:
	git config core.hooksPath .githooks
	@echo "core.hooksPath set to .githooks"
