"""Control-flow exceptions used when a worker loses work ownership."""


class WorkCancelled(RuntimeError):
    """The current work item was cancelled and must not publish further output."""


class LeaseLost(RuntimeError):
    """Another worker owns the current lease, so this worker must stop."""
