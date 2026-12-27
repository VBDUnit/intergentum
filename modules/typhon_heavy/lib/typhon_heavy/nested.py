# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Synchronous calls from trusted packages back into the current program.

An execution owns the interpreter only while the guest or its result exporters
are running. A native call is a shorter scope within it. In particular a saved
method or copied Context must never extend the lifetime of either scope.
"""

from contextvars import ContextVar

from .config import depth_cost, ITERATION_BITS
from .errors import ErrorKind, TyphonError
from .values.DANGER_index import pay_for_array


# In the recursive facade fixture CPython 3.12 and 3.13 added 18 live frames per
# round trip. Statement and expression already cost two levels. Charge the other
# 16 once while the model is active. The parser and converters inherit that depth.
# Even with 96 extra native frames per call, the normal meter fired first at the
# largest supported budget. Runtime cost never depends on inspecting the stack.
MODEL_DEPTH_WEIGHT = 16
_current = ContextVar("typhon_heavy_execution", default=None)


class _Run:
    __slots__ = ("executor", "top")

    def __init__(self, ev):
        self.executor = ev
        self.top = None


def run_program(ev, module):
    """Bind after construction. Unbind before registry teardown, even on failure."""
    from .evaluator import _Exit
    from .values import DANGER_convert as convert

    run = _Run(ev)
    token = _current.set((run, None))
    try:
        value = ev.run(module)
        attempts = 0
        while True:
            ev.serotonin.check_running()
            try:
                return convert.program_value(ev.milieu.organism, value, ev.registry)
            except _Exit as signal:
                # The final exporter itself ran a model. Its exit supersedes
                # the discarded result. Do not recurse into another run.
                ev.serotonin.stress(1)
                ev.serotonin.stress_magnitude(attempts, ITERATION_BITS)
                attempts += 1
                value = signal.value
    finally:
        run.executor = None
        _current.reset(token)


class FacadeCall:
    """One native call. Account for direct callbacks, including their descendants."""
    __slots__ = ("nested_cost", "pending", "level", "token")

    def __init__(self, level):
        self.nested_cost = 0
        self.pending = None
        self.level = level
        self.token = None

    def check(self, serotonin):
        serotonin.check_running()
        if self.pending is not None:
            raise self.pending

    def invoke(self, serotonin, function):
        context = _current.get()
        if context is None:
            return function()
        run, outer = context
        ev = run.executor
        if ev is None or ev.serotonin is not serotonin or run.top is not outer:
            return function()
        self.token = _current.set((run, self))
        run.top = self
        try:
            try:
                result = function()
            except Exception:
                # A library may translate an exit into a normal host exception.
                self.check(serotonin)
                raise
            self.check(serotonin)
            return result
        finally:
            run.top = outer
            self.pending = None
            _current.reset(self.token)
            self.token = None


def _entry(milieu):
    from .values.DANGER_protocol import milieu_прогона
    context = _current.get()
    if context is not None:
        run, call = context
        ev = run.executor
        if (ev is not None and ev.milieu is milieu and milieu_прогона() is milieu
                and call is not None and run.top is call and call.token is not None):
            # A copied Context sees the same values but cannot reset a token
            # issued in the original Context. Renew it only on a valid entry.
            try:
                _current.reset(call.token)
            except ValueError:
                raise RuntimeError("Cannot execute a model from a copied context.") from None
            call.token = _current.set(context)
            return ev, call
    raise RuntimeError("Model execution requires a live synchronous call in its original run.")


def execute(milieu, source, variables, *, write_back):
    from .evaluator import _Exit
    ev, call = _entry(milieu)
    s = ev.serotonin
    call.check(s)
    before = s.remaining
    depth = ev.depth
    try:
        ev.depth = max(depth, call.level) + MODEL_DEPTH_WEIGHT
        s.stress(depth_cost(ev.depth))
        return _model(ev, source, variables, write_back)
    except _Exit as signal:
        # Only record an exit that survived guest with/finally. The mark
        # expires at the immediate native boundary, before outer finally.
        s.check_running()
        call.pending = signal
        raise
    except TyphonError as error:
        if error.guest_type is None:
            s.mark_terminal(error)
        else:
            # Preparing a recoverable diagnostic can copy guest-provided text.
            s.stress(1)
            s.stress(len(error.message))
            s.stress(len(error.debug))
        if error.kind not in (ErrorKind.INTERNAL, ErrorKind.BURNOUT):
            error.in_model(write_back)
        s.check_running()
        raise
    except Exception as cause:
        s.check_running()
        error = TyphonError(ErrorKind.INTERNAL, "internal error",
                            debug="model execution failed: " + type(cause).__name__)
        s.mark_terminal(error)
        raise error from None
    finally:
        ev.depth = depth
        call.nested_cost += before - s.remaining


def _model(ev, source, variables, write_back):
    from .builtins import _run_nested
    from .lang.lexer import SOURCE_BITS, valid_variable_name
    from .values import DANGER_convert as convert

    s = ev.serotonin
    s.stress(1)
    if type(source) is not str:
        raise TyphonError(ErrorKind.TYPE, "model source must be a string", guest_type="TypeError")
    if variables is None:
        variables = {}
    if type(variables) is not dict:
        raise TyphonError(ErrorKind.TYPE, "model variables must be a dictionary", guest_type="TypeError")
    s.stress_magnitude(len(source), SOURCE_BITS)
    s.stress(len(source))
    pay_for_array(s, len(variables))
    organism = ev.milieu.organism
    # Reserve the source working copy and per-name table slots before staging.
    # Containers use the same conversion meter as the rest of the run.
    workspace = 4 * len(source) + 32 * len(variables)
    organism.charge(workspace)
    try:
        names = {}
        memo = {}
        for name, value in variables.items():
            s.stress(1)
            if not valid_variable_name(s, name):
                raise TyphonError(ErrorKind.VALUE, "invalid model variable name", guest_type="ValueError")
            names[name] = convert.to_typhon(s, value, level=ev.depth, memo=memo)
        memo.clear()
        with ev._model_scope(names):
            result = _run_nested(ev, source, "exec" if write_back else "eval", model=True)
            s.check_running()
            if write_back:
                _commit(ev, variables)
                return None
            return convert.program_value(organism, result, ev.registry, level=ev.depth)
    finally:
        organism.release(workspace)


def _commit(ev, variables):
    """Stage an entire group, preserving graph identity across output names."""
    from .values import DANGER_convert as convert

    s = ev.serotonin
    s.stress(1)
    pay_for_array(s, len(variables))
    keys, values, deleted = [], [], []
    for key in variables:
        s.stress(len(key))
        if key in ev.functions or key in ev._model_imports or (key in ev._прозвища and key not in ev.names):
            raise TyphonError(ErrorKind.TYPE, "a model output was rebound to a function or import",
                              guest_type="TypeError")
        if key in ev.names:
            keys.append(key)
            values.append(ev.names[key])
        else:
            deleted.append(key)

    # This list is a transport envelope. A guest list literal would traverse
    # its operands again and cannot represent a pre-existing cyclic value.
    output = convert.program_value(ev.milieu.organism, values, ev.registry, level=ev.depth)
    pay_for_array(s, len(keys))
    updates = dict(zip(keys, output))
    s.stress(len(variables))
    s.check_running()
    # Exact dict and str keys. All fallible conversions, exporters and checks
    # have finished. The native caller owns the transferred values from here.
    variables.update(updates)
    for key in deleted:
        del variables[key]
