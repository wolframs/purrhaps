.PHONY: test demo check bootstrap rattle test-rattle

BAZEL ?= ../build/bin/bazel

bootstrap:
	./rattle/bootstrap.sh

rattle: bootstrap
	cd rattle && $(BAZEL) build //:purrhaps
	install -m755 rattle/bazel-bin/purrhaps build/purrhaps

test:
	python3 -m unittest discover -s tests -v

test-rattle: rattle
	python3 -m unittest discover -s tests -p 'test_rattle*.py' -v

demo: rattle
	./prr examples/hello.prr --stats

check: rattle
	@for source in examples/*.prr examples/rattle/*.prr examples/projects/*/*.prr; do ./prr "$$source" --check || exit; done
