"""A long-lived Rattle engine with deterministic, provider-free checkpoint replay."""
from copy import deepcopy
from hashlib import sha256
import json
import math
import subprocess
import tempfile
from types import SimpleNamespace

from .project import ConfigurationError, load_project
from .syntax import PurrhapsError


def _wire_value(value, depth=1):
    # The outer turn packet uses one level of the Rattle JSON decoder's limit.
    if depth > 128:
        return False
    if type(value) is int:
        return -(2**63) <= value < 2**63
    if type(value) is float:
        return math.isfinite(value)
    if type(value) is list:
        return all(_wire_value(item, depth + 1) for item in value)
    if type(value) is dict:
        return all(type(k) is str and _wire_value(v, depth + 1) for k, v in value.items())
    return value is None or type(value) in (str, bool)


def _digest(data):
    encoded = json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return sha256(encoded.encode()).hexdigest()


class TurnError(PurrhapsError):
    """The program failed. Beliefs were rolled back and calls still count."""

    def __init__(self, kind, message, line, calls):
        self.kind, self.message, self.line, self.calls = kind, message, line, calls
        location = f"line {line}: " if line is not None else ""
        super().__init__(f"{kind}: {location}{message}")


class BayesianUpdateException(TurnError):
    """The supplied probabilities cannot yield a valid belief."""


class RattleSession:
    """Parse once and run one fresh lexical scope per turn. Use as a context manager."""

    def __init__(self, source=None, *, project=None, oracle=None, decision_oracle=None,
                 seed=0, max_calls=None, timeout=None, checkpoint=None):
        from .rattle import _configuration, binary

        if type(seed) is not int:
            raise ValueError("seed must be an integer")
        if max_calls is not None and (type(max_calls) is not int or not 0 < max_calls < 2**63):
            raise ValueError("max_calls must be a positive signed 64-bit integer")
        if timeout is not None and not 0 < timeout <= 86400:
            raise ValueError("timeout must be positive and at most 86400 seconds")
        self._project = load_project(project) if project is not None else None
        filename = None
        if source is None:
            if not self._project or "entry" not in self._project.data["project"]:
                raise ConfigurationError("supply source or a project with an entry")
            filename = self._project.root / self._project.data["project"]["entry"]
            source = filename.read_text(encoding="utf-8")
        if not isinstance(source, str):
            raise TypeError("source must be a string")
        self._options = SimpleNamespace(file=filename, seed=seed, max_calls=max_calls, timeout=timeout,
                                        model=None, decision_model=None, oracle_command=oracle,
                                        decision_oracle_command=decision_oracle)
        self._adapters = {("generative", None): oracle, ("decision", None): decision_oracle}
        config = _configuration(source, self._project, self._options)
        config["session"] = True
        self._source = source
        self._journal = []
        self._child = None
        self._stderr = tempfile.TemporaryFile()
        try:
            self._child = subprocess.Popen([binary(), "--host"], encoding="utf-8",
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=self._stderr)
            self._send(config)
            event = self._receive()
            if event[0] == "source":
                self._source = event[1]
                event = self._receive()
            if event != ["ready"]:
                raise PurrhapsError("expected a session-capable Rattle engine")
            # Include expanded imports and routing policy, never adapter configuration.
            self._program = _digest(dict(config, source=self._source, filename=None))
            if checkpoint is not None:
                self._restore(checkpoint)
        except BaseException:
            self._shutdown(abort=True)
            raise

    def _send(self, payload):
        from .rattle import _encode

        self._child.stdin.write(_encode(payload))
        self._child.stdin.flush()

    def _receive(self):
        line = self._child.stdout.readline()
        if not line:
            self._child.wait()
            self._stderr.seek(0)
            raise PurrhapsError(self._stderr.read().decode(errors="replace").strip()
                                or "Rattle engine closed the session")
        return json.loads(line)

    def _exchange(self, packet, replay=None):
        from .rattle import _answer

        self._send(packet)
        answers, prints = [], []
        while True:
            event = self._receive()
            if event[0] == "out":
                prints.append(event[1])
            elif event[0] == "ask":
                _, route, request = event
                key = _digest([route, request])
                if replay is None:
                    reply = json.loads(_answer(route, request, self._source, self._adapters,
                                               self._project, self._options))
                else:
                    saved = replay[len(answers)] if len(answers) < len(replay) else None
                    if (not isinstance(saved, dict) or saved.get("request") != key
                            or not isinstance(saved.get("reply"), dict)):
                        raise PurrhapsError("checkpoint oracle request mismatch")
                    reply = saved["reply"]
                answers.append({"request": key, "reply": reply})
                self._send(reply)
            elif event[0] in ("result", "error"):
                self._journal.append(dict(turn=packet, answers=answers, result=_digest([prints, event])))
                return event, prints
            else:
                raise PurrhapsError("unexpected Rattle session event")

    def turn(self, payload=None, *, perspective=""):
        """Return outputs, printed lines and the cumulative number of oracle calls."""
        if self._child is None:
            raise PurrhapsError("session is closed")
        if not isinstance(perspective, str) or (perspective and not perspective.strip()):
            raise ValueError("expected a perspective name or the default empty string")
        if not _wire_value(payload):
            raise ValueError("expected finite JSON with signed 64-bit integers and at most 127 nested containers")
        packet = dict(op="turn", input=deepcopy(payload), perspective=perspective)
        try:
            event, prints = self._exchange(packet)
        except BaseException:
            self._shutdown(abort=True)
            raise
        if event[0] == "error":
            fault = BayesianUpdateException if event[1] == "BayesianUpdateException" else TurnError
            raise fault(*event[1:])
        return dict(outputs=event[1], prints=prints, calls=event[2])

    def checkpoint(self):
        """Return a JSON journal. Treat it as private, like the input and model replies."""
        return dict(version=1, program=self._program, turns=deepcopy(self._journal))

    def _restore(self, checkpoint):
        if (not isinstance(checkpoint, dict) or checkpoint.get("version") != 1
                or checkpoint.get("program") != self._program or type(checkpoint.get("turns")) is not list):
            raise PurrhapsError("incompatible Rattle checkpoint")
        for record in deepcopy(checkpoint["turns"]):
            if (not isinstance(record, dict) or type(record.get("answers")) is not list
                    or not isinstance(record.get("turn"), dict) or record["turn"].get("op") != "turn"):
                raise PurrhapsError("invalid Rattle checkpoint")
            self._exchange(record["turn"], replay=record["answers"])
            if self._journal[-1] != record:
                raise PurrhapsError("checkpoint replay diverged")

    def _shutdown(self, *, abort):
        child, self._child = self._child, None
        if child is not None:
            if abort:
                child.kill()
            try:
                child.communicate(None if abort else '{"op":"close"}\n', timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
        self._stderr.close()

    def close(self):
        self._shutdown(abort=False)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
