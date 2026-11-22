"""External submission automation boundaries.

Only explicitly configured adapters may implement this protocol.  The Worker owns
transaction boundaries; adapters never decide whether a final action is replayable.
"""
