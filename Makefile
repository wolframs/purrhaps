.PHONY: test demo demo-build demo-dist check bootstrap rattle test-rattle

BAZEL ?= ../build/bin/bazel

bootstrap:
	./rattle/bootstrap.sh

rattle: bootstrap
	cd rattle && $(BAZEL) build //:purrhaps
	install -m755 rattle/bazel-bin/purrhaps build/purrhaps

test:
	python3 -m unittest discover -s tests -v

test-rattle: rattle demo-build
	python3 -m unittest discover -s tests -p 'test_rattle*.py' -v

demo-build: bootstrap
	cd rattle && $(BAZEL) build //:rattle_cats
	install -m755 rattle/bazel-bin/rattle_cats build/rattle-cats

demo: demo-build
	./build/rattle-cats --stats

demo-dist: demo-build
	./rattle/package-demo.sh

check: rattle
	@for source in examples/*.prr examples/rattle/*.prr examples/projects/*/*.prr; do ./prr "$$source" --check || exit; done
