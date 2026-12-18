"""Host I/O for the Rattle interpreter. The engine owns all language state."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

from .oracle import CommandOracle, validate
from .syntax import PurrhapsError
from .transpile import write_project


def binary():
    override = os.environ.get("PURRHAPS_RATTLE")
    if override:
        return override
    local = Path(__file__).resolve().parents[1] / "build" / "purrhaps"
    if local.is_file():
        return str(local)
    installed = shutil.which("purrhaps-rattle")
    if installed:
        return installed
    raise PurrhapsError("build the Rattle engine with 'make rattle' or set PURRHAPS_RATTLE")


def _encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"


def _configuration(source, project, options):
    config = dict(source=source, filename=str(options.file or "-"), seed=str(options.seed % (1 << 64)),
                  budget=options.max_calls or 1000,
                  external_generative=options.oracle_command is not None,
                  external_decision=options.decision_oracle_command is not None)
    if project:
        data = project.data
        config["budget"] = options.max_calls or data.get("runtime", {}).get("max_calls", 1000)
        config["routes"] = {}
        config["escalation"] = data.get("escalation", {})
        # Keep endpoints, command lines and credentials out of the interpreter.
        for name in data["routes"]:
            provider, profile = project.route(name)
            config["routes"][name] = dict(kind=profile["kind"], temperature=profile.get("temperature"),
                                          external=provider["transport"] != "demo")
        if not config["external_generative"]:
            config["generative"] = options.model or data["defaults"]["generative"]
        if not config["external_decision"]:
            config["decision"] = options.decision_model or data["defaults"]["decision"]
    return config


def _answer(route, request, source, adapters, project, options):
    try:
        lane = "decision" if request["kind"] in ("decision", "difference") else "generative"
        if route is None:
            oracle = adapters[(lane, None)]
        else:
            project.route(route, lane)
            if (lane, route) not in adapters:
                adapters[lane, route] = project.oracle(route, seed=options.seed, timeout_override=options.timeout)
            oracle = adapters[lane, route]
        request["source"] = source
        answer = validate(oracle.ask(request), source, request=request)
        return _encode(asdict(answer))
    except PurrhapsError as exc:
        return _encode(dict(error=type(exc).__name__, message=str(exc)))
    except (ValueError, TypeError):
        return _encode(dict(error="OracleError", message="invalid oracle response"))


def run(source, project, options):
    engine = binary()
    if options.check or options.types or options.emit_rust:
        mode = "--check" if options.check else "--types" if options.types else "--rust-source"
        result = subprocess.run([engine, mode, "--source-name", str(options.file), "-"],
                                input=source, encoding="utf-8", stdout=subprocess.PIPE)
        if result.returncode:
            return result.returncode
        if options.check:
            print(f"{options.file}: syntax is purrfect")
        elif options.types:
            print(result.stdout, end="")
        else:
            destination = write_project(result.stdout, options.emit_rust, project)
            print(f"Rust project written to {destination}")
        return 0
    args = [engine, "--host"]
    if options.repl:
        args.append("--repl")
    adapters = {}
    if options.stats:
        args.append("--stats")
    timeout = options.timeout or (project.data.get("runtime", {}).get("timeout", 30) if project else 30)
    for lane, command in (("generative", options.oracle_command), ("decision", options.decision_oracle_command)):
        if command is not None:
            adapters[lane, None] = CommandOracle(shlex.split(command), timeout)
    config = _configuration(source, project, options)
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8") as child:
        try:
            child.stdin.write(_encode(config))
            child.stdin.flush()
            for line in child.stdout:
                event = json.loads(line)
                if event[0] == "out":
                    print(event[1], flush=True)
                elif event[0] == "source":
                    source = event[1]
                elif event[0] == "append":
                    source += event[1]
                elif event[0] == "prompt" and options.repl:
                    if sys.stdin.isatty():
                        print("...  " if event[1] else "prr> ", end="", flush=True)
                    child.stdin.write(_encode(dict(line=sys.stdin.readline() or None)))
                    child.stdin.flush()
                elif event[0] == "ask":
                    child.stdin.write(_answer(event[1], event[2], source, adapters, project, options))
                    child.stdin.flush()
                else:
                    raise PurrhapsError("unexpected Rattle engine event")
        except BaseException:
            child.kill()
            raise
        status = child.wait()
    if status < 0:
        raise PurrhapsError(f"Rattle engine terminated by signal {-status}")
    return status


def main():
    from .__main__ import main as cli
    return cli(rattle=True)


if __name__ == "__main__":
    sys.exit(main())
